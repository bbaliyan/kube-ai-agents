"""Publisher, step 1: gets the recorded base commit from GitLab with a read token.

The action `packages` can run without a task. Then the base commit is the head of the default branch.

Why a program: it joins the ID token, the task record and Git. The output is all that the next two steps know about the
task: they cannot read the record.
"""

import os
import tempfile

from . import settings
from .access import require_developer, require_requester
from .cluster import Cluster
from .git import Repo
from .gitlab import GitLab
from .log import say


def main():
    gitlab = GitLab.from_environment()
    found = {}
    if settings.text("TASK_ACTION", "publish") == "packages" and not settings.text("TASK_ID", ""):
        require_developer()
    else:
        spec = Cluster.from_environment().open_task(settings.task_id())
        require_requester(spec["requesterId"])
        found = {name: spec[name] for name in ("baseCommit", "requesterId")}
    os.makedirs("base", exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        repo = Repo(os.path.join(work, "repo"))
        if not found:
            found["baseCommit"] = repo.remote_head(gitlab.remote)
        repo.fetch_commit(gitlab.remote, found["baseCommit"])
        with open("base/pack", "wb") as pack:
            repo.export_base(found["baseCommit"], pack)
    for name, value in found.items():
        with open(f"base/{name}", "w") as file:
            file.write(value)
    say("The base commit is ready.")
