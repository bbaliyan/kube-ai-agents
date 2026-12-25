"""The alert of pipelines/clean-up-alert.yaml, with promtool."""

import json
import pathlib
import subprocess
import tempfile
import unittest

import yaml

MANIFEST = pathlib.Path(__file__).parents[1] / "pipelines/clean-up-alert.yaml"
SERIES = 'kube_lease_renew_time{namespace="ai-agents-demo", lease="demo-task-clean-up"}'


class CleanUpAlert(unittest.TestCase):
    def firing(self, series, hours):
        """Whether the alert fires after `hours`, for a list of input series."""
        [rule] = [item for item in yaml.safe_load_all(MANIFEST.read_text()) if item["kind"] == "PrometheusRule"]
        alert = rule["spec"]["groups"][0]["rules"][0]
        test = {
            "rule_files": ["rules.yaml"], "evaluation_interval": "10m",
            "tests": [{
                "interval": "10m", "input_series": series,
                "alert_rule_test": [{"eval_time": f"{hours}h", "alertname": alert["alert"], "exp_alerts": []}]}],
        }
        with tempfile.TemporaryDirectory() as work:
            for name, content in (("rules.yaml", rule["spec"]), ("test.yaml", test)):
                pathlib.Path(work, name).write_text(json.dumps(content))
            subprocess.run(["promtool", "check", "rules", "rules.yaml"], cwd=work, check=True, capture_output=True)
            result = subprocess.run(["promtool", "test", "rules", "test.yaml"], cwd=work, check=False, capture_output=True, text=True)
        self.assertIn("SUCCESS" if result.returncode == 0 else "TaskCleanUpStopped", result.stdout + result.stderr)
        return result.returncode != 0

    def test_a_clean_up_that_runs(self):
        # Each hour has six samples with the time of the last run.
        self.assertFalse(self.firing([{"series": SERIES, "values": " ".join(f"{hour * 3600}x5" for hour in range(72))}], 60))

    def test_a_clean_up_that_stopped(self):
        stopped = [{"series": SERIES, "values": "0x500"}]
        self.assertFalse(self.firing(stopped, 24))
        self.assertTrue(self.firing(stopped, 26))

    def test_a_clean_up_that_never_ran(self):
        self.assertTrue(self.firing([], 2))
        other = SERIES.replace("demo-task", "other-task")
        self.assertTrue(self.firing([{"series": other, "values": "0x500"}], 2))


if __name__ == "__main__":
    unittest.main()
