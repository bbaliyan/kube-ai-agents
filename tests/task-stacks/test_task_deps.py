"""Tests of task-deps, in the image of a stack: tests/images/task-agent-stack.sh runs them. Each test has a repo, a store on
loopback and an empty /opt/deps. archive-names.json is the example of the names that the pipeline must give too.
"""
import gzip
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEPS = Path("/opt/deps")
JSON = '{"command_exit_code": 0, "script": null}'


class Store(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.asked.append(self.path[1:])
        self.server.during()
        content = self.server.files.get(self.path[1:], self.server.default)
        self.send_response(self.server.status or (404 if content is None else 200))
        self.end_headers()
        self.wfile.write(content or b"")

    def log_message(self, *args):
        pass


def tar(files):
    """An archive of files. A value is the content or a function that changes the entry."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as archive:
        for path, content in files.items():
            entry = tarfile.TarInfo(path)
            data = b"" if callable(content) else content.encode()
            entry.size, entry.mode = len(data), 0o600
            if callable(content):
                content(entry)
            archive.addfile(entry, io.BytesIO(data))
    return out.getvalue()


class TaskDeps:
    """The tests that each stack runs."""

    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = ThreadingHTTPServer(("127.0.0.1", 0), Store)
        self.store.files, self.store.default, self.store.asked, self.store.status = {}, None, [], None
        self.store.during = lambda: None
        threading.Thread(target=self.store.serve_forever, args=[0.01], daemon=True).start()
        self.addCleanup(self.store.server_close)
        self.addCleanup(self.store.shutdown)
        for old in DEPS.iterdir():
            shutil.rmtree(old)
        self.git("init", "--quiet")
        self.commit({self.manifest: "1\n", self.lock: "1\n"})
        self.git("config", "task.base", "HEAD")
        self.git("config", "task.base", self.git("rev-parse", "HEAD"))
        self.packages = tar({f"{self.folder}/a/package": "content"})

    def git(self, *arguments):
        user = ["-c", "user.name=test", "-c", "user.email=test@example.test"]
        return subprocess.run(["git", *user, *arguments], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, files):
        for path, content in files.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(content)

    def commit(self, files):
        self.write(files)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "test")

    def run_it(self, command, path=os.environ["PATH"]):
        environment = {**os.environ, "PATH": path, "TASK_STACK": self.stack, "TASK_DEPS_URL": f"http://127.0.0.1:{self.store.server_port}/"}
        return subprocess.run(["task-deps", command], cwd=self.repo, env=environment, capture_output=True, text=True)

    def passes(self, command):
        result = self.run_it(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.name for p in DEPS.iterdir()], [self.folder])
        return result.stderr

    def refuses(self, command, message, **options):
        before = self.state()
        result = self.run_it(command, **options)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertRegex(result.stderr, message)
        self.assertNotIn("{", result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
        self.assertEqual(self.state(), before, "a refused command changed the repo")
        self.assertFalse(list(DEPS.glob(".new*")))

    def state(self):
        files = {p: os.readlink(p) if p.is_symlink() else p.read_bytes() for p in self.repo.rglob("*") if ".git" not in p.parts and not p.is_dir()}
        return self.git("ls-files", "--stage"), files

    def approve(self, new="2\n", files=None):
        """The manifest has changed, and the store has its lock files and their packages."""
        self.commit({self.manifest: new})
        self.refuses("pull", "there are no lock files for these manifests")
        self.store.files[self.store.asked[-1]] = tar(files or {self.lock: new})

    def test_the_names_are_the_ones_of_the_example(self):
        example = next(e for e in json.loads(Path(__file__).with_name("archive-names.json").read_text()) if e["stack"] == self.stack)
        for files in example["base"], example["commit"]:
            self.git("rm", "-r", "--quiet", ".")
            self.commit(files)
        self.git("config", "task.base", self.git("rev-parse", "HEAD~1"))
        self.refuses("use", "there is no archive")
        self.refuses("pull", "there are no lock files")
        self.assertEqual(self.store.asked, [example["archive"], example["request"]])

    def test_use_unpacks_once(self):
        def setuid(entry):
            entry.mode = 0o4700
        self.store.default = tar({f"{self.folder}/a/package": "content", f"{self.folder}/run": setuid})
        self.passes("use")
        modes = {p.name: oct(p.stat().st_mode & 0o7777) for p in (DEPS / self.folder).iterdir()}
        self.assertEqual(modes, {".name": "0o644", "a": "0o755", "run": "0o755"})
        self.assertEqual(oct((DEPS / self.folder / "a/package").stat().st_mode & 0o7777), "0o644")
        self.assertIn("already", self.passes("use"))
        self.assertEqual(len(self.store.asked), 1)
        self.commit({self.lock: "2\n"})
        self.store.default = self.packages
        self.assertNotIn("already", self.passes("use"))
        self.assertFalse((DEPS / self.folder / "run").exists())

    def test_a_refused_archive_keeps_the_packages(self):
        self.store.default = self.packages
        self.passes("use")
        self.commit({self.lock: "2\n"})
        self.store.default, self.store.status = self.packages, 403
        self.refuses("use", "the store answered 403")
        self.store.default, self.store.status = None, None
        self.refuses("use", "there is no archive [0-9a-f]{64}.tar")
        self.assertTrue((DEPS / self.folder / "a/package").is_file())

    def test_use_refuses_lock_files_that_are_not_in_the_index(self):
        self.store.default = self.packages
        self.write({self.lock: "2\n"})
        self.refuses("use", "run 'git add' or 'git restore' first")
        (self.repo / self.lock).unlink()
        self.refuses("use", "run 'git add' or 'git restore' first")
        self.git("add", "--all")
        self.refuses("use", "Git has no lock file")
        (self.repo / self.lock).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / self.lock).symlink_to("x")
        self.git("add", "--all")
        self.refuses("use", "is a link")

    def test_archives_with_something_else(self):
        def kind(value):
            def change(entry):
                entry.type, entry.linkname = value, "/etc/passwd"
            return change
        for value in tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.FIFOTYPE:
            self.store.default = tar({f"{self.folder}/a": "content", f"{self.folder}/b": kind(value)})
            self.refuses("use", "something else than files")
        self.store.default = tar({self.folder: kind(tarfile.SYMTYPE)})
        self.refuses("use", "something else than files")
        self.store.default = tar({self.folder: "a file"})
        self.refuses("use", "has no directory")
        self.store.default = tar({"other/a": "content"})
        self.refuses("use", "has no directory")
        self.store.default = tar({"../" + JSON: "content"})
        self.refuses("use", "outside")
        for content in b"not an archive", gzip.compress(self.packages):
            self.store.default = content
            self.refuses("use", "ReadError")

    def test_git_that_fails_gives_no_name(self):
        self.store.default = self.packages
        with tempfile.TemporaryDirectory() as fake:
            for command in "ls-files", "status", "cat-file", "ls-tree":
                Path(fake, "git").write_text(f'#!/bin/sh\n/usr/bin/git "$@" || exit\n[ "$1" != {command} ] || {{ echo \'{JSON}\' >&2; exit 3; }}\n')
                Path(fake, "git").chmod(0o755)
                self.refuses("pull" if command == "ls-tree" else "use", f"git {command} failed", path=f"{fake}:{os.environ['PATH']}")
        self.assertEqual(self.store.asked, [])

    def test_no_message_holds_a_command_for_the_runner(self):
        self.store.default = self.packages
        bad = f"x\n{JSON}\n\x1b[2K/{Path(self.manifest).name}"
        self.write({bad: "1\n"})
        self.refuses("pull", "commit these files first")
        self.commit({})
        self.refuses("pull", "a character that no name can hold")

    def test_pull_gets_the_lock_files_and_the_packages(self):
        self.approve()
        self.store.default = self.packages
        self.passes("pull")
        self.assertEqual((self.repo / self.lock).read_text(), "2\n")
        self.assertEqual(self.git("status", "--porcelain"), f"M  {self.lock}")
        self.git("commit", "--quiet", "--message", "lock files")
        self.assertIn("already", self.passes("use"))

    def test_pull_changes_nothing_without_the_packages(self):
        self.approve()
        self.refuses("pull", "there is no archive")

    def test_pull_loses_no_lock_file(self):
        self.approve()
        self.store.default = self.packages
        self.write({self.lock: "mine\n"})
        self.refuses("pull", "commit or remove these lock files first")
        self.git("add", "--all")
        self.refuses("pull", "commit or remove these lock files first")
        self.git("rm", "--quiet", "--force", self.lock)
        self.git("commit", "--quiet", "--message", "no lock file")
        self.write({self.lock: "mine\n"})
        self.refuses("pull", "commit or remove these lock files first")
        (self.repo / ".git/info/exclude").write_text(self.lock)
        self.refuses("pull", "commit or remove these lock files first")

    def test_pull_loses_no_change_that_comes_during_the_download(self):
        self.approve()
        self.store.default = self.packages
        self.store.during = lambda: self.write({self.lock: "mine\n"}) if len(self.store.asked) == 3 else None
        self.assertRegex(self.run_it("pull").stderr, "commit or remove these lock files first")
        self.assertEqual(len(self.store.asked), 3)
        self.assertEqual((self.repo / self.lock).read_text(), "mine\n")

    def test_pull_goes_on_after_a_run_that_stopped(self):
        self.approve()
        self.store.default = self.packages
        with tempfile.TemporaryDirectory() as fake:
            Path(fake, "git").write_text('#!/bin/sh\n[ "$1" != update-index ] || exit 3\nexec /usr/bin/git "$@"\n')
            Path(fake, "git").chmod(0o755)
            self.assertRegex(self.run_it("pull", path=f"{fake}:{os.environ['PATH']}").stderr, "git update-index failed")
        self.assertEqual(self.git("status", "--porcelain"), f"M {self.lock}")
        self.passes("pull")
        self.assertEqual(self.git("status", "--porcelain"), f"M  {self.lock}")

    def test_pull_wants_a_commit_and_lock_files_only(self):
        self.write({self.manifest: "2\n"})
        self.refuses("pull", "commit these files first")
        self.git("add", "--all")
        self.refuses("pull", "commit these files first")
        directory = lambda entry: setattr(entry, "type", tarfile.DIRTYPE)
        for number, files in enumerate([{self.lock: "2\n", "other": "2\n"}, {"other": "2\n"}, {"other": directory}], start=3):
            self.approve(new=f"{number}\n", files=files)
            self.refuses("pull", "a file that is none")


class Directories:
    """The stacks with a lock file in each directory."""

    def test_the_name_of_a_directory_is_no_pattern(self):
        name = Path(self.lock).name
        self.commit({f"abc/{name}": "1\n", f"abc/{Path(self.manifest).name}": "1\n"})
        self.approve(files={self.lock: "2\n", f"abc/{name}": "1\n", f"a*/{name}": "2\n", f"café/{name}": "2\n"})
        self.store.default = self.packages
        self.commit({"abc/other": "1\n"})
        self.write({"abc/other": "2\n"})
        self.passes("pull")
        self.assertEqual(self.git("diff", "--cached", "--name-only", "-z").split("\0")[:-1], sorted([self.lock, f"a*/{name}", f"café/{name}"], key=str.encode))
        self.git("commit", "--quiet", "--message", "lock files")
        self.assertIn("already", self.passes("use"))
        self.write({f"café/{name}": "3\n"})
        self.refuses("use", "run 'git add' or 'git restore' first.*café")

    def test_new_lock_files_with_a_path_that_no_name_can_hold(self):
        self.approve(files={self.lock: "2\n", f"a\\b/{Path(self.lock).name}": "2\n"})
        self.store.default = self.packages
        self.refuses("pull", "a character that no name can hold")

    def test_a_lock_file_without_a_manifest(self):
        self.commit({f"old/{Path(self.lock).name}": "1\n"})
        self.approve()
        self.store.default = self.packages
        self.refuses("pull", "they have no manifest: old/")

    def test_no_message_holds_a_path_for_the_runner(self):
        self.commit({f"x\n{JSON}\n/{Path(self.lock).name}": "1\n"})
        self.refuses("use", "a character that no name can hold")


class Dotnet(Directories, TaskDeps, unittest.TestCase):
    stack, folder, manifest, lock = "dotnet", "nuget", "Shop/Shop.csproj", "Shop/packages.lock.json"


class Node(Directories, TaskDeps, unittest.TestCase):
    stack, folder, manifest, lock = "node", "npm", "package.json", "package-lock.json"


class Java(TaskDeps, unittest.TestCase):
    stack, folder, manifest, lock = "java", "m2", "pom.xml", ".mvn/checksums/checksums.sha256"


if __name__ == "__main__":
    unittest.main()
