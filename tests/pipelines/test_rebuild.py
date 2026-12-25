"""The step `rebuild` against bundles of a hostile actor, made with real Git."""

import os
import subprocess
import sys

from support import GIT_ENV, TASK, TestCase, ZERO, Project

from task_tools import changes, rebuild
from task_tools.errors import Refused

MAX_BYTES, MAX_OBJECTS = 4 << 20, 500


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
            "src/app.py": "print('new')\n", "src/new file.py": "new\n", "src/old.py": None,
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
        # Git writes the usual mode when it writes the tree again.
        self.publish(project.change({"src/app.py": "old\n", "src/other.py": "new\n"}), project)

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

    def test_a_merge_commit_gives_one_commit_with_one_parent(self):
        left = self.project.change({"docs/left.md": "l\n"})
        right = self.project.change({"docs/right.md": "r\n"})
        commit = self.publish(self.project.change({"docs/left.md": "l\n", "docs/right.md": "r\n"}, left, right))
        self.assertEqual(self.project.git("rev-list", "--parents", "-n1", commit).split()[1:], [self.project.base])


class RefusedChanges(RebuildCase):
    def test_protected_files(self):
        hidden, protected = "a hidden file or directory changed", "a protected file changed"
        for path, message in {
            ".gitlab-ci.yml": hidden, "src/.gitlab-ci.yml": hidden, ".GITLAB-CI.YML": hidden, "src/x.gitlab-ci.yml": protected,
            ".gitattributes": hidden, "src/.gitattributes": hidden, "src/.GitAttributes": hidden, "src/.gitignore": hidden,
            ".github/workflows/ci.yml": hidden, "src/.claude/settings.json": hidden, "src/.cursor/rules/a.md": hidden,
            "src/.vscode/tasks.json": hidden,
            "CODEOWNERS": protected, "docs/CODEOWNERS": protected, "docs/codeowners": protected,
            "AGENTS.md": protected, "src/a/AGENTS.md": protected, "src/a/Agents.MD": protected, "src/CLAUDE.md": protected,
            "src/GEMINI.md": protected, "src/opencode.json": protected, "src/skills/x/SKILL.md": protected,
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

    def test_paths_outside_the_list(self):
        for path in ("README.md", "Makefile", "srcx/a.py", "SRC/a.py", "lib/src/a.py", "src"):
            with self.subTest(path=path):
                files = {path: "x\n"} | ({name: None for name in self.project.files if name.startswith("src/")} if path == "src" else {})
                self.refused_change(files, "outside the allowed list|not a regular file")

    def test_names_that_look_like_other_names(self):
        for name in (
            "a\nb", "a\tb", "a\x1b[31mb", "a\x7fb", "CODEOWNERS\u200b", "\u200b.gitattributes", "CODEOWNERS.", "CODEOWNERS ",
            "AGENTS.md::$DATA", "a\\b", "C\u041eDEOWNERS", "\uff21GENTS.md", "\udcff", "\u202egnp.exe", "GIT~1x", "-rf", " a",
        ):
            with self.subTest(name=ascii(name)):
                self.refused_change({f"src/{name}": "x\n"}, "a character that is not allowed|pack of the bundle is not valid")

    def test_trees_that_git_never_writes(self):
        blob, git = self.project.blob("x\n"), self.project.git
        inner = self.project.raw_tree([("100644", "config", blob)])
        for label, entries in {
            ".git": [("040000", ".git", inner)], ".GIT": [("040000", ".GIT", inner)], "git~1": [("040000", "git~1", inner)],
            "..": [("040000", "..", inner)], ".": [("040000", ".", inner)], "slash": [("100644", "a/b", blob)],
            "twice": [("100644", "a", blob), ("100644", "a", blob)], "empty": [("100644", "", blob)],
            "mode": [("100666", "a", blob)], "null": [("100644", "a", ZERO)],
        }.items():
            with self.subTest(label=label):
                source = self.project.raw_tree(entries)
                tree = self.project.raw_tree([("040000", "src", source)])
                git("update-ref", "refs/heads/task", self.project.base)
                self.assert_raw_refused(tree)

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

    def assert_raw_refused(self, tree):
        """`git bundle` can refuse such a tree on its own, so the pack is made by hand."""
        tip = self.project.commit_tree(tree, self.project.base)
        names, stack = [tip], [tree]
        while stack:
            item = stack.pop()
            if item == ZERO:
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
        with self.assertRaises(Refused):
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
        try:
            self.publish(self.project.change({"src/.secret-name": "x\n", "Makefile": "x\n"}))
        except Refused as refusal:
            self.assertNotIn("secret-name", str(refusal))
            self.assertIn("1 of 2 changes", str(refusal))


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
        for bad in (b"", b"<html>", data[:40], data[:-30], data.replace(b"# v2", b"# v3"), data[:-1] + b"x"):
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
        with open(self.file("job/base/commit"), "w") as file:
            file.write(self.project.base + "\n")
        os.replace(bundle, self.file("job/fetch/bundle"))
        return subprocess.run(["task-tools", "rebuild"], cwd=self.file("job"), text=True, capture_output=True, check=False,
                              env=os.environ | {"TASK_ID": TASK} | variables)

    def test_the_step_runs_with_the_default_limits(self):
        result = self.run_step(self.project.bundle(self.project.change({"src/app.py": "new\n"}), self.file("bundle")))
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertGreater(os.path.getsize(self.file("job/rebuild/pack")), 100)


class Isolation(TestCase):
    def isolated(self, code):
        return subprocess.run(
            [sys.executable, "-c", f"from task_tools.isolation import drop_network; drop_network()\n{code}"], text=True,
            capture_output=True, env=os.environ | {"PYTHONPATH": sys.path[0], "GIT_CONFIG_GLOBAL": "/dev/null"}, check=False)

    def test_no_process_gets_a_socket(self):
        for code in (
            "import socket; socket.create_connection(('127.0.0.1', 9))",
            "import socket; socket.socket(socket.AF_UNIX)",
            "import socket; socket.getaddrinfo('example.test', 443)",
            "import subprocess, sys; sys.exit(subprocess.run([sys.executable, '-c', 'import socket; socket.socket()']).returncode)",
            "import subprocess, sys; sys.exit(subprocess.run(['git', 'ls-remote', 'https://192.0.2.1/x.git']).returncode)",
        ):
            with self.subTest(code=code):
                self.assertNotEqual(self.isolated(code).returncode, 0)

    def test_io_uring_and_ptrace_are_refused(self):
        code = (
            "import ctypes, os\nlibc = ctypes.CDLL(None, use_errno=True)\n"
            "for number in (425, 438, {'x86_64': 101, 'aarch64': 117}[os.uname().machine]):\n"
            "    assert libc.syscall(number, 0, 0, 0, 0) == -1 and ctypes.get_errno() == 1, number\n")
        result = self.isolated(code)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_git_gets_no_token_of_the_job(self):
        from task_tools.git import Repo
        os.environ["CI_JOB_TOKEN"] = "secret"
        self.addCleanup(os.environ.pop, "CI_JOB_TOKEN")
        self.assertNotIn("CI_JOB_TOKEN", Repo(self.file("repo")).env)
