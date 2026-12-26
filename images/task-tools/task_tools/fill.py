"""Packages, step 4: verifies the new lock files, gets the packages and uploads both to the store of the archives.

It has the upload token of the store, and no other one. The packages come only from the registry of the setting, and each
file of npm and Maven must have the hash of the lock file.

The store refuses a second upload under one name. The new lock files have the name of their input. When this name is taken,
an approved run made them from the same input, and this run works with the stored ones. The archive goes up first and the
lock files last, so stored lock files always have their packages.

Why a program: no package manager fills an archive without running, and none can compute these names.
"""

import base64
import hashlib
import os
import tarfile
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from . import maven, request, settings
from .data import parse_json
from .errors import Refused
from .log import say
from .package_files import MAX_LOCKS_BYTES, name_of, pack, unpack_locks
from .resolve import OUTPUT
from .web import request as call

RESULT = "fill/lock-files.tar"
MAX_PACKAGES, MAX_FILE_BYTES = 20_000, 512 << 20
WORKERS, TRIES = 16, 3
SECONDS = 600


class Store:
    """GET and HEAD below one address without a login, and PUT below another one with the token."""

    def __init__(self):
        self.read_url, self.upload_url = settings.directory("TASK_STORE_READ_URL"), settings.directory("TASK_STORE_UPLOAD_URL")
        self.token = settings.secret("TASK_STORE_TOKEN_FILE", "/var/run/task/store/token")
        self.ca_file = settings.text("TASK_CA_FILE", "")

    def send(self, url, method, max_bytes, **options):
        return call(url, method=method, ca_file=self.ca_file, max_bytes=max_bytes, seconds=SECONDS, **options)

    def get(self, name):
        """The file, or None when the name is free."""
        status, body = self.send(f"{self.read_url}{name}.tar", "GET", 2 * MAX_LOCKS_BYTES)
        if status not in (200, 404):
            raise Refused(f"the store answered {status}")
        return body if status == 200 else None

    def has(self, name):
        status, _ = self.send(f"{self.read_url}{name}.tar", "HEAD", 1 << 16)
        if status not in (200, 404):
            raise Refused(f"the store answered {status}")
        return status == 200

    def put(self, name, file):
        size = file.seek(0, os.SEEK_END)
        file.seek(0)
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/x-tar", "Content-Length": str(size)}
        status, _ = self.send(f"{self.upload_url}{name}.tar", "PUT", 1 << 20, data=file, headers=headers)
        if status == 409:
            raise Refused(f"another run stored {name}.tar at the same time. Retry this job")
        if status not in (200, 201):
            raise Refused(f"the store refused {name}.tar with the status {status}. If it is full, an operator must make room")


def new_locks(stack):
    """The lock files in the output of `resolve`."""
    output = request.read_limited(OUTPUT, 3 * MAX_LOCKS_BYTES)
    try:
        data = base64.b64decode(b"".join(output.split()), validate=True)
    except ValueError:
        raise Refused("the output of `resolve` is not valid") from None
    return unpack_locks(data, stack)


def check_pins(stack, locks):
    """A released file never changes. So a path that the base commit pins must keep its hash.

    npm and NuGet get the lock files of the base commit as an input and compare the hashes themselves. Maven does not.
    """
    if stack == "java":
        base = unpack_locks(request.read_limited(request.LOCKS, 2 * MAX_LOCKS_BYTES), stack)
        old = maven.checksums(base[maven.CHECKSUMS]) if base else {}
        changed = [path for path, digest in maven.checksums(locks[maven.CHECKSUMS]).items() if old.get(path, digest) != digest]
        if changed:
            raise Refused(f"{changed[0]} has another hash than on the base commit ({len(changed)} files)")


def packages_url(stack, registry, ca_file):
    """The address below which the files are."""
    if stack != "dotnet":
        return registry
    status, body = call(registry, ca_file=ca_file, max_bytes=1 << 20, seconds=60)
    if status != 200:
        raise Refused(f"the index of the registry answered {status}")
    found = [entry.get("@id") for entry in parse_json("the index of the registry", body).get("resources", [])
             if entry.get("@type") == "PackageBaseAddress/3.0.0"]
    if not found or urlsplit(str(found[0]))[:2] != urlsplit(registry)[:2]:
        raise Refused("the index of the registry names no address for the packages on the same host")
    return str(found[0]).rstrip("/")


class Budget:
    """The bytes that all downloads together can still use. The first failure closes it for all of them."""

    def __init__(self, bytes_left):
        self.bytes_left, self.lock, self.failure = bytes_left, threading.Lock(), None

    def fail(self, failure):
        with self.lock:
            self.failure = self.failure or failure

    def take(self, size):
        with self.lock:
            self.bytes_left -= size
            if self.bytes_left < 0:
                self.failure = self.failure or Refused("the packages are too large together")
        if self.failure:
            raise self.failure


class Counted:
    """A file that takes each part from the budget before it writes it."""

    def __init__(self, file, budget):
        self.file, self.budget, self.size = file, budget, 0

    def write(self, part):
        self.size += len(part)
        self.budget.take(len(part))
        self.file.write(part)


def download(item, url, directory, budget, ca_file):
    try:
        get_file(item, url, directory, budget, ca_file)
    except Exception as failure:
        budget.fail(failure)


def get_file(item, url, directory, budget, ca_file):
    place = os.path.join(directory, item.place)
    os.makedirs(os.path.dirname(place), exist_ok=True)
    for left in reversed(range(TRIES)):
        budget.take(0)
        with open(place, "wb") as file:
            counted = Counted(file, budget)
            try:
                status, _ = call(f"{url}/{item.url}", ca_file=ca_file, max_bytes=MAX_FILE_BYTES, seconds=SECONDS, into=counted)
            except Refused as refusal:
                if left and not budget.failure:
                    budget.take(-counted.size)
                    continue
                raise Refused(f"{item.url}: {refusal}") from None
        if status < 500 or not left:
            break
    if status != 200:
        raise Refused(f"the registry answered {status} for {item.url}")
    if item.algorithm:
        with open(place, "rb") as file:
            if hashlib.file_digest(file, item.algorithm).hexdigest() != item.digest:
                raise Refused(f"{item.url} has another hash than the lock file")


def add_archive(store, name, folder, items, url, ca_file):
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile() as archive:
        budget = Budget(settings.number("TASK_MAX_PACKAGE_BYTES", 2 << 30))
        with ThreadPoolExecutor(WORKERS) as pool:
            for item in items:
                pool.submit(download, item, url, directory, budget, ca_file)
        if budget.failure:
            raise budget.failure
        with tarfile.open(fileobj=archive, mode="w") as tar:
            # Lock files can name no package, and the tools still need their directory.
            top = tarfile.TarInfo(folder)
            top.type, top.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(top)
            for item in sorted(items, key=lambda item: item.place):
                with open(os.path.join(directory, item.place), "rb") as file:
                    member = tarfile.TarInfo(item.place)
                    member.size = os.path.getsize(file.name)
                    tar.addfile(member, file)
        store.put(name, archive)


def main():
    found = request.read_approved_request()
    stack, registry, ca_file = found["stack"], settings.registry_url(), settings.text("TASK_CA_FILE", "")
    store, wanted = Store(), f"requests/{found['manifests']}-{found['locks']}"
    stored = store.get(wanted)
    locks = new_locks(stack) if stored is None else unpack_locks(stored, stack)
    tool = request.TOOLS[stack]
    if set(locks) != tool.lock_files(found["project"]):
        raise Refused("the lock files are not the ones of the projects in the request")
    items = tool.downloads(locks, registry)
    check_pins(stack, locks)
    if len(items) > MAX_PACKAGES:
        raise Refused(f"the lock files name more than {MAX_PACKAGES} files")
    name = name_of(locks)
    if store.has(name):
        say(f"The archive {name}.tar is in the store already.")
    else:
        add_archive(store, name, tool.FOLDER, items, packages_url(stack, registry, ca_file), ca_file)
        say(f"Uploaded {name}.tar with {len(items)} files.")
    os.makedirs("fill", exist_ok=True)
    with open(RESULT, "w+b") as file:
        file.write(pack(locks))
        if stored is None:
            store.put(wanted, file)
    say(f"{'Uploaded' if stored is None else 'Used the stored'} {wanted}.tar with {len(locks)} lock files.")
