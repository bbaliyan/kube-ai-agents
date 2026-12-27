"""Runs one planning role: the Planner makes plan.json, the Architect makes decision.json.

Why a program: no declarative resource joins the approved sources, a fresh actor for each attempt and a validated document.

The role gets one snapshot in an actor of its own, with no tool, credential or history. Its answer is data. This module
adds the identity and the classification, applies the contract of a handoff and reads every source again before it writes.
"""

import http.client
import json
import os
import secrets
import signal
import sys
import tempfile
import time

from . import settings
from .cluster import Cluster
from .errors import Refused
from .handoff import read_document, save
from .handoff_contract import (
    DECISION, MAX_ATTEMPTS, MAX_DOCUMENT_BYTES, PLAN, check_answers, check_decision, check_plan, need, written,
)
from .handoff_sources import Sources
from .log import say
from .review import MAX_INPUT, actor_name, digest, dispatch, encode, fresh_actor, interrupt

# The gate and the model gateway refuse an actor that lives longer.
MAX_SECONDS = 300
# Kept free at the end of an attempt, so a role that takes too long still loses its actor.
CLEANUP_SECONDS = 10
MIN_SECONDS = 30


class Incomplete(Refused):
    """The role needs more input. Another attempt with the same input cannot help."""


class Planner:
    kind, fields, bound = "plan", PLAN, {}

    def __init__(self, folder):
        pass

    def context(self, current):
        return {}

    def check(self, document, current):
        check_plan(document, current)

    def verify_inputs(self, folder):
        pass

    def recheck(self, folder, current):
        pass


class Architect:
    kind, fields = "decision", DECISION

    def __init__(self, folder):
        self.plan, self.answers = read_document(folder, "plan"), read_document(folder, "answers")
        self.task = settings.text("TASK_PLAN_TASK")
        self.bound = {"plan_digest": digest(self.plan), "answers_digest": digest(self.answers)}

    def context(self, current):
        check_answers(self.answers, self.plan, current)
        task = next((task for task in self.plan["tasks"] if task["id"] == self.task), None)
        need(task, "TASK_PLAN_TASK: the plan has no such task")
        need(not task["depends_on"], "TASK_PLAN_TASK: the task depends on another one. Merge that one and plan again")
        return {
            "plan": {name: self.plan[name] for name in PLAN}, "task": self.task,
            # Without the login of the person, which the role does not need.
            "answers": [{name: answer[name] for name in ("id", "question", "answer")} for answer in self.answers]}

    def check(self, document, current):
        check_decision(document, self.plan, self.answers, current)
        need(document["task"] == self.task, "decision: it is for another task")

    def verify_inputs(self, folder):
        need(digest(read_document(folder, "plan")) == digest(self.plan), "plan: it changed during execution")
        need(digest(read_document(folder, "answers")) == digest(self.answers), "answers: it changed during execution")

    def recheck(self, folder, current):
        self.verify_inputs(folder)
        check_answers(self.answers, self.plan, current)


ROLES = {"planner": Planner, "architect": Architect}


def approved_instance(cluster, current):
    """The gateway of the instance selects the model, so its route must be the one that the policy approves."""
    config = cluster.instance_config("review")
    policy = json.loads(config["policy"])
    need(policy["projectId"] == current.identity["project_id"], "the instance is for another project")
    need(policy["policyRevision"] == current.identity["policy_revision"], "the instance has another policy revision")
    route = policy["routes"].get(current.classification, {})
    need({name: route.get(name) for name in current.route} == current.route,
         "the instance has another model route than the policy approves")
    return config


class Run:
    def __init__(self, name, role, cluster, current, config, snapshot, seconds):
        self.name, self.role, self.cluster, self.current = name, role, cluster, current
        self.config, self.snapshot, self.seconds = config, snapshot, seconds

    def document(self, answer, binding, attempt):
        kind, fields = self.role.kind, self.role.fields
        need(isinstance(answer, dict) and set(answer) == {"binding", "status", *fields}, f"{kind}: a field is missing or unknown")
        need(answer["binding"] == binding, f"{kind}: the answer is for another run")
        if answer["status"] == "incomplete":
            raise Incomplete(f"{kind}: the role needs more input")
        document = {name: answer[name] for name in ("status", *fields)} | {
            "version": 1, "kind": kind, "classification": self.current.classification,
            "identity": self.current.identity | self.role.bound | {"attempt": attempt}}
        need(len(written(document)) <= MAX_DOCUMENT_BYTES, f"{kind}: it is too large")
        self.role.check(document, self.current)
        return document

    def attempt(self, number):
        """The valid document, or None after an answer that is missing or not valid.

        An error of the actor itself, such as a failed removal, leaves this function. Then no other attempt starts.
        """
        expiry = int(time.time()) + self.seconds
        actor = actor_name(expiry, self.current.classification, self.config["policy"])
        binding = digest([self.name, actor, self.current.identity | self.role.bound | {"attempt": number}, digest(self.snapshot),
                          secrets.token_hex(16)])
        payload = encode({"role": self.name, "binding": binding, "snapshot": self.snapshot})
        need(len(payload) <= MAX_INPUT, "the selected files and the request are too large")
        signal.setitimer(signal.ITIMER_REAL, self.seconds - CLEANUP_SECONDS)
        try:
            with fresh_actor(self.cluster, self.config, actor, expiry) as uid:
                try:
                    return self.document(dispatch(self.cluster, actor, uid, payload, expiry), binding, number)
                except Incomplete:
                    raise
                except Refused as refusal:
                    reason = refusal
                except (KeyError, TypeError, ValueError, RecursionError, OSError, http.client.HTTPException):
                    reason = "the role gave no valid answer in time"
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        say(f"Attempt {number} of {MAX_ATTEMPTS} failed: {reason}")
        return None


def run(name, folder, seconds):
    role = ROLES[name](folder)
    need(not os.path.lexists(os.path.join(folder, f"{role.kind}.json")), f"{role.kind}.json exists")
    with tempfile.TemporaryDirectory() as work:
        sources = Sources(os.path.join(work, "repo"))
        current = sources.current()
        context = role.context(current)
        cluster = Cluster.from_environment()
        config = approved_instance(cluster, current)
        snapshot = {"request": current.request, "files": sources.contents(current.files), "owners": sorted(current.owners)} | context
        attempts = Run(name, role, cluster, current, config, snapshot, seconds)
        document = None
        for number in range(1, MAX_ATTEMPTS + 1):
            if number > 1:
                latest = sources.current()
                need(latest.identity == current.identity,
                     f"{role.kind}: the sources changed between attempts")
                need(approved_instance(cluster, latest) == config,
                     f"{role.kind}: the instance configuration changed between attempts")
                role.recheck(folder, latest)
            document = attempts.attempt(number)
            if document is not None:
                break
        need(document, f"{role.kind}: no attempt gave a valid document. A person must write it or change the request")
        # Again, because a person can change the ticket, merge or answer while the role runs.
        latest = sources.current()
        role.check(document, latest)
        need(approved_instance(cluster, latest) == config,
             f"{role.kind}: the instance configuration changed during execution")
        role.verify_inputs(folder)
    save(folder, role.kind, document)
    say(f"The {role.kind} is ready: {document['status']}, {digest(document)}")


def main(name):
    signal.signal(signal.SIGALRM, interrupt)
    # A canceled job gets SIGTERM. The exit removes the actor and starts no other attempt.
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: sys.exit(1))
    seconds = settings.number("TASK_PLANNING_SECONDS", MAX_SECONDS)
    need(MIN_SECONDS <= seconds <= MAX_SECONDS, f"TASK_PLANNING_SECONDS is not {MIN_SECONDS} to {MAX_SECONDS}")
    run(name, settings.text("TASK_HANDOFF_DIR"), seconds)
