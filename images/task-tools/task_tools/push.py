"""Publisher, step 4: pushes the rebuilt commit to agent/<task> and opens a draft merge request.

Why a program: it checks everything again before it uses the push token. The base, the branch and the names in the merge
request come from the task record. From the step `rebuild` it takes only objects, and it applies the same rules to them.
A fault in `rebuild` therefore cannot choose what is pushed, or where.
"""

import os
import re
import signal
import sys
import tempfile
from contextlib import ExitStack

from . import settings
from .access import require_requester
from .changes import Rules, accepted_changes
from .cluster import Cluster
from .errors import Refused
from .git import Repo
from .gitlab import GitLab, GitLabError
from .isolation import limit_job
from .log import say
from .rebuild import AUTHOR_EMAIL, AUTHOR_NAME, commit_message, rebuilt_tree

MAX_TITLE = 255


def import_commit(repo, path, base, task, max_bytes, max_object_bytes):
    if os.path.getsize(path) > max_bytes:
        raise Refused("the rebuilt commit is too large")
    with open(path, "rb", buffering=0) as pack:
        objects = repo.import_pack(
            pack, "--strict", f"--max-input-size={max_bytes}", failure="the pack of the rebuilt commit is not valid")
    found = repo.describe(objects)
    if any(size > max_object_bytes for _, size in found.values()):
        raise Refused("the rebuild holds an object that is too large")
    commits = [name for name, (kind, _) in found.items() if kind == "commit"]
    if len(commits) != 1:
        raise Refused("the rebuild must give one commit")
    person = re.escape(f"{AUTHOR_NAME} <{AUTHOR_EMAIL}>") + r" [0-9]{1,10} \+0000"
    form = rf"tree [0-9a-f]{{40}}\nparent {base}\nauthor {person}\ncommitter {person}\n\n{re.escape(commit_message(task))}"
    text = repo.run("cat-file", "commit", commits[0], failure="the rebuilt commit cannot be read")
    if not re.fullmatch(form.encode(), text):
        raise Refused("the rebuilt commit has another parent, author or message")
    return commits[0]


def check_tree(repo, base, commit, rules):
    """The rules read the changes. This also refuses what is no change for them, such as other permission bits."""
    if rebuilt_tree(repo, base, accepted_changes(repo, base, commit, rules)) != repo.tree(commit):
        raise Refused("the rebuilt commit changes more than its files")


def find_merge_request(gitlab, branch, seen=None):
    """The open merge request of the task, or None before the first publish. `seen` must still be open."""
    requests = gitlab.my_merge_requests(branch)
    if any(item["state"] != "opened" for item in requests):
        raise Refused("the merge request of this task is merged or closed. Start a new task")
    if seen and seen["iid"] not in [item["iid"] for item in requests]:
        raise Refused(f"the merge request !{seen['iid']} of this task is gone")
    if not requests and (others := gitlab.merge_requests(branch, state="opened")):
        # GitLab opens no second one for the same branches.
        raise Refused(f"another person opened !{others[0]['iid']} for the branch of the task. Close it first")
    return requests[0] if requests else None


def published_commit(gitlab, branch, base, merge_request):
    """The commit of an earlier publish, or an empty string."""
    found = gitlab.find("the branch of the task", "repository", "branches", branch)
    if not found:
        return ""
    commit = found["commit"]
    if not merge_request:
        raise Refused("the branch of the task exists, but this pipeline opened no merge request for it. Delete the branch")
    # An amend or a rebase keeps the author and changes the committer.
    if {commit["author_email"], commit["committer_email"]} != {AUTHOR_EMAIL} or commit["parent_ids"] != [base]:
        raise Refused("a person pushed to the branch of the task. This publish would remove that work")
    return commit["id"]


def make_drafts(gitlab, branch):
    """Every open merge request of the branch, because a person can open another one, for example for a release."""
    for item in gitlab.merge_requests(branch, state="opened"):
        if not item["draft"]:
            gitlab.call(
                "the change to a draft", "merge_requests", item["iid"], method="PUT",
                body={"title": f"Draft: {item['title']}"[:MAX_TITLE]})


def replace_commit(repo, gitlab, branch, before, commit, still_open):
    """Pushes `commit`. Returns the undo, which has already run when this fails."""
    def put_back():
        # The lease protects a later commit of a person. The job then reports why the publish failed, not this.
        try:
            repo.push(gitlab.remote, before, branch, expected=commit)
        except Refused:
            say("The branch was not put back. It moved, or GitLab refused the push.")

    with ExitStack() as undo:
        still_open()
        # Before the push: a push that times out can still move the branch.
        undo.callback(put_back)
        repo.push(gitlab.remote, commit, branch, expected=before)
        make_drafts(gitlab, branch)
        still_open()
        return undo.pop_all()


def open_merge_request(gitlab, branch, task, spec):
    description = "\n".join((
        f"Requested by @{spec['requesterLogin']} for #{spec['ticket']}. An agent wrote this change.", "",
        f"- Task: `{task}`", f"- Base commit: {spec['baseCommit']}", f"- Ticket text: `{spec['ticketHash']}`",
        f"- Model: `{spec['model']}`", f"- Image: `{spec['image']}`",
    ))
    return gitlab.call("the new merge request", "merge_requests", method="POST", body={
        "source_branch": branch, "target_branch": gitlab.call("the repo")["default_branch"],
        "title": f"Draft: Task {task} for #{spec['ticket']}", "description": description,
        "assignee_id": int(spec["requesterId"]), "remove_source_branch": True,
    })


def main():
    # A canceled job gets this signal. The exit runs the undo.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    limit_job()
    task = settings.task_id()
    cluster = Cluster.from_environment()
    spec = cluster.open_task(task)
    require_requester(spec["requesterId"])
    audit_issue = settings.number("TASK_AUDIT_ISSUE")
    rules, base, branch = Rules.from_environment(), spec["baseCommit"], f"agent/{task}"
    gitlab = GitLab.from_environment()
    merge_request = find_merge_request(gitlab, branch)
    before = published_commit(gitlab, branch, base, merge_request)

    def still_open():
        """A person can merge or close the request, and the clean-up can close the task, while this runs."""
        cluster.open_task(task)
        find_merge_request(gitlab, branch, seen=merge_request)

    with tempfile.TemporaryDirectory() as work:
        repo = Repo(os.path.join(work, "repo"))
        repo.fetch_commit(gitlab.remote, base)
        commit = import_commit(
            repo, "rebuild/pack", base, task, settings.number("TASK_MAX_BUNDLE_BYTES", 20 << 20), rules.max_blob_bytes)
        check_tree(repo, base, commit, rules)
        if before:
            repo.fetch_published(gitlab.remote, before)
        make_drafts(gitlab, branch)
        with replace_commit(repo, gitlab, branch, before, commit, still_open) as undo:
            merge_request = merge_request or open_merge_request(gitlab, branch, task, spec)
            undo.pop_all()
    note = f"Task `{task}`: merge request !{merge_request['iid']}"
    gitlab.ensure_note(audit_issue, note)
    try:
        gitlab.ensure_note(spec["ticket"], note)
    except GitLabError as error:
        # The author of a ticket can delete it at any moment. The work is published.
        if error.status != 404:
            raise
    say(f"The merge request !{merge_request['iid']} is up to date.")
