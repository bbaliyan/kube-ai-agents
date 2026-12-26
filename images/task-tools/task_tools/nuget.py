"""NuGet: the project files, Directory.Build.props, Directory.Packages.props and packages.lock.json."""

import os
import re
import xml.etree.ElementTree as ET

from .data import parse_json, parse_xml, table
from .errors import Refused
from .listing import Download, Listing
from .package_files import is_path

FOLDER = "nuget"
SOLUTION = "task.slnx"
SDKS = ("Microsoft.NET.Sdk", "Microsoft.NET.Sdk.Web", "Microsoft.NET.Sdk.Razor", "Microsoft.NET.Sdk.Worker")
FRAMEWORKS = re.compile(r"[a-z][a-z0-9.-]*(;[a-z][a-z0-9.-]*)*")
SWITCH = re.compile(r"(?i:true|false)")
PROPERTIES = {
    "TargetFramework": FRAMEWORKS, "TargetFrameworks": FRAMEWORKS, "RuntimeIdentifier": FRAMEWORKS, "RuntimeIdentifiers": FRAMEWORKS,
    "ManagePackageVersionsCentrally": SWITCH, "CentralPackageTransitivePinningEnabled": SWITCH,
}
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
EXACT = r"[0-9]+(?:\.[0-9]+){0,3}(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
VERSION = re.compile(rf"{EXACT}|[0-9]+(?:\.[0-9]+){{0,2}}\.\*|\*|[\[(](?:{EXACT})?(?:, ?(?:{EXACT})?)?[\])]")
_ASSET = r"(?i:all|none|compile|runtime|contentfiles|build|buildmultitargeting|buildtransitive|analyzers|native)"
ASSETS = re.compile(rf"{_ASSET}(; ?{_ASSET})*;?")
ASSET_KINDS = ("PrivateAssets", "IncludeAssets", "ExcludeAssets")
REFERENCES = ("PackageReference", "PackageVersion", "ProjectReference")
# These name a package too, and `resolve` does not know them.
UNKNOWN = ("GlobalPackageReference", "PackageDownload", "DotNetCliToolReference")
# They change nothing for the restore.
HARMLESS = {"Aliases", "GeneratePathProperty", "NoWarn", "Publish"}


def read(files):
    listing = Listing()
    projects = [file for file in sorted(files) if file.endswith("proj")]
    if not projects:
        raise Refused("the repo has no project file")
    if len({os.path.dirname(file) for file in projects}) != len(projects):
        raise Refused("two projects are in one directory, and they would share a lock file")
    for file in sorted(files):
        _file(listing, file, parse_xml(file, files[file]), projects)
    solution = ET.Element("Solution")
    for file in projects:
        ET.SubElement(solution, "Project", Path=file)
    listing.project[SOLUTION] = _text(solution)
    return listing


def _text(root):
    ET.indent(root)
    return ET.tostring(root, encoding="unicode") + "\n"


def _file(listing, file, root, projects):
    project = ET.Element("Project")
    if root.tag != "Project":
        raise Refused(f"{file}: it is not a project of MSBuild")
    if root.all("Sdk"):
        raise Refused(f"{file}: an SDK from a package")
    if file in projects:
        sdk = root.attributes.get("Sdk")
        if sdk not in SDKS:
            raise Refused(f"{file}: the SDK {sdk} is not one of {', '.join(SDKS)}")
        project.set("Sdk", sdk)
    for choice in root.all("Choose"):
        if any(_named(choice, name) for name in (*REFERENCES, *UNKNOWN, *PROPERTIES)):
            raise Refused(f"{file}: a condition (<Choose>) on a reference or on a target framework")
    properties, references = ET.SubElement(project, "PropertyGroup"), ET.SubElement(project, "ItemGroup")
    for group in root.all("PropertyGroup"):
        for node in group.children:
            if node.tag in PROPERTIES:
                _unconditional(file, group, node)
                value = _plain(file, node.tag, node.text.strip(), PROPERTIES[node.tag])
                ET.SubElement(properties, node.tag).text = value
                listing.add(file, "property", node.tag, value)
    for group in root.all("ItemGroup"):
        for node in group.children:
            if node.tag in UNKNOWN:
                raise Refused(f"{file}: <{node.tag}> is not supported")
            if node.tag in REFERENCES:
                _unconditional(file, group, node)
                ET.SubElement(references, node.tag, _reference(listing, file, node, projects))
    listing.project[file] = _text(project)


def _named(node, tag):
    return node.tag == tag or any(_named(child, tag) for child in node.children)


def _unconditional(file, group, node):
    if "Condition" in group.attributes or "Condition" in node.attributes:
        raise Refused(f"{file}: a condition on <{node.tag}>")


def _plain(file, what, value, pattern):
    if not pattern.fullmatch(value):
        raise Refused(f"{file}: {what} is {value[:200]}, which is not a plain value. A property or a function of MSBuild is refused")
    return value


def _reference(listing, file, node, projects):
    # Each value is an attribute or an element.
    given = dict(node.attributes)
    for child in node.children:
        if child.tag in given or child.attributes or child.children:
            raise Refused(f"{file}: <{node.tag}> has <{child.tag}> twice, or with a condition")
        given[child.tag] = child.text.strip()
    name = given.pop("Include", "")
    kept = {kind: _plain(file, kind, given.pop(kind), ASSETS) for kind in ASSET_KINDS if kind in given}
    if node.tag == "ProjectReference":
        target = os.path.normpath(os.path.join(os.path.dirname(file), name.replace("\\", "/")))
        if not is_path(target) or target not in projects:
            raise Refused(f"{file}: the project {name[:200]} is not in the repo")
        # The other values are for the build, and `resolve` has no need for them.
        listing.add(file, node.tag, target, _shown(kept))
        return {"Include": os.path.relpath(target, os.path.dirname(file) or ".")} | kept
    _plain(file, "the name of a package", name, NAME)
    versions = {key: _plain(file, f"the version of {name}", given.pop(key), VERSION) for key in ("Version", "VersionOverride") if key in given}
    if unknown := set(given) - HARMLESS:
        raise Refused(f"{file}: {name}: {', '.join(sorted(unknown))[:200]} is not supported")
    listing.add(file, node.tag, name, _shown(versions | kept))
    return {"Include": name} | versions | kept


def _shown(values):
    return ", ".join(value if key == "Version" else f"{key}={value}" for key, value in values.items())


def lock_files(project):
    return {os.path.join(os.path.dirname(file), "packages.lock.json") for file in project if file.endswith("proj")}


def downloads(locks, _):
    """The files of the lock files, below the address of the packages.

    `contentHash` is not the hash of the file, and only NuGet can compute it. So nothing verifies these files here. Each
    build runs `dotnet restore --locked-mode`, which refuses a package with another hash.
    """
    found = {}
    for file, data in locks.items():
        frameworks = table(file, parse_json(file, data).get("dependencies"))
        for packages in frameworks.values():
            for name, entry in table(file, packages).items():
                entry = table(file, entry)
                if entry.get("type") == "Project":
                    continue
                version, digest = str(entry.get("resolved")), str(entry.get("contentHash"))
                if not NAME.fullmatch(name) or not re.fullmatch(EXACT, version):
                    raise Refused(f"{file}: {name[:200]} has no plain name and version")
                if not re.fullmatch(r"[A-Za-z0-9+/]{86}==", digest):
                    raise Refused(f"{file}: {name} has no hash")
                name, version = name.lower(), version.lower().partition("+")[0]
                place = f"nuget/{name}.{version}.nupkg"
                found[place] = Download(f"{name}/{version}/{name}.{version}.nupkg", place)
    return list(found.values())
