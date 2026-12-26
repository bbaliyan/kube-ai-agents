"""The request: one file with everything that a person approves. Its digest is the SHA-256 of the file.

A retry of an earlier job can replace the file, so the digest comes from the input of the pipeline, which nobody can
change after the start. Each job after the approval computes the digest again and compares.
"""

import hashlib
import json
from collections import Counter

from . import maven, npm, nuget, settings
from .data import parse_json
from .errors import Refused
from .package_files import MAX_LOCK_BYTES, MAX_LOCKS_BYTES, MAX_MANIFEST_BYTES, STACKS, name_of, read_files

FILE, LOCKS = "list/request.json", "list/lock-files.tar"
APPROVAL, PROGRAM = "approve/approval.json", "approve/task-tools.pyz"
MAX_BYTES = 16 << 20
TOOLS = {"dotnet": nuget, "node": npm, "java": maven}


def locks_of(repo, commit, stack):
    locks = read_files(repo, commit, STACKS[stack][1], MAX_LOCK_BYTES)
    if sum(map(len, locks.values())) > MAX_LOCKS_BYTES:
        raise Refused("the lock files are too large together")
    return locks


def make(repo, stack, task, base, commit, agent_commit):
    """`commit` holds the files. `agent_commit` is the name that the agent and a person know."""
    manifests = read_files(repo, commit, STACKS[stack][0], MAX_MANIFEST_BYTES)
    listing = TOOLS[stack].read(manifests)
    notes, before = listing.notes, []
    try:
        before = TOOLS[stack].read(read_files(repo, base, STACKS[stack][0], MAX_MANIFEST_BYTES)).items
    except Refused:
        notes = [*notes, "the manifests of the base commit are not readable for this step, so each entry counts as new"]
    return {
        "stack": stack, "task": task, "commit": agent_commit, "base": base,
        "manifests": name_of(manifests), "locks": name_of(locks_of(repo, base, stack)),
        "packages": _compared(listing.items, before), "removed": _removed(listing.items, before),
        "notes": notes, "project": listing.project,
    }


def _key(item):
    return item["file"], item["kind"], item["name"]


def _compared(items, before):
    """Each item with its difference to the base commit."""
    old = {_key(item): item["version"] for item in before}
    same = Counter((*_key(item), item["version"]) for item in before)
    result = []
    for item in items:
        full = (*_key(item), item["version"])
        change = "" if same[full] else f"was {old[_key(item)]}" if _key(item) in old else "new"
        same[full] -= 1
        result.append(item | {"change": change})
    return result


def _removed(items, before):
    now = {_key(item) for item in items}
    return [item for item in before if _key(item) not in now]


def encode(request):
    return (json.dumps(request, sort_keys=True, indent=1) + "\n").encode()


def digest_of(data):
    return hashlib.sha256(data).hexdigest()


def table(request):
    """The request for a person. The changes come first."""
    rows = [(item["change"], item["kind"], item["name"], item["version"], item["file"]) for item in request["packages"]]
    rows.sort(key=lambda row: not row[0])
    rows += [("removed", item["kind"], item["name"], item["version"], item["file"]) for item in request["removed"]]
    rows = [("CHANGE", "KIND", "NAME", "VERSION", "FILE"), *rows]
    widths = [min(60, max(len(row[column]) for row in rows)) for column in range(5)]
    lines = ["  ".join(text.ljust(width) for text, width in zip(row, widths)).rstrip() for row in rows]
    return "\n".join([*lines, *(f"Note: {note}" for note in request["notes"])])


def approved_digest():
    return settings.text("TASK_APPROVE", pattern=r"[0-9a-f]{64}")


def read_request():
    """The request with the digest of the input, and nothing else."""
    data = read_limited(FILE, MAX_BYTES)
    if digest_of(data) != approved_digest():
        raise Refused("the request has another digest than the input `approve`. Read the request again")
    return parse_json(FILE, data)


def read_approved_request():
    """Also proves that the job `approve` verified a person for this digest."""
    request = read_request()
    if parse_json(APPROVAL, read_limited(APPROVAL, 1 << 16)).get("digest") != approved_digest():
        raise Refused("the approval is for another digest")
    return request


def read_limited(path, max_bytes):
    try:
        with open(path, "rb") as file:
            data = file.read(max_bytes + 1)
    except OSError:
        raise Refused(f"{path} cannot be read") from None
    if len(data) > max_bytes:
        raise Refused(f"{path} is too large")
    return data
