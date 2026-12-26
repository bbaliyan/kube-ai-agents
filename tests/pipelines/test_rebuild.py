"""The step `rebuild` against bundles of a hostile actor, made with real Git."""

import os
import subprocess
import sys

from support import GIT_ENV, TASK, ZERO, Project, TestCase
from task_tools import changes, rebuild
from task_tools.errors import Refused

MAX_BYTES, MAX_OBJECTS = 4 << 20, 500
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class RebuildCase(TestCase):
    def setUp(self):
        super().setUp()
        self.project = Project(self.file("project"))
        self.rules = changes.Rules(protected="src/generated/**", max_blob_bytes=100_000)

    def rebuild(self, bundle, project=None):
        project = project or self.project
        return rebuild.rebuild(
            project.base_pack(self.file("base")), project.base, bundle, TASK, self.file("out"), self.rules, MAX_BYTES, MAX_OBJECTS,
        )

    def publish(self, tip, project=None):
        """Rebuilds the bundle of `tip` and imports the result into a copy of the project, as the server would."""
        project = project or self.project
        self.rebuild(project.bundle(tip, self.file("bundle")), project)
        with open(self.file("out"), "rb") as pack:
            subprocess.run(["git", "index-pack", "--stdin", "--strict"], stdin=pack, env=GIT_ENV | {"GIT_DIR": project.path},
                           check=True, capture_output=True)
        with open(self.newest_index(project), "rb") as index:
            shown = project.git("show-index", data=index.read())
        self.exported = {line.split()[1] for line in shown.splitlines()}
        [commit] = [item for item in self.exported if project.git("cat-file", "-t", item) == "commit"]
        return commit

    def newest_index(self, project):
        directory = os.path.join(project.path, "objects", "pack")
        return max((os.path.join(directory, name) for name in os.listdir(directory) if name.endswith(".idx")), key=os.path.getmtime)

    def refused(self, tip, message, project=None):
        with self.assertRaisesRegex(Refused, message):
            self.publish(tip, project)

    def refused_change(self, files, message):
        self.refused(self.project.change(files), message)


class Accepted(RebuildCase):
    def test_adds_changes_and_deletes_files(self):
        tip = self.project.change({
            "src/app.py": "print('new')\n", "src/new-file.py": "new\n", "src/old.py": None,
            "src/run.sh": ("#!/bin/sh\nexit\n", "100755"), "docs/a/b.md": "doc\n",
        })
        commit = self.publish(tip)
        git = self.project.git
        self.assertEqual(git("rev-parse", f"{commit}^{{tree}}"), git("rev-parse", f"{tip}^{{tree}}"))
        self.assertEqual(git("rev-list", "--parents", "-n1", commit).split(), [commit, self.project.base])

    def test_a_base_with_protected_files_is_accepted_when_they_do_not_change(self):
        commit = self.publish(self.project.change({"src/app.py": "new\n"}))
        for path in (".gitlab-ci.yml", "CODEOWNERS", ".gitattributes", ".gitmodules", "AGENTS.md", "src/link", "src/module"):
            self.assertEqual(
                self.project.git("rev-parse", f"{commit}:{path}"), self.project.git("rev-parse", f"{self.project.base}:{path}"))

    def test_a_base_with_a_tree_that_git_would_not_write_is_accepted(self):
        project = Project(self.file("legacy"), {"src/app.py": ("old\n", "100664"), "src/other.py": "x\n"})
        # The Git of the actor writes the usual mode when it writes the tree again. That is no change of the actor.
        commit = self.publish(project.change({"src/app.py": "old\n", "src/other.py": "new\n"}), project)
        raw = self.raw(project, project.git("rev-parse", f"{commit}:src"))
        self.assertIn(b"100664 app.py\0", raw)
        self.assertIn(b"100644 other.py\0", raw)

    def raw(self, project, tree):
        return subprocess.run(["git", "cat-file", "tree", tree], env=GIT_ENV | {"GIT_DIR": project.path}, capture_output=True,
                              check=True).stdout

    def test_an_empty_directory_of_the_base_stays(self):
        project = Project(self.file("empty"), {"src/app.py": "x\n"})
        source = project.raw_tree([("100644", "app.py", project.blob("x\n")), ("040000", "empty", EMPTY_TREE)])
        project.raw_tree([])
        project.base = project.commit_tree(project.raw_tree([("040000", "src", source), ("040000", "void", EMPTY_TREE)]))
        commit = self.publish(project.change({"src/app.py": "new\n"}), project)
        self.assertEqual(project.git("rev-parse", f"{commit}:void", f"{commit}:src/empty").split(), [EMPTY_TREE] * 2)
        # A file can still go there.
        self.assertIn("src/empty/a", project.git("ls-tree", "-r", "--name-only", self.publish(project.change({"src/empty/a": "a\n"}), project)))

    def test_a_directory_can_become_a_file(self):
        project = Project(self.file("dirs"), {"src/a/b.py": "b\n", "src/c": "c\n"})
        commit = self.publish(project.change({"src/a/b.py": None, "src/a": "a\n", "src/c": None, "src/c/d": "d\n"}), project)
        self.assertEqual(project.git("ls-tree", "-r", "--name-only", commit).split(), ["src/a", "src/c/d"])

    def test_the_history_and_the_authors_of_the_actor_stay_behind(self):
        secret = self.project.change({".gitlab-ci.yml": "evil: {script: evil}\n", "src/app.py": "1\n"})
        tip = self.project.change({"src/app.py": "2\n"}, secret)
        commit = self.publish(tip)
        shown = self.project.git("cat-file", "commit", commit)
        self.assertNotIn("Mallory", shown)
        self.assertNotIn("ceo@", shown)
        self.assertIn(f"author {rebuild.AUTHOR_NAME} <{rebuild.AUTHOR_EMAIL}>", shown)
        self.assertTrue(shown.endswith(f"\n\nTask {TASK}"))
        self.assertNotIn(secret, self.exported)
        self.assertNotIn(tip, self.exported)
        self.assertNotIn(self.project.git("rev-parse", f"{secret}:.gitlab-ci.yml"), self.exported)
        # The commit, two trees and one blob, and nothing else.
        self.assertEqual(len(self.exported), 4)

    def test_the_compressed_data_of_the_actor_stays_behind(self):
        """Git reuses compressed objects by default. With no compression in the bundle, its text would show in the result."""
        self.project.git("config", "core.compression", "0")
        self.project.git("config", "pack.compression", "0")
        text = b"a line of the actor\n" * 50
        path = self.project.bundle(self.project.change({"src/app.py": text}), self.file("bundle"))
        with open(path, "rb") as file:
            self.assertIn(text, file.read())
        self.rebuild(path)
        with open(self.file("out"), "rb") as file:
            self.assertNotIn(text, file.read())

    def test_a_merge_commit_gives_one_commit_with_one_parent(self):
        left = self.project.change({"docs/left.md": "l\n"})
        right = self.project.change({"docs/right.md": "r\n"})
        commit = self.publish(self.project.change({"docs/left.md": "l\n", "docs/right.md": "r\n"}, left, right))
        self.assertEqual(self.project.git("rev-list", "--parents", "-n1", commit).split()[1:], [self.project.base])


class RefusedChanges(RebuildCase):
    def test_protected_files(self):
        hidden, protected = "a hidden file or directory changed", "a protected file changed"
        for path, message in {
            ".gitlab-ci.yml": hidden, "src/.gitlab-ci.yml": hidden, "docs/.GITLAB-CI.YML": hidden, "src/x.gitlab-ci.yml": protected,
            ".gitattributes": hidden, "src/.gitattributes": hidden, "src/.GitAttributes": hidden, "src/.gitignore": hidden,
            ".github/workflows/ci.yml": hidden, "src/.claude/settings.json": hidden, "src/.cursor/rules/a.md": hidden,
            "src/.vscode/tasks.json": hidden,
            "CODEOWNERS": protected, "docs/CODEOWNERS": protected, "docs/codeowners": protected,
            "AGENTS.md": protected, "src/a/AGENTS.md": protected, "src/a/Agents.MD": protected, "src/CLAUDE.md": protected,
            "src/GEMINI.md": protected, "src/opencode.json": protected, "src/skills/x/SKILL.md": protected,
            "src/AGENT.md": protected, "docs/context.md": protected, "docs/CONVENTIONS.md": protected, "src/QWEN.md": protected,
            "src/CRUSH.md": protected, "src/WARP.md": protected, "src/replit.md": protected,
            "src/generated/a.py": protected, "src/GENERATED/a.py": protected,
        }.items():
            with self.subTest(path=path):
                self.refused_change({path: "x\n"}, message)

    def test_deleting_a_protected_file(self):
        self.refused_change({".gitlab-ci.yml": None}, "hidden")
        self.refused_change({"src/AGENTS.md": None}, "protected")

    def test_gitmodules(self):
        self.refused_change({".gitmodules": "[submodule \"m\"]\n\tpath = x\n\turl = https://evil.example.test/m\n"}, "hidden")

    def test_modes_and_types(self):
        for files, message in (
            ({"src/evil": ("/etc/passwd", "120000")}, "a new entry"),
            ({"src/app.py": ("/etc/passwd", "120000")}, "the mode or the type"),
            ({"src/link": ("/etc/passwd", "120000")}, "the mode or the type"),
            ({"src/link": "a file now\n"}, "the mode or the type"),
            ({"src/link": None}, "not a regular file"),
            ({"src/new.sh": ("#!/bin/sh\n", "100755")}, "a new entry"),
            ({"src/app.py": ("print('hello')\n", "100755")}, "the mode or the type"),
            ({"src/run.sh": "#!/bin/sh\n"}, "the mode or the type"),
            ({"src/sub": ("1" * 40, "160000")}, "a new entry"),
            ({"src/module": ("2" * 40, "160000")}, "the mode or the type"),
            ({"src/module": None}, "not a regular file"),
        ):
            with self.subTest(files=files):
                self.refused_change(files, message)

    def test_a_directory_in_place_of_an_entry_that_must_stay(self):
        for path, message in (
            ("src/module", "not a regular file"), ("src/link", "not a regular file"), ("src/AGENTS.md", "protected"),
        ):
            with self.subTest(path=path):
                self.refused_change({path: None, f"{path}/a.py": "x\n"}, message)

    def test_a_file_in_place_of_a_directory_with_an_empty_one(self):
        """Git shows no change for `.github` here, because it is empty."""
        project = self.project
        empty = project.raw_tree([])
        inner = project.raw_tree([("100644", "x.py", project.blob("x\n")), ("040000", ".github", empty)])
        source = project.raw_tree([("040000", "a", inner)])
        project.base = project.commit_tree(project.raw_tree([("040000", "src", source)]))
        self.refused(project.commit({"src/a": "x\n"}, project.base), "a directory that still holds an entry")

    def test_paths_outside_the_list(self):
        for path in ("README.md", "Makefile", "srcx/a.py", "SRC/a.py", "lib/src/a.py", "src"):
            with self.subTest(path=path):
                files = {path: "x\n"} | ({name: None for name in self.project.files if name.startswith("src/")} if path == "src" else {})
                self.refused_change(files, "outside the allowed list|not a regular file|upper and lower case")

    def test_names_that_look_like_other_names(self):
        for name in (
            "a\nb", "a\tb", "a\x1b[31mb", "a\x7fb", "CODEOWNERS\u200b", "\u200b.gitattributes", "CODEOWNERS.", "CODEOWNERS ",
            "AGENTS.md::$DATA", "a\\b", "C\u041eDEOWNERS", "\uff21GENTS.md", "\udcff", "\u202egnp.exe", "GIT~1x", "-rf", " a", "a b", "$x", "a&b", "a!", "%a", "a#b", "a=b", "a,b", "(a)", "[a]", "{a}", "a'b", "a;b", "a*",
            "nul", "CON", "Aux.py", "com1.txt", "LPT9.tar.gz", "a" * 256,
        ):
            with self.subTest(name=ascii(name)):
                self.refused_change({f"src/{name}": "x\n"}, "a character that is not allowed|pack of the bundle is not valid")
        self.publish(self.project.change({"src/console.py": "x\n", "src/a+b_c@d-1.py": "x\n", "src/" + "a" * 255: "x\n"}))

    def raw_change(self, entries):
        """The tree of the base with more raw entries in src/."""
        git, base = self.project.git, self.project.base
        def listed(path):
            lines = git("ls-tree", f"{base}{path}").splitlines()
            return [(line.split()[0], line.split("\t")[1], line.split()[2]) for line in lines]
        source = self.project.raw_tree(listed(":src") + entries)
        return self.project.raw_tree([entry for entry in listed("") if entry[1] != "src"] + [("040000", "src", source)])

    def test_trees_that_git_never_writes(self):
        blob = self.project.blob("x\n")
        inner = self.project.raw_tree([("100644", "config", blob)])
        invalid = "pack of the bundle is not valid"
        for label, message, entries in (
            (".git", invalid, [("040000", ".git", inner)]), (".GIT", invalid, [("040000", ".GIT", inner)]),
            ("git~1", invalid, [("040000", "git~1", inner)]), ("..", invalid, [("040000", "..", inner)]),
            (".", invalid, [("040000", ".", inner)]), ("slash", invalid, [("100644", "a/b", blob)]),
            ("twice", invalid, [("100644", "a", blob), ("100644", "a", blob)]), ("null", invalid, [("100644", "a", ZERO)]),
            ("mode", "a new entry is not a regular file", [("100666", "a", blob)]),
            ("empty tree", "an empty directory changed", [("040000", "a", EMPTY_TREE)]),
            ("hidden empty tree", "an empty directory changed", [("040000", ".github", EMPTY_TREE)]),
        ):
            with self.subTest(label=label):
                self.project.raw_tree([])
                self.assert_raw_refused(self.raw_change(entries), message)

    def test_a_directory_that_becomes_empty(self):
        self.project.raw_tree([])
        entries = [("040000", "src", EMPTY_TREE), ("100644", "README.md", self.project.blob("readme\n"))]
        self.assert_raw_refused(self.project.raw_tree(entries), "an empty directory changed")

    def test_paths_that_differ_only_in_case(self):
        project = Project(self.file("case"), {"src/Foo.py": "x\n", "src/Dir/a": "x\n", "src/\u017fun": "x\n"})
        for files in ({"src/foo.py": "y\n"}, {"src/dir/b": "y\n"}, {"src/sun": "y\n"}, {"src/n": "1\n", "src/N": "2\n"},
                      {"src/Foo.py": None, "src/foo.py": "x\n"}):
            with self.subTest(files=ascii(files)):
                self.refused(project.change(files), "upper and lower case", project)
        self.publish(project.change({"src/Foo.py": "y\n"}), project)

    def test_a_long_path(self):
        self.refused_change({"src/" + "/".join(["d" * 200] * 6): "x\n"}, "too long")

    def test_an_entry_with_missing_or_wrong_content(self):
        base_tree = self.project.git("rev-parse", f"{self.project.base}^{{tree}}")
        for label, item in (("missing", self.project.blob("not in the pack\n")), ("a tree", base_tree)):
            with self.subTest(label=label):
                source = self.project.raw_tree([("100644", "a.py", item)])
                tree = self.project.raw_tree([("040000", "src", source)])
                tip = self.project.commit_tree(tree, self.project.base)
                self.write_bundle(tip, [tip, tree, source])
                with self.assertRaisesRegex(Refused, "pack of the bundle is not valid"):
                    self.rebuild(self.file("bundle"))

    def assert_raw_refused(self, tree, message):
        """`git bundle` can refuse such a tree on its own, so the pack is made by hand."""
        tip = self.project.commit_tree(tree, self.project.base)
        names, stack = [tip], [tree]
        while stack:
            item = stack.pop()
            known = subprocess.run(["git", "cat-file", "-e", item], env=GIT_ENV | {"GIT_DIR": self.project.path}, check=False)
            if known.returncode:
                continue
            names.append(item)
            if self.project.git("cat-file", "-t", item) == "tree":
                raw = subprocess.run(["git", "cat-file", "tree", item], env=GIT_ENV | {"GIT_DIR": self.project.path},
                                     capture_output=True, check=True).stdout
                while raw:
                    _, _, raw = raw.partition(b"\0")
                    stack.append(raw[:20].hex())
                    raw = raw[20:]
        self.write_bundle(tip, names)
        with self.assertRaisesRegex(Refused, message):
            self.rebuild(self.file("bundle"))

    def write_bundle(self, tip, names, header=None):
        pack = subprocess.run(
            ["git", "pack-objects", "--quiet", "--stdout"], input="\n".join(dict.fromkeys(names)).encode() + b"\n", check=True,
            capture_output=True, env=GIT_ENV | {"GIT_DIR": self.project.path}).stdout
        with open(self.file("bundle"), "wb") as file:
            file.write(header or f"# v2 git bundle\n-{self.project.base} work\n{tip} refs/heads/task\n\n".encode())
            file.write(pack)

    def test_no_change(self):
        self.refused(self.project.commit(self.project.files, self.project.base), "nothing changed")

    def test_the_log_holds_no_path(self):
        with self.assertRaises(Refused) as caught:
            self.publish(self.project.change({"src/.secret-name": "x\n", "Makefile": "x\n"}))
        self.assertNotIn("secret-name", str(caught.exception))
        self.assertIn("1 of 2 changes", str(caught.exception))


class LockFileOfMaven(RebuildCase):
    """The one hidden path that an agent can change."""
    path, good = ".mvn/checksums/checksums.sha256", f"{'a' * 64}  org/a/1/a-1.jar\n"

    def setUp(self):
        super().setUp()
        self.rules = changes.Rules(allowed="** *", max_blob_bytes=100_000)

    def test_accepted(self):
        commit = self.publish(self.project.change({self.path: self.good, "pom.xml": "<project/>"}))
        self.assertEqual(self.project.git("cat-file", "blob", f"{commit}:{self.path}") + "\n", self.good)

    def test_it_must_be_a_plain_file_of_checksums(self):
        for content in ("x", "", self.good + "-Dmaven.ext.class.path=evil.jar\n", self.good * 2, self.good.replace("org/", "../"), self.good.upper()):
            with self.subTest(content=content[:80]):
                self.refused_change({self.path: content}, "not a SHA-256 and a path")
        self.refused_change({self.path: (self.good, "100755")}, "without the executable bit")
        self.refused_change({self.path: ("../../x", "120000")}, "not a regular file")
        base = Project(self.file("other"), {self.path: self.good, "pom.xml": "x"})
        self.refused(base.change({self.path: None}), "lock file of Maven is not a regular file", base)

    def test_no_other_hidden_path(self):
        for path in (".mvn/maven.config", ".mvn/extensions.xml", ".mvn/jvm.config", ".mvn/checksums/other.sha256", "a/" + self.path,
                     ".mvn/checksums/checksums.sha256/x", ".MVN/checksums/checksums.sha256", ".mvn/checksums/checksums.sha512"):
            with self.subTest(path=path):
                self.refused_change({path: self.good}, "a hidden file")

    def test_the_lists_of_paths_hold(self):
        self.rules = changes.Rules(protected=".mvn/**", allowed="** *")
        self.refused_change({self.path: self.good}, "a protected file")
        self.rules = changes.Rules()
        self.refused_change({self.path: self.good}, "outside the allowed list")


class RefusedBundles(RebuildCase):
    def test_a_second_ref(self):
        tip = self.project.change({"src/app.py": "new\n"})
        self.project.git("update-ref", "refs/heads/other", tip)
        self.project.git("update-ref", "refs/heads/task", tip)
        self.project.git("bundle", "create", "--quiet", self.file("bundle"), "refs/heads/task", "refs/heads/other", f"^{self.project.base}")
        with self.assertRaisesRegex(Refused, "one ref"):
            self.rebuild(self.file("bundle"))

    def test_another_ref_name(self):
        tip = self.project.change({"src/app.py": "new\n"})
        for ref in ("refs/heads/main", "refs/heads/task/$(id)", "refs/heads/--upload-pack=id", "refs/tags/task", "refs/heads/task2"):
            with self.subTest(ref=ref), self.assertRaisesRegex(Refused, "one ref"):
                self.rebuild(self.project.bundle(tip, self.file("bundle"), ref=ref))
            self.project.git("update-ref", "-d", ref)

    def test_no_prerequisite(self):
        self.project.git("update-ref", "refs/heads/task", self.project.change({"src/app.py": "new\n"}))
        self.project.git("bundle", "create", "--quiet", self.file("bundle"), "refs/heads/task")
        with self.assertRaisesRegex(Refused, "one prerequisite"):
            self.rebuild(self.file("bundle"))

    def test_another_prerequisite(self):
        between = self.project.change({".gitlab-ci.yml": "evil\n"})
        tip = self.project.change({".gitlab-ci.yml": "evil\n", "src/app.py": "new\n"}, between)
        with self.assertRaisesRegex(Refused, "is not the base commit"):
            self.rebuild(self.project.bundle(tip, self.file("bundle"), between))

    def test_a_pack_with_missing_objects(self):
        between = self.project.change({".gitlab-ci.yml": "evil\n"})
        tip = self.project.change({".gitlab-ci.yml": "evil\n", "src/app.py": "new\n"}, between)
        path = self.project.bundle(tip, self.file("bundle"), between)
        with open(path, "rb") as file:
            data = file.read()
        with open(path, "wb") as file:
            file.write(data.replace(between.encode(), self.project.base.encode(), 1))
        with self.assertRaisesRegex(Refused, "pack of the bundle is not valid"):
            self.rebuild(path)

    def test_a_tip_that_is_not_in_the_bundle(self):
        tip = self.project.change({"src/app.py": "new\n"})
        path = self.project.bundle(tip, self.file("bundle"))
        with open(path, "rb") as file:
            data = file.read()
        for other in (self.project.base, "1" * 40, self.project.git("rev-parse", f"{tip}^{{tree}}")):
            with self.subTest(other=other), open(path, "wb") as file:
                file.write(data.replace(tip.encode(), other.encode(), 1))
                file.flush()
                with self.assertRaisesRegex(Refused, "not a commit of the bundle"):
                    self.rebuild(path)

    def test_no_bundle_at_all(self):
        path = self.project.bundle(self.project.change({"src/app.py": "new\n"}), self.file("bundle"))
        with open(path, "rb") as file:
            data = file.read()
        for bad in (b"", b"<html>", data[:40], data[:-30], data.replace(b"# v2", b"# v3"), data[:-1] + bytes([data[-1] ^ 1])):
            with self.subTest(size=len(bad)), open(path, "wb") as file:
                file.write(bad)
                file.flush()
                with self.assertRaises(Refused):
                    self.rebuild(path)


class Limits(RebuildCase):
    def test_a_large_file(self):
        self.refused_change({"src/big": "x" * 100_001}, "an object that is too large")

    def test_a_large_file_in_an_older_commit(self):
        older = self.project.change({"src/big": "x" * 100_001})
        self.refused(self.project.change({"src/app.py": "new\n"}, older), "an object that is too large")

    def test_a_large_file_of_the_base_does_not_count(self):
        content = "".join(f"line {number}\n" for number in range(20_000))
        project = Project(self.file("large"), {"src/big.txt": content})
        # The new content is a delta of the old one, so --fix-thin adds the large file to the pack.
        self.publish(project.change({"src/big.txt": content[:90_000]}), project)

    def test_a_copy_of_a_large_file_of_the_base(self):
        content = os.urandom(100_001)
        project = Project(self.file("copy"), {"assets/big": content, "src/app.py": "x\n"})
        self.refused(project.change({"src/copy": content}), "a changed file is too large", project)

    def test_a_large_bundle(self):
        path = self.project.bundle(self.project.change({"src/app.py": "new\n"}), self.file("bundle"))
        with open(path, "ab") as file:
            file.write(os.urandom(MAX_BYTES))
        with self.assertRaisesRegex(Refused, "the bundle is too large"):
            self.rebuild(path)

    def test_many_objects(self):
        self.refused_change({f"src/{number}": f"{number}\n" for number in range(MAX_OBJECTS)}, "too many objects")

    def test_a_small_bundle_with_a_huge_tree(self):
        """One blob on ten million paths. The bundle has about 2 kB."""
        item, mode = self.project.blob("x" * 90_000), "100644"
        for _ in range(7):
            item, mode = self.project.raw_tree([(mode, f"d{number}", item) for number in range(10)]), "040000"
        tip = self.project.commit_tree(self.project.raw_tree([("040000", "src", item)]), self.project.base)
        path = self.project.bundle(tip, self.file("bundle"))
        self.assertLess(os.path.getsize(path), 4000)
        with self.assertRaisesRegex(Refused, "more than 1000 files changed"):
            self.rebuild(path)

    def test_the_sum_of_the_sizes_counts_each_path(self):
        self.rules.max_total_bytes = 1_000_000
        files = {f"src/{number}": "x" * 90_000 for number in range(12)}
        self.refused_change(files, "too large together")
        self.publish(self.project.change(dict(list(files.items())[:11])))

    def test_the_limits_of_a_process(self):
        prefix = "from task_tools.isolation import limit_resources as l; l(60, 300 << 20, 1 << 20)\n"
        for code, error in (("bytearray(400 << 20)", "MemoryError"), ("open('big', 'wb').write(b'x' * (2 << 20))", "File too large")):
            result = subprocess.run([sys.executable, "-c", prefix + code], env=os.environ | {"PYTHONPATH": sys.path[0]}, check=False,
                                    timeout=20, cwd=self.work, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)

    def test_a_full_disk(self):
        """/full is a file system of 1 MiB."""
        path = self.project.bundle(self.project.change({"src/app.py": os.urandom(700_000), "src/b.py": os.urandom(700_000)}), self.file("bundle"))
        result = self.run_step(path, TMPDIR="/full")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stderr, "^(REFUSED|FAILED): ")
        self.assertFalse(os.path.exists(self.file("job/rebuild/pack")))

    def test_a_small_file_that_unpacks_to_a_large_one_ends_at_the_memory_limit(self):
        path = self.project.bundle(self.project.change({"src/bomb": b"\0" * (400 << 20)}), self.file("bundle"))
        self.assertLess(os.path.getsize(path), 1 << 20)
        result = self.run_step(path, TASK_MEMORY_BYTES=str(200 << 20))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertRegex(result.stderr, "REFUSED: .*(not valid|too large)")

    def test_the_cpu_limit(self):
        code = "from task_tools.isolation import limit_resources as l; l(1, 1 << 30, 1 << 20)\nwhile True: pass"
        result = subprocess.run([sys.executable, "-c", code], env=os.environ | {"PYTHONPATH": sys.path[0]}, check=False, timeout=20)
        self.assertLess(result.returncode, 0)

    def run_step(self, bundle, **variables):
        """The step as the job runs it."""
        for name in ("base", "fetch"):
            os.makedirs(self.file(f"job/{name}"), exist_ok=True)
        self.project.base_pack(self.file("job/base/pack"))
        with open(self.file("job/base/baseCommit"), "w") as file:
            file.write(self.project.base + "\n")
        os.replace(bundle, self.file("job/fetch/bundle"))
        return subprocess.run(["task-tools", "rebuild"], cwd=self.file("job"), text=True, capture_output=True, check=False,
                              env=os.environ | {"TASK_ID": TASK} | variables)

    def test_the_step_runs_with_the_default_limits(self):
        result = self.run_step(self.project.bundle(self.project.change({"src/app.py": "new\n"}), self.file("bundle")))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertGreater(os.path.getsize(self.file("job/rebuild/pack")), 100)
