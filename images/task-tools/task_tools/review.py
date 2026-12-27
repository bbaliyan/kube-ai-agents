"""One trusted review job. No declarative resource spans a snapshot, an actor and a validated result.

Only the trusted caller has the actor template, role, identity and limits. The actor receives a nonce-bound
prompt and the snapshot. Its output has no authority over the job, status, policy or provenance.
"""

import hashlib
import http.client
import json
import os
import re
import secrets
import signal
import sys
import time
import unicodedata
from contextlib import contextmanager

from .cluster import Cluster, ClusterError
from .errors import Refused
from .log import say

MAX_INPUT = 512 << 10
MAX_OUTPUT = 64 << 10
ROLES = ("code", "security", "privacy")
CLASSES = ("public", "internal", "restricted")


def require(condition):
    if not condition:
        raise ValueError("invalid review")


def fields(obj, names):
    require(isinstance(obj, dict) and set(obj) == set(names.split()))


def number(value):
    require(type(value) is int and value > 0)


def text(value, limit):
    require(isinstance(value, str) and value.strip() and len(value.encode()) <= limit)
    require(not any(unicodedata.category(c).startswith("C") for c in value))


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def decode(data, limit):
    require(0 < len(data) <= limit)
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(obj):
    return "sha256:" + hashlib.sha256(encode(obj)).hexdigest()


def identity(obj, *, confirmed):
    keys = "project_id head_sha pipeline_id attempt input_digest policy_revision"
    for key in ("mr_iid", "target_sha"):
        if confirmed or key in obj:
            keys += " " + key
    fields(obj, keys)
    for key in ("project_id", "mr_iid", "pipeline_id", "attempt"):
        if key in obj:
            number(obj[key])
    for key in ("head_sha", "target_sha", "policy_revision"):
        if key in obj:
            require(re.fullmatch("[a-f0-9]{40}", obj[key]))
    require(re.fullmatch("sha256:[a-f0-9]{64}", obj["input_digest"]))


def scope(snapshot, expected):
    fields(snapshot, "project_id head_sha target_sha intent changes context rules" +
           (" assessment" if "assessment" in snapshot else ""))
    number(snapshot["project_id"])
    for key in ("project_id", "head_sha", "target_sha"):
        require(snapshot[key] == expected[key])
    require(digest(snapshot) == expected["input_digest"])
    require(isinstance(snapshot["intent"], str) and snapshot["intent"].strip())
    for key in ("changes", "context", "rules"):
        require(isinstance(snapshot[key], list) and len(snapshot[key]) <= 128)
    require(snapshot["changes"])
    paths, changed = set(), {}
    for kind in ("changes", "context"):
        for item in snapshot[kind]:
            fields(item, "path text lines" if kind == "changes" else "path text")
            path = item["path"]
            text(path, 512)
            require(path not in paths and "\\" not in path and not {"", ".", ".."}.intersection(path.split("/")))
            paths.add(path)
            require(isinstance(item["text"], str) and item["text"].strip())
            if kind == "changes":
                lines = item["lines"]
                require(isinstance(lines, list))
                for line in lines:
                    number(line)
                require(lines == sorted(set(lines)))
                changed[path] = set(lines)
    for rule in snapshot["rules"]:
        require(re.fullmatch("[A-Za-z0-9_.-]{1,80}", rule))
    require(len(set(snapshot["rules"])) == len(snapshot["rules"]))
    return changed


def validate_answer(answer, binding, changed):
    fields(answer, "binding coverage findings")
    require(answer["binding"] == binding)
    coverage = answer["coverage"]
    require(isinstance(coverage, list) and sorted(coverage) == sorted(changed))


def findings(answer, binding, changed, rules):
    validate_answer(answer, binding, changed)
    return normalize(answer["findings"], changed, rules)


def normalize(items, changed, rules):
    require(isinstance(items, list) and len(items) <= 32)
    result = []
    for item in items:
        fields(item, "severity reason action " + ("rule" if "rule" in item else "path line"))
        if "rule" in item:
            require(item["rule"] in rules)
        else:
            number(item["line"])
            require(item["line"] in changed[item["path"]])
        require(item["severity"] in ("low", "medium", "high", "critical"))
        text(item["reason"], 512)
        text(item["action"], 512)
        result.append(dict(item, id=digest(item)))
    require(len({item["id"] for item in result}) == len(result))
    return result


def dispatch(cluster, name, uid, payload, expiry):
    remaining = expiry - time.time()
    require(remaining > 0)
    gate = f"{cluster.atespace}-task-gate.{cluster.namespace}.svc"
    connection = http.client.HTTPConnection(gate, 8084, timeout=remaining)
    try:
        connection.request("POST", "/" + name, payload, {"X-Review-UID": uid, "Content-Type": "application/json"})
        response = connection.getresponse()
        require(response.status == 200)
        return decode(response.read(MAX_OUTPUT + 1), MAX_OUTPUT)
    finally:
        connection.close()


def actor_name(expiry, classification, policy):
    """The gate and the model gateway read the deadline, the class and the policy from this name."""
    fingerprint = hashlib.sha256(policy.encode()).hexdigest()[:16]
    return f"r-{expiry}-{classification}-{fingerprint}-{secrets.token_hex(10)}"


@contextmanager
def fresh_actor(cluster, config, name, expiry):
    # A timed-out create may have succeeded. Never delete a name known to belong to another job.
    cleanup = True
    try:
        try:
            uid = cluster.create_actor(name, config["template"])
        except ClusterError as error:
            cleanup = not error.is_certain
            raise
        cluster.create_egress_policy(name, config["egress-policy.yaml"])
        yield uid
    finally:
        if cleanup:
            # The expiry sweep owns deletion if the job has no time left.
            remaining = expiry - time.time()
            require(remaining > 0)
            signal.setitimer(signal.ITIMER_REAL, min(5, remaining))
            cluster.delete_actor(name)


def interrupt(*_):
    raise TimeoutError


def run(request, cluster, *, require_assessment=False):
    expected, role = request["identity"], request["role"]
    identity(expected, confirmed=request.get("confirmed") is True)
    require(role in ROLES and type(request["version"]) is int and request["version"] == 1)
    number(request["job_id"])
    record = dict(version=1, identity=expected, role=role, job_id=request["job_id"], status="incomplete",
                  started_at=int(time.time()), coverage=[], findings=[])
    try:
        fields(request, "version identity confirmed role classification job_id timeout_seconds snapshot")
        require(request["confirmed"] is True)
        seconds = request["timeout_seconds"]
        number(seconds)
        require(seconds <= 300)
        expiry = record["started_at"] + seconds
        signal.setitimer(signal.ITIMER_REAL, seconds)
        classification = request["classification"]
        require(classification in CLASSES)
        snapshot = request["snapshot"]
        changed = scope(snapshot, expected)
        reviewer = None
        if require_assessment or "assessment" in snapshot:
            from . import review_code, review_privacy, review_security
            require(snapshot["assessment"]["role"] == role)
            reviewer = {"code": review_code, "privacy": review_privacy, "security": review_security}[role]
        config = cluster.instance_config("review")
        policy = config["policy"]
        settings = json.loads(policy)
        require(settings["projectId"] == expected["project_id"] and settings["policyRevision"] == expected["policy_revision"])
        if reviewer:
            record["classification"] = classification
            blockers = reviewer.validate(snapshot, classification)
            if blockers:
                items = normalize(blockers, changed, snapshot["rules"])
                require(any(item["severity"] in ("high", "critical") for item in items))
                record.update(status="hold", findings=items, decision_source="policy")
                return dict(record, finished_at=int(time.time()))
        route = settings["routes"][classification]
        require(route["location"] == "local" or (route["location"] == "cloud" and classification != "restricted"))
        text(route["model"], 128)
        record["model"] = route["model"]
        record["classification"] = classification
        name = actor_name(expiry, classification, policy)
        binding = digest([expected, role, name, request["job_id"]])
        payload = encode(dict(binding=binding, role=role, snapshot=snapshot))
        require(len(payload) <= MAX_INPUT and time.time() < expiry)
        with fresh_actor(cluster, config, name, expiry) as uid:
            answer = dispatch(cluster, name, uid, payload, expiry)
            if reviewer:
                validate_answer(answer, binding, changed)
                items = normalize(reviewer.assess(snapshot, answer), changed, snapshot["rules"])
            else:
                items = findings(answer, binding, changed, snapshot["rules"])
        require(time.time() < expiry)
        status = "hold" if any(item["severity"] in ("high", "critical") for item in items) else "pass"
        record.update(status=status, coverage=sorted(changed), findings=items)
        if reviewer:
            record["decision_source"] = "actor"
    except (KeyError, TypeError, ValueError, RecursionError, OSError, http.client.HTTPException, Refused):
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    return dict(record, finished_at=int(time.time()))


def main(*, require_assessment=False):
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGALRM, interrupt)
    try:
        request = decode(sys.stdin.buffer.read(MAX_INPUT + 1), MAX_INPUT)
        with os.fdopen(os.open(os.environ["TASK_REVIEW_RESULT"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
            record = run(request, Cluster.from_environment(), require_assessment=require_assessment)
            output.write(encode(record) + b"\n")
        if require_assessment:
            from .review_evidence import save
            save(record)
    except (KeyError, TypeError, ValueError, RecursionError, OSError):
        raise Refused("invalid review request or private result destination") from None
    say("Review " + record["status"])
