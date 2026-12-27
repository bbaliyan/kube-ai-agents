"""The synthetic example of a handoff, and what a role run, an owner and the trusted job do to it."""

import hashlib
import json
from pathlib import Path

import support  # noqa: F401  sets the import path of task_tools
from task_tools.handoff_contract import Current
from task_tools.review import digest

FOLDER = Path(__file__).parent / "handoff"
NAMES = ("plan", "answers", "decision", "confirmations")


def example(name):
    return json.loads((FOLDER / f"{name}.json").read_bytes())


def documents():
    return {name: example(name) for name in NAMES}


def identity_of(request):
    return {name: request[name] for name in ("project_id", "ticket", "base_commit", "policy_revision")} | {
        "request_digest": "sha256:" + hashlib.sha256(f"{request['title']}\n{request['description']}".encode()).hexdigest(),
        "files_digest": digest(request["files"])}


def bind(documents, identity):
    """New role runs and a new confirmation for changed inputs."""
    plan, answers, decision, confirmations = documents.values()
    plan["identity"].update(identity)
    decision["identity"].update(identity, plan_digest=digest(plan), answers_digest=digest(answers))
    for item in confirmations:
        item["decision_digest"] = digest(decision)


def records(documents):
    """The owners gave exactly these answers and confirmations."""
    return {(kind, digest(item["id"])): (digest(item), item["by"])
            for kind, name in (("answer", "answers"), ("confirmation", "confirmations")) for item in documents[name]}


def current(request, documents):
    return Current(identity_of(request), request["classification"], request["owners"], request["files"], records(documents))
