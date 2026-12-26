"""Maven: pom.xml and the trusted checksums of the resolver."""

import functools
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .data import Node, parse_xml
from .errors import Refused
from .listing import Download, Listing
from .package_files import is_path

FOLDER = "m2"
CHECKSUMS = ".mvn/checksums/checksums.sha256"
GOALS = "task-goals.txt"
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_VERSION = r"[A-Za-z0-9][A-Za-z0-9_.+-]*"
VERSION = re.compile(rf"{_VERSION}|[\[(](?:{_VERSION})?(?:, ?(?:{_VERSION})?)?[\])]")
# Its file changes under one name, or is one of the files that did.
MOVING = re.compile(r"(?i:SNAPSHOT)|[0-9]{8}\.[0-9]{6}-[0-9]+")
USED = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
SWITCH = re.compile("true|false")
MAX_STEPS = 10
FIELDS = {
    "groupId": WORD, "artifactId": WORD, "version": VERSION, "type": WORD, "classifier": WORD, "packaging": WORD,
    "scope": re.compile("compile|provided|runtime|test|import"), "optional": SWITCH,
}
COORDINATES = ("groupId", "artifactId", "version")
CHECKSUM = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9_.+-]+(?:/[A-Za-z0-9_.+-]+)+)")
# Surefire names its provider only when a class has the name of a test. A plugin that makes an application needs a main class.
STUBS = {
    "src/main/java/TaskStub.java": "public class TaskStub { public static void main(String[] a) {} }\n",
    "src/test/java/TaskStubTest.java": "class TaskStubTest {}\n",
}


@dataclass
class Pom:
    file: str
    root: Node
    properties: dict
    # Paths of other POMs. The parent is None when Maven takes it from the registry.
    modules: list
    parent: str | None


def read(files):
    poms = {}
    _collect(files, "pom.xml", poms)
    listing = Listing()
    copies = [_Copy(listing, pom, poms) for pom in poms.values()]
    ours = {copy.coordinates() for copy in copies}
    for copy in copies:
        listing.project[copy.file] = copy.text(ours)
    for file in sorted(set(files) - set(poms)):
        listing.notes.append(f"{file} is no module, so its packages are not part of the list")
    return listing


def extra_files(project):
    """The goals and the classes that make the plugins get everything that they need."""
    goals, stubs = set(), {}
    for file, text in project.items():
        root = parse_xml(file, text.encode())
        if root.value("packaging") != "pom":
            stubs |= {os.path.join(os.path.dirname(file), path): content for path, content in STUBS.items()}
        # go-offline does not resolve the dependencies that a POM adds to a plugin. Maven does it when a goal of this
        # plugin runs, and most plugins have the goal `help`.
        for plugin in root.all("build/plugins/plugin") + root.all("build/pluginManagement/plugins/plugin"):
            if plugin.one("dependencies"):
                goals.add(f"{plugin.value('groupId') or 'org.apache.maven.plugins'}:{plugin.value('artifactId')}:help\n")
    return stubs | {GOALS: "".join(sorted(goals))}


def _collect(files, file, poms):
    """The root, its modules and the parents in the repo."""
    if file in poms:
        return
    if file not in files:
        raise Refused(f"the repo has no {file}")
    root = _root(file, files[file])
    names = root.one("properties")
    properties = {node.tag: node.text.strip() for node in names.children if not node.children} if names else {}
    modules = [_beside(file, module.text.strip()) for module in root.all("modules/module")]
    parent_file = _parent(files, file, root.one("parent"))
    poms[file] = Pom(file, root, properties, modules, parent_file)
    for other in filter(None, (*modules, parent_file)):
        _collect(files, other, poms)


@functools.cache
def _root(file, data):
    root = parse_xml(file, data)
    if root.tag != "project":
        raise Refused(f"{file}: it is not a POM")
    return root


def _parent(files, file, parent):
    """The file of the parent, by the rule of Maven: relativePath names it, and it has the coordinates that <parent> names.

    Maven compares the texts, before it reads a property.
    """
    given = parent.value("relativePath") if parent else ""
    if given == "":
        return None
    found = _beside(file, given) if given else os.path.normpath(os.path.join(os.path.dirname(file), "../pom.xml"))
    if found not in files:
        if given:
            raise Refused(f"{file}: the repo has no {found}")
        return None
    root = _root(found, files[found])
    same = all(parent.value(tag) == _inherited(root, tag) for tag in ("groupId", "version"))
    return found if same and parent.value("artifactId") == root.value("artifactId") else None


def _inherited(root, tag):
    parent = root.one("parent")
    return root.value(tag) or (parent.value(tag) if parent else None)


def _beside(file, path):
    """The POM that `path` names in `file`: a directory or a file."""
    target = os.path.normpath(os.path.join(os.path.dirname(file), path))
    target = target if target.endswith(".xml") else os.path.normpath(os.path.join(target, "pom.xml"))
    if not is_path(target):
        raise Refused(f"{file}: {path[:200]} is not in the repo")
    return target


class _Copy:
    """The known parts of one POM, with a literal value for each property."""

    def __init__(self, listing, pom, poms):
        self.listing, self.file, self.root, self.modules, self.parent = listing, pom.file, pom.root, pom.modules, pom.parent
        self.properties, seen = {}, set()
        while pom and pom.file not in seen:
            seen.add(pom.file)
            self.properties = pom.properties | self.properties
            pom = poms.get(pom.parent)

    def refuse(self, why):
        raise Refused(f"{self.file}: {why}")

    def beside(self, file):
        return os.path.relpath(file, os.path.dirname(self.file) or ".")

    def coordinates(self):
        found = {tag: _inherited(self.root, tag) for tag in ("groupId", "version")} | {"artifactId": self.root.value("artifactId")}
        return tuple(self.literal(tag, found[tag]) for tag in COORDINATES)

    def expand(self, text):
        """The text without a property. Maven would also read its environment, which can hold a token."""
        parent = self.root.one("parent")
        known = self.properties | {
            "project.groupId": _inherited(self.root, "groupId"), "project.version": _inherited(self.root, "version"),
            "project.parent.version": parent.value("version") if parent else None}

        def value(match):
            if known.get(match[1]) is None:
                self.refuse(f"the property {match[1][:200]}, which neither this POM nor its parents in the repo set")
            return known[match[1]]

        for _ in range(MAX_STEPS):
            # A text can grow with each step.
            if "$" not in text or len(text) > 200:
                return text
            text = USED.sub(value, text)
        self.refuse("a property with too many steps")

    def literal(self, tag, value):
        """The checked value of a field, or None. A property is possible in a version, and the group of the project in a name."""
        if value is None:
            return None
        if tag == "version" or tag in ("groupId", "artifactId") and set(USED.findall(value)) == {"project.groupId"}:
            value = self.expand(value)
        if not FIELDS[tag].fullmatch(value) or len(value) > 200:
            self.refuse(f"<{tag}> is {value[:200]}, which is not a plain value")
        return value

    def text(self, ours):
        root, new = self.root, ET.Element("project")
        self.ours = ours
        ET.SubElement(new, "modelVersion").text = "4.0.0"
        for tag in ("repositories", "pluginRepositories"):
            if root.all(tag):
                self.refuse(f"<{tag}>. Every artifact must come from the one registry")
        if parent := root.one("parent"):
            copy = ET.SubElement(new, "parent")
            self.artifact(parent, copy, COORDINATES, self.ours if self.parent else ())
            ET.SubElement(copy, "relativePath").text = self.beside(self.parent) if self.parent else None
        self.copy(root, new, (*COORDINATES, "packaging"))
        self.versions(ET.SubElement(new, "properties"))
        if managed := root.one("dependencyManagement"):
            self.dependencies(managed, ET.SubElement(new, "dependencyManagement"))
        self.dependencies(root, new)
        if build := root.one("build"):
            self.build(build, ET.SubElement(new, "build"))
        modules = ET.SubElement(new, "modules")
        for module in self.modules:
            ET.SubElement(modules, "module").text = self.beside(module)
        if root.all("profiles/profile"):
            self.listing.notes.append(f"{self.file} has profiles, which are not part of the list")
        _remove_empty(new)
        ET.indent(new)
        return ET.tostring(new, encoding="unicode") + "\n"

    def versions(self, new):
        """Each `*.version` with a number, because it can replace one of a parent from the registry.

        No other property is copied, because some of them choose a program for a plugin.
        """
        names = self.root.one("properties")
        for node in names.children if names else ():
            if not node.tag.endswith(".version"):
                continue
            try:
                value = self.expand(node.text.strip())
                if MOVING.search(value):
                    self.refuse("it is a SNAPSHOT")
                if node.children or not WORD.fullmatch(node.tag) or not re.fullmatch(r"[0-9][A-Za-z0-9_.+-]{0,99}", value):
                    self.refuse("it is not a number")
                ET.SubElement(new, node.tag).text = value
            except Refused as refusal:
                self.listing.notes.append(f"the property {node.tag} is not part of the list. {refusal}")

    def copy(self, node, new, tags):
        given = {tag: value for tag in tags if (value := self.literal(tag, node.value(tag))) is not None}
        for tag, value in given.items():
            ET.SubElement(new, tag).text = value
        return given

    def artifact(self, node, new, tags, ours):
        """An artifact that can come from the registry."""
        given = self.copy(node, new, tags)
        for tag in ("groupId", "artifactId"):
            # Maven has a default for the group of a plugin.
            if tag not in given and (node.tag, tag) != ("plugin", "groupId"):
                self.refuse(f"a <{node.tag}> without <{tag}>")
        # Only a module of the repo can change under its version.
        if MOVING.search(given.get("version", "")) and tuple(given.get(tag) for tag in COORDINATES) not in ours:
            self.refuse(f"{given.get('groupId')}:{given.get('artifactId')} is a SNAPSHOT from outside the repo")

    def dependencies(self, node, new):
        copy = ET.SubElement(new, "dependencies")
        for dependency in node.all("dependencies/dependency"):
            if dependency.value("scope") == "system" or dependency.all("systemPath"):
                self.refuse("a dependency with a path of the system")
            entry = ET.SubElement(copy, "dependency")
            self.artifact(dependency, entry, (*COORDINATES, "type", "classifier", "scope", "optional"), self.ours)
            excluded = ET.SubElement(entry, "exclusions")
            for exclusion in dependency.all("exclusions/exclusion"):
                new_exclusion = ET.SubElement(excluded, "exclusion")
                for tag in ("groupId", "artifactId"):
                    if (value := exclusion.value(tag)) is None:
                        self.refuse(f"a <exclusion> without <{tag}>")
                    ET.SubElement(new_exclusion, tag).text = value if value == "*" else self.literal(tag, value)

    def build(self, build, new):
        if build.all("extensions"):
            self.refuse("<extensions>. An extension is code that runs when Maven starts")
        if management := build.one("pluginManagement"):
            self.copy_plugins(management, ET.SubElement(new, "pluginManagement"))
        self.copy_plugins(build, new)

    def copy_plugins(self, node, new):
        copy = ET.SubElement(new, "plugins")
        for plugin in node.all("plugins/plugin"):
            if plugin.value("extensions") not in (None, "false"):
                self.refuse(f"the plugin {plugin.value('artifactId')} is an extension")
            entry = ET.SubElement(copy, "plugin")
            self.artifact(plugin, entry, COORDINATES, self.ours)
            self.dependencies(plugin, entry)


def _remove_empty(node):
    for child in list(node):
        _remove_empty(child)
        if not len(child) and not child.text and child.tag != "relativePath":
            node.remove(child)


def checksums(data):
    """{path: SHA-256} of the file CHECKSUMS."""
    found = {}
    for line in data.decode(errors="replace").removesuffix("\n").split("\n"):
        match = CHECKSUM.fullmatch(line)
        if not match or not is_path(match[2]) or match[2] in found:
            raise Refused(f"{CHECKSUMS}: a line is not a SHA-256 and a path, or a path is there twice")
        found[match[2]] = match[1]
    return found


def lock_files(_):
    return {CHECKSUMS}


def downloads(locks, _):
    return [Download(path, f"m2/{path}", "sha256", digest) for path, digest in checksums(locks[CHECKSUMS]).items()]
