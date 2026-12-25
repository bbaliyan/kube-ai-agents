"""Which changes of an agent may reach GitLab. `rebuild` and `push` both apply these rules."""

import glob
import re
from collections import Counter
from dataclasses import dataclass

from . import settings
from .errors import Refused

ABSENT, FILE, EXECUTABLE = "000000", "100644", "100755"

DEFAULT_ALLOWED = "docs/** src/** tests/**"

# ASCII only, no "~", ":" or backslash, and no dot or space at the end. So no name can stand for a protected one through
# Unicode, a short name of NTFS or a file system that drops characters. A component that starts with a dot is refused on
# its own: .git, .gitattributes, .gitmodules, .gitlab-ci.yml, .github, .claude, .cursor and all other hidden files.
COMPONENT = re.compile(r"[A-Za-z0-9_@+=,()\[\]{}$%#&!.](?:[A-Za-z0-9_@+=,()\[\]{}$%#&!. -]*[A-Za-z0-9_@+=,()\[\]{}$%#&!-])?")

# Files that give rights, start a pipeline or steer an agent. Lower case, compared with each part of the path.
PROTECTED = re.compile(
    r"codeowners|.*\.gitlab-ci\.ya?ml"
    r"|agents(\.override)?\.md|claude(\.local)?\.md|gemini\.md|skill\.md|copilot-instructions\.md|opencode\.jsonc?"
)


@dataclass(frozen=True)
class Change:
    old_mode: str
    new_mode: str
    blob: str
    path: str


def _patterns(text, flags=0):
    return [
        re.compile(glob.translate(item, recursive=True, include_hidden=True, seps="/"), flags) for item in text.split()
    ]


class Rules:
    def __init__(self, allowed=DEFAULT_ALLOWED, protected="", max_blob_bytes=1 << 20):
        self.allowed = _patterns(allowed)
        self.protected = _patterns(protected, re.IGNORECASE)
        self.max_blob_bytes = max_blob_bytes

    @classmethod
    def from_environment(cls):
        return cls(
            settings.text("TASK_ALLOWED_PATHS", DEFAULT_ALLOWED),
            settings.text("TASK_PROTECTED_PATHS", ""),
            settings.number("TASK_MAX_BLOB_BYTES", 1 << 20),
        )

    def violation(self, change):
        """The rule that the change breaks, or None."""
        parts = change.path.split("/")
        if change.new_mode == ABSENT:
            if change.old_mode not in (FILE, EXECUTABLE):
                return "an entry that is not a regular file changed"
        elif change.old_mode == ABSENT:
            if change.new_mode != FILE:
                return "a new entry is not a regular file without the executable bit"
        elif change.new_mode != change.old_mode or change.new_mode not in (FILE, EXECUTABLE):
            return "the mode or the type of an entry changed"
        if any(part.startswith(".") for part in parts):
            return "a hidden file or directory changed"
        if not all(COMPONENT.fullmatch(part) for part in parts):
            return "a path has a character that is not allowed"
        if any(PROTECTED.fullmatch(part.lower()) for part in parts) or any(p.match(change.path) for p in self.protected):
            return "a protected file changed"
        if not any(pattern.match(change.path) for pattern in self.allowed):
            return "a path is outside the allowed list"
        return None


def read_changes(repo, base, commit):
    raw = repo.run(
        "diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "--no-textconv",
        "--ignore-submodules=none", base, commit, failure="the trees cannot be compared",
    )
    fields = raw.split(b"\0")[:-1]
    changes = []
    for entry, path in zip(fields[::2], fields[1::2], strict=True):
        old_mode, new_mode, _, blob, _ = entry.decode().removeprefix(":").split(" ")
        # A byte that is not UTF-8 becomes a lone surrogate, which COMPONENT refuses.
        changes.append(Change(old_mode, new_mode, blob, path.decode(errors="surrogateescape")))
    return changes


def accepted_changes(repo, base, commit, rules):
    """The changes from `base` to `commit`, when each of them keeps the rules."""
    changes = read_changes(repo, base, commit)
    if not changes:
        raise Refused("nothing changed since the base commit")
    broken = Counter(filter(None, map(rules.violation, changes)))
    if broken:
        # The paths are task data, so the log names the rule and the number of paths only.
        raise Refused("; ".join(f"{rule} ({count} of {len(changes)} changes)" for rule, count in broken.items()))
    blobs = {change.blob for change in changes if change.new_mode != ABSENT}
    if any(size > rules.max_blob_bytes for _, size in repo.describe(blobs).values()):
        raise Refused("a changed file is too large")
    return changes
