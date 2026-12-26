"""Reads JSON and XML that a stranger wrote. It accepts less than the package managers do: what it does not know, it refuses."""

import json
import xml.parsers.expat
from dataclasses import dataclass, field

from .errors import Refused

MAX_DEPTH = 64
MAX_NODES = 100_000


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("a key is there twice")
    return result


def _constant(name):
    raise ValueError(name)


def parse_json(name, data):
    """A JSON object. Two tools can read a key that is there twice in two ways, so it is refused."""
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_object, parse_constant=_constant)
    except (ValueError, RecursionError):
        raise Refused(f"{name}: it is not valid JSON, or a key is there twice") from None
    return table(name, value)


def table(name, value):
    if not isinstance(value, dict):
        raise Refused(f"{name}: a value is not an object")
    return value


@dataclass
class Node:
    tag: str
    attributes: dict
    children: list = field(default_factory=list)
    text: str = ""

    def all(self, path):
        """The elements below this one with this path, such as `modules/module`."""
        found = [self]
        for tag in path.split("/"):
            found = [child for node in found for child in node.children if child.tag == tag]
        return found

    def one(self, tag):
        found = self.all(tag)
        if len(found) > 1:
            raise Refused(f"<{tag}> is there twice")
        return found[0] if found else None

    def value(self, tag):
        """The text of the element, or None without one."""
        node = self.one(tag)
        if node is None:
            return None
        if node.children:
            raise Refused(f"<{tag}> is not a plain value")
        return node.text.strip()


def parse_xml(name, data):
    """The root element. A DTD is refused, so there is no entity but the five of XML."""
    parser = xml.parsers.expat.ParserCreate()
    top = Node("", {})
    stack, count = [top], 0

    def start(tag, attributes):
        nonlocal count
        count += 1
        if len(stack) > MAX_DEPTH or count > MAX_NODES:
            raise Refused(f"{name}: it has too many elements")
        # Maven and MSBuild do not read a prefix in the same way.
        if ":" in tag:
            raise Refused(f"{name}: an element has a prefix")
        node = Node(tag, attributes)
        stack[-1].children.append(node)
        stack.append(node)

    def text(value):
        stack[-1].text += value

    def doctype(*_):
        raise Refused(f"{name}: it has a DTD")

    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler = start, lambda _: stack.pop()
    parser.CharacterDataHandler, parser.StartDoctypeDeclHandler = text, doctype
    try:
        parser.Parse(data, True)
    except (xml.parsers.expat.ExpatError, ValueError, LookupError):
        raise Refused(f"{name}: it is not valid XML") from None
    return top.children[0]
