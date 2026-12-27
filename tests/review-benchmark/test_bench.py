"""Offline checks of the harness. Fake model clients on loopback; no sign-in and no model."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import aggregate  # noqa: E402
import bench  # noqa: E402

# Order, IDs, classification and payload of the #422 run.
FIXTURES = "a583106532f85e749e7263d4d8acc3fcdee76fbac3012492ba5b37dbccffb663"

FAKE_CLAUDE = """#!%s
import json, sys
sys.path.insert(0, %r)
import test_bench
args = sys.argv[1:]
json.loads(args[args.index("--json-schema") + 1])
user = sys.stdin.read()
assert json.loads(user)["role"] != "privacy"
usage = dict(inputTokens=1, outputTokens=1, cacheReadInputTokens=0, cacheCreationInputTokens=0, costUSD=0)
print(json.dumps(dict(subtype="success", is_error=False, num_turns=2, stop_reason="tool_use",
                      modelUsage={"claude-sonnet-4-6": usage}, structured_output=test_bench.clear(user))))
"""


def clear(user):
    """A reply that passes every validator, whatever the seed."""
    data = json.loads(user)
    snap, role = data["snapshot"], data["role"]
    path = snap["changes"][0]["path"]
    if role == "code":
        findings = [dict(path=c["path"], rule=c["rule"], observation="ok") for c in snap["assessment"]["criteria"]]
    elif role == "security":
        findings = [
            dict(control=name, decision="supported", **{k: item[k] for k in ("rule", "evidence", "test")})
            for component in snap["assessment"]["components"].values()
            for name, item in component["controls"].items()
        ]
    else:
        findings = [dict(flow=n, decision="clear") for n in range(1, len(snap["assessment"]["flows"]) + 1)]
        findings.append(dict(inventory="complete"))
    return dict(binding=data["binding"], coverage=[path], findings=findings)


class FakeOllama(BaseHTTPRequestHandler):
    done = "stop"
    model = None
    counted = True
    trickle = 0  # Seconds of one byte at a time, which no socket timeout stops.

    def log_message(self, *args):
        pass

    def do_POST(self):
        x = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert x["format"]["type"] == "object"
        reply = dict(
            model=self.model or x["model"],
            done=True,
            done_reason=self.done,
            message=dict(role="assistant", content=json.dumps(clear(x["messages"][1]["content"]))),
        )
        if self.counted:
            reply.update(prompt_eval_count=1, eval_count=1)
        body = json.dumps(reply).encode()
        pad = int(self.trickle * 20)
        self.send_response(200)
        self.send_header("Content-Length", str(pad + len(body)))
        self.end_headers()
        try:
            for _ in range(pad):
                self.wfile.write(b" ")
                time.sleep(0.05)
            self.wfile.write(body)
        except OSError:
            pass


def serve_ollama():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def rows_of(engine):
    return [
        dict(
            {k: c[k] for k in ("stack", "i", "role", "seed")},
            engine=engine,
            model=bench.MODELS[engine],
            outcome="pass",
            seconds=1,
        )
        for c in bench.cases(engine)
    ]


class Aggregate(unittest.TestCase):
    def summary(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "run.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return aggregate.summary(path)

    def test_whole_run(self):
        for engine, count in (("claude", 20), ("glm", 24)):
            rows = rows_of(engine)
            self.assertEqual(sum(g["requests"] for g in self.summary(rows) if g["group"] in bench.mods), count)

    def test_unknown_usage_is_not_zero(self):
        rows = rows_of("glm")
        group = self.summary(rows)[0]
        self.assertEqual(group["measured_usage"], 0)
        self.assertIsNone(group["input_tokens"])
        self.assertIsNone(group["output_tokens"])
        next(r for r in rows if r["role"] == "code").update(prompt=0, output=3)
        group = self.summary(rows)[0]
        self.assertEqual((group["measured_usage"], group["input_tokens"], group["output_tokens"]), (1, 0, 3))

    def test_refuses_anything_else(self):
        rows = rows_of("glm")
        first, rest = rows[0], rows[1:]
        bad = dict(
            no_model=[{k: v for k, v in first.items() if k != "model"}] + rest,
            unknown=[dict(first, outcome="other")] + rest,
            empty=[],
            partial=rest,
            duplicate=rows + [first],
            replaced=rest + [rows[1]],
            mixed=[dict(first, engine="claude")] + rest,
            engine=[dict(r, engine="other") for r in rows],
            privacy_to_claude=[dict(r, engine="claude") for r in rows],
            seed=[dict(first, seed=not first["seed"])] + rest,
            stack=[dict(first, stack="other")] + rest,
            role=[dict(first, role="other")] + rest,
            model=[dict(first, model="other")] + rest,
        )
        for name, changed in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.summary(changed)


class Clients(unittest.TestCase):
    def glm(self, seconds=10, **fake):
        server, row = serve_ollama(), {}
        try:
            with (
                mock.patch.multiple(FakeOllama, **(fake or dict(done="stop"))),
                mock.patch.dict(os.environ, GLM_PORT=str(server.server_port)),
            ):
                bench.glm("s", bench.cases("glm")[0]["user"], dict(type="object"), row, time.monotonic() + seconds)
        finally:
            server.shutdown()
            server.server_close()
        return row

    def test_missing_counts_are_not_measured(self):
        self.assertEqual(self.glm()["prompt"], 1)
        row = self.glm(counted=False)
        self.assertNotIn("prompt", row)
        self.assertNotIn("output", row)

    def test_other_ollama_model(self):
        with self.assertRaises(RuntimeError):
            self.glm(model="other")

    def test_trickling_reply_ends_at_deadline(self):
        start = time.monotonic()
        with self.assertRaises(Exception):
            self.glm(seconds=0.5, trickle=5)
        self.assertLess(time.monotonic() - start, 3)

    def test_claude_success_without_usage(self):
        x = dict(subtype="success", is_error=False, num_turns=2, stop_reason="tool_use", structured_output={})
        done = subprocess.CompletedProcess([], 0, json.dumps(x), "")
        with mock.patch.object(bench.subprocess, "run", return_value=done), self.assertRaises(RuntimeError):
            bench.claude("s", "u", {}, {}, time.monotonic() + 10)


class Fixtures(unittest.TestCase):
    def test_unchanged(self):
        rows = bench.cases("glm")
        self.assertEqual(sorted(c["i"] for c in rows), list(range(1, 25)))
        self.assertEqual(
            FIXTURES,
            hashlib.sha256(
                json.dumps([[c["i"], c["classification"], c["user"]] for c in rows]).encode()
            ).hexdigest(),
        )

    def test_no_privacy_to_claude(self):
        rows = bench.cases("claude")
        self.assertEqual(len(rows), 20)
        self.assertEqual({c["classification"] for c in rows}, {"public"})
        self.assertNotIn("privacy", {c["role"] for c in rows})


@unittest.skipUnless(os.environ.get("REVIEW_TEST_BINARY") or shutil.which("go"), "needs Go or REVIEW_TEST_BINARY")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.binary = bench.build(cls.tmp.name)
        cls.ollama = serve_ollama()
        fake = Path(cls.tmp.name) / "claude"
        fake.write_text(FAKE_CLAUDE % (sys.executable, str(Path(__file__).resolve().parent)))
        fake.chmod(0o755)
        cls.env = mock.patch.dict(
            os.environ, GLM_PORT=str(cls.ollama.server_port), PATH=cls.tmp.name + os.pathsep + os.environ["PATH"]
        )
        cls.env.start()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()
        cls.ollama.shutdown()
        cls.ollama.server_close()
        cls.tmp.cleanup()

    def test_all_cases_pass_through_actor_and_gateway(self):
        for engine, count in (("glm", 24), ("claude", 20)):
            rows = [bench.one(c, engine, self.binary) for c in bench.cases(engine)]
            self.assertEqual([r.get("error") for r in rows], [None] * count)
            self.assertEqual({r["outcome"] for r in rows}, {"pass"})
            path = Path(self.tmp.name) / "run.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))
            self.assertEqual(aggregate.summary(path)[0]["valid"], 20)

    def test_truncated_reply_stays_incomplete(self):
        with mock.patch.object(FakeOllama, "done", "length"):
            row = bench.one(bench.cases("glm")[0], "glm", self.binary)
        self.assertEqual((row["outcome"], row["error"]), ("incomplete", "stop-Incomplete"))

    def test_deadline(self):
        with mock.patch.object(bench, "DEADLINE", 0.001):
            row = bench.one(bench.cases("glm")[0], "glm", self.binary)
        self.assertEqual((row["outcome"], row["error"]), ("incomplete", "timeout"))

    def test_stalled_model_call_ends_with_the_case(self):
        start = time.monotonic()
        with mock.patch.object(bench, "DEADLINE", 1), mock.patch.object(FakeOllama, "trickle", 8):
            row = bench.one(bench.cases("glm")[0], "glm", self.binary)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual((row["outcome"], row["error"]), ("incomplete", "timeout"))
        self.assertEqual(set(row), {"stack", "i", "role", "seed", "engine", "outcome", "error", "seconds"})

    def test_gateway_refuses_restricted_on_cloud(self):
        case = next(c for c in bench.cases("glm") if c["role"] == "privacy")
        row = bench.one(case, "claude", self.binary)
        self.assertEqual((row["outcome"], row["error"]), ("incomplete", "client-RuntimeError"))


if __name__ == "__main__":
    unittest.main()
