"""What the list step finds in the manifests of a repo, and how a person sees it.

The table comes from the project itself, the text that `resolve` runs the package manager on. So it has a row for each value
that an agent can send to a registry, and two projects never have the same rows.
"""

import json
from dataclasses import dataclass, field

from .data import parse_xml

# Each child of these is a row. The plain children of another element are one row together.
GROUPS = ("PropertyGroup", "properties", "modules")


@dataclass
class Listing:
    # What a person should know, such as a manifest that is not part of the list.
    notes: list = field(default_factory=list)
    # The manifests for `resolve`: {path: text}.
    project: dict = field(default_factory=dict)


def rows(project):
    """(file, place, value) for each value, in the order of the files."""
    found = []
    for file, text in sorted(project.items()):
        if file.endswith(".json"):
            entries = _json((), json.loads(text))
        else:
            root = parse_xml(file, text.encode())
            entries = [((root.tag,), _shown(root)), *(row for node in _nested(root) for row in _xml((), node))]
        found += [(file, " / ".join(place), value) for place, value in entries]
    return found


def _json(place, value):
    if isinstance(value, dict) and value:
        return [row for key, child in value.items() for row in _json((*place, key), child)]
    if isinstance(value, list) and value:
        return [row for child in value for row in _json(place, child)]
    return [(place, value if isinstance(value, str) else json.dumps(value))]


def _is_plain(node):
    return not node.children and not node.attributes


def _nested(node):
    return [child for child in node.children if not _is_plain(child)]


def _xml(place, node):
    if node.tag in GROUPS:
        return [((*place, node.tag, child.tag), child.text) for child in node.children]
    shown = _shown(node)
    # The rows below an entry name it, because an exclusion belongs to one dependency.
    below = (*place, f"{node.tag} {shown}".strip())
    found = [((*place, node.tag), shown)] if shown else []
    return found + [row for child in _nested(node) for row in _xml(below, child)]


def _shown(node):
    """The coordinates first, then each other value with its name."""
    values = node.attributes | {child.tag: child.text for child in node.children if _is_plain(child)}
    maven = [values.pop(tag, "") for tag in ("groupId", "artifactId", "version")]
    nuget = [values.pop(name) for name in ("Include", "Version") if name in values]
    return " ".join([*nuget, *([":".join(maven).rstrip(":")] if any(maven) else []), *(f"{name}={value}" for name, value in values.items())])


@dataclass(frozen=True)
class Download:
    """A file that the lock files name."""
    url: str  # Below the address of the registry.
    place: str  # In the archive.
    algorithm: str = ""
    # Hex. Empty when the lock file holds no hash of the file.
    digest: str = ""
