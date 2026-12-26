"""Closes the tasks that are done, expired or not used, and removes actors that have no record.

Why a program: whether a task is over depends on GitLab (the merge request), Agent Substrate (the last use) and the
record (the expiry). Neither a TTL of Kubernetes nor a policy of Agent Substrate joins them.

To close a task is to delete its record first. From then on the gate refuses it, whatever happens to the actor. A run
that stops there leaves an actor with no record, which the next run removes.

The last use is `metadata.updateTime` of the actor. Agent Substrate sets it on each resume and each suspend, and the
idle suspend ends every period of use. An actor that is not suspended is in use now.
"""

from datetime import UTC, datetime, timedelta

from . import settings
from .cluster import Cluster, is_expired, parse_time
from .errors import Refused
from .gitlab import GitLab
from .identity import person_of_this_job
from .log import say

# An actor without a record can belong to a start that still runs.
START_GRACE = timedelta(hours=1)
# GitLab locks a merge request while it merges, and opens it again when the merge fails.
FINAL_STATES = {"merged", "closed"}


class CleanUp:
    def __init__(self, cluster, gitlab, audit_issue, max_idle, notice, closed_grace):
        self.cluster, self.gitlab, self.audit_issue = cluster, gitlab, audit_issue
        self.max_idle, self.notice, self.closed_grace = max_idle, notice, closed_grace
        self.now = datetime.now(UTC)
        self.failures = 0

    def run(self):
        # The actors first: a task that starts between the two lists then has a record and no actor here, not the other way
        # round. So its actor is not taken for an orphan, and it is read again.
        actors = {actor["metadata"]["name"]: actor for actor in self.cluster.actors()}
        records = {actor_name(record): record for record in self.cluster.tasks()}
        for name, record in records.items():
            self.attempt(record["metadata"]["name"], self.check, record, name, actors.get(name))
        tasks = {record["metadata"]["name"] for record in records.values()}
        for name, actor in actors.items():
            is_task = settings.ACTOR_NAME.fullmatch(name)
            if is_task and name.split("-")[0] not in tasks and parse_time(actor["metadata"]["createTime"]) < self.now - START_GRACE:
                self.attempt(name, self.remove_orphan, name)

    def attempt(self, name, action, *args):
        """One task that fails does not stop the others."""
        try:
            action(*args)
        except Refused as refusal:
            self.failures += 1
            say(f"FAILED: {name}: {refusal}")

    def remove_orphan(self, name):
        self.cluster.delete_actor(name)
        say(f"Removed {name}: an actor with no record.")

    def check(self, record, name, actor):
        task, spec = record["metadata"]["name"], record["spec"]
        if not settings.ACTOR_NAME.fullmatch(name):
            raise Refused("the record names no actor of a task, so nothing is deleted")
        actor = actor or self.cluster.actor(name)
        if is_expired(record):
            return self.close(record, "it expired")
        if not actor or actor["metadata"]["uid"] != spec["actorUID"]:
            return self.close(record, "its actor is gone")
        requests = self.gitlab.my_merge_requests(f"agent/{task}")
        states = {item["state"] for item in requests}
        if states and states <= FINAL_STATES:
            return self.check_final(record, states, requests)
        last_use = self.last_use(actor)
        idle_end, expiry = last_use + self.max_idle, parse_time(spec["expiresAt"])
        if self.now < min(idle_end, expiry) - self.notice:
            return None
        if expiry <= idle_end:
            text = f"The task `{task}` closes on {expiry:%Y-%m-%d}, because its time ends. Publish the work before that."
        else:
            text = (f"The task `{task}` was last used on {last_use:%Y-%m-%d}. It closes when nobody uses it for "
                    f"{self.notice.days} more days. Open it to keep it.")
        noticed = self.notify(spec["ticket"], text)
        if self.now >= idle_end and noticed <= self.now - self.notice:
            return self.close(record, "nobody used it")
        return None

    def check_final(self, record, states, requests):
        """Any Developer can close our request, so a person gets time to open it again. A merge is the end."""
        if "merged" in states:
            return self.close(record, "its merge request is merged")
        # GitLab does not know `closed_at` of every request.
        closed = max(parse_time(item["closed_at"] or item["updated_at"]) for item in requests).astimezone(UTC)
        # The time in the text makes a new notice when the request is closed again.
        noticed = self.notify(record["spec"]["ticket"], (
            f"The merge request of the task `{record['metadata']['name']}` was closed on {closed:%Y-%m-%d at %H:%M:%S} UTC. "
            f"The task closes {self.closed_grace // timedelta(hours=1)} hours after this note. "
            "Open the merge request again to keep it."))
        if noticed <= self.now - self.closed_grace:
            return self.close(record, "its merge request is closed")
        return None

    def last_use(self, actor):
        in_use = actor["status"]["state"] not in ("ACTOR_STATE_SUSPENDED", "ACTOR_STATE_CRASHED")
        return self.now if in_use else parse_time(actor["metadata"]["updateTime"])

    def issue_exists(self, issue):
        return self.gitlab.find("the issue", "issues", issue) is not None

    def notify(self, ticket, text):
        """Writes the notice once, and returns when it got this text."""
        issue = ticket if self.issue_exists(ticket) else self.audit_issue
        for note in self.gitlab.my_notes(issue):
            if note["body"] == text:
                # A Maintainer can edit an old note of the bot into this one.
                return max(parse_time(note["created_at"]), parse_time(note["updated_at"]))
        self.gitlab.add_note(issue, text)
        return self.now

    def close(self, record, reason):
        task, ticket = record["metadata"]["name"], record["spec"]["ticket"]
        self.cluster.delete_task(task)
        self.cluster.delete_actor(actor_name(record))
        say(f"Closed {task}: {reason}.")
        text = f"The task `{task}` is closed: {reason}. Its actor and its snapshots are deleted."
        self.gitlab.add_note(self.audit_issue, text)
        if self.issue_exists(ticket):
            self.gitlab.add_note(ticket, text)


def actor_name(record):
    return f"{record['metadata']['name']}-{record['spec']['baseCommit']}"


def main():
    # It closes nothing before its time, so any person can own the schedule. The project and the branch must be right.
    person_of_this_job()
    cluster = Cluster.from_environment()
    clean_up = CleanUp(
        cluster, GitLab.from_environment(), settings.number("TASK_AUDIT_ISSUE"),
        timedelta(days=settings.number("TASK_MAX_IDLE_DAYS", 14)), timedelta(days=settings.number("TASK_NOTICE_DAYS", 3)),
        timedelta(hours=settings.number("TASK_CLOSED_HOURS", 24)),
    )
    clean_up.run()
    if clean_up.failures:
        raise Refused(f"{clean_up.failures} tasks or actors could not be handled")
    cluster.renew_lease()
    say("The clean-up is complete.")
