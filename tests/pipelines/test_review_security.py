import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

import support
from task_tools import review, review_security


def security_request():
    """A fresh, digest-bound synthetic request covering all five controls."""
    request = json.loads((Path(__file__).parent / "review/request.json").read_text())
    request["role"] = "security"
    snapshot = request["snapshot"]
    names = ("authorisation", "least_privilege", "isolation", "dependency_approval", "configuration")
    controls = {
        name: dict(rule=f"SEC-{i}", evidence=i, result="pass", test=100 + i, test_result="pass")
        for i, name in enumerate(names, 1)
    }
    controls["authorisation"]["owner"] = "approved"
    controls["dependency_approval"].update(requested_record=17, approved_record=17)
    snapshot["rules"] = ["SCAN-1"] + [check["rule"] for check in controls.values()]
    snapshot["assessment"] = {
        "role": "security",
        "scanner": {"rule": "SCAN-1", "evidence": 50, "result": "pass"},
        "components": {
            "src/order.py": {
                "kinds": ["permissions", "isolation", "dependency", "configuration"],
                "controls": controls,
            },
        },
    }
    request["identity"]["input_digest"] = review.digest(snapshot)
    return request


def security_answer(snapshot, binding):
    components = snapshot["assessment"]["components"]
    return {
        "binding": binding,
        "coverage": [change["path"] for change in snapshot["changes"]],
        "findings": [
            dict(control=name, rule=check["rule"], evidence=check["evidence"], test=check["test"], decision="supported")
            for component in components.values() for name, check in component["controls"].items()
        ],
    }


class Security(unittest.TestCase):
    def setUp(self):
        self.request = security_request()
        self.snapshot = self.request["snapshot"]
        self.assessment = self.snapshot["assessment"]
        self.components = self.assessment["components"]
        self.component = self.components["src/order.py"]
        self.controls = self.component["controls"]
        self.answer = security_answer(self.snapshot, "bound")

    def validate(self):
        return review_security.validate(self.snapshot, self.request["classification"])

    def normalized(self, findings):
        changed = {change["path"]: set(change["lines"]) for change in self.snapshot["changes"]}
        return review.findings(self.answer | {"findings": findings}, "bound", changed, self.snapshot["rules"])

    def test_compliant_and_human_decision(self):
        review.scope(self.snapshot, self.request["identity"])
        self.assertEqual(self.validate(), [])
        self.answer["findings"].reverse()
        items = self.normalized(review_security.assess(self.snapshot, self.answer))
        self.assertEqual(len(items), 5)
        self.assertEqual({item["severity"] for item in items}, {"low"})
        self.answer["findings"][0]["decision"] = "human"
        items = self.normalized(review_security.assess(self.snapshot, self.answer))
        held, = [item for item in items if item["severity"] == "high"]
        self.assertEqual(held["rule"], "SEC-5")
        self.assertIn("evidence 5", held["reason"])
        self.assertIn("test 105", held["reason"])

    def assert_held(self, rule, reason):
        held, = self.normalized(self.validate())
        self.assertEqual((held["severity"], held["rule"]), ("high", rule))
        self.assertIn(reason, held["reason"])
        with self.assertRaises(ValueError):
            review_security.assess(self.snapshot, self.answer)

    def test_permission_needs_owner(self):
        self.controls["authorisation"]["owner"] = "required"
        self.assert_held("SEC-1", "owner")

    def test_inconsistent_package_record(self):
        self.controls["dependency_approval"]["requested_record"] = 18
        self.assert_held("SEC-4", "record")

    def test_failed_scanner_cannot_be_overridden(self):
        self.assessment["scanner"]["result"] = "fail"
        self.assert_held("SCAN-1", "evidence 50")

    def test_failed_control_and_test(self):
        self.controls["configuration"]["result"] = "fail"
        self.controls["isolation"]["test_result"] = "fail"
        self.assertEqual({item["rule"] for item in self.normalized(self.validate())}, {"SEC-3", "SEC-5"})

    def test_missing_isolation_evidence_even_with_a_failure(self):
        self.assessment["scanner"]["result"] = "fail"
        del self.controls["isolation"]["evidence"]
        with self.assertRaises(ValueError):
            self.validate()

    def test_dispatch_only_on_complete_clean_evidence(self):
        cluster = Mock()
        policy = dict(projectId=101, policyRevision=self.request["identity"]["policy_revision"],
                      routes={"restricted": {"location": "local", "model": "example-local-v1"}})
        cluster.instance_config.return_value = {
            "policy": json.dumps(policy), "template": "review-template", "egress-policy.yaml": "model only",
        }

        def respond(cluster, name, uid, payload, expiry):
            prompt = json.loads(payload)
            return security_answer(prompt["snapshot"], prompt["binding"])

        def run():
            self.request["identity"]["input_digest"] = review.digest(self.snapshot)
            return review.run(self.request, cluster, require_assessment=True)["status"]

        with patch.object(review, "dispatch", side_effect=respond) as dispatch:
            self.assessment["scanner"]["result"] = "fail"
            self.assertEqual(run(), "hold")
            self.assessment["scanner"]["result"] = "pass"
            isolation = self.controls.pop("isolation")
            self.assertEqual(run(), "incomplete")
            self.controls["isolation"] = isolation
            test = isolation.pop("test")
            self.assertEqual(run(), "incomplete")
            cluster.create_actor.assert_not_called()
            dispatch.assert_not_called()
            isolation["test"] = test
            self.assertEqual(run(), "pass")
            dispatch.assert_called_once()

    def test_strict_evidence_and_scope(self):
        for obj, key, value in (
            (self.assessment, "role", "other"), (self.assessment, "scanner", None),
            (self.assessment["scanner"], "result", "unknown"), (self.assessment, "extra", "text"),
            (self.component, "kinds", []), (self.component, "kinds", ["unknown"]),
            (self.component, "kinds", self.component["kinds"] * 2),
            (self.controls["authorisation"], "owner", True),
            (self.controls["dependency_approval"], "approved_record", None),
            (self.controls["isolation"], "rule", "unknown"), (self.controls["isolation"], "test", False),
            (self.controls["isolation"], "test", 101), (self.controls["isolation"], "test_result", 1),
            (self.controls["isolation"], "evidence", 50), (self.controls["isolation"], "test", 0),
            (self.controls["isolation"], "notes", "text"), (self.controls, "other", {}),
        ):
            with self.subTest(key=key, value=value):
                original = obj.copy()
                obj[key] = value
                with self.assertRaises(ValueError):
                    self.validate()
                obj.clear()
                obj.update(original)
        for name in list(self.controls):
            check = self.controls.pop(name)
            with self.assertRaises(ValueError):
                self.validate()
            self.controls[name] = check

    def test_each_changed_component_needs_its_own_evidence(self):
        self.snapshot["changes"].append(dict(path="src/second.py", lines=[], text="mode change"))
        with self.assertRaises(ValueError):
            self.validate()
        check = dict(rule="SEC-1", evidence=6, result="pass", test=106, test_result="pass")
        self.components["src/second.py"] = dict(kinds=["access"], controls={"authorisation": check})
        self.assertEqual(self.validate(), [])
        self.answer["coverage"].append("src/second.py")
        with self.assertRaises(ValueError):
            review_security.assess(self.snapshot, self.answer)
        self.answer = security_answer(self.snapshot, "bound")
        self.assertEqual(len(self.normalized(review_security.assess(self.snapshot, self.answer))), 6)

    def test_no_ungrounded_or_partial_conclusions(self):
        items = self.answer["findings"]
        for change in ({"status": "pass"}, {"findings": items[1:]}, {"findings": items + items[:1]},
                       {"findings": None}, {"coverage": []}, {"binding": None}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                review_security.assess(self.snapshot, self.answer | change)
        for change in ({"control": "isolation"}, {"evidence": True}, {"evidence": 6}, {"rule": "SEC-2"},
                       {"test": 102}, {"decision": "waive"}, {"severity": "low"}, {"reason": "text"}):
            answer = deepcopy(self.answer)
            answer["findings"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                review_security.assess(self.snapshot, answer)

    def test_only_trusted_templates_reach_the_report(self):
        marker = "synthetic-private-value"
        self.snapshot["changes"][0]["text"] = marker
        self.snapshot["context"][0]["text"] = marker
        self.answer["findings"][0]["decision"] = "human"
        self.assertNotIn(marker, json.dumps(self.normalized(review_security.assess(self.snapshot, self.answer))))
        self.answer["findings"][0]["action"] = marker
        with self.assertRaises(ValueError) as error:
            review_security.assess(self.snapshot, self.answer)
        self.assertNotIn(marker, str(error.exception))
