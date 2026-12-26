"""Maven: pom.xml and the trusted checksums of the resolver."""

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .data import Node, parse_xml
from .errors import Refused
from .listing import Download, Listing
from .package_files import is_path

CHECKSUMS = ".mvn/checksums/checksums.sha256"
GOALS = "task-goals.txt"
WORD = re.compile(r"(?:[A-Za-z0-9_.-]|\$\{[A-Za-z0-9_.-]+\})+")
VERSION = re.compile(r"(?:[A-Za-z0-9_.+-]|\$\{[A-Za-z0-9_.-]+\})+|[\[(][A-Za-z0-9_.+, -]+[\])]")
PLAIN = re.compile(r"[A-Za-z0-9_.-]+")
USED = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
SWITCH = re.compile("true|false")
BUILT_IN = {"project.version", "project.groupId", "project.parent.version"}
FIELDS = {
    "groupId": WORD, "artifactId": WORD, "version": VERSION, "type": WORD, "classifier": WORD, "packaging": PLAIN,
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
    # Paths of other POMs. The parent is None when it comes from the registry.
    modules: list
    parent: str | None


def read(files):
    poms = {}
    _collect(files, "pom.xml", poms)
    listing = Listing()
    copies = [_Copy(listing, pom) for pom in poms.values()]
    for copy in copies:
        copy.fields()
    _refuse_snapshots(poms, copies)
    used = _used_properties(poms, set().union(*(copy.used for copy in copies)))
    for copy in copies:
        copy.finish(used)
    # go-offline does not resolve the dependencies that a POM adds to a plugin. Maven does it when a goal of this plugin
    # runs, and most plugins have the goal `help`.
    listing.project[GOALS] = "".join(f"{plugin}:help\n" for plugin in sorted(set().union(*(copy.plugins for copy in copies))))
    for file in sorted(set(files) - set(poms)):
        listing.notes.append(f"{file} is no module, so its packages are not part of the list")
    return listing


def _collect(files, file, poms):
    """The root, its modules and the parents in the repo."""
    if file in poms:
        return
    if file not in files:
        raise Refused(f"the repo has no {file}")
    root = parse_xml(file, files[file])
    if root.tag != "project":
        raise Refused(f"{file}: it is not a POM")
    names = root.one("properties")
    properties = {node.tag: node.text.strip() for node in names.children if not node.children} if names else {}
    modules = [_beside(file, module.text.strip()) for module in root.all("modules/module")]
    parent = root.one("parent")
    given = parent.value("relativePath") if parent else ""
    parent_file = _beside(file, given) if given else os.path.normpath(os.path.join(os.path.dirname(file), "../pom.xml"))
    if given and parent_file not in files:
        raise Refused(f"{file}: the repo has no {parent_file}")
    parent_file = parent_file if given != "" and parent_file in files else None
    poms[file] = Pom(file, root, properties, modules, parent_file)
    for other in filter(None, (*modules, parent_file)):
        _collect(files, other, poms)


def _beside(file, path):
    """The POM that `path` names in `file`: a directory or a file."""
    target = os.path.normpath(os.path.join(os.path.dirname(file), path))
    target = target if target.endswith(".xml") else os.path.normpath(os.path.join(target, "pom.xml"))
    if not is_path(target):
        raise Refused(f"{file}: {path[:200]} is not in the repo")
    return target


def _refuse_snapshots(poms, copies):
    """A SNAPSHOT changes under its name. Only a module of the repo can be one."""
    ours = {copy.coordinates()[:2] for copy in copies}
    for copy in copies:
        group = copy.coordinates()[0]
        for wanted, artifact, version in copy.wanted:
            wanted = group if wanted == "${project.groupId}" else wanted
            versions = [pom.properties.get(version[2:-1], version) for pom in poms.values()]
            if any(item.endswith("-SNAPSHOT") for item in versions) and (wanted, artifact) not in ours:
                copy.refuse(f"{wanted}:{artifact} is a SNAPSHOT from outside the repo")


def _used_properties(poms, names):
    """The names, and the properties that their values use."""
    found = set()
    while names - found:
        name = min(names - found)
        found.add(name)
        values = [pom.properties[name] for pom in poms.values() if name in pom.properties]
        if not values and name not in BUILT_IN:
            raise Refused(f"a version or a name uses the property {name[:200]}, which no POM of the repo sets")
        for value in values:
            if not VERSION.fullmatch(value) or len(value) > 200:
                raise Refused(f"the property {name[:200]} is not a plain value")
            names = names | set(USED.findall(value))
    return found


class _Copy:
    """The known parts of one POM."""

    def __init__(self, listing, pom):
        self.listing, self.pom, self.file, self.root = listing, pom, pom.file, pom.root
        # The names of the properties, the plugins with dependencies, and each artifact that is not this module.
        self.used, self.plugins, self.wanted = set(), set(), []
        self.new = ET.Element("project")
        ET.SubElement(self.new, "modelVersion").text = "4.0.0"

    def refuse(self, why):
        raise Refused(f"{self.file}: {why}")

    def beside(self, file):
        return os.path.relpath(file, os.path.dirname(self.file) or ".")

    def coordinates(self):
        parent = self.root.one("parent")
        group = self.root.value("groupId") or (parent.value("groupId") if parent else None)
        return group, self.root.value("artifactId")

    def fields(self):
        root, new = self.root, self.new
        for tag in ("repositories", "pluginRepositories"):
            if root.all(tag):
                self.refuse(f"<{tag}>. Every artifact must come from the one registry")
        if parent := root.one("parent"):
            copy = ET.SubElement(new, "parent")
            self.artifact(parent, copy, "parent", COORDINATES)
            ET.SubElement(copy, "relativePath").text = self.beside(self.pom.parent) if self.pom.parent else None
        self.artifact(root, new, "this module", (*COORDINATES, "packaging"))
        self.properties = ET.SubElement(new, "properties")
        if managed := root.one("dependencyManagement"):
            self.dependencies(managed, ET.SubElement(new, "dependencyManagement"), "managed")
        self.dependencies(root, new, "dependency")
        if build := root.one("build"):
            self.build(build, ET.SubElement(new, "build"))
        if self.pom.modules:
            copy = ET.SubElement(new, "modules")
            for module in self.pom.modules:
                ET.SubElement(copy, "module").text = self.beside(module)
        if root.all("profiles/profile"):
            self.listing.notes.append(f"{self.file} has profiles, which are not part of the list")

    def finish(self, used):
        """Adds the properties: the used ones, and each `*.version` with a number, which can replace one of a parent.

        No other property is copied, because some of them choose a program for a plugin.
        """
        for name, value in self.pom.properties.items():
            if name in used or name.endswith(".version") and re.fullmatch(r"[0-9][A-Za-z0-9_.+-]{0,99}", value):
                ET.SubElement(self.properties, name).text = value
                self.listing.add(self.file, "property", name, value)
        ET.indent(self.new)
        self.listing.project[self.file] = ET.tostring(self.new, encoding="unicode") + "\n"
        if self.root.value("packaging") != "pom":
            for path, text in STUBS.items():
                self.listing.project[os.path.join(os.path.dirname(self.file), path)] = text

    def field(self, node, tag):
        """The checked value of a field, or None."""
        value = node.value(tag)
        if value == "*" and node.tag == "exclusion":
            return value
        if value is not None and (not FIELDS[tag].fullmatch(value) or len(value) > 200):
            self.refuse(f"<{tag}> is {value[:200]}, which is not a plain value")
        self.used |= set(USED.findall(value or ""))
        return value

    def artifact(self, node, new, kind, tags):
        given = {tag: value for tag in tags if (value := self.field(node, tag)) is not None}
        for tag, value in given.items():
            ET.SubElement(new, tag).text = value
        version = given.get("version", "")
        if kind != "this module":
            self.wanted.append((given.get("groupId"), given.get("artifactId"), version))
        more = [f"{tag}={value}" for tag, value in given.items() if tag not in COORDINATES]
        name = f"{given.get('groupId', '')}:{given.get('artifactId', '')}"
        self.listing.add(self.file, kind, name, " ".join([version, *more]).strip())
        return given

    def dependencies(self, node, new, kind):
        found = node.all("dependencies/dependency")
        if not found:
            return
        copy = ET.SubElement(new, "dependencies")
        for dependency in found:
            if dependency.value("scope") == "system" or dependency.all("systemPath"):
                self.refuse("a dependency with a path of the system")
            entry = ET.SubElement(copy, "dependency")
            self.artifact(dependency, entry, kind, (*COORDINATES, "type", "classifier", "scope", "optional"))
            if exclusions := dependency.all("exclusions/exclusion"):
                excluded = ET.SubElement(entry, "exclusions")
                for exclusion in exclusions:
                    self.artifact(exclusion, ET.SubElement(excluded, "exclusion"), "exclusion", ("groupId", "artifactId"))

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
            given = self.artifact(plugin, entry, "plugin", COORDINATES)
            if plugin.all("dependencies/dependency"):
                self.dependencies(plugin, entry, "plugin dependency")
                name = f"{given.get('groupId', 'org.apache.maven.plugins')}:{given.get('artifactId')}"
                if "$" in name:
                    self.refuse("a plugin with dependencies has a property in its name")
                self.plugins.add(name)


def checksums(data):
    """{path: SHA-256} of the file CHECKSUMS."""
    found = {}
    for line in data.decode(errors="replace").removesuffix("\n").split("\n"):
        match = CHECKSUM.fullmatch(line)
        if not match or not is_path(match[2]) or match[2] in found:
            raise Refused(f"{CHECKSUMS}: a line is not a SHA-256 and a path, or a path is there twice")
        found[match[2]] = match[1]
    return found


def downloads(locks, _):
    if set(locks) != {CHECKSUMS}:
        raise Refused(f"Maven must give one lock file, {CHECKSUMS}")
    return [Download(path, f"m2/{path}", "sha256", digest) for path, digest in checksums(locks[CHECKSUMS]).items()]
