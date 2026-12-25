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
from .isolation import drop_network, limit_resources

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


def write_commit(repo, base, changes, task):
    index = {"GIT_INDEX_FILE": os.path.join(repo.path, "rebuild-index")}
    repo.run("read-tree", base, env=index, failure="the tree of the base cannot be read")
    entries = "".join(f"{change.new_mode} {change.blob}\t{change.path}\0" for change in changes)
    repo.run("update-index", "-z", "--index-info", data=entries.encode(), env=index, failure="the tree cannot be written")
    tree = repo.run("write-tree", env=index, failure="the tree cannot be written").decode().strip()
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


def rebuild(base_pack, base, bundle, task, output, rules, max_bytes, max_objects):
    with tempfile.TemporaryDirectory() as work:
        repo = Repo(os.path.join(work, "repo"))
        with open(base_pack, "rb") as pack:
            base_objects = repo.import_base(pack, base)
        tip = import_bundle(repo, bundle, base, base_objects, rules, max_bytes, max_objects)
        changes = accepted_changes(repo, base, tip, rules)
        commit = write_commit(repo, base, changes, task)
        with open(output, "wb") as pack:
            repo.export_commit(commit, base, pack)
    return len(changes)


def main():
    rules = Rules.from_environment()
    max_bytes = settings.number("TASK_MAX_BUNDLE_BYTES", 20 << 20)
    max_objects = settings.number("TASK_MAX_OBJECTS", 20000)
    task = settings.text("TASK_ID", pattern=settings.TASK_ID)
    with open("base/commit") as file:
        base = file.read().strip()
    if not settings.COMMIT.fullmatch(base):
        raise Refused("the base commit is not valid")
    limit_resources(
        settings.number("TASK_CPU_SECONDS", 120),
        settings.number("TASK_MEMORY_BYTES", 2 << 30),
        settings.number("TASK_FILE_BYTES", 1 << 30),
    )
    drop_network()
    os.makedirs("rebuild", exist_ok=True)
    count = rebuild("base/pack", base, "fetch/bundle", task, "rebuild/pack", rules, max_bytes, max_objects)
    print(f"One commit with {count} changed files is ready for the push.")
