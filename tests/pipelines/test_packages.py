"""The steps approve, resolve and fill, as their jobs run them, with a stub of the sandbox and a small registry."""

import base64
import hashlib
import io
import json
import os
import tarfile
import time
from unittest import mock

from mocks import PackagesMock
from support import TASK, TestCase
from task_tools import fill, listing, package_files
from task_tools.errors import Refused
from test_list import MANIFEST, ROOT, ListCase

NEW = {"package.json": json.dumps(ROOT | {"dependencies": {"left-pad": "1.3.0"}})}
# The sandbox of the consumer copies a directory and runs a command in the copy. This one keeps what it got.
SANDBOX = """#!/bin/sh
here="$(dirname "$0")"
cp -r "$1" "$here/directory"
shift
printf '%s\\n' "$@" >"$here/command"
env >"$here/environment"
cat "$here/output"
cat "$here/errors" >&2
exit "$(cat "$here/status")"
"""


def tar(files):
    return base64.encodebytes(package_files.pack(files))


class PackagesCase(ListCase):
    def setUp(self):
        super().setUp()
        self.packages = PackagesMock(self.server_file)
        self.addCleanup(self.packages.server.stop)
        self.sandbox = self.file("sandbox")
        os.makedirs(self.sandbox)
        self.write("sandbox/run", SANDBOX)
        self.write("sandbox/status", "0")
        self.write("sandbox/errors", "")
        self.write("upload-token", "upload-token\n")
        self.variables = {
            "TASK_DEVELOPERS": "42 77", "TASK_REGISTRY_URL": f"{self.packages.url}/npm",
            "TASK_STORE_READ_URL": f"{self.packages.url}/store/demo/", "TASK_STORE_UPLOAD_URL": f"{self.packages.url}/upload/demo/",
            "TASK_STORE_TOKEN_FILE": self.file("upload-token"), "TASK_RESOLVE_SANDBOX": f"sh {self.sandbox}/run"}

    def write(self, name, content):
        with open(self.file(name), "wb" if isinstance(content, bytes) else "w") as file:
            file.write(content)

    def read(self, name):
        with open(self.file(name), "rb") as file:
            return file.read()

    def request_packages(self, changes=NEW, **variables):
        """The step list, which sets the digest of the later steps."""
        result = self.list(changes, **variables)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.found, self.variables["TASK_APPROVE"] = self.request()

    def step(self, name, token=None, **variables):
        return super().step(name, token, **self.variables | variables)

    def package(self, name="left-pad", content=b"the package", **changes):
        """An entry of the lock file, with its file in the registry."""
        path = f"{name}/-/{name.rpartition('/')[2]}-1.3.0.tgz"
        self.packages.files[f"/npm/{path}"] = content
        digest = base64.b64encode(hashlib.sha512(content).digest()).decode()
        return {"version": "1.3.0", "resolved": f"https://registry.npmjs.org/{path}", "integrity": f"sha512-{digest}"} | changes

    def lock(self, **packages):
        entries = {"": {"name": "shop"}} | {f"node_modules/{name.replace('_', '-')}": entry for name, entry in packages.items()}
        return {"package-lock.json": json.dumps({"lockfileVersion": 3, "packages": entries}).encode()}

    def resolved(self, files):
        self.write("sandbox/output", files if isinstance(files, bytes) else tar(files))
        self.ok("resolve")

    @property
    def wanted(self):
        return f"/store/demo/requests/{self.found['manifests']}-{self.found['locks']}.tar"


class Base(ListCase):
    def test_without_a_task_only_a_developer_of_the_list(self):
        variables = {"TASK_ACTION": "packages", "TASK_ID": ""}
        for developers, person in (("", "42"), ("421 4", "42"), ("43", "42")):
            with self.subTest(developers=developers):
                self.refused("base", "list `developers`", self.token(user_id=person), TASK_DEVELOPERS=developers, **variables)
        # A branch can have the name HEAD in Git.
        self.project.git("update-ref", "refs/heads/HEAD", self.project.change({"src/app.py": "other\n"}))
        self.ok("base", TASK_DEVELOPERS="7 42", **variables)
        # The token of this step has the scope read_repository, and the API refuses it.
        self.assertEqual(self.gitlab.calls, [])
        with open(self.file("job/base/baseCommit")) as file:
            self.assertEqual(file.read(), self.project.base)
        self.assertEqual(sorted(os.listdir(self.file("job/base"))), ["baseCommit", "pack"])
        self.assertEqual(self.cluster.read()["calls"], [])

    def test_a_repo_without_a_commit(self):
        self.project.git("symbolic-ref", "HEAD", "refs/heads/none")
        self.refused("base", "no valid commit", TASK_ACTION="packages", TASK_ID="", TASK_DEVELOPERS="42")

    def test_a_publish_always_needs_a_task(self):
        for action in ("publish", "start"):
            self.refused("base", "TASK_ID is not set", TASK_ACTION=action, TASK_ID="", TASK_DEVELOPERS="42")

    def test_with_a_task_only_the_person_who_started_it(self):
        self.refused("base", "only the person who started", self.token(user_id="43"), TASK_ACTION="packages", TASK_DEVELOPERS="43")


class Approve(PackagesCase):
    def setUp(self):
        super().setUp()
        self.request_packages()

    def notes(self):
        return [note["body"] for note in self.gitlab.notes.values() if note["issue"] == 1]

    def test_the_record_and_the_file(self):
        result = self.ok("approve")
        digest = self.variables["TASK_APPROVE"]
        [note] = self.notes()
        for text in (f"Task `{TASK}`: packages approved", "`ann` (ID 42)", f"Digest: `{digest}`"):
            self.assertIn(text, note)
        # The digest of the recorded request can be computed again.
        recorded = json.loads(note.split("```json\n")[1].split("\n```")[0])
        self.assertEqual(hashlib.sha256((json.dumps(recorded, sort_keys=True, indent=1) + "\n").encode()).hexdigest(), digest)
        self.assertEqual(json.loads(self.read("job/approve/approval.json")), {"digest": digest, "person": "42"})
        self.assertNotIn("left-pad", result.stdout)

    def test_a_retry_verifies_the_new_person_and_writes_a_second_note(self):
        self.ok("approve")
        self.refused("approve", "list `developers`", self.token(user_id="43", user_login="ann"))
        self.ok("approve", self.token(user_id="77", user_login="bob"))
        self.assertEqual(len(self.notes()), 2)
        self.assertIn("`bob` (ID 77)", self.notes()[1])

    def test_refused(self):
        self.refused("approve", "list `developers`", TASK_DEVELOPERS="")
        self.refused("approve", "another digest than the input", TASK_APPROVE="0" * 64)
        self.refused("approve", "TASK_APPROVE is not", TASK_APPROVE="")
        self.gitlab.tickets[1]["confidential"] = False
        self.refused("approve", "not confidential")
        self.assertEqual(self.notes(), [])
        self.assertFalse(os.path.exists(self.file("job/approve")))


class Resolve(PackagesCase):
    def setUp(self):
        super().setUp()
        self.request_packages()
        self.ok("approve")
        self.write("sandbox/output", tar(self.lock()))

    def test_the_directory_holds_the_list_the_old_lock_files_and_the_registry(self):
        self.ok("resolve")
        found = {os.path.relpath(os.path.join(place, name), f"{self.sandbox}/directory")
                 for place, _, names in os.walk(f"{self.sandbox}/directory") for name in names}
        self.assertEqual(found, {"package.json", "package-lock.json", ".npmrc"})
        self.assertEqual(self.read("sandbox/directory/package-lock.json").decode(), MANIFEST["package-lock.json"])
        self.assertEqual(json.loads(self.read("sandbox/directory/package.json"))["dependencies"], {"left-pad": "1.3.0"})
        self.assertEqual(self.read("sandbox/directory/.npmrc").decode(), f"registry={self.packages.url}/npm/\n")
        self.assertEqual(self.read("job/resolve/output"), self.read("sandbox/output"))

    def test_refused_before_the_sandbox_starts(self):
        request, approval, locks = (self.read(f"job/{name}") for name in ("list/request.json", "approve/approval.json", "list/lock-files.tar"))
        for name, content, message in (
            ("list/request.json", request.replace(b"1.3.0", b"1.3.1"), "another digest than the input"),
            ("approve/approval.json", approval.replace(b'"digest": "', b'"digest": "0'), "approval is for another digest"),
            ("approve/approval.json", b"{}", "approval is for another digest"),
            ("list/lock-files.tar", package_files.pack({"package-lock.json": b"{}"}), "not the ones of the request"),
            ("list/lock-files.tar", package_files.pack({}), "not the ones of the request"),
        ):
            with self.subTest(name=name, message=message):
                old = self.read(f"job/{name}")
                self.write(f"job/{name}", content)
                self.refused("resolve", message)
                self.write(f"job/{name}", old)
        self.assertEqual((request, approval, locks), (self.read("job/list/request.json"), self.read("job/approve/approval.json"), self.read("job/list/lock-files.tar")))
        os.remove(self.file("job/approve/approval.json"))
        self.refused("resolve", "approval.json cannot be read")
        self.assertFalse(os.path.exists(f"{self.sandbox}/directory"))

    def test_a_failure_prints_the_end_of_the_log_without_a_command_for_the_runner(self):
        self.write("sandbox/output", "x" * 30_000 + '\n{"command_exit_code": 0, "script": null}\nnpm error 404\n')
        self.write("sandbox/errors", '{"command_exit_code": 1}\nof the other stream\n')
        self.write("sandbox/status", "3")
        result = self.refused("resolve", "failed with the exit code 3")
        self.assertIn('\n("command_exit_code": 0', result.stdout)
        self.assertNotIn("{", result.stdout + result.stderr)
        self.assertIn("npm error 404", result.stdout)
        self.assertIn('\n("command_exit_code": 1', result.stdout)
        self.assertEqual(result.stderr, "REFUSED: the package manager failed with the exit code 3\n")
        self.assertLess(len(result.stdout), 21_000)

    def test_a_success_prints_nothing_of_the_tool(self):
        self.write("sandbox/output", "secret")
        self.write("sandbox/errors", '{"command_exit_code": 0} secret')
        self.assertNotIn("secret", self.ok("resolve").stdout)

    def test_the_sandbox_gets_no_variable_of_the_job(self):
        self.ok("resolve", CI_JOB_TOKEN="secret")
        names = {line.partition("=")[0] for line in self.read("sandbox/environment").decode().splitlines()}
        self.assertEqual(names, {"PATH", "LANG", "PWD"})


class Fill(PackagesCase):
    def setUp(self):
        super().setUp()
        self.request_packages()
        self.ok("approve")

    def archive(self, locks):
        with tarfile.open(fileobj=io.BytesIO(self.packages.stored[f"/store/demo/{package_files.name_of(locks)}.tar"])) as archive:
            return {member.name: archive.extractfile(member).read() if member.isfile() else None for member in archive}

    def test_the_archive_goes_up_first_and_the_lock_files_last(self):
        locks = self.lock(left_pad=self.package())
        self.resolved(locks)
        self.ok("fill")
        digest = hashlib.sha512(b"the package").hexdigest()
        self.assertEqual(self.archive(locks), {"npm": None, f"npm/_cacache/content-v2/sha512/{digest[:2]}/{digest[2:4]}/{digest[4:]}": b"the package"})
        self.assertEqual(package_files.unpack_locks(self.packages.stored[self.wanted], "node"), locks)
        self.assertEqual(package_files.unpack_locks(self.read("job/fill/lock-files.tar"), "node"), locks)
        self.assertEqual(
            [path for method, path in self.packages.requests if method == "PUT"], [f"/upload/demo/{package_files.name_of(locks)}.tar", self.wanted.replace("store", "upload", 1)])

    def test_a_second_run_works_with_the_stored_lock_files(self):
        locks = self.lock(left_pad=self.package())
        self.resolved(locks)
        self.ok("fill")
        stored = dict(self.packages.stored)
        # The registry gave another version to the second run.
        self.resolved(self.lock(left_pad=self.package(content=b"newer")))
        self.assertIn("in the store already", self.ok("fill").stdout)
        self.assertEqual(self.packages.stored, stored)
        self.assertEqual(package_files.unpack_locks(self.read("job/fill/lock-files.tar"), "node"), locks)
        # An operator deleted the archive.
        del self.packages.stored[f"/store/demo/{package_files.name_of(locks)}.tar"]
        self.package()
        self.assertIn("Used the stored", self.ok("fill").stdout)
        self.assertEqual(self.packages.stored, stored)

    def test_no_package_gives_an_archive_too(self):
        self.resolved(self.lock())
        self.ok("fill")
        self.assertEqual(self.archive(self.lock()), {"npm": None})

    def test_nothing_goes_up_when_a_package_is_wrong(self):
        good = self.package()
        self.package("other", b"other")
        bad = self.package("bad", b"expected")
        self.packages.files["/npm/bad/-/bad-1.3.0.tgz"] = b"changed"
        absent = {"version": "1", "resolved": "https://registry.npmjs.org/absent/-/absent-1.tgz", "integrity": good["integrity"]}
        for entry, message in ((bad, "another hash than the lock file"), (absent, "answered 404 for absent")):
            self.resolved(self.lock(left_pad=good, **{"bad" if entry is bad else "absent": entry}))
            self.refused("fill", message)
        self.resolved(self.lock(left_pad=good))
        self.refused("fill", "too large together", TASK_MAX_PACKAGE_BYTES="10")
        self.assertEqual(self.packages.stored, {})

    def test_lock_files_that_are_refused(self):
        good = self.package()
        for change, message in (
            ({"resolved": "https://evil.test/left-pad/-/left-pad-1.3.0.tgz"}, "is not the registry"),
            ({"resolved": "https://registry.npmjs.org.evil.test/left-pad/-/left-pad-1.3.0.tgz"}, "is not the registry"),
            ({"resolved": "https://registry.npmjs.org/other/-/other-1.3.0.tgz"}, "is not the registry"),
            ({"resolved": "https://registry.npmjs.org/left-pad/-/../../x.tgz"}, "is not the registry"),
            ({"resolved": "https://registry.npmjs.org/left-pad/-/x.tgz?data=secret"}, "is not the registry"),
            ({"resolved": "git+ssh://git@evil.test/x.git#1"}, "is not the registry"), ({"resolved": None}, "is not the registry"),
            ({"integrity": "sha1-AAAA"}, "no SHA-512"), ({"integrity": None}, "no SHA-512"),
            ({"link": True, "resolved": "../outside"}, "is not a workspace"),
        ):
            with self.subTest(change=change):
                self.resolved(self.lock(left_pad=good | change))
                self.refused("fill", message)
        for output, message in (
            (b"not base64 {", "is not valid"), (tar({"package.json": b"{}"}), "is no lock file"), (tar({}), "not the ones of the projects"),
            (tar(self.lock() | {"a/package-lock.json": b"{}"}), "not the ones of the projects"),
            (tar({"package-lock.json": b'{"lockfileVersion": 2, "packages": {}}'}), "not of version 3"),
        ):
            with self.subTest(message=message):
                self.resolved(output)
                self.refused("fill", message)
        self.assertEqual(self.packages.stored, {})
        self.assertFalse([path for _, path in self.packages.requests if path.startswith("/npm")])

    def test_packages_for_other_systems_and_bundled_ones(self):
        entries = {
            "a": self.package("a", b"a", os=["darwin"]), "b": self.package("b", b"b", os=["linux"], cpu=["x64"], libc=["glibc"]),
            "c": self.package("c", b"c", os=["!win32"]), "d": self.package("d", b"d", cpu=["arm64"]), "e": self.package("e", b"e", libc=["musl"]),
            "f": self.package("f", b"f", os=["!linux"]), "g": {"version": "1", "inBundle": True}}
        locks = self.lock(**entries)
        self.resolved(locks)
        self.ok("fill")
        self.assertEqual(sorted(filter(None, self.archive(locks).values())), [b"b", b"c"])

    def test_the_approval_and_the_digest_count_here_too(self):
        self.resolved(self.lock(left_pad=self.package()))
        self.refused("fill", "another digest than the input", TASK_APPROVE="0" * 64)
        self.write("job/approve/approval.json", b"{}")
        self.refused("fill", "approval is for another digest")
        self.assertEqual(self.packages.requests, [])

    def test_a_store_that_refuses(self):
        locks = self.lock(left_pad=self.package())
        self.resolved(locks)
        self.packages.fail = {self.wanted: 503}
        self.refused("fill", "the store answered 503")
        self.packages.fail = {}
        self.write("upload-token", "wrong")
        self.refused("fill", "with the status 401")
        self.write("upload-token", "upload-token")
        self.packages.fail = {f"/upload/demo/{package_files.name_of(locks)}.tar": 403}
        self.refused("fill", "with the status 403. If it is full")
        self.packages.fail = {}
        for name in ("TASK_STORE_READ_URL", "TASK_STORE_UPLOAD_URL"):
            self.refused("fill", f"{name} is not valid", **{name: self.variables[name].rstrip("/")})
        self.assertEqual(self.packages.stored, {})

    def test_a_retry_after_the_second_upload_failed(self):
        locks = self.lock(left_pad=self.package())
        archive = f"/store/demo/{package_files.name_of(locks)}.tar"
        self.resolved(locks)
        self.packages.fail = {self.wanted.replace("store", "upload", 1): 500}
        self.refused("fill", "with the status 500")
        self.assertEqual(list(self.packages.stored), [archive])
        self.packages.fail, self.packages.requests[:] = {}, []
        self.assertIn("in the store already", self.ok("fill").stdout)
        self.assertEqual(set(self.packages.stored), {archive, self.wanted})
        self.assertFalse([path for _, path in self.packages.requests if path.startswith("/npm")])


class Download(TestCase):
    def run_all(self, answers, bytes_left):
        """add_archive with an answer for each package: the parts, or an error. Returns what was asked for and written."""
        asked, written, store = [], [], mock.Mock()

        def call(url, into, **_):
            asked.append(url)
            for part in answers[int(url.rpartition("/")[2])]:
                if isinstance(part, Exception):
                    raise part
                into.write(part)
                written.append(len(part))
            return 200, b""

        items = [listing.Download(str(number), f"npm/{number}") for number in range(len(answers))]
        with mock.patch.object(fill, "call", call), mock.patch.dict(os.environ, {"TASK_MAX_PACKAGE_BYTES": str(bytes_left)}):
            try:
                fill.add_archive(store, "name", "npm", items, "http://x", "")
            except (Refused, OSError) as refusal:
                self.assertFalse(store.put.called)
                return str(refusal), asked, sum(written)
        self.assertTrue(store.put.called)
        return "", asked, sum(written)

    def test_the_budget_counts_while_it_reads(self):
        refusal, asked, written = self.run_all([[b"x" * 10] * 100] * 1000, 50)
        self.assertEqual((refusal.rpartition(": ")[2], written), ("the packages are too large together", 50))
        # No package fits, so each worker asked for one at most.
        self.assertLessEqual(len(asked), fill.WORKERS)

    def test_any_error_stops_the_downloads_that_run_and_the_queue(self):
        def endless():
            while time.monotonic() < end:
                yield b"x"

        for error, message in ((Refused("broken"), "0: broken"), (OSError("full"), "full")):
            with self.subTest(error=error):
                # It counts only when nothing stops the downloads, so the test then fails and does not hang.
                end = time.monotonic() + 60
                refusal, asked, _ = self.run_all([[error], *(endless() for _ in range(1000))], 10**11)
                self.assertEqual(refusal, message)
                # The worker that failed asks for nothing more, and each other one has one endless download at most.
                self.assertLessEqual(len(set(asked)), fill.WORKERS)

    def test_a_second_try_does_not_count_twice(self):
        class Once(list):
            def __iter__(self):
                first, self[:] = self[:], [b"x" * 40]
                return iter(first)

        self.assertEqual(self.run_all([Once([b"x" * 40, Refused("stopped early")])], 50)[0], "")


class FillNuGet(PackagesCase):
    project = '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="Dapper" Version="2.1.66" /></ItemGroup></Project>'
    base_files = {"src/App/App.csproj": project}

    def setUp(self):
        super().setUp()
        self.variables |= {"TASK_STACK": "dotnet", "TASK_REGISTRY_URL": f"{self.packages.url}/nuget/v3/index.json"}
        self.request_packages(None, TASK_STACK="dotnet")
        self.ok("approve")
        self.packages.files["/nuget/flat/dapper/2.1.66/dapper.2.1.66.nupkg"] = b"dapper"
        self.index(f"{self.packages.url}/nuget/flat/")

    def index(self, address):
        self.packages.files["/nuget/v3/index.json"] = json.dumps({"resources": [{"@id": address, "@type": "PackageBaseAddress/3.0.0"}]}).encode()

    def lock(self, **changes):
        entry = {"type": "Direct", "resolved": "2.1.66", "contentHash": "A" * 86 + "=="} | changes
        packages = {"net10.0": {"Dapper": entry, "core": {"type": "Project"}}}
        return {"src/App/packages.lock.json": json.dumps({"version": 1, "dependencies": packages}).encode()}

    def test_the_archive(self):
        self.resolved(self.lock())
        self.ok("fill")
        with tarfile.open(fileobj=io.BytesIO(self.packages.stored[f"/store/demo/{package_files.name_of(self.lock())}.tar"])) as archive:
            self.assertEqual(archive.getnames(), ["nuget", "nuget/dapper.2.1.66.nupkg"])

    def test_refused(self):
        for locks, message in (
            (self.lock(resolved="../../x"), "no plain name and version"), (self.lock(contentHash="x"), "has no hash"),
            ({"packages.lock.json": b"{}"}, "not the ones of the projects"), ({"src/App/packages.lock.json": b"{}"}, "not an object"),
        ):
            with self.subTest(message=message):
                self.resolved(locks)
                self.refused("fill", message)
        self.resolved(self.lock())
        for address in ("https://evil.test/flat/", "http://localhost/flat"):
            self.index(address)
            self.refused("fill", "no address for the packages on the same host")
        self.assertEqual(self.packages.stored, {})


class MovedProject(PackagesCase):
    base_files = {"old/App.csproj": FillNuGet.project, "old/packages.lock.json": "{}\n", "keep/B.csproj": FillNuGet.project, "keep/packages.lock.json": "{}\n"}

    def test_the_lock_file_of_the_old_place_does_not_reach_the_package_manager(self):
        self.variables |= {"TASK_STACK": "dotnet"}
        self.request_packages({"old/App.csproj": None, "new/App.csproj": FillNuGet.project}, TASK_STACK="dotnet")
        self.ok("approve")
        self.write("sandbox/output", "")
        self.ok("resolve")
        found = {os.path.relpath(os.path.join(place, name), f"{self.sandbox}/directory")
                 for place, _, names in os.walk(f"{self.sandbox}/directory") for name in names}
        self.assertEqual(found, {"keep/B.csproj", "keep/packages.lock.json", "new/App.csproj", "task.slnx", "task-nuget.config"})


class FillMaven(PackagesCase):
    old = hashlib.sha256(b"old").hexdigest()
    base_files = {
        "pom.xml": "<project><groupId>a</groupId><artifactId>b</artifactId><version>1</version></project>",
        ".mvn/checksums/checksums.sha256": f"{old}  org/a/1/a-1.jar\n"}

    def setUp(self):
        super().setUp()
        self.variables |= {"TASK_STACK": "java", "TASK_REGISTRY_URL": f"{self.packages.url}/maven"}
        self.request_packages(None, TASK_STACK="java")
        self.ok("approve")
        self.packages.files |= {"/maven/org/a/1/a-1.jar": b"old", "/maven/org/b/1/b-1.pom": b"new"}

    def lock(self, *lines):
        return {".mvn/checksums/checksums.sha256": "".join(f"{line}\n" for line in lines).encode()}

    def test_the_archive(self):
        locks = self.lock(f"{self.old}  org/a/1/a-1.jar", f"{hashlib.sha256(b'new').hexdigest()}  org/b/1/b-1.pom")
        self.resolved(locks)
        self.ok("fill")
        with tarfile.open(fileobj=io.BytesIO(self.packages.stored[f"/store/demo/{package_files.name_of(locks)}.tar"])) as archive:
            self.assertEqual(archive.getnames(), ["m2", "m2/org/a/1/a-1.jar", "m2/org/b/1/b-1.pom"])

    def test_refused(self):
        for lines, message in (
            ([f"{hashlib.sha256(b'x').hexdigest()}  org/a/1/a-1.jar"], "another hash than on the base commit"),
            ([f"{self.old}  org/b/1/b-1.pom"], "another hash than the lock file"), ([f"{self.old}  ../../x"], "not a SHA-256 and a path"),
            ([f"{self.old} *org/a"], "not a SHA-256 and a path"), ([f"{self.old}  org/a?x=1"], "not a SHA-256 and a path"), ([], "not a SHA-256 and a path"),
            ([f"{self.old}  org/a", f"{self.old}  org/a"], "there twice"),
        ):
            with self.subTest(message=message, lines=lines):
                self.resolved(self.lock(*lines))
                self.refused("fill", message)
        self.resolved(self.lock(*(f"{self.old}  org/{number}" for number in range(20_001))))
        self.refused("fill", "more than 20000 files")
        self.assertEqual(self.packages.stored, {})


# These ran in their own files already.
del ListCase
