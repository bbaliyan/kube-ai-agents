import os
import subprocess

from support import GIT_ENV, TASK
from world import PublishCase


class HostileRebuild(PublishCase):
    """push does not trust what rebuild hands over."""

    def hand_over(self, *commits, extra=()):
        self.prepare()
        names = list(extra)
        for commit in commits:
            names += [line.split()[0] for line in self.actor.git("rev-list", "--objects", commit, f"^{self.actor.base}").splitlines()]
        pack = subprocess.run(["git", "pack-objects", "--quiet", "--stdout"], input="".join(f"{n}\n" for n in names).encode(),
                              env=GIT_ENV | {"GIT_DIR": self.actor.path}, capture_output=True, check=True).stdout
        with open(self.file("job/rebuild/pack"), "wb") as file:
            file.write(pack)

    def forge(self, files, *parents, **changes):
        identity = {
            "GIT_AUTHOR_NAME": "Task agent", "GIT_AUTHOR_EMAIL": "task-agent@noreply.invalid", "GIT_AUTHOR_DATE": "1700000000 +0000",
            "GIT_COMMITTER_NAME": "Task agent", "GIT_COMMITTER_EMAIL": "task-agent@noreply.invalid",
            "GIT_COMMITTER_DATE": "1700000000 +0000",
        } | changes.pop("env", {})
        tree = changes.pop("tree", None) or self.actor.tree(self.actor.files | files)
        words = [word for parent in parents or (self.actor.base,) for word in ("-p", parent)]
        return self.actor.git("commit-tree", tree, *words, data=changes.get("message", f"Task {TASK}\n"), env=identity)

    def test_the_forged_commit_is_good_by_default(self):
        self.hand_over(self.forge({"src/app.py": "x\n"}))
        self.ok("push")

    def test_another_commit(self):
        good = {"src/app.py": "x\n"}
        parent = self.forge({"src/app.py": "parent\n"})
        for label, message, commits in (
            ("another parent", "one commit", [self.forge(good, parent)]),
            ("two parents", "one commit", [self.forge(good, self.actor.base, parent)]),
            ("the base twice", "another parent", [self.duplicate_parent(good)]),
            ("two commits", "one commit", [parent, self.forge(good)]),
            ("author", "author", [self.forge(good, env={"GIT_AUTHOR_NAME": "CEO"})]),
            ("message", "message", [self.forge(good, message=f"Task {TASK}\n\nCo-authored-by: x <x@example.test>\n")]),
            ("ci file", "hidden file", [self.forge({".gitlab-ci.yml": "evil\n"})]),
            ("symlink", "a new entry", [self.forge({"src/evil": ("/etc", "120000")})]),
            ("outside", "outside", [self.forge({"Makefile": "x\n"})]),
        ):
            with self.subTest(label=label):
                self.hand_over(*commits)
                self.refused("push", message)
                self.assertIsNone(self.branch())

    def test_the_lock_file_of_maven_is_read_again(self):
        self.hand_over(self.forge({".mvn/checksums/checksums.sha256": "evil\n"}))
        self.refused("push", "not a SHA-256 and a path", TASK_ALLOWED_PATHS="** *")
        self.hand_over(self.forge({".mvn/maven.config": "evil\n"}))
        self.refused("push", "hidden file", TASK_ALLOWED_PATHS="** *")

    def duplicate_parent(self, files):
        text = self.actor.git("cat-file", "commit", self.forge(files))
        parent = f"parent {self.actor.base}\n"
        return self.actor.git("hash-object", "-w", "-t", "commit", "--literally", "--stdin", data=text.replace(parent, parent * 2) + "\n")

    def test_no_pack(self):
        self.prepare()
        for data in (b"", b"PACK garbage"):
            with open(self.file("job/rebuild/pack"), "wb") as file:
                file.write(data)
            self.refused("push", "not valid")

    def test_a_small_pack_with_a_huge_tree(self):
        """One blob on ten million paths."""
        item, mode = self.actor.blob("x" * 90_000), "100644"
        for _ in range(7):
            item, mode = self.actor.raw_tree([(mode, f"d{number}", item) for number in range(10)]), "040000"
        self.hand_over(self.forge({}, tree=self.actor.raw_tree([("040000", "src", item)])))
        self.assertLess(os.path.getsize(self.file("job/rebuild/pack")), 4000)
        self.refused("push", "more than 1000 files")
        self.assertIsNone(self.branch())

    def test_the_total_size_counts_each_path(self):
        self.hand_over(self.forge({f"src/{number}": "x" * 1000 for number in range(5)}))
        self.refused("push", "too large together", TASK_MAX_TOTAL_BYTES="4999")
        self.ok("push", TASK_MAX_TOTAL_BYTES="5000")

    def test_a_change_that_the_rules_do_not_see(self):
        """Other permission bits of a protected file, and an empty directory of the base that is gone."""
        def entries(treeish):
            lines = (line.split(maxsplit=3) for line in self.actor.git("ls-tree", treeish).splitlines())
            return [(mode, name, item) for mode, _, item, name in lines]

        root = [("100664" if name == "CODEOWNERS" else mode, name, item) for mode, name, item in entries(self.forge({"src/app.py": "x\n"}))]
        self.hand_over(self.forge({}, tree=self.actor.raw_tree(root)))
        self.refused("push", "changes more than its files")
        self.assertIsNone(self.branch())

    def test_a_large_object_that_no_file_uses(self):
        """300 MiB of zeros in a pack of 300 kB."""
        commit, big = self.forge({"src/app.py": "x\n"}), self.actor.blob(bytes(300 << 20))
        self.hand_over(commit, extra=[big])
        self.refused("push", "an object that is too large")
        self.assertIsNone(self.branch())

    def test_the_step_limits_itself(self):
        self.hand_over(self.forge({"src/app.py": "x\n"}))
        self.assertNotEqual(self.step("push", TASK_MEMORY_BYTES=str(20 << 20)).returncode, 0)
        self.assertIsNone(self.branch())

    def test_a_large_file(self):
        self.hand_over(self.forge({"src/big": "x" * 5000}))
        self.refused("push", "too large", TASK_MAX_BLOB_BYTES="4000")
