"""In a pod, kubectl finds the API server only while no flag changes its client configuration. --request-timeout does,
and kubectl then calls localhost:8080. So the time limit of a call is the one of its process."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "images/task-tools"))

from task_tools.cluster import Cluster, ClusterError


class Kubectl(unittest.TestCase):
    cluster = Cluster("demo-ns", "demo", "/token")

    def test_keeps_the_configuration_of_the_pod_and_has_a_time_limit(self):
        done = subprocess.CompletedProcess([], 0, b"out", b"")
        with mock.patch("subprocess.run", return_value=done) as run:
            self.cluster.kubectl("the call", "get", "configmap")
        self.assertEqual(run.call_args.args[0], ["kubectl", "--namespace=demo-ns", "get", "configmap"])
        self.assertEqual(run.call_args.kwargs["timeout"], 60)

    def test_a_call_that_takes_too_long_can_still_have_stored_the_object(self):
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("kubectl", 60)):
            with self.assertRaisesRegex(ClusterError, "the call: it took too long") as raised:
                self.cluster.kubectl("the call", "create")
        self.assertFalse(raised.exception.is_certain)


if __name__ == "__main__":
    unittest.main()
