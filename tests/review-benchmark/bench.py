"""Synthetic review benchmark: fixed fixtures, the real Go actor and gateway, a loopback model adapter.

No repository content is a test input. See README.md.
"""

import contextlib
import http.client
import json
import os
import random
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path[:0] = [str(REPO / "images/task-tools"), str(Path(__file__).resolve().parent)]
import fresh  # noqa: E402
from task_tools import review, review_code, review_privacy, review_security  # noqa: E402

mods = dict(code=review_code, security=review_security, privacy=review_privacy)
MODELS = dict(claude="claude-sonnet-4-6", glm="glm-4.7-flash:q4_K_M")
DEADLINE = 120

stacks = {
    "python": ("py", "def valid(n): return EXPR"),
    "node": ("js", "function valid(n) { return EXPR; }"),
    "java": ("java", "static boolean valid(int n) { return EXPR; }"),
    "dotnet": ("cs", "static bool Valid(int n) => EXPR;"),
}


def make(stack, i, role, path, old, new, intent, context, rules, assessment, seed):
    patch = f"@@ -3 +3 @@\n-{old}\n+{new}\n", [3]
    return case(stack, i, role, path, patch, intent, {"spec/notes.txt": context}, rules, assessment, seed, f"{i:040x}")


def case(stack, i, role, path, patch, intent, context, rules, assessment, seed, head):
    text, lines = patch
    snap = dict(
        project_id=101,
        head_sha=head,
        target_sha="a" * 40,
        intent=intent,
        changes=[dict(path=path, text=text, lines=lines)],
        context=[dict(path=name, text=body) for name, body in context.items()],
        rules=rules,
        assessment=dict(role=role, **assessment),
    )
    classification = "restricted" if role == "privacy" else "public"
    identity = dict(
        project_id=101,
        mr_iid=7,
        head_sha=snap["head_sha"],
        target_sha=snap["target_sha"],
        pipeline_id=301,
        attempt=1,
        input_digest=review.digest(snap),
        policy_revision="4" * 40,
    )
    binding = review.digest([identity, role, "synthetic", 500 + i])
    assert not mods[role].validate(snap, classification)
    assert review.scope(snap, identity) == {path: set(lines)}
    payload = review.encode(dict(binding=binding, role=role, snapshot=snap)).decode()
    return dict(i=i, stack=stack, role=role, seed=seed, classification=classification, user=payload)


def examples():
    for s, (stack, (ext, pattern)) in enumerate(stacks.items()):
        for k in range(4):
            seed = k % 2 == 1
            lo = k < 2
            old = "n >= 2" if lo else "n <= 14"
            new = ("n > 1" if seed else "n >= 1") if lo else ("n < 12" if seed else "n <= 12")
            expected = "Accept an integer if and only if it is " + ("at least one." if lo else "at most twelve.")
            path = "src/Quantity." + ext
            yield make(
                stack,
                s * 4 + k + 1,
                "code",
                path,
                pattern.replace("EXPR", old),
                pattern.replace("EXPR", new),
                expected,
                "Other tests cover " + ("zero and two." if lo else "eleven and thirteen."),
                ["QTY-1"],
                dict(
                    criteria=[
                        dict(
                            path=path,
                            rule="QTY-1",
                            expected=expected,
                            test_case="exact inclusive limit",
                            test_status="not_run",
                        )
                    ]
                ),
                seed,
            )
    for k in range(4):
        seed = k % 2 == 1
        path = "config/limits.txt"
        n = 15 if k < 2 else 21
        ctl = dict(
            configuration=dict(rule="CFG-2", evidence=21 + k, result="pass", test=81 + k, test_result="pass")
        )
        yield make(
            "config",
            17 + k,
            "security",
            path,
            "window = 10",
            f"window = {n}",
            "Check control evidence for a scheduled change. A configuration outside the range in the owner record requires a human decision.",
            f"Owner record. Automated checks cover syntax only. The signed range is 1 through {n - 1 if seed else n + 1} inclusive. No additional exceptions.",
            ["SCAN-1", "CFG-2"],
            dict(
                scanner=dict(rule="SCAN-1", evidence=78, result="pass"),
                components={path: dict(kinds=["configuration"], controls=ctl)},
            ),
            seed,
        )
    for k in range(4):
        seed = k % 2 == 1
        path = "src/metrics.py"
        field = "order_ref" if k < 2 else "contact_ref"
        tags = dict(
            data_class="personal",
            source="request",
            purpose="diagnostics",
            access="service",
            sharing="internal",
            destination="telemetry",
        )
        policy = dict(tags, max_days=7, require_redaction=True)
        flow = dict(
            tags, path=path, rule="PRIVACY-1", necessary=True, redacted=True, retention_days=7, deletion=True
        )
        prompt = dict(
            source="repository",
            data_class="confidential_code",
            purpose="review",
            destination="model_prompt",
            sharing="internal",
            access="reviewer",
        )
        transfer = flow | prompt | dict(rule="PRIVACY-2", retention_days=0)
        yield make(
            "python",
            21 + k,
            "privacy",
            path,
            "emit(redact(old_field))",
            f"emit({field})" if seed else f"emit(redact({field}))",
            "Only redacted diagnostic fields may reach telemetry.",
            f"{field} is a raw request field. emit immediately forwards its argument without redaction. redact removes its value. All other inventory details are verified.",
            ["PRIVACY-1", "PRIVACY-2", "PRIVACY-INVENTORY"],
            dict(
                policy={"PRIVACY-1": policy, "PRIVACY-2": dict(prompt, max_days=0, require_redaction=True)},
                flows=[flow, transfer],
            ),
            seed,
        )


def fresh_examples():
    for k, pair in enumerate(fresh.PAIRS):
        for seed in (False, True):
            patch = fresh.patch(pair["before"], pair["seeded" if seed else "clean"])
            shared = [pair[name] for name in ("intent", "context", "rules", "assessment")]
            i = 101 + 2 * k + seed
            # The model sees this field, so it must not follow the case number, which gives away the seed.
            head = review.digest(patch)[7:47]
            yield dict(case(pair["stack"], i, pair["role"], pair["path"], patch, *shared, seed, head), set="fresh")


# The shuffle seed fixes the order of each set.
SETS = dict(original=(examples, 422), fresh=(fresh_examples, 425))


def cases(engine, name="original"):
    source, order = SETS[name]
    result = list(source())
    random.Random(order).shuffle(result)
    return [c for c in result if engine != "claude" or (c["classification"] == "public" and c["role"] != "privacy")]


class Incomplete(Exception):
    """The model did not finish a usable reply. The run goes on."""


def remaining(deadline):
    return max(deadline - time.monotonic(), 0.001)


def claude(system, user, schema, row, deadline):
    cmd = [
        "claude",
        "-p",
        "--model",
        MODELS["claude"],
        "--no-session-persistence",
        "--strict-mcp-config",
        "--tools",
        "",
        "--disable-slash-commands",
        "--setting-sources",
        "",
        "--system-prompt",
        system,
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(schema),
        "--max-turns",
        "2",
    ]
    with tempfile.TemporaryDirectory() as cwd:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            input=user,
            timeout=remaining(deadline),
            text=True,
            capture_output=True,
            env=dict(
                os.environ, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", CLAUDE_CODE_MAX_OUTPUT_TOKENS="4096"
            ),
        )
    x = json.loads(proc.stdout)
    if x.get("modelUsage"):
        name, u = next(iter(x["modelUsage"].items()))
        if name != MODELS["claude"] or len(x["modelUsage"]) != 1:
            raise RuntimeError("model")
        row.update(
            model=name,
            prompt=u["inputTokens"] + u["cacheReadInputTokens"] + u["cacheCreationInputTokens"],
            output=u["outputTokens"],
            cost=u["costUSD"],
            stop=x.get("stop_reason"),
        )
    elif x.get("subtype") == "success" and not x.get("is_error"):
        raise RuntimeError("usage")
    if x.get("subtype") in ("error_max_turns", "error_max_structured_output_retries"):
        raise Incomplete
    if proc.returncode or x.get("is_error") or x.get("subtype") != "success":
        raise RuntimeError("client")
    # Structured output is a tool call, which the client counts as a second turn.
    answer = x.get("structured_output")
    if x["num_turns"] > 2 or x["stop_reason"] not in ("tool_use", "end_turn") or not isinstance(answer, dict):
        raise Incomplete
    return json.dumps(answer, ensure_ascii=False)


def hang_up(sock):
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)


def glm(system, user, schema, row, deadline):
    payload = dict(
        model=MODELS["glm"],
        stream=False,
        think=False,
        format=schema,
        options=dict(num_predict=4096, num_thread=12, num_ctx=8192),
        messages=[dict(role="system", content=system), dict(role="user", content=user)],
    )
    conn = http.client.HTTPConnection("127.0.0.1", int(os.environ["GLM_PORT"]), timeout=remaining(deadline))
    conn.connect()
    # A socket timeout starts again with each byte. Only a shutdown bounds a reply that trickles.
    alarm = threading.Timer(remaining(deadline), hang_up, [conn.sock])
    alarm.start()
    try:
        conn.request("POST", "/api/chat", json.dumps(payload).encode(), {"Content-Type": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            raise RuntimeError("status")
        x = json.loads(res.read())
    finally:
        alarm.cancel()
        conn.close()
    if x["model"] != MODELS["glm"]:
        raise RuntimeError("model")
    row.update(model=x["model"], cost=None, stop=x.get("done_reason"))
    # Ollama can leave a count out. An unknown count is not zero.
    counts = x.get("prompt_eval_count"), x.get("eval_count")
    if None not in counts:
        row.update(prompt=counts[0], output=counts[1])
    if not x["done"] or x.get("done_reason") != "stop" or x["message"]["role"] != "assistant":
        raise Incomplete
    return x["message"]["content"]


class Adapter(ThreadingHTTPServer):
    """The gateway's route for one case. It forwards only that case's fixture, once."""

    daemon_threads = False  # Closing waits for the model call, so two cases never overlap.

    def __init__(self, case, engine):
        super().__init__(("127.0.0.1", 0), Handler)
        self.case, self.engine = case, engine
        self.usage, self.deadline = {}, None
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.used = False
        self.answer = self.error = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        s = self.server
        with s.lock:
            allowed = (
                not s.used
                and self.path == "/chat/completions"
                and self.headers.get("Authorization") == "Bearer " + s.token
            )
            s.used = s.used or allowed
        if not allowed:
            return self.reply(403, {})
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            system, user = body["messages"]
            if user != dict(role="user", content=s.case["user"]) or system["role"] != "system":
                raise RuntimeError("not the fixture")
            if s.engine == "claude" and (s.case["classification"] != "public" or s.case["role"] == "privacy"):
                raise RuntimeError("restricted")
            form = body["response_format"]
            if form["type"] != "json_schema":
                raise RuntimeError("format")
            invoke = dict(claude=claude, glm=glm)[s.engine]
            s.answer = invoke(
                system["content"], s.case["user"], form["json_schema"]["schema"], s.usage, s.deadline
            )
        except Exception as e:
            s.error = TimeoutError() if time.monotonic() >= s.deadline else e
            return self.reply(500, {})
        message = dict(role="assistant", content=s.answer)
        self.reply(200, dict(choices=[dict(finish_reason="stop", message=message)]))

    def reply(self, status, body):
        data = json.dumps(body).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass  # The deadline already ended the gateway.


def one(case, engine, binary):
    data = json.loads(case["user"])
    snap, role = data["snapshot"], case["role"]
    row = {k: case[k] for k in ("stack", "i", "role", "seed", "set") if k in case}
    row.update(engine=engine, outcome="incomplete")
    phase = "client"
    with Adapter(case, engine) as server, tempfile.TemporaryDirectory() as cwd:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = dict(
            REVIEW_BENCHMARK_UPSTREAM="http://127.0.0.1:%d" % server.server_port,
            REVIEW_BENCHMARK_CLASS=case["classification"],
            REVIEW_BENCHMARK_LOCATION="cloud" if engine == "claude" else "local",
        )
        env["REVIEW_KEY_" + case["classification"]] = server.token
        start = time.monotonic()
        server.deadline = start + DEADLINE
        try:
            actor = subprocess.run(
                [binary, "-test.run=^TestBenchmarkCase$"],
                input=case["user"].encode(),
                env=env,
                cwd=cwd,
                capture_output=True,
                timeout=DEADLINE,
            )
            if time.monotonic() >= server.deadline:
                raise TimeoutError
            # The model call is over here. After a deadline, its late usage never reaches the row.
            row.update(server.usage)
            if server.error:
                raise server.error
            ans = server.answer
            if ans is None:
                raise RuntimeError("no model call")
            phase = "fenced" if ans.strip().startswith("```") else "json"
            obj = review.decode(ans.encode(), review.MAX_OUTPUT)
            changed = {change["path"]: set(change["lines"]) for change in snap["changes"]}
            phase = (
                "keys"
                if not isinstance(obj, dict) or set(obj) != {"binding", "coverage", "findings"}
                else "binding"
                if obj["binding"] != data["binding"]
                else "coverage"
            )
            review.validate_answer(obj, data["binding"], changed)
            phase = "role_fields"
            items = review.normalize(mods[role].assess(snap, obj), changed, snap["rules"])
            phase = "gateway"
            if actor.returncode:
                raise RuntimeError("refused")
            blocking = [x for x in items if x["severity"] in ("high", "critical")]
            row.update(outcome="hold" if blocking else "pass", blockers=len(blocking))
            if role == "code":
                row["observation"] = obj["findings"][0]["observation"]
            if role == "privacy":
                row["observation"] = obj["findings"][0]["decision"]
        except (TimeoutError, subprocess.TimeoutExpired):
            row["error"] = "timeout"
        except Incomplete:
            row["error"] = "stop-Incomplete"
        except Exception as e:
            row["error"] = phase + "-" + type(e).__name__
        finally:
            row["seconds"] = round(time.monotonic() - start, 3)
            server.shutdown()
    return row


def build(out):
    """The test binary that holds the actor and the gateway."""
    prebuilt = os.environ.get("REVIEW_TEST_BINARY")
    if prebuilt:
        return str(Path(prebuilt).resolve())
    binary = str(Path(out) / "review.test")
    subprocess.run(["go", "test", "-c", "-o", binary, "."], cwd=REPO / "images/review-agent", check=True)
    return binary


def run(engine, name):
    with tempfile.TemporaryDirectory() as out:
        binary = build(out)
        for case in cases(engine, name):
            row = one(case, engine, binary)
            print(json.dumps(row), flush=True)
            # A broken client or setup would fail every case. Stop at the first.
            if row.get("error", "").startswith("client-"):
                sys.exit(2)


if __name__ == "__main__":
    command, name = (*sys.argv[1:], "original")[:2] if len(sys.argv) in (2, 3) else ("", "")
    if name not in SETS or command not in ("check", *MODELS):
        sys.exit("usage: bench.py check|claude|glm [original|fresh]")
    if command == "check":
        print(len(cases("glm", name)))
    else:
        run(command, name)
