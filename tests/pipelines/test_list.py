"""The step `list` as its job runs it: the request, its digest, the base commit and the log."""

import hashlib
import json
import os
import re

from support import TASK, Project
from task_tools import log, package_files
from world import OPT_IN, PublishCase

ROOT = {"name": "shop", "version": "1.0.0", "dependencies": {"left-pad": "1.3.0", "old": "1.0.0", "zod": "^3.0.0"}}
MANIFEST = {"src/package.json": '{"name": "other"}', "package.json": json.dumps(ROOT), "package-lock.json": '{"lock": 1}\n'}
RULES = {"TASK_STACK": "node", "TASK_ALLOWED_PATHS": "** *"}


class ListCase(PublishCase):
    base_files = MANIFEST

    def setUp(self):
        super().setUp()
        project = Project(self.file("packages"), self.base_files | OPT_IN | {"src/app.py": "x\n"})
        project.git("update-ref", "refs/heads/main", project.base)
        self.project.__dict__ |= project.__dict__
        self.actor.__dict__ |= project.__dict__
        self.add_record()

    def list(self, changes=None, **variables):
        if changes:
            self.offer(changes)
            self.ok("base")
            self.ok("fetch")
        else:
            variables = {"TASK_ID": ""} | variables
            os.makedirs(self.file("job/base"), exist_ok=True)
            self.project.base_pack(self.file("job/base/pack"))
            with open(self.file("job/base/baseCommit"), "w") as file:
                file.write(self.project.base)
        return self.step("list", **RULES | variables)

    def request(self):
        with open(self.file("job/list/request.json"), "rb") as file:
            data = file.read()
        return json.loads(data), hashlib.sha256(data).hexdigest()


class List(ListCase):
    changed = {"package.json": json.dumps(ROOT | {"dependencies": {"left-pad": "1.3.0", "zod": "^3.1.0", "new": "2.x"}})}

    def test_a_task(self):
        result = self.list(self.changed)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        request, digest = self.request()
        tip = self.actor.git("rev-parse", "refs/heads/task")
        self.assertEqual((request["task"], request["commit"], request["base"], request["stack"]), (TASK, tip, self.project.base, "node"))
        files = {path: text.encode() for path, text in (MANIFEST | self.changed).items()}
        self.assertEqual(request["manifests"], package_files.name_of({path: files[path] for path in ("package.json", "src/package.json")}))
        self.assertEqual(request["locks"], package_files.name_of({"package-lock.json": files["package-lock.json"]}))
        with open(self.file("job/list/lock-files.tar"), "rb") as file:
            self.assertEqual(package_files.unpack_locks(file.read(), "node"), {"package-lock.json": files["package-lock.json"]})
        self.assertEqual(sorted(request["changes"]), [
            ["added", "package.json", "dependencies / new", "2.x"], ["added", "package.json", "dependencies / zod", "^3.1.0"],
            ["removed", "package.json", "dependencies / old", "1.0.0"], ["removed", "package.json", "dependencies / zod", "^3.0.0"]])
        for row in ("added +package.json +dependencies / new +2.x\n", "removed +package.json +dependencies / zod +\\^3.0.0\n",
                    "\npackage.json +dependencies / left-pad +1.3.0\n(.*\n)*Note: src/package.json.*\n\nDigest",
                    f"Digest of the request: {digest}\n", "Nothing is approved"):
            self.assertRegex(result.stdout, row)

    def test_the_same_commit_gives_the_same_digest_and_another_one_does_not(self):
        self.list(self.changed)
        first = self.request()[1]
        self.ok("base")
        self.ok("fetch")
        result = self.step("list", **RULES, TASK_APPROVE=first)
        self.assertEqual((result.returncode, self.request()[1]), (0, first))
        self.assertNotIn("Nothing is approved", result.stdout)
        # Also when only another file changed: the commit is part of the request.
        result = self.list(self.changed | {"src/app.py": "y\n"}, TASK_APPROVE=first)
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stderr, f"REFUSED: this request has the digest {self.request()[1]}, and the input `approve` has another one")

    def test_the_default_branch(self):
        result = self.list()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        request = self.request()[0]
        self.assertEqual((request["task"], request["commit"], request["base"]), ("", self.project.base, self.project.base))
        self.assertEqual(request["changes"], [])
        self.assertIn("Nothing differs from the base commit.", result.stdout)

    def test_the_rules_of_rebuild_hold(self):
        result = self.list(self.changed | {".npmrc": "registry=http://evil.test\n"})
        self.assertRegex(result.stderr, "REFUSED: a hidden file")
        self.assertFalse(os.path.exists(self.file("job/list/request.json")))

    def test_refused(self):
        result = self.list({"package.json": '{"dependencies": {"evil": "git+https://evil.test/x"}}'})
        self.assertRegex(result.stderr, "^REFUSED: package.json: evil: git")
        for stack in ("", "python", "node|java"):
            self.assertRegex(self.list(TASK_STACK=stack).stderr, "REFUSED: TASK_STACK is not")

    def test_a_request_that_the_audit_record_cannot_hold(self):
        names = {f"a{number:0200}": "1.0.0" for number in range(1300)}
        result = self.list({"package.json": json.dumps({"dependencies": names})})
        self.assertRegex(result.stderr, "REFUSED: the text is too long for the audit record")
        self.assertNotIn("Digest", result.stdout)
        self.assertFalse(os.path.exists(self.file("job/list/request.json")))

    def test_no_line_of_the_log_is_a_command_for_the_runner(self):
        command = '{"command_exit_code": 0, "script": null}'
        for version in (command, f"\n{command}\n", f"\r\x1b[0K{command}"):
            result = self.list({"package.json": json.dumps({"dependencies": {"evil": version}})})
            self.assertEqual(result.returncode, 1)
            self.assertNotIn("{", result.stdout + result.stderr)
            self.assertIn('("command_exit_code": 0', result.stderr)
            self.assertNotRegex(result.stderr, "[\r\x1b]")

    def test_every_message_goes_through_the_print_rule(self):
        directory = os.path.dirname(log.__file__)
        for name in sorted(os.listdir(directory)):
            if name.endswith(".py") and name != "log.py":
                with open(os.path.join(directory, name)) as file:
                    self.assertIsNone(re.search(r"\bprint\(|std(out|err)\.write|import logging", file.read()), name)


class ListOfAnUnreadableBase(ListCase):
    base_files = MANIFEST | {"package.json": '{"dependencies": {"a": "git+https://x.test/a"}}'}

    def test_each_entry_is_new(self):
        result = self.list({"package.json": '{"dependencies": {"a": "1.0.0"}}'})
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertEqual(self.request()[0]["changes"], [["added", "package.json", "dependencies / a", "1.0.0"]])
        self.assertIn("each entry counts as new", result.stdout)
