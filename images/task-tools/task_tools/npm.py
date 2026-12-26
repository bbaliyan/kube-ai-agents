"""npm: package.json and package-lock.json."""

import base64
import json
import os
import re

from .data import parse_json, table
from .errors import Refused
from .listing import Download, Listing
from .package_files import is_path

PUBLIC_REGISTRY = "https://registry.npmjs.org"
NAME = re.compile(r"(@[A-Za-z0-9~-][A-Za-z0-9._~-]*/)?[A-Za-z0-9~-][A-Za-z0-9._~-]*")
_NUMBER = r"(?:[0-9]+|[xX*])"
_VERSION = rf"v?{_NUMBER}(?:\.{_NUMBER}){{0,2}}(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
# Each text has one way to match, so a long one cannot take long.
_PART = rf"(?:(?:\^|~|>=|<=|>|<|=) ?)?{_VERSION}"
VERSION = re.compile(_VERSION)
# Numbers only. A tag such as `latest` is refused, because it names no version.
_SET = rf"{_PART}(?: - {_VERSION}|(?: +{_PART})*)"
RANGE = re.compile(rf"{_SET}(?: ?\|\| ?{_SET})*")
KINDS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
MAX_OVERRIDES = 10
INTEGRITY = re.compile(r"sha512-([A-Za-z0-9+/]{86}==)")
TARBALL = re.compile(r"[A-Za-z0-9~_][A-Za-z0-9._~+-]*\.tgz")


def read(files):
    if "package.json" not in files:
        raise Refused("the repo has no package.json in its root")
    listing = Listing()
    root = _package(listing, files, "package.json")
    members = _workspaces(files, root)
    for file in members:
        _package(listing, files, file)
    for file in sorted(set(files) - {"package.json", *members}):
        listing.notes.append(f"{file} is no workspace, so its packages are not part of the list")
    return listing


def _package(listing, files, file):
    data, keep = parse_json(file, files[file]), {}
    name, version = data.get("name", ""), data.get("version", "")
    if name != "" and not _matches(NAME, name) or version != "" and not _matches(VERSION, version):
        raise Refused(f"{file}: its own name or version is not valid")
    listing.add(file, "this package", name, version)
    keep |= {key: value for key, value in (("name", name), ("version", version)) if value}
    if data.get("private") is True:
        keep["private"] = True
    for kind in KINDS:
        if kind in data:
            keep[kind] = table(file, data[kind])
            for dependency, wanted in keep[kind].items():
                _check(file, dependency, wanted)
                listing.add(file, kind, dependency, wanted)
    if "overrides" in data:
        keep["overrides"] = table(file, data["overrides"])
        _overrides(listing, file, keep["overrides"], ())
    if "workspaces" in data:
        keep["workspaces"] = data["workspaces"]
        for pattern in _patterns(data):
            listing.add(file, "workspaces", pattern, "")
    listing.project[file] = json.dumps(keep, indent=2) + "\n"
    return data


def _matches(pattern, value):
    return isinstance(value, str) and len(value) <= 214 and bool(pattern.fullmatch(value))


def _check(file, name, wanted):
    if not _matches(NAME, name):
        raise Refused(f"{file}: {name[:214]} is not a name of the registry")
    if not _matches(RANGE, wanted):
        raise Refused(f"{file}: {name}: {str(wanted)[:214]} is not a version of the registry. "
                      "A Git, GitHub, URL, file or alias source is refused, and also a tag")


def _overrides(listing, file, node, parents):
    """{name: version}, {name@range: version} or {name: {...}}. The key `.` is the version of the parent."""
    if len(parents) >= MAX_OVERRIDES:
        raise Refused(f"{file}: the overrides are too deep")
    for key, value in node.items():
        name, wanted = _split(key)
        if key == "." and parents:
            name, wanted = _split(parents[-1])[0], ""
        if not _matches(NAME, name) or wanted and not _matches(RANGE, wanted):
            raise Refused(f"{file}: overrides: {key[:214]} is not a name of the registry")
        path = (*parents, name + (f"@{wanted}" if wanted else ""))
        if isinstance(value, dict):
            listing.add(file, "overrides", " > ".join(path), "")
            _overrides(listing, file, value, path)
            continue
        # `$name` is the version of a direct dependency, which is in the list.
        if not (isinstance(value, str) and value.startswith("$") and _matches(NAME, value[1:])):
            _check(file, name, value)
        listing.add(file, "overrides", " > ".join(path), value)


def _split(key):
    """The name and the range of `name@range`. A scope starts with @ too."""
    name, _, wanted = key[1:].partition("@")
    return key[:1] + name, wanted


def _patterns(data):
    value = data.get("workspaces", [])
    if isinstance(value, dict) and set(value) == {"packages"}:
        value = value["packages"]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise Refused("package.json: the workspaces are not a list of paths")
    for pattern in value:
        if not is_path(pattern.removeprefix("./").removesuffix("/*")):
            raise Refused(f"package.json: the workspace {pattern[:214]} is not a path in the repo, or a path with /* at its end")
    return value


def _workspaces(files, root):
    members = []
    for pattern in _patterns(root):
        pattern = pattern.removeprefix("./")
        if pattern.endswith("/*"):
            parent = pattern.removesuffix("/*")
            found = [file for file in sorted(files) if os.path.dirname(os.path.dirname(file)) == parent and file.count("/") > 1]
        else:
            found = [f"{pattern}/package.json"]
            if found[0] not in files:
                raise Refused(f"package.json: the workspace {pattern} has no package.json")
        members += [file for file in found if file not in members]
    return members


def downloads(locks, registry):
    """The files of the lock file. Each one comes from the registry and has a SHA-512."""
    if set(locks) != {"package-lock.json"}:
        raise Refused("npm must give one lock file, package-lock.json")
    lock = parse_json("package-lock.json", locks["package-lock.json"])
    if lock.get("lockfileVersion") != 3:
        raise Refused("package-lock.json: it is not of version 3")
    packages = table("package-lock.json", lock.get("packages"))
    found = {}
    for key, entry in packages.items():
        entry = table("package-lock.json", entry)
        if "node_modules" not in key.split("/"):
            if "resolved" in entry or "integrity" in entry or key and not is_path(key):
                raise Refused(f"package-lock.json: {key} is not a workspace")
            continue
        if entry.get("link") is True:
            target = entry.get("resolved")
            if target not in packages or not target or "node_modules" in target.split("/"):
                raise Refused(f"package-lock.json: the link {key} is not a workspace of the repo")
            continue
        # The tarball of another package holds this one, and the hash of that tarball covers it.
        if entry.get("inBundle") is True and "resolved" not in entry:
            continue
        download = _tarball(key, entry, registry)
        if runs_here(entry):
            found[download.place] = download
    return list(found.values())


def _tarball(key, entry, registry):
    name = entry.get("name", key.rpartition("node_modules/")[2])
    source, digest = str(entry.get("resolved")), INTEGRITY.fullmatch(str(entry.get("integrity")))
    base = next((base for base in (registry, PUBLIC_REGISTRY) if source.startswith(f"{base}/{name}/-/")), None)
    if not _matches(NAME, name) or not base or not TARBALL.fullmatch(source.removeprefix(f"{base}/{name}/-/")):
        raise Refused(f"package-lock.json: the source of {key} is not the registry")
    if not digest:
        raise Refused(f"package-lock.json: {key} has no SHA-512")
    value = base64.b64decode(digest[1]).hex()
    # The content store of the cache of npm. `npm ci --offline` finds a file there by its hash.
    place = f"npm/_cacache/content-v2/sha512/{value[:2]}/{value[2:4]}/{value[4:]}"
    return Download(source.removeprefix(f"{base}/"), place, "sha512", value)


def runs_here(entry):
    """npm installs a package for another system on no Linux node on x64, so the archive leaves it out."""
    for key, here in (("os", "linux"), ("cpu", "x64"), ("libc", "glibc")):
        values = entry.get(key, [])
        values = [values] if isinstance(values, str) else values
        if not isinstance(values, list):
            raise Refused(f"package-lock.json: a value of {key} is not valid")
        wanted = [value for value in values if not str(value).startswith("!")]
        if f"!{here}" in values or wanted and here not in wanted and "any" not in wanted:
            return False
    return True
