import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

import support
from task_tools import review, review_privacy


def privacy_request(**flow_changes):
    """Build a digest-bound synthetic privacy request, optionally changing one observation."""
    request = json.loads((Path(__file__).parent / "review/request.json").read_text())
    request["role"] = "privacy"
    snapshot = request["snapshot"]
    snapshot["intent"] = "Record only a redacted diagnostic event."
    snapshot["changes"][0]["text"] = "@@ -1 +1 @@\n-emit(field)\n+emit(redact(field))\n"
    snapshot["context"][0]["text"] = "assert event() == '[removed]'"
    snapshot["rules"] = ["PRIVACY-1", "PRIVACY-2", "PRIVACY-INVENTORY"]
    tags = dict(data_class="personal", source="request", purpose="diagnostics", access="service",
                sharing="internal", destination="telemetry")
    rule = tags | dict(max_days=7, require_redaction=True)
    flow = tags | dict(path=snapshot["changes"][0]["path"], rule="PRIVACY-1", necessary=True,
                       redacted=True, retention_days=7, deletion=True)
    prompt = dict(source="repository", data_class="confidential_code", purpose="review", destination="model_prompt",
                  sharing="internal", access="reviewer")
    policy = {"PRIVACY-1": rule, "PRIVACY-2": prompt | dict(max_days=0, require_redaction=True)}
    transfer = flow | prompt | dict(rule="PRIVACY-2", retention_days=0)
    snapshot["assessment"] = dict(role="privacy", policy=policy, flows=[flow | flow_changes, transfer])
    request["identity"]["input_digest"] = review.digest(snapshot)
    return request


def privacy_answer(snapshot, binding):
    return {
        "binding": binding,
        "coverage": [change["path"] for change in snapshot["changes"]],
        "findings": [dict(flow=index, decision="clear") for index in range(1, len(snapshot["assessment"]["flows"]) + 1)]
                    + [dict(inventory="complete")],
    }


class Privacy(unittest.TestCase):
    def setUp(self):
        self.request = privacy_request()
        self.snapshot = self.request["snapshot"]
        self.assessment = self.snapshot["assessment"]
        self.policy = self.assessment["policy"]["PRIVACY-1"]
        self.flow = self.assessment["flows"][0]
        self.answer = privacy_answer(self.snapshot, "bound")

    def validate(self):
        return review_privacy.validate(self.snapshot, self.request["classification"])

    def normalized(self, findings):
        changed = {change["path"]: set(change["lines"]) for change in self.snapshot["changes"]}
        return review.findings(self.answer | {"findings": findings}, "bound", changed, self.snapshot["rules"])

    def test_safe_redaction_and_restricted_route(self):
        self.assertEqual(review.digest(self.snapshot), self.request["identity"]["input_digest"])
        self.assertEqual(self.validate(), [])
        self.assertEqual(review_privacy.assess(self.snapshot, self.answer), [])
        for classification in ("public", "internal", "unknown", None):
            with self.assertRaises(ValueError):
                review_privacy.validate(self.snapshot, classification)

    def test_preflight_stops_before_actor_creation(self):
        cluster = Mock()
        policy = dict(projectId=101, policyRevision="4" * 40,
                      routes={"restricted": dict(model="example-cloud", location="cloud")})
        cluster.instance_config.return_value = {"policy": json.dumps(policy)}
        with patch.object(review, "dispatch") as dispatch:
            result = review.run(self.request, cluster, require_assessment=True)
            self.assertEqual(result["status"], "incomplete")
            policy["routes"]["restricted"]["location"] = "local"
            cluster.instance_config.return_value["policy"] = json.dumps(policy)
            for request, status in ((privacy_request(destination="support_export"), "hold"),
                                    (privacy_request(purpose="unknown"), "hold"),
                                    (privacy_request(deletion=None), "incomplete")):
                result = review.run(request, cluster, require_assessment=True)
                self.assertEqual(result["status"], status)
            cluster.create_actor.assert_not_called()
            dispatch.assert_not_called()

    def test_policy_holds_cannot_be_cleared(self):
        for change, reason in (
                (dict(necessary=False), "Collection"), (dict(retention_days=None), "Expiry"),
                (dict(retention_days=8), "Expiry"), (dict(deletion=False), "Deletion"),
                (dict(destination="support_export"), "destination"), (dict(access="public"), "Access"),
                (dict(sharing="external"), "Sharing"), (dict(purpose="analytics"), "purpose"),
                (dict(redacted=False), "redaction"), (dict(source="database"), "source"),
                (dict(data_class="customer_material"), "data class")):
            with self.subTest(change=change):
                snapshot = privacy_request(**change)["snapshot"]
                findings = review_privacy.validate(snapshot, "restricted")
                self.assertEqual(findings, review_privacy.assess(snapshot, self.answer))
                item, = self.normalized(findings)
                self.assertEqual((item["rule"], item["severity"]), ("PRIVACY-1", "high"))
                self.assertIn(reason, item["reason"])
                self.assertTrue(item["action"])

    def test_confidential_material_and_onward_copies(self):
        self.flow.update(source="repository", redacted=False)
        self.policy.update(source="repository")
        for kind in ("confidential_code", "business_data", "internal_identifier", "customer_material"):
            self.flow["data_class"] = self.policy["data_class"] = kind
            for destination in ("telemetry", "trace", "log", "fixture", "model_prompt", "review_output",
                                "third_party", "build_artifact", "support_export"):
                self.flow["destination"] = destination
                item, = self.normalized(self.validate())
                self.assertIn(f"{kind} from repository to {destination}", item["reason"])
                if destination == "telemetry":
                    self.assertIn("redaction", item["reason"])

    def test_unknown_requires_owner(self):
        for key in ("purpose", "destination"):
            snapshot = privacy_request(**{key: "unknown"})["snapshot"]
            item, = review_privacy.validate(snapshot, "restricted")
            self.assertIn("data owner", item["action"])
        self.answer["findings"][0]["decision"] = "owner"
        item, = self.normalized(review_privacy.assess(self.snapshot, self.answer))
        self.assertIn("data owner", item["action"])

    def test_missing_or_untrusted_evidence_is_incomplete(self):
        for obj in (self.assessment, self.policy, self.flow):
            for key in list(obj):
                value = obj.pop(key)
                with self.assertRaises(ValueError):
                    self.validate()
                obj[key] = value
            obj["extra"] = "synthetic-private-value"
            with self.assertRaises(ValueError):
                self.validate()
            del obj["extra"]
        for obj, key, value in (
                (self.assessment, "role", "code"), (self.assessment, "flows", []),
                (self.assessment, "flows", [self.flow] * 33), (self.assessment, "policy", []),
                (self.policy, "destination", "unknown"), (self.policy, "max_days", -1),
                (self.policy, "require_redaction", 1), (self.flow, "retention_days", True),
                (self.flow, "retention_days", 1.5), (self.flow, "necessary", "yes"),
                (self.flow, "redacted", None), (self.flow, "deletion", 1),
                (self.flow, "source", ["database"]), (self.flow, "purpose", "synthetic-private-value"),
                (self.flow, "rule", []), (self.flow, "rule", "PRIVACY-2"), (self.snapshot, "rules", [])):
            old, obj[key] = obj[key], value
            with self.assertRaises(ValueError):
                self.validate()
            obj[key] = old
        self.flow["necessary"] = False
        self.assessment["flows"].append({})
        with self.assertRaises(ValueError):
            self.validate()

    def test_every_changed_path_needs_an_inventory(self):
        self.snapshot["changes"].append(dict(path="src/event.py", lines=[1], text="+emit(field)"))
        with self.assertRaises(ValueError):
            self.validate()
        self.assessment["flows"].append(self.flow | {"path": "src/event.py"})
        with self.assertRaises(ValueError):
            self.validate()
        self.assessment["flows"].append(self.assessment["flows"][1] | {"path": "src/event.py"})
        self.assertEqual(self.validate(), [])
        with self.assertRaises(ValueError):
            review_privacy.assess(self.snapshot, self.answer | {"findings": privacy_answer(self.snapshot, "bound")["findings"]})

    def test_prompt_and_unlisted_transfer(self):
        prompt = self.assessment["flows"].pop()
        with self.assertRaises(ValueError):
            self.validate()
        self.assessment["flows"].append(prompt)
        prompt["retention_days"] = 1
        item, = self.validate()
        self.assertIn("model_prompt", item["reason"])
        prompt["retention_days"] = 0
        self.answer["findings"][-1]["inventory"] = "unlisted"
        item, = self.normalized(review_privacy.assess(self.snapshot, self.answer))
        self.assertEqual(item["rule"], "PRIVACY-INVENTORY")
        self.assertIn("data owner", item["action"])

    def test_exact_bounded_decisions(self):
        self.assessment["flows"].extend(deepcopy(self.flow) for _ in range(29))
        self.answer = privacy_answer(self.snapshot, "bound")
        self.answer["findings"][-1]["inventory"] = "unlisted"
        for item in self.answer["findings"][:-1]:
            item["decision"] = "retention"
        items = self.normalized(review_privacy.assess(self.snapshot, self.answer))
        self.assertEqual(len({item["id"] for item in items}), 32)
        self.answer["findings"].reverse()
        with self.assertRaises(ValueError):
            review_privacy.assess(self.snapshot, self.answer)

    def test_malformed_model_answer(self):
        item, other, inventory = self.answer["findings"]
        for findings in (None, [], [item, item, inventory], [{}, other, inventory],
                         [item | {"flow": True}, other, inventory], [item | {"flow": 2}, other, inventory],
                         [item | {"decision": ["clear"]}, other, inventory], [item, other],
                         [item, other, {"inventory": "maybe"}], [item | {"severity": "low"}, other, inventory]):
            with self.assertRaises(ValueError):
                review_privacy.assess(self.snapshot, self.answer | {"findings": findings})
        for change in ({"status": "pass"}, {"coverage": "src/order.py"}, {"binding": None}):
            with self.assertRaises(ValueError):
                review_privacy.assess(self.snapshot, self.answer | change)

    def test_no_seed_in_findings_or_diagnostics(self):
        seed = "synthetic-private-value"
        self.snapshot["changes"][0]["text"] += seed
        self.snapshot["context"][0]["text"] += seed
        self.snapshot["intent"] += seed
        log = io.StringIO()
        with redirect_stdout(log), redirect_stderr(log):
            self.answer["findings"][0]["decision"] = "redaction"
            items = self.normalized(review_privacy.assess(self.snapshot, self.answer))
            self.flow["redacted"] = False
            self.assertEqual(items, self.normalized(self.validate()))
            self.assertNotIn(seed, json.dumps(items))
            for extra in ({"reason": seed}, {"decision": seed}):
                with self.assertRaises(ValueError) as error:
                    review_privacy.assess(self.snapshot, self.answer | {"findings": [dict(flow=1) | extra, *self.answer["findings"][1:]]})
                self.assertNotIn(seed, str(error.exception))
            self.snapshot["rules"] = [seed]
            self.assessment["policy"] = {seed: self.policy}
            self.flow["rule"] = seed
            with self.assertRaises(ValueError) as error:
                self.validate()
            self.assertNotIn(seed, str(error.exception))
        self.assertEqual(log.getvalue(), "")
