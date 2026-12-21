"""The keyed agent contract, rendered offline. It needs Helm and Python with PyYAML.

The values are the input of the parent chart. The input of the chart of one instance is never written by hand: each
test takes it from the Applications that the parent renders, as Argo CD does. The files are in tests/contract/.
negative.yaml holds the values that the charts must refuse, each with the path and the message of the error.
"""
import collections
import concurrent.futures
import copy
import json
import pathlib
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "contract"
PARENT = ROOT / "charts" / "stack" / "ai-agents"
CHILD_PATH = "charts/instance/agent"

SCHEMA_ERROR = re.compile(r"^- at '(?P<pointer>[^']*)': (?P<message>.*)$")
PROPERTY = re.compile(r"(?:missing|additional) propert(?:y|ies) (?P<names>'.*')")

Result = collections.namedtuple("Result", "parent children error")


def load(name):
    return yaml.safe_load((DATA / f"{name}.yaml").read_text())


def template(chart, release, values):
    """Helm merges the values files in order, so an overlay and a null behave as they do for a consumer."""
    with tempfile.TemporaryDirectory() as tmp:
        command = ["helm", "template", release, str(chart), "--namespace", "argocd"]
        for index, layer in enumerate(values):
            path = pathlib.Path(tmp) / f"{index}.yaml"
            # Block style with no sorting: the order of a map stays as the caller wrote it.
            path.write_text(yaml.safe_dump(layer, sort_keys=False))
            command += ["--values", str(path)]
        return subprocess.run(command, capture_output=True, text=True)


def documents(text):
    return {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(text) if d}


def render(*values):
    """Renders the parent, then the chart of each instance with the values of its Application."""
    parent = template(PARENT, "ai-agents", values)
    if parent.returncode:
        return Result(None, {}, parent.stderr)
    children = {}
    for (kind, name), doc in documents(parent.stdout).items():
        if kind == "Application" and doc["spec"]["source"]["path"] == CHILD_PATH:
            child = template(ROOT / CHILD_PATH, name, [doc["spec"]["source"]["helm"]["valuesObject"]])
            if child.returncode:
                return Result(parent.stdout, children, child.stderr)
            children[name] = child.stdout
    return Result(parent.stdout, children, None)


def dotted(pointer):
    path = ""
    for part in pointer.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        path += f"[{part}]" if part.isdigit() else f".{part}" if path else part
    return path


def plain(message):
    """Helm 4.2 and 4.3 differ in the quotes of a pattern and in the text of minItems."""
    message = re.sub(r"minItems: got \d+, want (\d+)", r"minimum \1 items", message)
    return message.replace("'", "")


def schema_errors(stderr):
    """Each error of the schema as (path, message). A missing or an extra property is also reported at its own path."""
    for line in stderr.splitlines():
        match = SCHEMA_ERROR.match(line.strip())
        if not match:
            continue
        path, message = dotted(match["pointer"]), match["message"]
        yield path, plain(message)
        named = PROPERTY.search(message)
        for name in re.findall(r"'([^']*)'", named["names"]) if named else []:
            yield f"{path}.{name}" if path else name, plain(message)


class Refused(unittest.TestCase):
    cases = load("negative")["cases"]

    def test_every_case_is_present(self):
        self.assertEqual(collections.Counter(c["layer"] for c in self.cases.values()), {"schema": 42, "render": 23})

    def test_cases(self):
        def run(case):
            return render(load(case.get("base", "mixed")), case["values"])

        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = pool.map(run, self.cases.values())
        for (name, case), result in zip(self.cases.items(), results):
            with self.subTest(name):
                self.assertIsNotNone(result.error, "the charts accepted the values")
                errors = list(schema_errors(result.error))
                if case["layer"] == "schema":
                    self.assertTrue(
                        any(path == case["path"] and plain(case["message"]) in message for path, message in errors),
                        result.error)
                else:
                    self.assertEqual(errors, [], "the schema refused the values before the rule")
                    path = re.compile(rf"(?<![\w.\-]){re.escape(case['path'])}(?![\w\-\[]|\.\w)")
                    self.assertTrue(
                        any(path.search(line) and case["message"] in line for line in result.error.splitlines()),
                        result.error)


class Accepted(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mixed = load("mixed")
        cls.base = cls.rendered(cls.mixed)

    @staticmethod
    def rendered(*values):
        result = render(*values)
        if result.error:
            raise AssertionError(result.error)
        return result

    def assert_untouched(self, result, names):
        before, after = documents(self.base.parent), documents(result.parent)
        for name in names:
            with self.subTest(name):
                self.assertEqual(after[("Application", name)], before[("Application", name)])
                self.assertEqual(result.children[name], self.base.children[name])

    def stack_agents(self, result):
        values = documents(result.parent)[("Application", "substrate")]["spec"]["source"]["helm"]["valuesObject"]
        return [agent["name"] for agent in values["agents"]]

    def test_examples(self):
        for name, instances in [("mixed", ["developer", "reviewer", "reviewer-docs"]), ("minimal", ["reviewer"]),
                                ("empty", [])]:
            with self.subTest(name):
                result = self.rendered(load(name))
                self.assertEqual(sorted(result.children), instances)
                self.assertEqual(self.stack_agents(result), instances)

    def test_order_of_the_values_changes_nothing(self):
        def reverse(value):
            if isinstance(value, dict):
                return {key: reverse(value[key]) for key in reversed(list(value))}
            return [reverse(item) for item in value] if isinstance(value, list) else value

        self.assertEqual(self.rendered(reverse(self.mixed)), self.base)

    def test_overlay_adds_one_instance_and_changes_one_field(self):
        result = self.rendered(self.mixed, load("second-reviewer"))
        self.assertEqual(self.stack_agents(result), ["developer", "reviewer", "reviewer-docs", "reviewer-infra"])
        self.assert_untouched(result, ["developer", "reviewer-docs"])
        self.assertNotEqual(result.children["reviewer"], self.base.children["reviewer"])

    def test_change_of_one_instance_leaves_the_others(self):
        result = self.rendered(self.mixed, {"agents": {"reviewer-docs": {"contextLength": 32000}}})
        self.assert_untouched(result, ["developer", "reviewer"])
        self.assertNotEqual(result.children["reviewer-docs"], self.base.children["reviewer-docs"])

    def test_deleted_instance_is_gone_and_leaves_the_others(self):
        values = copy.deepcopy(self.mixed)
        del values["agents"]["reviewer-docs"]
        result = self.rendered(values)
        self.assertEqual(self.stack_agents(result), ["developer", "reviewer"])
        self.assertNotIn(("Application", "reviewer-docs"), documents(result.parent))
        self.assertNotIn("reviewer-docs", json.dumps(list(documents(result.parent).values())))
        self.assert_untouched(result, ["developer", "reviewer"])

    def test_empty_map_in_a_later_layer_removes_nothing(self):
        self.assertEqual(self.rendered(self.mixed, {"agents": {}}), self.base)


if __name__ == "__main__":
    unittest.main()
