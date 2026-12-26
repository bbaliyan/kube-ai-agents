"""Publisher, step 3: makes one clean commit from the hostile bundle of an actor. It has no credential and no network.

Why a program: no Git command compares a bundle with a list of allowed changes, and GitLab has no push rules on the free
edition. Git does the parsing. Only the header of the bundle is read here, because it must have exactly one form.

The commit is built from the tree of the base and the accepted changes. So a forbidden entry cannot reach it, even when
a rule below misses it in the tree of the actor. The commits of the actor, with their files and authors, stay behind.
"""

import os
import re
import tempfile
import time

from . import settings
from .changes import Rules, accepted_changes
from .errors import Refused
from .git import Repo
from .isolation import enter, limit_job
from .log import say
from .trees import TreeReader, write_tree

AUTHOR_NAME = "Task agent"
AUTHOR_EMAIL = "task-agent@noreply.invalid"

HEADER_BYTES = 1 << 16
HEADER = re.compile(
    rb"# v2 git bundle\n-(?P<base>[0-9a-f]{40})(?: [^\n]*)?\n(?P<tip>[0-9a-f]{40}) refs/heads/task\n\n(?=PACK)"
)


def read_header(bundle, base, max_objects):
    """Leaves `bundle` at the start of the pack and returns the commit of the actor."""
    start = bundle.read(HEADER_BYTES)
    header = HEADER.match(start)
    if not header:
        raise Refused("the bundle must have one ref, refs/heads/task, and one prerequisite")
    if header["base"].decode() != base:
        raise Refused("the prerequisite of the bundle is not the base commit of the task")
    pack = start[header.end():]
    if len(pack) < 12 or int.from_bytes(pack[8:12]) > max_objects:
        raise Refused("the bundle has too many objects")
    bundle.seek(header.end())
    return header["tip"].decode()


def import_bundle(repo, path, base, base_objects, rules, max_bytes, max_objects):
    if os.path.getsize(path) > max_bytes:
        raise Refused("the bundle is too large")
    # No buffer: git continues to read at the position of this file.
    with open(path, "rb", buffering=0) as bundle:
        tip = read_header(bundle, base, max_objects)
        # --strict refuses a pack with a malformed object or a link to an object that is missing or of another type.
        objects = repo.import_pack(
            bundle, "--fix-thin", "--strict", f"--max-input-size={max_bytes}", failure="the pack of the bundle is not valid",
        )
    # --fix-thin adds objects of the base to the pack, and their size is not the work of the actor.
    sizes = repo.describe(objects - base_objects)
    if any(size > rules.max_blob_bytes for _, size in sizes.values()):
        raise Refused("the bundle holds an object that is too large, maybe in an older commit")
    if sizes.get(tip, ("missing",))[0] != "commit":
        raise Refused("the ref of the bundle is not a commit of the bundle")
    return tip


def rebuilt_tree(repo, base, changes):
    with TreeReader(repo) as reader:
        tree = write_tree(repo, reader, repo.tree(base), changes)
    if not tree:
        raise Refused("no file is left")
    return tree


def write_commit(repo, base, changes, task):
    tree = rebuilt_tree(repo, base, changes)
    date = f"{int(time.time())} +0000"
    identity = {
        "GIT_AUTHOR_NAME": AUTHOR_NAME, "GIT_AUTHOR_EMAIL": AUTHOR_EMAIL, "GIT_AUTHOR_DATE": date,
        "GIT_COMMITTER_NAME": AUTHOR_NAME, "GIT_COMMITTER_EMAIL": AUTHOR_EMAIL, "GIT_COMMITTER_DATE": date,
    }
    return repo.run(
        "commit-tree", tree, "-p", base, data=commit_message(task).encode(), env=identity,
        failure="the commit cannot be written",
    ).decode().strip()


def commit_message(task):
    return f"Task {task}\n"


def rebuild_commit(repo, base_pack, base, bundle, task, rules, max_bytes, max_objects):
    """Returns the clean commit, the commit of the actor and the number of changes."""
    with open(base_pack, "rb") as pack:
        base_objects = repo.import_base(pack, base)
    tip = import_bundle(repo, bundle, base, base_objects, rules, max_bytes, max_objects)
    changes = accepted_changes(repo, base, tip, rules)
    return write_commit(repo, base, changes, task), tip, len(changes)


def rebuild(base_pack, base, bundle, task, output, rules, max_bytes, max_objects):
    with tempfile.TemporaryDirectory() as work:
        repo = Repo(os.path.join(work, "repo"))
        commit, _, count = rebuild_commit(repo, base_pack, base, bundle, task, rules, max_bytes, max_objects)
        with open(output, "wb") as pack:
            repo.export_commit(commit, base, pack)
    return count


def read_base_commit():
    with open("base/baseCommit") as file:
        base = file.read().strip()
    if not settings.COMMIT.fullmatch(base):
        raise Refused("the base commit is not valid")
    return base


def bundle_limits():
    return settings.number("TASK_MAX_BUNDLE_BYTES", 20 << 20), settings.number("TASK_MAX_OBJECTS", 20000)


def main():
    enter("rebuild", read=("base", "fetch"), write="rebuild")
    limit_job()
    count = rebuild(
        "base/pack", read_base_commit(), "fetch/bundle", settings.task_id(), "rebuild/pack", Rules.from_environment(), *bundle_limits())
    say(f"One commit with {count} changed files is ready for the push.")
