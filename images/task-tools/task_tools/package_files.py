"""The manifests and the lock files of a stack, and the name of a set of files.

`task-deps` in the images of the stacks gives the same names. The rule is in the README of the pipelines, section
"Names". A test of each side has the same fixed example.
"""

import hashlib
import io
import os
import re
import tarfile

from .errors import Refused

# The manifests and the lock files of each stack.
STACKS = {
    "dotnet": (r"(.*/)?([^/]*\.(cs|fs|vb)proj|Directory\.(Build|Packages)\.props)", r"(.*/)?packages\.lock\.json"),
    "node": (r"(.*/)?package\.json", r"(.*/)?package-lock\.json"),
    "java": (r"(.*/)?pom\.xml", r"\.mvn/checksums/checksums\.sha256"),
}
PATH = re.compile(r"[A-Za-z0-9_@+.-]+(/[A-Za-z0-9_@+.-]+)*")
MAX_FILES = 1000
MAX_MANIFEST_BYTES = 1 << 20
MAX_LOCK_BYTES = 32 << 20
MAX_LOCKS_BYTES = 64 << 20


def is_path(text):
    """A plain relative path that stays in the repo."""
    return bool(PATH.fullmatch(text)) and not {".", ".."} & set(text.split("/"))


def read_files(repo, commit, pattern, max_bytes):
    """The files of the commit that match, as {path: content}."""
    listing = repo.run("ls-tree", "-r", "-z", commit, failure="the files of a commit cannot be listed")
    found = {}
    for entry in listing.decode(errors="surrogateescape").split("\0")[:-1]:
        kind, path = entry.split("\t", 1)
        if not re.fullmatch(pattern, path, re.DOTALL):
            continue
        mode, _, blob = kind.split()
        if mode not in ("100644", "100755"):
            raise Refused(f"{path}: it is not a regular file")
        if not is_path(path):
            raise Refused(f"{path}: the path has a character that is not allowed")
        found[path] = blob
    if len(found) > MAX_FILES:
        raise Refused(f"the repo has more than {MAX_FILES} manifests or lock files")
    sizes = repo.describe(set(found.values()))
    for path, blob in found.items():
        if sizes[blob][1] > max_bytes:
            raise Refused(f"{path}: it is too large")
    return {path: repo.run("cat-file", "blob", blob, failure="a file cannot be read") for path, blob in found.items()}


def name_of(files):
    """The SHA-256 of what sha256sum prints for the files, in the order of their paths in the C locale."""
    lines = "".join(f"{hashlib.sha256(files[path]).hexdigest()}  {path}\n" for path in sorted(files, key=os.fsencode))
    return hashlib.sha256(lines.encode()).hexdigest()


def pack(files):
    """A tar file. The same files give the same bytes."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path in sorted(files):
            member = tarfile.TarInfo(path)
            member.size = len(files[path])
            tar.addfile(member, io.BytesIO(files[path]))
    return buffer.getvalue()


def unpack_locks(data, stack):
    """The lock files of a tar file, which can come from code of a package."""
    files = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            while member := tar.next():
                path = member.name.removeprefix("./")
                if not member.isreg() or member.issparse() or not is_path(path) or path in files:
                    raise Refused("the tar file of the lock files has an entry that is not a plain file, or is there twice")
                if not re.fullmatch(STACKS[stack][1], path):
                    raise Refused(f"{path}: it is no lock file")
                if member.size > MAX_LOCK_BYTES or len(files) >= MAX_FILES:
                    raise Refused("the lock files are too large, or too many")
                files[path] = tar.extractfile(member).read()
    except (tarfile.TarError, EOFError, ValueError):
        raise Refused("the tar file of the lock files is not valid") from None
    return files
