"""The web UI in the session gate and the OpenCode server in the actors must be the same version.

The UI calls the API of its own version. Run: python3 -m unittest discover -s tests
"""
import pathlib
import re
import unittest

IMAGES = pathlib.Path(__file__).resolve().parents[1] / "images"
PIN = re.compile(r"ghcr\.io/anomalyco/opencode:\S+")


class OpenCodeVersion(unittest.TestCase):
    def test_every_image_takes_the_same_opencode(self):
        pins = {f.parent.name: PIN.findall(f.read_text()) for f in IMAGES.glob("*/Dockerfile")}
        pins = {name: found for name, found in pins.items() if found}
        self.assertLessEqual({"session-gate", "opencode-agent"}, set(pins))
        self.assertEqual(len({pin for found in pins.values() for pin in found}), 1, pins)


if __name__ == "__main__":
    unittest.main()
