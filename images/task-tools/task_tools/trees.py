"""Compares and writes tree objects.

Why not `git diff-tree`: it holds every changed path in memory before it prints the first one, and a small bundle can
give a million paths. It also leaves out an empty tree and the exact mode of an entry. A tree object is a list of
(mode, name, ID), and `git index-pack --strict` has checked the form of the hostile ones.
"""

import subprocess
from dataclasses import dataclass
from functools import lru_cache

from .errors import Refused

ABSENT, TREE, FILE, EXECUTABLE = "000000", "040000", "100644", "100755"


@dataclass(frozen=True)
class Change:
    old_mode: str
    new_mode: str
    blob: str
    path: str


def same_mode(one, other):
    """Old versions of Git wrote other permission bits. Git reads each regular file as 100644 or 100755."""
    return one == other or (one[:3] == other[:3] == "100" and int(one, 8) & 0o100 == int(other, 8) & 0o100)


class TreeReader:
    """Reads trees through one `git cat-file --batch`, as {name: (mode, ID)}."""

    def __init__(self, repo):
        self.process = subprocess.Popen(
            ["git", "cat-file", "--batch"], env=repo.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.read = lru_cache(maxsize=1024)(self._read)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.stdin.close()
        self.process.stdout.close()
        self.process.wait()

    def _read(self, name):
        self.process.stdin.write(f"{name}\n".encode())
        self.process.stdin.flush()
        _, kind, *size = self.process.stdout.readline().decode().split() or ("", "")
        if kind != "tree":
            raise Refused("a tree cannot be read")
        data = self.process.stdout.read(int(size[0]) + 1)[:-1]
        entries, start = {}, 0
        while start < len(data):
            end = data.index(b"\0", start)
            mode, _, path = data[start:end].partition(b" ")
            # A byte that is not UTF-8 becomes a lone surrogate, which no rule for a path allows.
            entries[path.decode(errors="surrogateescape")] = (mode.decode().zfill(6), data[end + 1:end + 21].hex())
            start = end + 21
        return entries

    def changes(self, old, new, prefix=""):
        """Yields each change from the tree `old` to `new`. None is no tree. It holds no list, so the caller can stop."""
        before = self.read(old) if old else {}
        after = self.read(new) if new else {}
        folded = {}
        for name in before.keys() | after.keys():
            folded.setdefault(name.casefold(), set()).add(name)
        for name in sorted(before.keys() | after.keys()):
            old_mode, old_id = before.get(name, (ABSENT, ""))
            new_mode, new_id = after.get(name, (ABSENT, ""))
            if old_id == new_id and same_mode(old_mode, new_mode):
                continue
            if old_mode == ABSENT and len(folded[name.casefold()]) > 1:
                raise Refused("a new path differs from another one only in upper and lower case")
            path = prefix + name
            if len(path) > 1024:
                raise Refused("a path is too long")
            if new_mode == TREE and not self.read(new_id):
                raise Refused("an empty directory changed")
            old_tree, new_tree = (item if mode == TREE else None for mode, item in ((old_mode, old_id), (new_mode, new_id)))
            # A file can take the place of a directory, and the other way round. An empty directory of the base that the
            # Git of the actor left out gives no change here, so it stays.
            if old_mode not in (ABSENT, TREE) and new_mode in (ABSENT, TREE):
                yield Change(old_mode, ABSENT, "", path)
            if old_tree or new_tree:
                yield from self.changes(old_tree, new_tree, f"{path}/")
            if new_mode not in (ABSENT, TREE):
                yield Change(ABSENT if old_mode == TREE else old_mode, new_mode, new_id, path)


def write_tree(repo, reader, base, changes):
    """The tree `base` with `changes`. Every other entry stays as it is, with its mode."""
    nested = {}
    for change in changes:
        *directories, name = change.path.split("/")
        place = nested
        for directory in directories:
            place = place.setdefault(directory, ({}, []))[0]
        place.setdefault(name, ({}, []))[1].append(change)
    return _write(repo, reader, base, nested)


def _write(repo, reader, base, nested):
    entries = dict(reader.read(base)) if base else {}
    for name, (inner, changes) in nested.items():
        if any(change.new_mode == ABSENT for change in changes):
            entries.pop(name, None)
        if inner:
            mode, item = entries.pop(name, (ABSENT, ""))
            if tree := _write(repo, reader, item if mode == TREE else None, inner):
                entries[name] = (TREE, tree)
        # A rule saw only the files of the old directory. It can also hold an empty one, such as `.github`.
        if name in entries and entries[name][0] == TREE and any(change.new_mode != ABSENT for change in changes):
            raise Refused("a file replaces a directory that still holds an entry")
        entries.update((name, (change.new_mode, change.blob)) for change in changes if change.new_mode != ABSENT)
    if not entries:
        return None
    # Git sorts a directory as if its name ended with a slash.
    ordered = sorted((name.encode(errors="surrogateescape") + b"/" * (mode == TREE), mode, item)
                     for name, (mode, item) in entries.items())
    data = b"".join(
        mode.lstrip("0").encode() + b" " + name.removesuffix(b"/") + b"\0" + bytes.fromhex(item) for name, mode, item in ordered)
    # --literally: an old entry of the base can have a mode that Git does not write now.
    return repo.run(
        "hash-object", "-w", "-t", "tree", "--literally", "--stdin", data=data, failure="the tree cannot be written",
    ).decode().strip()
