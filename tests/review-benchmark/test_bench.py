"""Offline checks of the harness. Fake model clients on loopback; no sign-in and no model."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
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

FAKE_CLAUDE = '''#!%s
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
'''


def clear(user):
    """A reply that passes every validator, whatever the seed."""
    data = json.loads(user)
    snap, role = data["snapshot"], data["role"]
    path = snap["changes"][0]["path"]
    if role == "code":
        findings = [dict(path=c["path"], rule=c["rule"], observation="ok") for c in snap["assessment"]["criteria"]]
    elif role == "security":
        findings = [dict(control=name, decision="supported", **{k: item[k] for k in ("rule", "evidence", "test")})
                    for component in snap["assessment"]["components"].values()
                    for name, item in component["controls"].items()]
    else:
        findings = [dict(flow=n, decision="clear") for n in range(1, len(snap["assessment"]["flows"]) + 1)]
        findings.append(dict(inventory="complete"))
    return dict(binding=data["binding"], coverage=[path], findings=findings)


class FakeOllama(BaseHTTPRequestHandler):
    done = "stop"

    def log_message(self, *args):
        pass

    def do_POST(self):
        x = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert x["format"]["type"] == "object"
        body = json.dumps(dict(model=x["model"], done=True, done_reason=self.done, prompt_eval_count=1, eval_count=1,
                               message=dict(role="assistant",
                                            content=json.dumps(clear(x["messages"][1]["content"]))))).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Fixtures(unittest.TestCase):
    def test_unchanged(self):
        rows = bench.cases("glm")
        self.assertEqual(sorted(c["i"] for c in rows), list(range(1, 25)))
        self.assertEqual(FIXTURES, hashlib.sha256(
            json.dumps([[c["i"], c["classification"], c["user"]] for c in rows]).encode()).hexdigest())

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
        cls.ollama = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=cls.ollama.serve_forever, daemon=True).start()
        fake = Path(cls.tmp.name) / "claude"
        fake.write_text(FAKE_CLAUDE % (sys.executable, str(Path(__file__).resolve().parent)))
        fake.chmod(0o755)
        cls.env = mock.patch.dict(os.environ, GLM_PORT=str(cls.ollama.server_port),
                                  PATH=cls.tmp.name + os.pathsep + os.environ["PATH"])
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

    def test_gateway_refuses_restricted_on_cloud(self):
        case = next(c for c in bench.cases("glm") if c["role"] == "privacy")
        row = bench.one(case, "claude", self.binary)
        self.assertEqual((row["outcome"], row["error"]), ("incomplete", "client-RuntimeError"))


if __name__ == "__main__":
    unittest.main()
