"""Which changes of an agent may reach GitLab. `rebuild` and `push` both apply these rules."""

import glob
import re
from collections import Counter

from . import settings
from .errors import Refused
from .maven import CHECKSUMS, checksums
from .trees import ABSENT, EXECUTABLE, FILE, TreeReader, same_mode

DEFAULT_ALLOWED = "docs/** src/** tests/**"

# Letters, digits and five more characters. So no name can stand for a protected one through Unicode, a short name of
# NTFS or a file system that drops characters, and none has a meaning in a shell or in Make. A component that starts with
# a dot is refused on its own: .git, .gitattributes, .gitmodules, .gitlab-ci.yml, .github, .claude and all others.
COMPONENT = re.compile(r"[A-Za-z0-9_@+.](?:[A-Za-z0-9_@+.-]{0,253}[A-Za-z0-9_@+-])?")

# Windows opens a device for these names, with any extension.
DEVICE = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")

# Files that give rights, start a pipeline or steer an agent. Lower case, compared with each part of the path.
PROTECTED = re.compile(
    r"codeowners|.*\.gitlab-ci\.ya?ml|opencode\.jsonc?"
    r"|(agents?|agents\.override|claude|claude\.local|context|conventions|copilot-instructions|crush|gemini|qwen|replit|skill|warp)"
    r"\.md"
)


def _patterns(text, flags=0):
    return [
        re.compile(glob.translate(item, recursive=True, include_hidden=True, seps="/"), flags) for item in text.split()
    ]


class Rules:
    def __init__(self, allowed=DEFAULT_ALLOWED, protected="", max_blob_bytes=1 << 20, max_changes=1000, max_total_bytes=20 << 20):
        self.allowed = _patterns(allowed)
        self.protected = _patterns(protected, re.IGNORECASE)
        self.max_blob_bytes, self.max_changes, self.max_total_bytes = max_blob_bytes, max_changes, max_total_bytes

    @classmethod
    def from_environment(cls):
        return cls(
            settings.text("TASK_ALLOWED_PATHS", DEFAULT_ALLOWED),
            settings.text("TASK_PROTECTED_PATHS", ""),
            settings.number("TASK_MAX_BLOB_BYTES", 1 << 20),
            settings.number("TASK_MAX_CHANGES", 1000),
            settings.number("TASK_MAX_TOTAL_BYTES", 20 << 20),
        )

    def violation(self, change):
        """The rule that the change breaks, or None."""
        if change.new_mode == ABSENT:
            if not is_file(change.old_mode):
                return "an entry that is not a regular file changed"
        elif change.old_mode == ABSENT:
            if change.new_mode != FILE:
                return "a new entry is not a regular file without the executable bit"
        elif change.new_mode not in (FILE, EXECUTABLE) or not same_mode(change.old_mode, change.new_mode):
            return "the mode or the type of an entry changed"
        if change.path == CHECKSUMS and change.new_mode != FILE:
            return "the lock file of Maven is not a regular file"
        return self.path_violation(change.path)

    def path_violation(self, path):
        """The rule that the name breaks, or None."""
        parts = path.split("/")
        # The one hidden path: the lock file of Maven. accepted_changes reads its lines.
        if path != CHECKSUMS and any(part.startswith(".") for part in parts):
            return "a hidden file or directory changed"
        if not all(COMPONENT.fullmatch(part) and not DEVICE.fullmatch(part.lower()) for part in parts):
            return "a path has a name or a character that is not allowed"
        if any(PROTECTED.fullmatch(part.lower()) for part in parts) or any(p.match(path) for p in self.protected):
            return "a protected file changed"
        if not any(pattern.match(path) for pattern in self.allowed):
            return "a path is outside the allowed list"
        return None


def is_file(mode):
    return same_mode(mode, FILE) or same_mode(mode, EXECUTABLE)


def read_changes(repo, base, commit, limit):
    changes = []
    with TreeReader(repo) as reader:
        for change in reader.changes(repo.tree(base), repo.tree(commit)):
            changes.append(change)
            if len(changes) > limit:
                raise Refused(f"more than {limit} files changed")
    return changes


def accepted_changes(repo, base, commit, rules):
    """The changes from `base` to `commit`, when each of them keeps the rules."""
    changes = read_changes(repo, base, commit, rules.max_changes)
    if not changes:
        raise Refused("nothing changed since the base commit")
    broken = Counter(filter(None, map(rules.violation, changes)))
    if broken:
        # The paths are task data, so the log names the rule and the number of paths only.
        raise Refused("; ".join(f"{rule} ({count} of {len(changes)} changes)" for rule, count in broken.items()))
    contents = [change.blob for change in changes if change.new_mode != ABSENT]
    found = repo.describe(set(contents))
    # One small blob can be the content of many files, so each path counts.
    sizes = [found[blob][1] for blob in contents]
    if any(size > rules.max_blob_bytes for size in sizes):
        raise Refused("a changed file is too large")
    if sum(sizes) > rules.max_total_bytes:
        raise Refused("the changed files are too large together")
    for change in changes:
        if change.path == CHECKSUMS:
            checksums(repo.run("cat-file", "blob", change.blob, failure="the lock file of Maven cannot be read"))
    return changes
