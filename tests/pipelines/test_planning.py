"""The steps planner and architect against a GitLab, real Git objects, a cluster and a synthetic role."""

import contextlib
import copy
import io
import json
import os
import signal
import sys
from unittest.mock import Mock, patch

import handoffs
from task_tools import main, planning, review
from task_tools.handoff_contract import DECISION, PLAN
from task_tools.review import digest
from test_handoff_sources import POLICY_COMMIT, policy
from world import WorldCase

FIELDS = {"planner": PLAN, "architect": DECISION}
KINDS = {"planner": "plan", "architect": "decision"}
SECRET = "synthetic-private-value"


class Planning(WorldCase):
    def setUp(self):
        super().setUp()
        self.project.files |= {"src/orders/discount.py": "limit = 'café'\n", "src/orders/total.py": "total\n"}
        self.base = self.move(self.project.files)
        self.request = handoffs.example("request")
        self.text = {name: self.request[name] for name in ("title", "description")}
        self.gitlab.tickets[7] = {"state": "opened"} | self.text
        self.request |= {"ticket": 7, "base_commit": self.base, "files": {
            path: blob and self.project.git("rev-parse", f"{self.base}:{path}") for path, blob in self.request["files"].items()}}
        self.identity = handoffs.identity_of(self.request)
        self.documents = handoffs.documents()
        handoffs.bind(self.documents, self.identity)
        self.set_routes(handoffs.ROUTE)
        for name in ("plan", "answers"):
            self.save(name)
        self.add_owner_records()
        self.answers, self.sent, self.names = [], [], []
        for number in (signal.SIGALRM, signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        self.addCleanup(signal.setitimer, signal.ITIMER_REAL, 0)

    def move(self, files, *parents):
        commit = self.project.commit(files, *(parents or (self.project.base,)))
        self.project.git("update-ref", "refs/heads/main", commit)
        return commit

    def set_routes(self, approved, instance=None, **changes):
        self.gitlab.policies["platform/policy", "handoff-policy.json", POLICY_COMMIT] = json.dumps(
            policy(routes={"internal": approved})).encode()
        settings = {"projectId": 101, "policyRevision": POLICY_COMMIT, "routes": {"internal": instance or approved}} | changes
        self.cluster.change(review={
            "template": "review-template", "egress-policy.yaml": "model only", "policy": json.dumps(settings)})

    def save(self, name):
        with open(self.file(f"job/{name}.json"), "w") as file:
            json.dump(self.documents[name], file)

    def add_owner_records(self):
        for (kind, document, item), (content, by) in handoffs.records(self.documents).items():
            self.gitlab.next_id += 1
            record = {"version": 1, "kind": kind, "document": document, "item": item, "content": content, "by": by}
            self.gitlab.notes[self.gitlab.next_id] = {
                "id": self.gitlab.next_id, "issue": 1, "body": "handoff-owner-v1:" + json.dumps(record), "author": {"id": 900}}

    def body(self, role, **changes):
        """What a role returns, without its binding."""
        document = self.documents[KINDS[role]]
        return copy.deepcopy({name: document[name] for name in ("status", *FIELDS[role])}) | changes

    def role(self, cluster, name, uid, payload, expiry):
        """The synthetic role. Its actor and its egress policy must be there, and no other actor."""
        state = self.cluster.read()
        self.assertEqual((list(state["actors"]), state["policies"]), ([name], {name: "model only"}))
        self.assertEqual((state["actors"][name]["template"], state["actors"][name]["metadata"]["uid"]), ("review-template", uid))
        self.sent.append(json.loads(payload))
        self.names.append(name)
        answer = self.answers.pop(0)
        answer = answer() if callable(answer) else answer
        if isinstance(answer, dict):
            return {"binding": self.sent[-1]["binding"]} | answer
        return answer

    def run_role(self, role, *answers, **variables):
        self.answers = list(answers)
        env = {
            "PATH": f"{self.cluster.bin}:{os.environ['PATH']}", "HOME": "/tmp", "STUB_STATE": self.cluster.file,
            "TASK_GITLAB_URL": self.gitlab.url, "TASK_CA_FILE": self.ca, "TASK_INSTANCE": "demo", "TASK_NAMESPACE": "demo-ns",
            "TASK_PROJECT": "group/repo", "TASK_GITLAB_TOKEN_FILE": self.file("token"), "TASK_AUDIT_ISSUE": "1", "TASK_TICKET": "7",
            "TASK_HANDOFF_DIR": self.file("job"), "TASK_BASE_COMMIT": self.base, "TASK_SELECTED_PATHS": " ".join(self.request["files"]),
            "TASK_POLICY_PROJECT": "platform/policy", "TASK_POLICY_REVISION": POLICY_COMMIT,
            "TASK_POLICY_TOKEN_FILE": self.file("token"), "TASK_PLAN_TASK": "T1"} | variables
        log = io.StringIO()
        with patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", ["task-tools", role]), \
                patch.object(planning, "dispatch", self.role), contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            code = main.main()
        self.log = log.getvalue()
        self.assertEqual({method for method, _ in self.gitlab.calls} - {"GET"}, set())
        self.assertNotIn(SECRET, self.log)
        return code

    def result(self, role):
        return self.file(f"job/{KINDS[role]}.json")

    def remove_result(self, role):
        if role == "architect":
            self.save("plan")  # An earlier run of the Planner in the same test replaced it.
        if os.path.exists(self.result(role)):
            os.remove(self.result(role))

    def stopped(self, message, role, *answers, actors=0, **variables):
        """Refused, with no document and no actor left."""
        self.remove_result(role)
        self.sent, self.names = [], []
        self.assertEqual(self.run_role(role, *answers, **variables), 1, self.log)
        self.assertRegex(self.log, message)
        self.assertFalse(os.path.exists(self.result(role)))
        self.assertEqual(len(self.names), actors)
        self.assertEqual(self.cluster.read()["actors"], {})

    def test_the_planner(self):
        self.remove_result("planner")
        self.assertEqual(self.run_role("planner", self.body("planner")), 0, self.log)
        with open(self.result("planner")) as file:
            plan = json.load(file)
        self.assertEqual(plan, self.documents["plan"])
        self.assertEqual(self.log, f"The plan is ready: needs_human, {digest(plan)}\n")
        self.assertEqual(os.stat(self.result("planner")).st_mode & 0o777, 0o600)
        self.assertEqual(self.sent, [{"role": "planner", "binding": self.sent[0]["binding"], "snapshot": {
            "request": self.text, "owners": ["module owner", "product owner"],
            "files": {"src/orders/discount.py": "limit = 'café'\n", "src/orders/total.py": "total\n", "tests/test_discount.py": None}}}])
        self.assertRegex(self.names[0], r"^r-[0-9]{10}-internal-[0-9a-f]{16}-[0-9a-f]{20}$")
        self.assertEqual(self.cluster.read()["actors"], {})
        self.assertEqual(self.run_role("planner"), 1)
        self.assertIn("plan.json exists", self.log)

    def test_the_architect(self):
        self.remove_result("architect")
        self.assertEqual(self.run_role("architect", self.body("architect")), 0, self.log)
        with open(self.result("architect")) as file:
            self.assertEqual(json.load(file), self.documents["decision"])
        snapshot = self.sent[0]["snapshot"]
        self.assertEqual(set(snapshot), {"request", "files", "owners", "plan", "answers", "task"})
        self.assertEqual(snapshot["plan"], {name: self.documents["plan"][name] for name in PLAN})
        self.assertEqual((snapshot["task"], [set(item) for item in snapshot["answers"]]), ("T1", [{"id", "question", "answer"}]))
        for private in ("example-owner", "example-developer", handoffs.ASSIGNER, POLICY_COMMIT, "example-1"):
            self.assertNotIn(private, json.dumps(self.sent))

    def test_the_documents_make_a_handoff(self):
        self.save("confirmations")
        self.assertEqual(self.run_role("architect", self.body("architect")), 0, self.log)
        self.ok("handoff", TASK_HANDOFF_DIR=".", TASK_BASE_COMMIT=self.base, TASK_SELECTED_PATHS=" ".join(self.request["files"]),
                TASK_POLICY_PROJECT="platform/policy", TASK_POLICY_REVISION=POLICY_COMMIT, TASK_POLICY_TOKEN_FILE=self.file("token"))

    def test_each_attempt_has_a_fresh_actor(self):
        def late():
            raise TimeoutError

        for role in FIELDS:
            with self.subTest(role):
                self.remove_result(role)
                self.sent, self.names = [], []
                self.assertEqual(self.run_role(role, late, self.body(role, status="complete"), self.body(role)), 0, self.log)
                with open(self.result(role)) as file:
                    self.assertEqual(json.load(file)["identity"]["attempt"], 3)
                self.assertEqual((len(set(self.names)), len({sent["binding"] for sent in self.sent})), (3, 3))
                self.assertEqual([sent["snapshot"] for sent in self.sent], [self.sent[0]["snapshot"]] * 3)
                self.assertIn("Attempt 2 of 3 failed", self.log)

    def test_three_attempts_are_the_limit(self):
        for role in FIELDS:
            with self.subTest(role):
                self.stopped("no attempt gave a valid document", role, *[{"status": SECRET}] * 4, actors=3)
                self.assertEqual(len(self.answers), 1)

    def test_an_answer_that_is_not_valid(self):
        question = {"id": "Q1", "text": "Why?", "blocking": True, "owner": "module owner"}
        plan, decision = self.body("planner"), self.body("architect")
        for role, label, answer in (
            ("planner", "list", []),
            ("planner", "binding", plan | {"binding": "replay"}),
            ("planner", "identity", plan | {"identity": self.identity}),
            ("planner", "missing", {name: value for name, value in plan.items() if name != "goal"}),
            ("planner", "status", plan | {"status": []}),
            ("planner", "owner", plan | {"questions": [question | {"owner": SECRET}]}),
            ("planner", "criterion", plan | {"acceptance": []}),
            ("planner", "hidden text", plan | {"goal": "a\u202eb"}),
            ("planner", "surrogate", plan | {"goal": "\ud800"}),
            ("planner", "size", plan | {"goal": "x" * 65_536}),
            ("architect", "path", decision | {"paths": ["src/app.py"]}),
            ("architect", "task", decision | {"task": "T2"}),
            ("architect", "ID of the plan", decision | {"questions": [question]}),
            ("architect", "no test", decision | {"tests": []}),
        ):
            with self.subTest(f"{role}: {label}"):
                self.stopped("no attempt gave a valid document", role, *[answer] * 3, actors=3)

    def test_an_incomplete_role_gets_no_other_attempt(self):
        for role, fields in FIELDS.items():
            with self.subTest(role):
                empty = {name: "" if form == "text" else [] for name, form in fields.items()}
                self.stopped("the role needs more input", role, {"status": "incomplete"} | empty, actors=1)

    def test_no_actor_without_an_approved_route(self):
        route = handoffs.ROUTE
        for label, message, approved, instance, changes in (
            ("model", "another model route", route, route | {"model": "example-2"}, {}),
            ("address", "another model route", route, route | {"url": "https://other.example.test/v1"}, {}),
            ("location", "another model route", route, route | {"location": "local"}, {}),
            ("no route", "another model route", route, None, {"routes": {"public": route}}),
            ("project", "for another project", route, None, {"projectId": 102}),
            ("revision", "another policy revision", route, None, {"policyRevision": "5" * 40}),
        ):
            with self.subTest(label):
                self.set_routes(approved, instance, **changes)
                self.stopped(message, "planner")
                self.assertFalse(any(name == "kubectl-ate" for name, *_ in self.cluster.read()["calls"]))

    def test_the_classification(self):
        route = handoffs.ROUTE
        for label, message, change in (
            ("unknown", "classification is unknown", {"classification": "secret"}),
            ("missing route", "no approved route", {"classification": "public"}),
            ("restricted cloud", "location that its classification does not allow", {"classification": "restricted", "routes": {"restricted": route}}),
        ):
            with self.subTest(label):
                self.gitlab.calls.clear()
                self.gitlab.policies["platform/policy", "handoff-policy.json", POLICY_COMMIT] = json.dumps(policy(**change)).encode()
                self.stopped(message, "planner")
                self.assertFalse(any("issues" in path for _, path in self.gitlab.calls), "the request was read")
                self.assertEqual(self.cluster.read()["calls"], [])

    def test_restricted_input_stays_on_the_local_route(self):
        local = {"restricted": handoffs.ROUTE | {"location": "local"}, "internal": handoffs.ROUTE}
        self.set_routes(handoffs.ROUTE, routes=local)
        self.gitlab.policies["platform/policy", "handoff-policy.json", POLICY_COMMIT] = json.dumps(
            policy(classification="restricted", routes=local)).encode()
        self.remove_result("planner")
        self.assertEqual(self.run_role("planner", self.body("planner")), 0, self.log)
        self.assertIn("-restricted-", self.names[0])

    def test_a_model_change_needs_only_configuration(self):
        for role in FIELDS:
            sent = []
            for route in (handoffs.ROUTE, {"model": "example-2", "url": "http://model.demo.svc/v1", "location": "local"}):
                with self.subTest(role, model=route["model"]):
                    self.set_routes(route)
                    self.remove_result(role)
                    self.sent = []
                    self.assertEqual(self.run_role(role, self.body(role)), 0, self.log)
                    sent.append([{"role": item["role"], "snapshot": item["snapshot"]} for item in self.sent])
            self.assertEqual(sent[0], sent[1])

    def test_a_failed_model_reaches_no_other_route(self):
        def failed():
            raise ValueError(SECRET)

        self.set_routes(handoffs.ROUTE, routes={"internal": handoffs.ROUTE, "public": handoffs.ROUTE | {"model": "example-2"}})
        self.stopped("no attempt gave a valid document", "planner", *[failed] * 3, actors=3)
        self.assertEqual({name.split("-")[2] for name in self.names}, {"internal"})
        self.assertEqual(len({name.split("-")[3] for name in self.names}), 1)

    def test_the_architect_needs_an_answered_plan(self):
        with self.subTest("another task"):
            self.stopped("the plan has no such task", "architect", TASK_PLAN_TASK="T2")
        with self.subTest("a record that is missing"):
            notes, self.gitlab.notes = self.gitlab.notes, {}
            self.stopped("no current record that an assigner", "architect")
            self.gitlab.notes = notes
        with self.subTest("an open question"):
            self.documents["answers"] = []
            self.save("answers")
            self.stopped("a recorded one is missing", "architect")
        with self.subTest("a task that waits for another one"):
            self.documents = handoffs.documents()
            plan = self.documents["plan"]
            plan["tasks"].append({"id": "T2", "title": "Next", "acceptance": ["A1"], "depends_on": ["T1"]})
            handoffs.bind(self.documents, self.identity)
            self.save("plan")
            self.save("answers")
            self.add_owner_records()
            self.stopped("depends on another one", "architect", TASK_PLAN_TASK="T2")
        self.assertEqual(self.cluster.read()["calls"], [])

    def test_a_source_that_changes_while_the_role_runs(self):
        for role in FIELDS:
            with self.subTest(role):
                def answer(role=role):
                    self.gitlab.tickets[7]["description"] = "Another text."
                    return self.body(role)

                self.stopped("it is stale", role, answer, actors=1)
                self.gitlab.tickets[7] |= self.text

    def test_a_source_change_between_attempts_stops_the_job(self):
        """Sources changed during a failed attempt must block the retry, not reuse the stale snapshot."""
        for role in FIELDS:
            with self.subTest(role):
                def bad_then_change():
                    self.gitlab.tickets[7]["description"] = "Another text."
                    return {"status": SECRET}

                self.stopped("the sources changed between attempts", role, bad_then_change, actors=1)
                self.gitlab.tickets[7] |= self.text

    def test_answers_replaced_during_architect_execution_stops_the_job(self):
        """Replaced answers.json after the role runs must be caught before the decision is saved."""
        old_answers = self.documents["answers"]

        def answer_and_replace():
            new_answers = copy.deepcopy(old_answers)
            new_answers[0]["answer"] = "Changed answer."
            with open(self.file("job/answers.json"), "w") as f:
                json.dump(new_answers, f)
            return self.body("architect")

        self.stopped("answers: it changed during execution", "architect", answer_and_replace, actors=1)

    def test_revoked_owner_records_between_attempts_stop_the_architect(self):
        """Revoked answer approval records between attempts must block the retry."""
        def bad_then_revoke():
            self.gitlab.notes = {}
            return {"status": SECRET}

        self.stopped("no current record", "architect", bad_then_revoke, actors=1)

    def test_route_change_between_attempts_stops_the_job(self):
        """An instance route change between attempts must block the retry."""
        for role in FIELDS:
            with self.subTest(role):
                def bad_then_change_route():
                    self.set_routes(handoffs.ROUTE, handoffs.ROUTE | {"model": "example-2"})
                    return {"status": SECRET}

                self.stopped("another model route", role, bad_then_change_route, actors=1)
                self.set_routes(handoffs.ROUTE)

    def test_on_disk_plan_edit_between_attempts_stops_the_architect(self):
        """An on-disk plan edit between attempts must block the retry."""
        def bad_then_edit():
            with open(self.file("job/plan.json")) as f:
                plan = json.load(f)
            plan["goal"] = "Changed goal."
            with open(self.file("job/plan.json"), "w") as f:
                json.dump(plan, f)
            return {"status": SECRET}

        self.stopped("plan: it changed during execution", "architect", bad_then_edit, actors=1)
        self.save("plan")

    def test_the_selected_files(self):
        for label, content, message in (
            ("binary", b"\xff\xfe", "not UTF-8 text"), ("null", "a\0b", "not UTF-8 text"), ("large", "x" * (512 << 10), "too large"),
            ("large with the rest", "x" * ((512 << 10) - 10), "too large"),
        ):
            with self.subTest(label):
                self.base = self.move(self.project.files | {"src/data.txt": content})
                self.stopped(message, "planner", TASK_SELECTED_PATHS="src/data.txt")

    def test_a_failure_of_the_actor_starts_no_other_attempt(self):
        for call, actors in (("kubectl-ate create actor", 0), ("kubectl-ate create egress-policy", 0)):
            with self.subTest(call):
                self.cluster.change(fail={call: "Error: rpc error: code = Unavailable desc = x"})
                self.stopped("REFUSED: the (new actor|egress policy)", "planner", self.body("planner"), actors=actors)
                self.assertEqual(self.creations(), 1)
        with self.subTest("removal"):
            self.remove_result("planner")
            self.names = []
            self.cluster.change(calls=[], fail={"kubectl-ate delete actor": "Error: rpc error: code = Unavailable desc = x"})
            self.assertEqual(self.run_role("planner", self.body("planner")), 1)
            self.assertIn("the removal of the actor", self.log)
            self.assertFalse(os.path.exists(self.result("planner")))
            self.assertEqual(self.creations(), 1)

    def creations(self):
        calls = self.cluster.read()["calls"]
        self.cluster.change(calls=[])
        return sum(name == "kubectl-ate" and "create" in args and "actor" in args for name, args, _ in calls)

    def test_a_canceled_job(self):
        self.remove_result("planner")
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(number.name), self.assertRaises(SystemExit) as stop:
                self.names = []
                self.run_role("planner", lambda number=number: signal.raise_signal(number))
            self.assertEqual((stop.exception.code, len(self.names)), (1, 1))
            self.assertEqual(self.cluster.read()["actors"], {})
            self.assertFalse(os.path.exists(self.result("planner")))
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)

    def test_the_time_limit(self):
        left = []

        def slow():
            left.append(signal.getitimer(signal.ITIMER_REAL)[0])
            signal.raise_signal(signal.SIGALRM)

        self.stopped("no attempt gave a valid document", "planner", *[slow] * 3, actors=3, TASK_PLANNING_SECONDS="60")
        self.assertTrue(all(0 < seconds <= 50 for seconds in left), left)
        for seconds in ("29", "301"):
            self.stopped("TASK_PLANNING_SECONDS is not", "planner", TASK_PLANNING_SECONDS=seconds)

    def test_the_request_to_the_gate(self):
        connection = Mock()
        connection.getresponse.return_value = Mock(status=200, read=lambda limit: json.dumps({
            "binding": json.loads(connection.request.call_args.args[2])["binding"]} | self.body("planner")).encode())
        self.remove_result("planner")
        with patch.object(self, "role", review.dispatch), patch.object(review.http.client, "HTTPConnection", return_value=connection) as gate:
            self.assertEqual(self.run_role("planner"), 0, self.log)
        self.assertEqual(gate.call_args.args, ("demo-task-gate.demo-ns.svc", 8084))
        method, path, _, headers = connection.request.call_args.args
        self.assertEqual(method, "POST")
        self.assertRegex(path, "^/r-")
        self.assertEqual(set(headers), {"X-Review-UID", "Content-Type"})
