"""The table and the changes show all that a request holds: two projects never have the same table."""

import copy
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from support import TestCase
from task_tools import request
from task_tools.errors import Refused

SAMPLES = Path("/packages")
MAVEN = """<project><groupId>a</groupId><artifactId>b</artifactId><version>1</version>
  <dependencies>
    <dependency><groupId>c</groupId><artifactId>d</artifactId><version>1</version><exclusions>
      <exclusion><groupId>e</groupId><artifactId>f</artifactId></exclusion></exclusions></dependency>
    <dependency><groupId>g</groupId><artifactId>h</artifactId><version>1</version><exclusions/></dependency>
    <dependency><groupId>c</groupId><artifactId>d</artifactId><version>1</version><exclusions>
      <exclusion><groupId>i</groupId><artifactId>j</artifactId></exclusion>
      <exclusion><groupId>k</groupId><artifactId>l</artifactId></exclusion></exclusions></dependency>
  </dependencies>
  <build><plugins><plugin><artifactId>p</artifactId><dependencies>
    <dependency><groupId>c</groupId><artifactId>d</artifactId><version>1</version><exclusions>
      <exclusion><groupId>e</groupId><artifactId>f</artifactId></exclusion></exclusions></dependency>
    <dependency><groupId>g</groupId><artifactId>h</artifactId><version>1</version><exclusions/></dependency>
  </dependencies></plugin></plugins></build></project>"""
OVERRIDES = {"dependencies": {"e": "1"}, "overrides": {"a": {".": "1", "b": "2"}, "c@1 > 2": "3", "d": {"a": {"b": "2"}}, "e": "$e"}}


def sample(stack):
    names = {"node": ("package.json",), "dotnet": (".csproj", ".props"), "java": ("pom.xml",)}[stack]
    # ElementTree writes a namespace as a prefix, which the list step refuses.
    return {str(path.relative_to(SAMPLES / stack)): path.read_text().replace(' xmlns="http://maven.apache.org/POM/4.0.0"', "") for path in sorted((SAMPLES / stack).rglob("*")) if path.name.endswith(names)}


def json_variants(text):
    """The document with each value changed, removed, added again under another name, and moved to each other object."""
    root = json.loads(text)

    def objects(node, path=()):
        yield path
        for key, child in node.items() if isinstance(node, dict) else ():
            if isinstance(child, dict):
                yield from objects(child, (*path, key))

    def at(node, path):
        for key in path:
            node = node[key]
        return node

    for path in objects(root):
        for key, value in at(root, path).items():
            def variant(change):
                new = copy.deepcopy(root)
                change(new, at(new, path))
                return json.dumps(new)

            yield variant(lambda _, node: node.pop(key))
            yield variant(lambda _, node: node.update({"zz": value}))
            yield variant(lambda _, node: node.update({key: node.pop(key)}))
            if isinstance(value, str):
                yield variant(lambda _, node: node.update({key: "7.7.7"}))
                yield variant(lambda _, node: node.update({key: {".": value}}))
            if isinstance(value, list):
                for index in range(len(value)):
                    yield variant(lambda _, node: node[key].pop(index))
                    yield variant(lambda _, node: node[key].reverse())
            for other in objects(root):
                if other != path and other[:len(path) + 1] != (*path, key):
                    yield variant(lambda new, node: at(new, other).update({key: node.pop(key)}))


def xml_variants(text):
    root = ET.fromstring(text)
    count = len(list(root.iter()))

    def variant(index, change):
        new = copy.deepcopy(root)
        nodes = list(new.iter())
        parents = {child: parent for parent in nodes for child in parent}
        change(nodes, parents, nodes[index])
        return ET.tostring(new, encoding="unicode")

    def move(target):
        def change(nodes, parents, node):
            parents[node].remove(node)
            nodes[target].append(node)
        return change

    def split(at):
        """Two entries that share the children of one."""
        def change(_, parents, node):
            entry = parents[node]
            second = copy.deepcopy(entry)
            for child in list(node)[at:]:
                node.remove(child)
            rest = second.find(node.tag)
            for child in list(rest)[:at]:
                rest.remove(child)
            parents[entry].insert(list(parents[entry]).index(entry) + 1, second)
        return change

    parents = {child: parent for parent in root.iter() for child in parent}
    nodes = list(root.iter())
    for index, node in enumerate(nodes):
        for name, value in node.attrib.items():
            yield variant(index, lambda *all: all[2].attrib.pop(name))
            for new in ("7.7.7", "Microsoft.NET.Sdk.Worker", "none"):
                yield variant(index, lambda *all: all[2].set(name, new))
        if (node.text or "").strip():
            for new in ("7.7.7", "net9.0", "false", "test"):
                yield variant(index, lambda *all: setattr(all[2], "text", new))
        if not index:
            continue
        yield variant(index, lambda _, parents, node: parents[node].remove(node))
        yield variant(index, lambda _, parents, node: parents[node].append(copy.deepcopy(node)))
        yield variant(index, lambda _, parents, node: (parents[node].remove(node), parents[node].insert(0, node)))
        if node.tag in ("exclusions", "dependencies") and parents[node] in parents:
            for at in range(len(node) + 1):
                yield variant(index, split(at))
        # Below each other element of the same kind as its parent.
        for target in range(count):
            if nodes[target].tag == parents[node].tag and nodes[target] not in (parents[node], *node.iter()):
                yield variant(index, move(target))


class Table(TestCase):
    def read(self, stack, files):
        return request.TOOLS[stack].read({path: text.encode() for path, text in files.items()}).project

    def table(self, project):
        return request.table({"changes": [], "notes": [], "project": project})

    def compare(self, stack, files, at_least):
        """Reads each variant, and compares its table with the ones of all others."""
        first = self.read(stack, files)
        projects = {self.table(first): first}
        for file, text in files.items():
            for variant in (json_variants if stack == "node" else xml_variants)(text):
                try:
                    project = self.read(stack, files | {file: variant})
                except Refused:
                    continue
                self.assertEqual(projects.setdefault(self.table(project), project), project)
                self.assertEqual(bool(request.changes(first, project)), project != first, variant)
                if stack == "java":
                    self.assertNotIn("$", str(project))
        self.assertGreater(len(projects), at_least)

    def test_each_variant_of_the_samples_has_its_own_table(self):
        for stack, at_least in (("node", 60), ("dotnet", 60), ("java", 100)):
            with self.subTest(stack=stack):
                self.compare(stack, sample(stack), at_least)

    def test_each_variant_of_nested_entries_has_its_own_table(self):
        self.compare("node", {"package.json": json.dumps(OVERRIDES)}, 20)
        self.compare("java", {"pom.xml": MAVEN}, 40)

    def test_pairs(self):
        def app(sdk="Microsoft.NET.Sdk", items=""):
            return {"A.csproj": f'<Project Sdk="{sdk}"><ItemGroup>{items}</ItemGroup></Project>'}

        exclusion = MAVEN[MAVEN.index("<exclusion>"):MAVEN.index("</exclusions>")]
        head, tail = MAVEN.split("<build>")
        twice = '<PackageReference Include="x" Version="1.0" />'
        for stack, one, two in (
            ("dotnet", app(), app("Microsoft.NET.Sdk.Web")),
            ("node", {"package.json": '{"overrides": {"a": {".": "1"}}}'}, {"package.json": '{"overrides": {"a": {"a": "1"}}}'}),
            ("java", {"pom.xml": MAVEN}, {"pom.xml": head.replace(exclusion, "").replace("<exclusions/>", f"<exclusions>{exclusion}</exclusions>") + "<build>" + tail}),
            ("java", {"pom.xml": MAVEN}, {"pom.xml": head + "<build>" + tail.replace(exclusion, "").replace("<exclusions/>", f"<exclusions>{exclusion}</exclusions>")}),
            ("dotnet", app(items=twice * 2), app(items=twice)),
        ):
            with self.subTest(one=one, two=two):
                one, two = self.read(stack, one), self.read(stack, two)
                self.assertNotEqual(one, two)
                self.assertNotEqual(self.table(one), self.table(two))
                self.assertTrue(request.changes(one, two))
                self.assertTrue(request.changes(two, one))
