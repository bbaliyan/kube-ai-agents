"""Git plumbing on a bare repository that this program makes. Nothing is ever checked out."""

import base64
import os
import subprocess

from .errors import Refused
from .settings import COMMIT

TIMEOUT_SECONDS = 300


class Repo:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        # Only these variables reach git. A job has tokens in its environment, and hostile data reaches git.
        self.env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": self.path,
            "LC_ALL": "C",
            "GIT_DIR": self.path,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",  # Remote allows its own.
        }
        # An empty template: no hooks.
        self.run("init", "--quiet", "--bare", "--template=", self.path, failure="git init failed")
        for key, value in (("pack.threads", "1"), ("core.packedGitWindowSize", "32m"), ("core.packedGitLimit", "256m")):
            self.run("config", key, value, failure="git config failed")

    def run(self, *args, failure, stdin=subprocess.DEVNULL, data=None, stdout=subprocess.PIPE, env=None):
        """Returns stdout. What git writes to stderr can hold task data, so only `failure` is reported."""
        source = {"input": data} if data is not None else {"stdin": stdin}
        try:
            result = subprocess.run(
                ["git", *args], env=self.env | (env or {}), stdout=stdout, stderr=subprocess.DEVNULL,
                timeout=TIMEOUT_SECONDS, **source,
            )
        except subprocess.TimeoutExpired:
            raise Refused(f"{failure}: it took too long") from None
        if result.returncode != 0:
            raise Refused(failure)
        return result.stdout

    def import_pack(self, file, *options, failure):
        """Indexes the pack from the present position of `file` and returns the IDs of its objects."""
        name = self.run("index-pack", "--stdin", *options, stdin=file, failure=failure).split()[1].decode()
        with open(os.path.join(self.path, "objects", "pack", f"pack-{name}.idx"), "rb") as index:
            listing = self.run("show-index", stdin=index, failure=failure)
        return {line.split()[1].decode() for line in listing.splitlines()}

    def tree(self, commit):
        return self.run("rev-parse", "--verify", f"{commit}^{{tree}}", failure="the commit has no tree").decode().strip()

    def import_base(self, file, commit):
        """The base comes from GitLab as one commit without its history."""
        objects = self.import_pack(file, failure="the pack of the base commit is not valid")
        with open(os.path.join(self.path, "shallow"), "w") as shallow:
            shallow.write(commit + "\n")
        if self.describe([commit])[commit][0] != "commit":
            raise Refused("the pack of the base does not hold the base commit")
        return objects

    def remote_head(self, remote):
        """The head of the default branch. The token of the step base reads Git only, and not the API of GitLab."""
        lines = self.run("ls-remote", remote.url, "HEAD", env=remote.env(), failure="the default branch cannot be read from GitLab")
        # The pattern also finds a branch with this name.
        commits = [commit for commit, name in (line.split("\t") for line in lines.decode().splitlines()) if name == "HEAD"]
        if not commits or not COMMIT.fullmatch(commits[0]):
            raise Refused("the default branch has no valid commit")
        return commits[0]

    def fetch_commit(self, remote, commit):
        self.run(
            "fetch", "--quiet", "--depth=1", "--no-tags", remote.url, commit, env=remote.env(),
            failure="the base commit cannot be fetched from GitLab",
        )

    def fetch_published(self, remote, commit):
        """An earlier commit of a task. Its parent, the base, is here."""
        self.run(
            "fetch", "--quiet", "--no-tags", remote.url, commit, env=remote.env(),
            failure="the present commit of the branch cannot be fetched from GitLab",
        )

    def push(self, remote, commit, branch, expected):
        """Replaces `branch` only when it still is at `expected`. An empty ID means that the branch does not exist."""
        ref = f"refs/heads/{branch}"
        self.run(
            "push", "--quiet", f"--force-with-lease={ref}:{expected}", remote.url, f"{commit}:{ref}", env=remote.env(),
            failure="GitLab refused the push, or the branch changed in the meantime",
        )

    def describe(self, objects):
        """Maps each object ID to its type and size. A missing object has the type "missing"."""
        lines = self.run(
            "cat-file", "--batch-check", data="".join(f"{name}\n" for name in objects).encode(),
            failure="the objects cannot be read",
        ).decode().splitlines()
        found = (line.split() for line in lines)
        return {name: (kind, int(size[0]) if size else 0) for name, kind, *size in found}

    def export_commit(self, commit, base, file):
        """Writes the objects of `commit` that `base` does not have.

        --no-reuse-object: Git compresses each object again, so no compressed byte of the actor reaches `push`.
        """
        self.run(
            "pack-objects", "--quiet", "--revs", "--no-reuse-object", "--stdout", data=f"{commit}\n^{base}\n".encode(), stdout=file,
            failure="the new objects cannot be packed",
        )

    def export_base(self, commit, file):
        self.run(
            "pack-objects", "--quiet", "--revs", "--stdout", data=f"{commit}\n".encode(), stdout=file,
            failure="the base cannot be packed",
        )


class Remote:
    def __init__(self, url, token, ca_file):
        self.url, self.token, self.ca_file = url, token, ca_file

    def env(self):
        """The credential goes through the environment, so it is not on the command line."""
        basic = base64.b64encode(f"task-tools:{self.token}".encode()).decode()
        settings = {"http.extraHeader": f"Authorization: Basic {basic}", "http.followRedirects": "false"}
        env = {"GIT_ALLOW_PROTOCOL": self.url.partition(":")[0], "GIT_CONFIG_COUNT": str(len(settings))}
        for number, (key, value) in enumerate(settings.items()):
            env |= {f"GIT_CONFIG_KEY_{number}": key, f"GIT_CONFIG_VALUE_{number}": value}
        return env | ({"GIT_SSL_CAINFO": self.ca_file} if self.ca_file else {})
