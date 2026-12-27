import io
import json
import os
import signal
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import support
from task_tools import assess, review, review_evidence
from task_tools.errors import Refused
from test_review import fixture
from test_review_privacy import privacy_request, privacy_answer
from test_review_security import security_request, security_answer

STACKS = {
    "py": "def accepts(n): return n >= 1",
    "ts": "function accepts(n: number) { return n >= 1; }",
    "cs": "static bool Accepts(int n) => n >= 1;",
    "java": "static boolean accepts(int n) { return n >= 1; }",
}


def code_request(stack="py", boundary=False):
    request = fixture("request")
    snapshot = request["snapshot"]
    path = "src/order." + stack
    source = STACKS[stack]
    replacement = source.replace(">=", ">") if boundary else source
    snapshot.update(intent="Accept orders from one item upwards.", changes=[dict(
        path=path, lines=[3], text=f'@@ -3 +3 @@\n-{source.replace(">= 1", ">= 2")}\n+{replacement}\n')],
        context=[dict(path="tests/notes.md", text="Current tests cover zero and two. Unrelated old issue in shipping.")],
        assessment=dict(role="code", criteria=[dict(path=path, rule="ORDER-1", expected="one item is accepted",
                                                     test_case="a one-item order", test_status="not_run")]))
    request["identity"]["input_digest"] = review.digest(snapshot)
    return request


def code_answer(snapshot, binding):
    path = snapshot["changes"][0]["path"]
    return dict(binding=binding, coverage=[path], findings=[dict(path=path, rule="ORDER-1", observation="ok")])


class TypedReview(unittest.TestCase):
    def setUp(self):
        self.cluster = Mock()
        self.cluster.create_actor.return_value = "uid"
        self.route = dict(location="local", model="example-v1")
        self.cluster.instance_config.side_effect = lambda _: {
            "template": "isolated", "egress-policy.yaml": "only-model",
            "policy": json.dumps(dict(projectId=101, policyRevision="4" * 40, routes={"restricted": self.route}))}
        self.sent = []
        self.change = None

    def reply(self, cluster, name, uid, payload, expiry):
        data = json.loads(payload)
        self.sent.append(data)
        make = dict(code=code_answer, security=security_answer, privacy=privacy_answer)[data["role"]]
        answer = make(data["snapshot"], data["binding"])
        if self.change:
            self.change(answer)
        return answer

    def run_one(self, request):
        with patch.object(review, "dispatch", self.reply):
            return review.run(request, self.cluster, require_assessment=True)

    def test_code_scope(self):
        for stack in STACKS:
            with self.subTest(stack=stack):
                self.change = None
                self.assertEqual(self.run_one(code_request(stack))["status"], "pass")
                self.change = lambda a: a["findings"][0].update(observation="boundary", line=3)
                result = self.run_one(code_request(stack, True))
                self.assertEqual(result["status"], "hold")
                item, = result["findings"]
                self.assertEqual((item["path"], item["line"]), ("src/order." + stack, 3))
                self.assertIn("one item is accepted", item["reason"])
                self.assertIn("one-item order", item["action"])
                self.assertNotIn("shipping", str(result))
                self.change = lambda a: a["findings"][0].update(observation="missing_test", line=3)
                advice = self.run_one(code_request(stack))
                self.assertEqual(advice["findings"][0]["severity"], "medium")

    def test_regression(self):
        for stack, source in STACKS.items():
            request = code_request(stack)
            snapshot = request["snapshot"]
            snapshot["assessment"]["criteria"][0].update(expected="two items are still accepted", test_case="a two-item order")
            before = source.replace(">= 1", ">= 2")
            after = source.replace("n >= 1", "False" if stack == "py" else "false")
            snapshot["changes"][0]["text"] = f"@@ -3 +3 @@\n-{before}\n+{after}\n"
            request["identity"]["input_digest"] = review.digest(snapshot)
            self.change = lambda a: a["findings"][0].update(observation="wrong_result", line=3, actual="false")
            result = self.run_one(request)
            self.assertEqual(result["status"], "hold")
            item, = result["findings"]
            self.assertIn("two items are still accepted", item["reason"])
            self.assertIn("returns false", item["reason"])
            self.assertIn("two-item order", item["action"])
        request = code_request()
        snapshot = request["snapshot"]
        snapshot["changes"][0]["text"] = "@@ -3 +3 @@\n-def accepts(n): return n >= 2\n+def accepts(n): return None\n"
        request["identity"]["input_digest"] = review.digest(snapshot)
        self.change = lambda a: a["findings"][0].update(observation="wrong_result", line=3, actual="null")
        item, = self.run_one(request)["findings"]
        self.assertIn("returns no value", item["reason"])

    def test_failed_tests_on_two_paths(self):
        request = code_request()
        snapshot = request["snapshot"]
        cases = snapshot["assessment"]["criteria"]
        cases[0]["test_status"] = "failed"
        cases.append(cases[0] | dict(path="src/cart.py", test_case="adding a single item to the cart"))
        snapshot["changes"].append(snapshot["changes"][0] | {"path": cases[1]["path"]})
        request["identity"]["input_digest"] = review.digest(snapshot)
        result = self.run_one(request)
        self.assertEqual(result["status"], "hold")
        self.assertEqual(len(result["findings"]), 2)
        for item, case in zip(result["findings"], cases):
            self.assertIn(case["path"], item["reason"])
            self.assertIn(case["test_case"], item["action"])
        self.cluster.create_actor.assert_not_called()

    def test_no_fabricated_or_out_of_scope_claims(self):
        for change in ({"test_status": "passed"}, {"observation": "incomplete"}, {"rule": "OTHER"},
                       {"observation": "error", "line": 1}, {"path": "tests/notes.md"},
                       {"reason": "Tests failed"}, {"observation": "style", "line": 3}):
            self.change = lambda a: a["findings"][0].update(change)
            self.assertEqual(self.run_one(code_request())["status"], "incomplete")
        for change in ({"coverage": []}, {"findings": []}, {"binding": "old"}):
            self.change = lambda a: a.update(change)
            self.assertEqual(self.run_one(code_request())["status"], "incomplete")

    def test_missing_scope_and_deterministic_holds(self):
        self.assertEqual(self.run_one(fixture("request"))["status"], "incomplete")
        for key in ("context", "intent", "assessment"):
            request = code_request()
            del request["snapshot"][key]
            request["identity"]["input_digest"] = review.digest(request["snapshot"])
            self.assertEqual(self.run_one(request)["status"], "incomplete")
        request = code_request()
        request["snapshot"]["assessment"]["criteria"][0]["test_status"] = "failed"
        security = security_request()
        security["snapshot"]["assessment"]["scanner"]["result"] = "fail"
        for req in (request, security, privacy_request(retention_days=None)):
            req["identity"]["input_digest"] = review.digest(req["snapshot"])
            result = self.run_one(req)
            self.assertEqual((result["status"], result["decision_source"]), ("hold", "policy"))
            self.assertNotIn("model", result)
            self.assertEqual(result["coverage"], [])
        self.route["location"] = "cloud"
        self.assertEqual(self.run_one(privacy_request())["status"], "incomplete")
        self.cluster.create_actor.assert_not_called()

    def test_bound_isolated_roles(self):
        for request in (code_request(), security_request(), privacy_request(), code_request()):
            result = self.run_one(request)
            self.assertEqual((result["status"], result["decision_source"]), ("pass", "actor"))
            self.assertEqual(self.sent[-1], dict(binding=self.sent[-1]["binding"], role=request["role"],
                                                snapshot=request["snapshot"]))
        self.assertEqual(len(set(item["binding"] for item in self.sent)), 4)
        self.assertEqual(self.cluster.delete_actor.call_count, 4)
        request["snapshot"]["assessment"]["criteria"][0]["expected"] = "changed"
        self.assertEqual(self.run_one(request)["status"], "incomplete")
        self.assertEqual(len(self.sent), 4)

    def test_private_receipt(self):
        request = privacy_request()
        marker = "synthetic-private-material"
        request["snapshot"]["changes"][0]["text"] += marker
        request["identity"]["input_digest"] = review.digest(request["snapshot"])
        for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "receipt"
            private = Path(root) / "result"
            log = io.StringIO()
            with patch.dict(os.environ, TASK_REVIEW_RESULT=str(private), TASK_REVIEW_EVIDENCE=str(path)), \
                    patch.object(review.Cluster, "from_environment", return_value=self.cluster), \
                    patch.object(review, "dispatch", self.reply), patch.object(sys, "stdin", buffer=io.BytesIO(review.encode(request))), \
                    redirect_stdout(log), redirect_stderr(log):
                assess.main()
                review_evidence.main()
            receipt = review_evidence.read(path)
            comment, metric = review_evidence.publication(receipt)
            self.assertEqual(comment, "Review receipt for privacy is pass.")
            self.assertEqual(metric, "review_receipt_privacy_pass 1")
            self.assertNotIn(marker, comment + metric)
            self.assertIn(comment, log.getvalue())
            self.assertIn(metric, log.getvalue())
            self.assertEqual(receipt["result_digest"], review.digest(json.loads(private.read_bytes())))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(marker, private.read_text() + path.read_text() + log.getvalue())
            self.assertNotIn("src/order.py", path.read_text())
            self.assertEqual(receipt["expires_at"], receipt["finished_at"] + 86400)
            with patch.object(review_evidence.time, "time", return_value=receipt["expires_at"]):
                with self.assertRaises(Refused):
                    review_evidence.read(path)
            self.assertFalse(path.exists())
