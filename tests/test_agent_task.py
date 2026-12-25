"""The record of a task takes each image that the values of the stack take."""
import json
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]


class AgentTask(unittest.TestCase):
    def test_the_image_pattern_is_the_one_of_the_stack(self):
        crd = yaml.safe_load((ROOT / "charts/runtime/agent-task/templates/agent-task.yaml").read_text())
        record = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]["properties"]
        stack = json.loads((ROOT / "charts/stack/ai-agents/values.schema.json").read_text())
        self.assertEqual(record["image"]["pattern"], stack["$defs"]["image"]["pattern"])


if __name__ == "__main__":
    unittest.main()
