"""Real Git repositories for the tests of the pipelines."""

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.environ.get("TASK_TOOLS", "/usr/local/lib/task-tools"))

ZERO = "0" * 40
TASK = "t0123456789ab"

GIT_ENV = {
    "PATH": os.environ["PATH"], "HOME": "/nonexistent", "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_AUTHOR_NAME": "Mallory", "GIT_AUTHOR_EMAIL": "ceo@example.test",
    "GIT_COMMITTER_NAME": "Mallory", "GIT_COMMITTER_EMAIL": "ceo@example.test",
}

BASE_FILES = {
    "README.md": "readme\n",
    "src/app.py": "print('hello')\n",
    "src/old.py": "old\n",
    "src/run.sh": ("#!/bin/sh\n", "100755"),
    "src/link": ("app.py", "120000"),
    "src/module": (ZERO[:-1] + "1", "160000"),
    ".gitlab-ci.yml": "build: {script: make}\n",
    ".gitattributes": "* text=auto\n",
    ".gitmodules": "[submodule \"m\"]\n\tpath = src/module\n\turl = https://git.example.test/m.git\n",
    "CODEOWNERS": "* @owners\n",
    "AGENTS.md": "rules\n",
    "src/AGENTS.md": "rules\n",
}


class Project:
    """Commits are made from a map of files with plumbing, so a test can write what `git add` refuses."""

    def __init__(self, path, files=None):
        self.path = path
        self.git("init", "--quiet", "--bare", "--initial-branch=main", path)
        self.files = dict(BASE_FILES if files is None else files)
        self.base = self.commit(self.files)

    def git(self, *args, data=None, env=None):
        if isinstance(data, str):
            data = data.encode()
        result = subprocess.run(
            ["git", *args], input=data, env=GIT_ENV | {"GIT_DIR": self.path} | (env or {}), capture_output=True, check=False,
        )
        if result.returncode:
            raise AssertionError(f"git {args}: {result.stderr.decode()}")
        return result.stdout.decode(errors="surrogateescape").strip()

    def blob(self, content):
        return self.git("hash-object", "-w", "--stdin", data=content)

    def tree(self, files):
        """`files` maps a path to its content or to (content, mode). The content of 160000 is a commit ID."""
        here, below = {}, {}
        for path, value in files.items():
            content, mode = value if isinstance(value, tuple) else (value, "100644")
            name, slash, rest = path.partition("/")
            if slash:
                below.setdefault(name, {})[rest] = value
            else:
                here[name] = (mode, "commit", content) if mode == "160000" else (mode, "blob", self.blob(content))
        here |= {name: ("040000", "tree", self.tree(inner)) for name, inner in below.items()}
        return self.raw_tree((mode, name, item) for name, (mode, _, item) in here.items())

    def raw_tree(self, entries):
        """Writes the bytes of a tree object as they are, with no check of Git."""
        def order(entry):
            return os.fsencode(entry[1]) + (b"/" if entry[0] == "040000" else b"")
        data = b"".join(
            mode.lstrip("0").encode() + b" " + os.fsencode(name) + b"\0" + bytes.fromhex(item)
            for mode, name, item in sorted(entries, key=order)
        )
        return self.git("hash-object", "-w", "-t", "tree", "--literally", "--stdin", data=data)

    def commit(self, files, *parents, message="work\n"):
        return self.commit_tree(self.tree(files), *parents, message=message)

    def commit_tree(self, tree, *parents, message="work\n"):
        return self.git("commit-tree", tree, *(word for parent in parents for word in ("-p", parent)), data=message)

    def change(self, changes, *parents):
        """A commit of the actor: the base with `changes`. None deletes a path."""
        files = {path: value for path, value in (self.files | changes).items() if value is not None}
        return self.commit(files, *(parents or (self.base,)))

    def bundle(self, tip, path, *exclude, ref="refs/heads/task"):
        self.git("update-ref", ref, tip)
        self.git("bundle", "create", "--quiet", path, ref, *(f"^{item}" for item in (exclude or (self.base,))))
        return path

    def base_pack(self, path):
        """What the step `base` hands over: the base commit with no history."""
        objects = self.git("rev-list", "--objects", "--no-walk", self.base)
        names = "".join(line.split()[0] + "\n" for line in objects.splitlines())
        pack = subprocess.run(
            ["git", "pack-objects", "--quiet", "--stdout"], input=names.encode(), check=True, capture_output=True,
            env=GIT_ENV | {"GIT_DIR": self.path},
        ).stdout
        with open(path, "wb") as file:
            file.write(pack)
        return path


class TestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = directory.name

    def file(self, name):
        return os.path.join(self.work, name)
