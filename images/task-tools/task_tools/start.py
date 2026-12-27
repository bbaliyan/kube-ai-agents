"""Makes a task: an actor, its egress policy, the notes and the record, in this order.

Why a program: one transaction over GitLab, Agent Substrate and Kubernetes, with an identity check before it and a
rollback after a failure. No declarative tool spans the three.

The record comes last, because it opens the task. The gate wakes no actor without a record, so an actor never runs
before its egress policy exists. When a step fails, the actor and the notes are removed. The
audit note stays when it is not known whether the record exists. When the run is killed, the
clean-up removes the actor, because it has no record.

A handoff ticket starts only with its approval, at the approved base commit. The approval is verified before the actor
and again before the record. Any other ticket starts at the head of the default branch.
"""

import hashlib
import json
import re
import secrets
import signal
import sys
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta

from . import settings
from .cluster import Cluster, ClusterError
from .errors import Refused
from .gitlab import GitLab
from .handoff_approval import approval_of
from .identity import person_of_this_job
from .log import say
from .tickets import check_audit_issue, open_ticket, text_of

DEVELOPER = 30
# GitLab takes 1,000,000 characters in a note.
MAX_RECORDED_BYTES = 500_000
WEB_USER_CLAIMS = ("user_id", "user_login", "user_email")


def check_person(gitlab, person):
    member = gitlab.find("the membership of the person", "members", "all", person.id)
    if not member or member.get("state") != "active" or member.get("access_level", 0) < DEVELOPER:
        raise Refused("only an active member of the repo with the role Developer or higher can start a task")


def check_limit(cluster, person, limit):
    if sum(record["spec"]["requesterId"] == person.id for record in cluster.tasks()) >= limit:
        raise Refused(f"you have {limit} open tasks, which is the limit")


def base_commit(gitlab, opt_in):
    commit = gitlab.default_commit()
    if gitlab.find("the opt-in file", "repository", "files", opt_in, ref=commit) is None:
        raise Refused("the repo has no opt-in file on its default branch")
    return commit


def as_data(value):
    """One line of JSON with only ASCII and no character that ends a code block, names a person or starts HTML.

    GitLab reads a quick action only at the start of a line, and this line starts with a quote or a brace.
    """
    line = json.dumps(value)
    for character in "`@<>&":
        line = line.replace(character, f"\\u{ord(character):04x}")
    # Its size in a call to the API, which encodes it again.
    if len(json.dumps(line)) > MAX_RECORDED_BYTES:
        raise Refused("the text is too long for the audit record")
    return line


def web_user(person, claim):
    if claim not in WEB_USER_CLAIMS:
        raise Refused("TASK_WEB_USER_CLAIM is not valid")
    user = str(person.claims.get(claim) or "")
    if not re.fullmatch(r"[!-~]{1,254}", user):
        raise Refused(f"the ID token has no valid {claim}")
    return user


def audit_note(task, spec, text):
    return "\n".join((
        f"Task `{task}` started", "",
        f"- Requester: `{spec['requesterLogin']}` (ID {spec['requesterId']})",
        f"- Ticket: #{spec['ticket']}, text `{spec['ticketHash']}`",
        f"- Base commit: {spec['baseCommit']}",
        f"- Model: `{spec['model']}`",
        f"- Image: `{spec['image']}`",
        f"- Expires: {spec['expiresAt']}", "",
        "The text of the ticket, as a JSON string:", "",
        "```json", text, "```",
    ))


def ticket_note(task, spec, host):
    return "\n".join((
        f"@{spec['requesterLogin']} started the task `{task}`: https://{task}.{host}", "",
        f"Only they can open and publish it. It closes on {spec['expiresAt']} at the latest.",
    ))


def main():
    # A canceled job gets this signal. The exit runs the rollback.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    person = person_of_this_job()
    ticket = settings.number("TASK_TICKET")
    audit_issue = settings.number("TASK_AUDIT_ISSUE")
    host = settings.text("TASK_BASE_HOST", pattern=r"[a-z0-9.-]+")
    user = web_user(person, settings.text("TASK_WEB_USER_CLAIM", "user_id"))
    lifetime = timedelta(days=settings.number("TASK_MAX_DAYS", 30))
    gitlab, cluster = GitLab.from_environment(), Cluster.from_environment()

    check_person(gitlab, person)
    opt_in = settings.text("TASK_OPT_IN_FILE", ".gitlab/task-agents.yml")
    base = base_commit(gitlab, opt_in)
    check_audit_issue(gitlab, audit_issue)
    found = open_ticket(gitlab, ticket)
    text = text_of(found)
    recorded_text = as_data(text)
    check_limit(cluster, person, settings.number("TASK_MAX_OPEN", 5))
    config = cluster.instance_config()
    approval = approval_of(found, config, audit_issue)
    if approval:
        base, _ = approval.verify(cluster)

    task = "t" + secrets.token_hex(6)
    actor = f"{task}-{base}"
    with ExitStack() as undo, ExitStack() as undo_audit:
        # Before the call: a call that times out can still make the actor.
        undo.callback(cluster.delete_actor, actor)
        uid = cluster.create_actor(actor, config["template"])
        cluster.create_egress_policy(actor, config["egress-policy.yaml"])
        spec = {
            "webUser": user, "requesterId": person.id, "requesterLogin": person.login, "actorUID": uid, "baseCommit": base,
            "expiresAt": (datetime.now(UTC) + lifetime).strftime("%Y-%m-%dT%H:%M:%SZ"), "ticket": ticket,
            "ticketHash": "sha256:" + hashlib.sha256(text.encode()).hexdigest(), "model": config["model"], "image": config["image"],
        }
        # Again, because the note holds the text of the ticket, and a person can open the issue while the actor is made.
        check_audit_issue(gitlab, audit_issue)
        undo_audit.callback(gitlab.delete_note, audit_issue, gitlab.add_note(audit_issue, audit_note(task, spec, recorded_text)))
        undo.callback(gitlab.delete_note, ticket, gitlab.add_note(ticket, ticket_note(task, spec, host)))
        if approval:
            # Again, because a person can change a source while the actor is made.
            _, checked_head = approval.verify(cluster)
            # A merge during verification could change the selected files or end the opt-in.
            if base_commit(gitlab, opt_in) != checked_head:
                raise Refused("the default branch moved during verification. Start the pipeline again")
        # A call without an answer can still make the record, and every record needs its audit note.
        remove_audit_note = undo_audit.pop_all()
        try:
            cluster.create_task(task, spec)
        except ClusterError as error:
            if error.is_certain:
                remove_audit_note.close()
            raise
        undo.pop_all()
    say(f"The task {task} is open. Its link is on the ticket.")
