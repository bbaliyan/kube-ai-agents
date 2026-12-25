"""Every example, rendered offline through the parent and every chart of this repository below it, as Argo CD would.

To check your own values, give the files in the order that Helm merges them:

    python3 tests/test_examples.py my-values.yaml [my-overlay.yaml ...]

It needs Helm and Python with PyYAML, and no cluster. It does not render the charts of Agent Substrate.
"""
import pathlib
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_contract import documents

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
PARENT = "charts/stack/ai-agents"
# An overlay does not render on its own.
OVERLAYS = {"second-reviewer.yaml": "mixed.yaml"}
# The agent type task will call this chart (bbaliyan/cloud-hub#389). Remove the entry then.
WAITING = {"charts/services/access-proxy", "charts/runtime/agent-task", "charts/services/task-gate"}


def helm_template(chart, release, namespace, files):
    command = ["helm", "template", release, str(ROOT / chart), "--namespace", namespace]
    for file in files:
        command += ["--values", str(file)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(f"{chart} (release {release}):\n{result.stderr}")
    return result.stdout


def render_tree(*files):
    """Returns (chart, release) of every chart that was rendered. Raises on the first chart that fails."""
    parent = helm_template(PARENT, "ai-agents", "argocd", files)
    # An Application with this address is a chart of this checkout. The others belong to Agent Substrate.
    application = next(d for (kind, _), d in documents(parent).items() if kind == "Application")
    own_repo = application["spec"]["source"]["repoURL"]
    rendered = [(PARENT, "ai-agents")]
    pending = [parent]
    with tempfile.TemporaryDirectory() as tmp:
        while pending:
            for (kind, name), doc in documents(pending.pop()).items():
                if kind != "Application" or doc["spec"]["source"]["repoURL"] != own_repo:
                    continue
                source = doc["spec"]["source"]
                helm = source.get("helm", {})
                values = pathlib.Path(tmp) / "values.yaml"
                values.write_text(yaml.safe_dump(helm.get("valuesObject", {}), sort_keys=False))
                release = helm.get("releaseName", name)
                pending.append(helm_template(source["path"], release, doc["spec"]["destination"]["namespace"], [values]))
                rendered.append((source["path"], release))
    return rendered


class Examples(unittest.TestCase):
    def test_every_example_renders_every_chart_below_it(self):
        rendered = set()
        for example in sorted(EXAMPLES.glob("*.yaml")):
            with self.subTest(example.name):
                rendered |= {chart for chart, _ in render_tree(example)}
        charts = {chart.parent.relative_to(ROOT).as_posix() for chart in ROOT.glob("charts/**/Chart.yaml")}
        self.assertEqual(charts - rendered, WAITING, "no example reaches these charts")

    def test_every_overlay_renders_on_its_base(self):
        overlays = sorted(EXAMPLES.glob("overlays/*.yaml"))
        self.assertEqual([o.name for o in overlays], sorted(OVERLAYS), "give each overlay its base in OVERLAYS")
        for overlay in overlays:
            with self.subTest(overlay.name):
                render_tree(EXAMPLES / OVERLAYS[overlay.name], overlay)

    def test_a_failure_of_a_child_chart_is_reported(self):
        values = yaml.safe_load((EXAMPLES / "external-gitlab.yaml").read_text())
        values["agents"]["reviewer"]["egressTrustBundle"] = False
        with tempfile.TemporaryDirectory() as tmp:
            file = pathlib.Path(tmp) / "values.yaml"
            file.write_text(yaml.safe_dump(values, sort_keys=False))
            with self.assertRaisesRegex(AssertionError, "egressTrustBundle"):
                render_tree(file)


if __name__ == "__main__":
    if sys.argv[1:]:
        try:
            for chart, release in render_tree(*sys.argv[1:]):
                print(f"ok  {release}  {chart}")
        except AssertionError as error:
            sys.exit(str(error))
    else:
        unittest.main()
