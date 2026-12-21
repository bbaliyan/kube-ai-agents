"""A reviewer must export metrics for idle suspension to observe busy reviews."""

import unittest

import test_contract as contract


class BusySignalTest(unittest.TestCase):
    def test_busy_signal_requires_metrics(self):
        values = contract.load("minimal")
        agent = values["agents"]["reviewer"]
        agent["idleSuspend"] = {
            "enabled": True,
            "prometheusUrl": "http://prometheus.example.test:9090",
            "busySignal": True,
        }
        self.assertIn("agents.reviewer.idleSuspend.busySignal needs metricsCollector.enabled or metricsEndpoint",
                      contract.render(values).error or "")
        for source in ({"metricsCollector": {"enabled": True}},
                       {"metricsEndpoint": "http://collector.example.test:4318"}):
            with self.subTest(source=source):
                agent.update(source)
                self.assertIsNone(contract.render(values).error)
                agent.pop(next(iter(source)))
