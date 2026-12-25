"""The image task-agent has the OpenCode version of the image opencode-agent. Renovate updates only the second."""
import re
import unittest
from pathlib import Path

IMAGES = Path(__file__).parent.parent / "images"


def versions(image, pattern):
    return set(re.findall(pattern, (IMAGES / image / "Dockerfile").read_text()))


class TaskImage(unittest.TestCase):
    def test_same_opencode_version(self):
        task = versions("task-agent", r"opencode/releases/download/v([0-9.]+)/")
        session = versions("opencode-agent", r"anomalyco/opencode:([0-9.]+)@")
        self.assertEqual(len(session), 1)
        self.assertEqual(task, session)


if __name__ == "__main__":
    unittest.main()
