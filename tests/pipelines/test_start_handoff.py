"""The step start with a ticket that holds a handoff. The records are written here as the protected handoff job writes them."""

import base64
import copy
import hashlib
import json
import os

import handoffs
from task_tools import handoff_contract
from task_tools.review import digest, encode
from test_handoff_sources import POLICY_COMMIT, policy
from world import WorldCase

AUTHOR, START_BOT = 901, 900
REQUEST, TICKET, OTHER_TICKET = 7, 8, 9
OWNER_RECORD, TICKET_RECORD, MARKER = "handoff-owner-v1:", "handoff-ticket-v1:", "handoff-v1:"
# Only a test changes the place of the policy token. No variable of a job can.
RUN = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from task_tools import handoff_approval, main
handoff_approval.POLICY_TOKEN_FILE = sys.argv.pop(1)
sys.exit(main.main())
"""


class Handoff(WorldCase):
    def setUp(self):
        super().setUp()
        self.project.files |= {"src/orders/discount.py": "limit\n", "src/orders/total.py": "total\n"}
        self.base = self.move(self.project.files)
        request = handoffs.example("request")
        self.gitlab.tickets[REQUEST] = {
            "iid": REQUEST, "state": "opened", "author": {"id": 42}, "title": request["title"], "description": request["description"]}
        self.request = request | {"ticket": REQUEST, "base_commit": self.base, "files": {
            path: blob and self.project.git("rev-parse", f"{self.base}:{path}") for path, blob in request["files"].items()}}
        self.set_policy()
        self.settings = {
            "projectId": 101, "auditAuthorId": AUTHOR, "policyProject": "platform/policy", "policyRevision": POLICY_COMMIT,
            "policyFile": "handoff-policy.json", "alias": "mock", "route": handoffs.ROUTE}
        self.enable()
        self.documents = handoffs.documents()
        handoffs.bind(self.documents, handoffs.identity_of(self.request))
        self.handoff = self.approve(TICKET)

    def move(self, files, *parents):
        commit = self.project.commit(files, *(parents or (self.project.base,)))
        self.project.git("update-ref", "refs/heads/main", commit)
        return commit

    def set_policy(self, **changes):
        self.gitlab.policies["platform/policy", "handoff-policy.json", POLICY_COMMIT] = json.dumps(policy(**changes)).encode()

    def enable(self, **changes):
        self.configure(handoff=json.dumps(self.settings | changes))

    def configure(self, **changes):
        config = self.cluster.read()["config"] | changes
        self.cluster.change(config={name: value for name, value in config.items() if value is not None})

    def note(self, prefix, record, author=AUTHOR):
        self.gitlab.next_id += 1
        self.gitlab.notes[self.gitlab.next_id] = {
            "id": self.gitlab.next_id, "issue": 1, "body": prefix + encode(record).decode(), "author": {"id": author}}
        return self.gitlab.next_id

    def approve(self, issue):
        """The owner records, the reservation, the ticket and its approval, in this order."""
        for (kind, document, item), (content, by) in handoffs.records(self.documents).items():
            self.note(OWNER_RECORD, {"version": 1, "kind": kind, "document": document, "item": item, "content": content, "by": by})
        handoff = handoff_contract.assemble(handoffs.current(self.request, self.documents), *self.documents.values())
        ticket = {"iid": issue, "state": "opened", "confidential": True, "author": {"id": AUTHOR},
                  "title": f"Handoff for ticket {REQUEST}", "description": MARKER + base64.urlsafe_b64encode(encode(handoff)).decode()}
        identity = handoff["identity"]
        record = {
            "version": 1, "kind": "reserved", "handoff": digest(handoff), "identity": identity,
            "answers_digest": digest(self.documents["answers"]), "task": digest(handoff["task"]),
            "route": digest({"classification": "internal", **handoffs.ROUTE}), "owner_records": self.pin(identity), "issue": None,
            "text": "sha256:" + hashlib.sha256(f"{ticket['title']}\n{ticket['description']}".encode()).hexdigest(),
            "by": handoffs.ASSIGNER, "by_id": "41", "job": "5001"}
        self.note(TICKET_RECORD, record)
        self.gitlab.tickets[issue] = ticket
        self.approval = record | {"kind": "approved", "issue": issue}
        self.approved_at = self.note(TICKET_RECORD, self.approval)
        return handoff

    def pin(self, identity):
        found = [[number, json.loads(note["body"].removeprefix(OWNER_RECORD))]
                 for number, note in sorted(self.gitlab.notes.items()) if note["body"].startswith(OWNER_RECORD)]
        return digest([item for item in found if item[1]["document"] in (identity["plan_digest"], identity["decision_digest"])])

    def command(self, name):
        tools = os.environ.get("TASK_TOOLS", "/usr/local/lib/task-tools")
        return ["python3", "-I", "-B", "-c", RUN, tools, self.file("token"), name]

    def step(self, name, token=None, **variables):
        return super().step(name, token, **{"TASK_TICKET": str(TICKET)} | variables)

    def stopped(self, message, **variables):
        """Refused before the actor. Nothing is written, and no text of the handoff is in the log."""
        self.gitlab.calls.clear()
        self.cluster.change(calls=[])
        result = self.refused("start", message, **variables)
        self.assertEqual({method for method, _ in self.gitlab.calls} - {"GET"}, set())
        self.assertFalse([call for call in self.cluster.read()["calls"] if call[0] == "kubectl-ate"])
        self.assertNotIn(self.handoff["goal"], result.stdout + result.stderr)
        self.assertNotIn(MARKER, result.stdout + result.stderr)

    def rolled_back(self, message):
        """Refused after the actor. The actor, its policy and both notes are gone."""
        notes = {number for number, note in self.gitlab.notes.items() if note["author"]["id"] == START_BOT}
        self.refused("start", message)
        state = self.cluster.read()
        self.assertTrue([call for call in state["calls"] if call[0] == "kubectl-ate" and "create" in call[1]])
        self.assertEqual((state["actors"], state["policies"], state["tasks"]), ({}, {}, {}))
        self.assertEqual({number for number, note in self.gitlab.notes.items() if note["author"]["id"] == START_BOT}, notes)

    def on_start_note(self, change):
        """The change happens when start writes its first note, so after it made the actor."""
        def call(method, path):
            if (method, path) == ("POST", "issues/1/notes"):
                self.gitlab.on_call = lambda *_: None
                change()
        self.gitlab.on_call = call

    def test_an_approved_handoff_starts_at_its_base(self):
        head = self.move(self.project.files | {"README.md": "new\n"}, self.base)
        self.assertNotEqual(head, self.base)
        result = self.ok("start")
        state = self.cluster.read()
        [(task, record)] = state["tasks"].items()
        self.assertEqual(list(state["actors"]), [f"{task}-{self.base}"])
        spec = record["spec"]
        self.assertEqual((spec["baseCommit"], spec["ticket"], spec["ticketHash"]), (self.base, TICKET, self.approval["text"]))
        self.assertEqual((spec["requesterLogin"], spec["model"]), ("ann", "mock"))
        self.assertIn(digest(self.handoff), result.stdout)
        self.assertNotIn(self.handoff["goal"], result.stdout)

    def test_an_ordinary_ticket_starts_at_the_head(self):
        self.gitlab.notes.clear()
        for label, handoff in (("enabled", json.dumps(self.settings)), ("disabled", None)):
            with self.subTest(label):
                self.configure(handoff=handoff)
                self.gitlab.calls.clear()
                self.cluster.change(tasks={}, actors={})
                self.ok("start", TASK_TICKET=str(REQUEST))
                [record] = self.cluster.read()["tasks"].values()
                self.assertEqual((record["spec"]["baseCommit"], record["spec"]["ticket"]), (self.base, REQUEST))
                self.assertFalse([path for _, path in self.gitlab.calls if "policy" in path])

    def test_a_disabled_instance_takes_no_marker(self):
        self.configure(handoff=None)
        ticket = self.gitlab.tickets[TICKET]
        for text in (ticket["description"], "Please\n  " + ticket["description"], MARKER):
            with self.subTest(text[:12]):
                self.gitlab.tickets[TICKET] = ticket | {"description": text}
                self.stopped("this instance takes none")
        self.gitlab.tickets[TICKET] = ticket | {"description": "The word handoff-v1: is in this text."}
        self.ok("start")

    def test_a_marker_is_no_approval(self):
        with self.subTest("a copy of a person"):
            self.gitlab.tickets[OTHER_TICKET] = self.gitlab.tickets[TICKET] | {"iid": OTHER_TICKET, "author": {"id": 42}}
            self.stopped("another author", TASK_TICKET=str(OTHER_TICKET))
        with self.subTest("a copy of the bot"):
            self.gitlab.tickets[OTHER_TICKET]["author"] = {"id": AUTHOR}
            self.stopped("no approval", TASK_TICKET=str(OTHER_TICKET))
        del self.gitlab.notes[self.approved_at]
        with self.subTest("a reservation only"):
            self.stopped("no approval")
        with self.subTest("the token of the start wrote it"):
            self.note(TICKET_RECORD, self.approval, author=START_BOT)
            self.stopped("no approval")

    def test_the_ticket(self):
        ticket = self.gitlab.tickets[TICKET]
        altered = MARKER + base64.urlsafe_b64encode(encode(self.handoff | {"goal": "Another goal."})).decode()
        for label, message, change in (
            ("removed marker", "another text", {"description": ticket["description"].removeprefix(MARKER)}),
            ("ordinary text", "another text", {"description": "Do something else."}), ("no text", "another text", {"description": None}),
            ("added text", "another text", {"description": ticket["description"] + "\nAlso this."}),
            ("altered handoff", "another text", {"description": altered}), ("title", "another text", {"title": "Another title"}),
            ("public", "not confidential", {"confidential": False}), ("closed", "is closed", {"state": "closed"}),
        ):
            with self.subTest(label):
                self.gitlab.tickets[TICKET] = ticket | change
                self.stopped(message)

    def test_an_approval_for_another_content(self):
        ticket = self.gitlab.tickets[TICKET]
        identity = self.approval["identity"]
        for label, message, change in (
            ("handoff", "two tickets|no reservation", {"handoff": digest("x")}), ("task", "for another handoff", {"task": digest("T9")}),
            ("base", "for another handoff", {"identity": identity | {"base_commit": self.project.base}}),
            ("text", "another text", {"text": digest("x")}), ("route", "another model route", {"route": digest("x")}),
            ("approver", "no assigner", {"by": "example-owner"}), ("ticket", "two tickets", {"issue": OTHER_TICKET}),
            ("extra field", "not valid", {"extra": 1}), ("number", "not valid", {"issue": True}), ("commit", "not valid", {"identity": identity | {"base_commit": "main"}}),
        ):
            with self.subTest(label):
                number = self.note(TICKET_RECORD, self.approval | change)
                self.stopped(message)
                del self.gitlab.notes[number]
        with self.subTest("not JSON"):
            self.gitlab.notes[self.note(TICKET_RECORD, {})]["body"] = TICKET_RECORD + "{"
            self.stopped("a ticket record")
        self.gitlab.notes.popitem()
        with self.subTest("a text that is no handoff"):
            text = MARKER + "bm8="
            self.gitlab.tickets[TICKET] = ticket | {"description": text}
            self.note(TICKET_RECORD, self.approval | {
                "text": "sha256:" + hashlib.sha256(f"{ticket['title']}\n{text}".encode()).hexdigest()})
            self.stopped("the handoff")

    def test_the_reservation(self):
        reserved = next(number for number, note in self.gitlab.notes.items() if '"reserved"' in note["body"])
        note = self.gitlab.notes.pop(reserved)
        self.stopped("no reservation before it")
        self.gitlab.next_id += 1
        self.gitlab.notes[self.gitlab.next_id] = note | {"id": self.gitlab.next_id}
        self.stopped("no reservation before it")

    def second_handoff(self):
        documents = copy.deepcopy(self.documents)
        self.documents["plan"]["goal"] = "Another goal."
        handoffs.bind(self.documents, handoffs.identity_of(self.request))
        self.approve(OTHER_TICKET)
        return documents

    def test_a_superseded_handoff(self):
        first = self.approval
        self.second_handoff()
        self.stopped("a newer handoff")
        self.note(TICKET_RECORD, first)
        self.stopped("a newer handoff")
        self.ok("start", TASK_TICKET=str(OTHER_TICKET))

    def test_the_sources(self):
        files, request = self.project.files, dict(self.gitlab.tickets[REQUEST])
        with self.subTest("the request"):
            self.gitlab.tickets[REQUEST]["description"] = "Another request."
            self.stopped("stale")
            self.gitlab.tickets[REQUEST] = request | {"state": "closed"}
            self.stopped("closed")
            self.gitlab.tickets[REQUEST] = request
        with self.subTest("the class"):
            self.set_policy(classification="public", routes={"public": handoffs.ROUTE})
            self.stopped("stale")
        with self.subTest("the assigner"):
            self.set_policy(assigners=["example-owner"])
            self.stopped("no assigner")
        with self.subTest("the route of the policy"):
            other = handoffs.ROUTE | {"model": "example-2"}
            self.set_policy(routes={"internal": other})
            self.stopped("another model route than the approved")
            self.enable(route=other)
            self.stopped("the policy has another model route")
            self.enable()
            self.set_policy()
        with self.subTest("a selected file"):
            self.move(files | {"src/orders/total.py": "new\n"}, self.base)
            self.stopped("a selected file changed")
        with self.subTest("a base that is not on the default branch"):
            self.move(files)
            self.stopped("not on the default branch")

    def test_the_owner_records(self):
        record = json.loads(next(note["body"] for note in self.gitlab.notes.values() if '"answer"' in note["body"]).removeprefix(OWNER_RECORD))
        for label, author, change, message in (
            ("another document", AUTHOR, {"document": digest("other")}, None), ("another author", 43, {"content": digest("x")}, None),
            ("another answer", AUTHOR, {"content": digest("x")}, "an owner record changed"),
            ("the same answer again", AUTHOR, {}, "an owner record changed"), ("a bad record", AUTHOR, {"by": ["x"]}, "an owner record is not valid"),
        ):
            with self.subTest(label):
                number = self.note(OWNER_RECORD, record | change, author=author)
                self.stopped(message) if message else self.ok("start")
                del self.gitlab.notes[number]
        with self.subTest("a removed record"):
            del self.gitlab.notes[min(self.gitlab.notes)]
            self.stopped("an owner record changed")

    def test_the_settings_of_the_instance(self):
        for label, message, change in (
            ("model", "another model route", {"route": handoffs.ROUTE | {"model": "example-2"}}),
            ("url", "another model route", {"route": handoffs.ROUTE | {"url": "https://other.example.test/v1"}}),
            ("location", "another model route", {"route": handoffs.ROUTE | {"location": "local"}}),
            ("alias", "another model than", {"alias": "other"}), ("project", "for another project", {"projectId": 102}),
            ("author", "another author", {"auditAuthorId": 902}), ("revision", "404", {"policyRevision": "5" * 40}),
            ("policy project", "404", {"policyProject": "platform/other"}), ("same project", "another repo than the work", {"policyProject": "group/repo"}),
            ("branch", "not valid", {"policyRevision": "main"}), ("number as text", "not valid", {"projectId": "101"}),
            ("boolean", "not valid", {"auditAuthorId": True}), ("extra", "not valid", {"approved": True}),
            ("empty file", "not valid", {"policyFile": ""}), ("route fields", "not valid", {"route": {"model": "example-1"}}),
        ):
            with self.subTest(label):
                self.enable(**change)
                self.stopped(message)
        for text in ("", "null", "[]", "{", '{"projectId": 1, "projectId": 1}'):
            with self.subTest(text):
                self.configure(handoff=text)
                self.stopped("the handoff settings of the instance")
                self.stopped("the handoff settings of the instance", TASK_TICKET=str(REQUEST))

    def test_variables_have_no_effect(self):
        self.ok("start", TASK_POLICY_PROJECT="other/policy", TASK_POLICY_REVISION="5" * 40, TASK_POLICY_FILE="other.json",
                TASK_POLICY_TOKEN_FILE="/missing", TASK_BASE_COMMIT=self.project.base, TASK_SELECTED_PATHS="src/app.py",
                TASK_AUDIT_AUTHOR_ID="42")

    def test_the_policy_token(self):
        """The real command, which reads the fixed place."""
        self.command = lambda name: ["task-tools", name]
        self.stopped("the file of TASK_POLICY_TOKEN_FILE cannot be read", TASK_POLICY_TOKEN_FILE=self.file("token"))

    def test_the_paths_of_the_publisher(self):
        self.stopped("outside the allowed list", TASK_ALLOWED_PATHS="docs/**")

    def test_a_change_during_the_first_verification(self):
        def call(method, path):
            if (method, path) == ("GET", f"issues/{REQUEST}"):
                del self.gitlab.notes[self.approved_at]
                self.gitlab.on_call = lambda *_: None
        self.gitlab.on_call = call
        self.stopped("no approval")

    def approve_again(self, owner):
        """An owner gives a record again, and an assigner approves the same ticket with it."""
        self.note(OWNER_RECORD, owner)
        self.note(TICKET_RECORD, self.approval | {"owner_records": self.pin(self.approval["identity"])})

    def test_an_owner_record_with_a_new_approval_before_the_start(self):
        self.approve_again(json.loads(self.gitlab.notes[min(self.gitlab.notes)]["body"].removeprefix(OWNER_RECORD)))
        self.ok("start")

    def test_no_text_goes_to_an_audit_issue_that_became_public(self):
        def call(method, path):
            if (method, path) == ("GET", "issues/1") and self.cluster.read()["actors"]:
                self.gitlab.tickets[1]["confidential"] = False
        for ticket in (TICKET, REQUEST):
            with self.subTest(ticket=ticket):
                self.gitlab.tickets[1]["confidential"] = True
                self.gitlab.calls.clear()
                self.gitlab.on_call = call
                self.refused("start", "the audit issue is not confidential", TASK_TICKET=str(ticket))
                self.assertEqual({method for method, _ in self.gitlab.calls}, {"GET"})
                state = self.cluster.read()
                self.assertEqual((state["actors"], state["policies"], state["tasks"]), ({}, {}, {}))

    def test_new_commit_during_final_verification(self):
        # Sources reads the request just after it compares the files.
        def call(method, path):
            if (method, path) == ("GET", f"issues/{REQUEST}") and self.cluster.read()["actors"]:
                self.gitlab.on_call = lambda *_: None
                self.move(self.project.files | {"src/orders/total.py": "changed\n"}, self.base)
        self.gitlab.on_call = call
        self.rolled_back("the default branch moved")

    def test_a_change_while_the_actor_is_made(self):
        owner = json.loads(self.gitlab.notes[min(self.gitlab.notes)]["body"].removeprefix(OWNER_RECORD))
        for label, message, change in (
            ("ticket", "changed during the start", lambda: self.gitlab.tickets[TICKET].update(description="Another text.")),
            ("public", "not confidential", lambda: self.gitlab.tickets[TICKET].update(confidential=False)),
            ("closed", "is closed", lambda: self.gitlab.tickets[TICKET].update(state="closed")),
            ("audit issue", "audit issue is not confidential", lambda: self.gitlab.tickets[1].update(confidential=False)),
            ("request", "stale", lambda: self.gitlab.tickets[REQUEST].update(description="Another request.")),
            ("approval", "no approval", lambda: self.gitlab.notes.pop(self.approved_at)),
            ("newer handoff", "a newer handoff", self.second_handoff),
            ("owner and a new approval", "the approval changed", lambda: self.approve_again(owner)),
            ("the same approval again", "the approval changed", lambda: self.note(TICKET_RECORD, self.approval)),
            ("opt-in", "no opt-in file", lambda: self.move(
                {path: text for path, text in self.project.files.items() if path != ".gitlab/task-agents.yml"}, self.base)),
            ("owner", "an owner record changed", lambda: self.note(OWNER_RECORD, owner)),
            ("file", "a selected file changed", lambda: self.move(self.project.files | {"src/orders/total.py": "new\n"}, self.base)),
            ("route", "settings of the instance changed", lambda: self.configure(image="registry.example.test/other@sha256:" + "1" * 64)),
        ):
            with self.subTest(label):
                state = copy.deepcopy((self.gitlab.tickets, self.gitlab.notes, self.documents, self.approval)), self.cluster.read()["config"]
                self.on_start_note(change)
                self.rolled_back(message)
                (self.gitlab.tickets, self.gitlab.notes, self.documents, self.approval), config = state
                self.cluster.change(config=config, calls=[])
                self.project.git("update-ref", "refs/heads/main", self.base)
        self.ok("start")
