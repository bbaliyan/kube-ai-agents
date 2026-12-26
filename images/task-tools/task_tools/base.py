"""Publisher, step 1: gets the recorded base commit from GitLab with a read token.

Why a program: it joins the ID token, the task record and Git. The output is all that the next two steps know about the
task: they cannot read the record.
"""

import os
import tempfile

from . import settings
from .access import require_requester
from .cluster import Cluster
from .git import Repo
from .gitlab import GitLab
from .log import say


def main():
    spec = Cluster.from_environment().open_task(settings.task_id())
    require_requester(spec["requesterId"])
    os.makedirs("base", exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        repo = Repo(os.path.join(work, "repo"))
        repo.fetch_commit(GitLab.from_environment().remote, spec["baseCommit"])
        with open("base/pack", "wb") as pack:
            repo.export_base(spec["baseCommit"], pack)
    for name in ("baseCommit", "requesterId"):
        with open(f"base/{name}", "w") as file:
            file.write(spec[name])
    say("The base commit is ready.")
