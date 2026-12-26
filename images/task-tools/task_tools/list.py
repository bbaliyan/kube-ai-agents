"""Packages, step 1: reads the manifests of a commit as data, and writes the request that a person approves.

It has no credential and no network, as the step `rebuild`. It runs no package manager, because a project file and a POM
are code. With a task it first makes the clean commit of `rebuild` in memory, with the same rules, and reads that one.
Without a task it reads the base commit, which is the head of the default branch.

Why a program: no package manager lists what a manifest wants without running it.
"""

import os
import tempfile

from . import request, settings
from .changes import Rules
from .errors import Refused
from .git import Repo
from .isolation import enter, limit_job
from .log import say
from .package_files import pack
from .rebuild import bundle_limits, read_base_commit, rebuild_commit
from .start import as_data


def main():
    task = settings.text("TASK_ID", "", pattern=f"({settings.TASK_ID.pattern})?")
    enter("list", read=("base", "fetch") if task else ("base",), write="list")
    limit_job()
    stack = settings.text("TASK_STACK", pattern="|".join(request.STACKS))
    base = read_base_commit()
    with tempfile.TemporaryDirectory() as work:
        repo = Repo(os.path.join(work, "repo"))
        if task:
            commit, agent_commit, _ = rebuild_commit(
                repo, "base/pack", base, "fetch/bundle", task, Rules.from_environment(), *bundle_limits())
        else:
            with open("base/pack", "rb") as file:
                repo.import_base(file, base)
            commit = agent_commit = base
        found = request.make(repo, stack, task, base, commit, agent_commit)
        locks = request.locks_of(repo, base, stack)
    data = request.encode(found)
    # The limit of the audit record counts now, and not after a person read the request.
    as_data(found)
    for path, content in ((request.FILE, data), (request.LOCKS, pack(locks))):
        with open(path, "wb") as file:
            file.write(content)
    say(f"Stack {stack}, task {task or 'none'}, commit {agent_commit}, base commit {base}\n\n{request.table(found)}\n")
    digest = request.digest_of(data)
    approved = settings.text("TASK_APPROVE", "")
    if approved and approved != digest:
        raise Refused(f"this request has the digest {digest}, and the input `approve` has another one. Read the request again")
    say(f"Digest of the request: {digest}")
    if not approved:
        say("Nothing is approved. To approve these packages, start the pipeline again with this digest in `approve`.")
