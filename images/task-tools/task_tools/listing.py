"""What the list step finds in the manifests of a repo: the list for a person, and the project for the step `resolve`.

Every text of a manifest that reaches the project is also an item of the list. So a person sees all that an agent can
send to a registry.
"""

from dataclasses import dataclass, field


@dataclass
class Listing:
    items: list = field(default_factory=list)
    # What a person should know, such as a manifest that is not part of the list.
    notes: list = field(default_factory=list)
    # The files that `resolve` runs the package manager on: {path: text}.
    project: dict = field(default_factory=dict)

    def add(self, file, kind, name, version):
        self.items.append({"file": file, "kind": kind, "name": name, "version": version})


@dataclass(frozen=True)
class Download:
    """A file that the lock files name."""
    url: str  # Below the address of the registry.
    place: str  # In the archive.
    algorithm: str = ""
    # Hex. Empty when the lock file holds no hash of the file.
    digest: str = ""
