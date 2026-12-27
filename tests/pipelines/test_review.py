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
from task_tools import review
from task_tools.errors import Refused

HERE = Path(__file__).parent / "review"


def fixture(name):
    return json.loads((HERE / (name + ".json")).read_text())


class Review(unittest.TestCase):
    def setUp(self):
        self.request = fixture("request")
        self.cluster = Mock()
        self.cluster.create_actor.return_value = "unique-id"
        self.route = {"location": "local", "model": "example-local-v1"}
        self.policy = {"routes": {"restricted": self.route}, "projectId": 101, "policyRevision": "4" * 40}
        self.cluster.instance_config.side_effect = lambda purpose: {
            "template": "review-template", "egress-policy.yaml": "model only", "policy": json.dumps(self.policy)}
        self.answer = {"coverage": ["src/order.py"], "findings": []}
        self.sent = []

    def send(self, cluster, name, uid, payload, expiry):
        self.assertEqual(uid, "unique-id")
        self.cluster.create_egress_policy.assert_called_with(name, "model only")
        self.sent.append(json.loads(payload))
        return {"binding": self.sent[-1]["binding"], **self.answer}

    def run_review(self, **kwargs):
        with patch.object(review, "dispatch", self.send):
            return review.run(self.request | kwargs, self.cluster)

    def test_canonical_utf8_and_held_record(self):
        expected = fixture("hold")
        self.assertEqual(review.digest(self.request["snapshot"]), expected["identity"]["input_digest"])
        self.answer["findings"] = [{k: v for k, v in expected["findings"][0].items() if k != "id"}]
        with patch.object(review.time, "time", side_effect=[1800000000] * 4 + [1800000001]):
            self.assertEqual(self.run_review(), expected)

    def test_unconfirmed_push_has_no_merge_request_yet(self):
        partial = self.request["identity"].copy()
        del partial["mr_iid"], partial["target_sha"]
        result = self.run_review(identity=partial, confirmed=False)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["identity"], partial)
        self.cluster.create_actor.assert_not_called()
        with self.assertRaises(ValueError):
            self.run_review(identity=partial, confirmed=True)

    def test_metadata_only_changes_have_no_changed_lines(self):
        snapshot = self.request["snapshot"]
        change = snapshot["changes"][0]
        change.update(lines=[], text="old mode 100644\nnew mode 100755")
        self.request["identity"]["input_digest"] = review.digest(snapshot)
        self.assertEqual(self.run_review()["status"], "pass")
        self.answer["findings"] = [dict(path=change["path"], line=1, severity="low", reason="why", action="fix")]
        self.assertEqual(self.run_review()["status"], "incomplete")

    def test_delete_keeps_a_deadline_even_after_interruption(self):
        deadlines = []
        self.cluster.delete_actor.side_effect = lambda name: deadlines.append(signal.getitimer(signal.ITIMER_REAL)[0])
        self.assertEqual(self.run_review()["status"], "pass")
        with patch.object(review, "dispatch", side_effect=TimeoutError):
            self.assertEqual(review.run(self.request, self.cluster)["status"], "incomplete")
        self.assertEqual(len(deadlines), 2)
        self.assertTrue(all(0 < d <= 5 for d in deadlines))
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_expired_job_leaves_deletion_to_the_sweep(self):
        with patch.object(review.time, "time", side_effect=[1800000000, 1800000000, 1800000091, 1800000091]):
            self.assertEqual(self.run_review()["status"], "incomplete")
        self.cluster.create_actor.assert_called_once()
        self.cluster.delete_actor.assert_not_called()

    def test_no_shared_state(self):
        for project in (101, 102):
            self.policy["projectId"] = project
            snapshot = self.request["snapshot"] | {"project_id": project, "intent": f"project {project}"}
            for role in review.ROLES:
                ident = self.request["identity"] | {"project_id": project, "input_digest": review.digest(snapshot)}
                result = self.run_review(identity=ident, snapshot=snapshot, role=role)
                self.assertEqual(result["status"], "pass")
                self.assertEqual(self.sent[-1], {"binding": self.sent[-1]["binding"], "role": role, "snapshot": snapshot})
        names = [c.args[0] for c in self.cluster.create_actor.call_args_list]
        self.assertEqual(len(set(names)), 6)
        self.assertEqual(len({p["binding"] for p in self.sent}), 6)
        self.assertEqual(names, [c.args[0] for c in self.cluster.delete_actor.call_args_list])

    def test_refuse_before_creation(self):
        for invalid in ({"confirmed": False}, {"confirmed": 1}, {"classification": "unknown"}, {"classification": "internal"},
                        {"timeout_seconds": True}, {"timeout_seconds": 301}, {"route": "override"}):
            self.assertEqual(self.run_review(**invalid)["status"], "incomplete")
        for key, value in (("project_id", 102), ("head_sha", "3" * 40), ("target_sha", "3" * 40),
                           ("input_digest", "sha256:" + "0" * 64), ("policy_revision", "3" * 40)):
            self.assertEqual(self.run_review(identity=self.request["identity"] | {key: value})["status"], "incomplete")
        for key, value in (("project_id", True), ("attempt", 0), ("pipeline_id", 1.0), ("mr_iid", -1),
                           ("head_sha", "A" * 40), ("input_digest", None)):
            with self.assertRaises((TypeError, ValueError)):
                self.run_review(identity=self.request["identity"] | {key: value})
        with self.assertRaises(ValueError):
            self.run_review(role="author")
        self.route["location"] = "cloud"
        self.assertEqual(self.run_review()["status"], "incomplete")
        self.request.pop("confirmed")
        self.assertEqual(self.run_review()["status"], "incomplete")
        self.cluster.create_actor.assert_not_called()
        self.assertFalse(self.sent)

    def test_malformed_partial_and_out_of_scope(self):
        with self.assertRaises(ValueError):
            review.decode(b'{"x":{"value":0,"value":1}}', 200)
        with self.assertRaises(ValueError):
            review.decode(b" " * review.MAX_OUTPUT + b"{}", review.MAX_OUTPUT)
        valid = dict(path="src/order.py", line=1, severity="low", reason="why", action="fix")
        self.answer["findings"] = [valid]
        self.assertEqual(self.run_review()["status"], "pass")
        for change in ({"binding": "replay"}, {"coverage": []}, {"coverage": ["src/order.py"] * 2},
                       {"status": "pass"}, {"findings": [valid] * 2}, {"findings": [{"rule": "other"}]}):
            self.answer = {"coverage": ["src/order.py"], "findings": []} | change
            self.assertEqual(self.run_review()["status"], "incomplete")
        for change in ({"line": True}, {"line": 2}, {"path": "tests/order.py"}, {"rule": "ORDER-1"},
                       {"reason": 1}, {"reason": "x\n"}, {"action": "x" * 513}, {"severity": "none"}):
            self.answer["findings"] = [valid | change]
            self.assertEqual(self.run_review()["status"], "incomplete")
        self.assertEqual(self.cluster.delete_actor.call_count, self.cluster.create_actor.call_count)

    def test_expiry_cancellation_and_failed_setup(self):
        for event in (signal.SIGALRM, signal.SIGTERM):
            self.addCleanup(signal.signal, event, signal.signal(event, review.interrupt))
            with patch.object(review, "dispatch", side_effect=lambda *_: signal.raise_signal(event)):
                self.assertEqual(review.run(self.request, self.cluster)["status"], "incomplete")
        self.cluster.create_egress_policy.side_effect = TimeoutError
        self.assertEqual(self.run_review()["status"], "incomplete")
        self.assertEqual(self.cluster.delete_actor.call_count, 3)
        self.cluster.create_egress_policy.side_effect = None
        self.cluster.delete_actor.side_effect = Refused("failed")
        self.assertEqual(self.run_review()["status"], "incomplete")

    def test_private_output_and_no_raw_error_logs(self):
        secret = "synthetic-private-value"
        self.answer["findings"] = [dict(rule="ORDER-1", reason=secret, action="fix", severity="critical")]
        for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM):
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))
        for side_effect, state in ((self.send, "hold"), (Refused(secret), "incomplete")):
            with tempfile.TemporaryDirectory() as root:
                path = Path(root) / "result"
                log = io.StringIO()
                with patch.dict(os.environ, TASK_REVIEW_RESULT=str(path)), patch.object(review.Cluster, "from_environment", return_value=self.cluster), \
                        patch.object(review, "dispatch", side_effect=side_effect), patch.object(sys, "stdin", buffer=io.BytesIO(review.encode(self.request))), \
                        redirect_stdout(log), redirect_stderr(log):
                    review.main()
                self.assertEqual(log.getvalue(), "Review " + state + "\n")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(json.loads(path.read_bytes())["status"], state)
                self.assertEqual(secret in path.read_text(), state == "hold")
