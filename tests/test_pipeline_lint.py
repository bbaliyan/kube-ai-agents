"""The rules of tests/pipelines/lint.py: each one must find its fault in a copy of the pipelines."""

import pathlib
import re
import shutil
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "tests/pipelines"))

import lint


class PipelineLint(unittest.TestCase):
    def problems(self, old=None, new=""):
        with tempfile.TemporaryDirectory() as directory:
            copy = pathlib.Path(directory, "pipelines")
            shutil.copytree(ROOT / "pipelines", copy)
            if old:
                template = copy / "task.gitlab-ci.yml"
                text, count = re.subn(old, new, template.read_text(), count=1, flags=re.MULTILINE)
                self.assertEqual(count, 1, old)
                template.write_text(text)
            # The empty schema accepts all. `make lint-pipelines` uses the one of GitLab.
            return "\n".join(lint.check(copy, {}))

    def test_the_pipelines_are_good(self):
        self.assertEqual(self.problems(), "")

    def test_a_resource_group_that_is_gone_or_shared_too_widely(self):
        for old, new in (
            (r"^  resource_group: start\n", ""), (r"^  resource_group: push-.*\n", ""),
            (r"^  resource_group: clean-up\n", ""), (r"^  resource_group: fill\n", ""),
            (r"^  resource_group: start$", "  resource_group: start-$CI_JOB_ID"),
        ):
            with self.subTest(old=old, new=new):
                self.assertIn("another resource group", self.problems(old, new))

    def test_every_input_needs_its_regex_or_its_options(self):
        header, _ = lint.load(ROOT / "pipelines/task.gitlab-ci.yml")
        for name in header["spec"]["inputs"]:
            with self.subTest(name=name):
                old = rf"(^    {name}:\n(?:      (?!regex|options).*\n)*)      (?:regex|options): .*\n"
                self.assertIn(f"input {name} takes any text", self.problems(old, r"\1"))

    def test_http_is_only_for_a_service(self):
        header, _ = lint.load(ROOT / "pipelines/task.gitlab-ci.yml")
        regex = re.compile(header["spec"]["inputs"]["gitlab-url"]["regex"])
        for address in ("https://gitlab.example.test/x", "http://a.b.svc", "http://a.b.svc.cluster.local:8080/x"):
            self.assertRegex(address, regex)
        for address in ("http://gitlab.example.test", "http://a.svc.example.test", "http://gitlab.example.test/x.svc", "http://a.svc@b"):
            self.assertNotRegex(address, regex)

    def test_the_other_rules(self):
        for old, new, message in (
            (r"regex: \^\[1-9\]\[0-9\]\*\$", "regex: ^[1-9][0-9]*", "matches a part"),
            (r"GIT_STRATEGY: none", "GIT_STRATEGY: clone", "checks the project out"),
            (r"access: none", "access: all", "can read its artifacts"),
            (r"script: \[task-tools push\]", "script: [task-tools push, id]", "more than one step"),
            (r"^  id_tokens: \*identity\n", "", "it needs an ID token"),
            (r"inputs.push-tag", "inputs.base-tag", "same runner tag"),
            (r"(^approve:(?:\n.*){3})inputs.start-tag", r"\1inputs.push-tag", "another runner than start"),
            (r"approve/task-tools.pyz resolve\]", "approve/task-tools.pyz fill]", "more than one step"),
            (r"(^fill:\n)", r"\1  id_tokens: *identity\n", "it must have none"),
            (r"access: developer", "access: all", "can read its artifacts"),
        ):
            with self.subTest(message=message):
                self.assertIn(message, self.problems(old, new))

    def test_start_forwards_path_rules_to_match_publisher(self):
        header, body = lint.load(ROOT / "pipelines/task.gitlab-ci.yml")
        start_vars = body["start"]["variables"]
        self.assertIn("TASK_ALLOWED_PATHS", start_vars, "start does not forward TASK_ALLOWED_PATHS")
        self.assertIn("TASK_PROTECTED_PATHS", start_vars, "start does not forward TASK_PROTECTED_PATHS")


if __name__ == "__main__":
    unittest.main()
