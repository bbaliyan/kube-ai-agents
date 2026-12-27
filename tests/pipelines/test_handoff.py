"""The contracts of a handoff, on the example of the design. test_handoff_sources.py covers the approved sources."""

import json
import unittest
from dataclasses import replace

import handoffs
from task_tools.errors import Refused
from task_tools.handoff_contract import MAX_DOCUMENT_BYTES, assemble, check_answers, check_plan, load, written
from task_tools.review import digest


class Handoff(unittest.TestCase):
    def setUp(self):
        self.request, self.documents = handoffs.example("request"), handoffs.documents()
        self.plan, self.answers, self.decision, self.confirmations = self.documents.values()

    def current(self):
        return handoffs.current(self.request, self.documents)

    def bind(self):
        handoffs.bind(self.documents, handoffs.identity_of(self.request))

    def assemble(self, current=None):
        return assemble(current or self.current(), **self.documents)

    def refused(self, message, current=None):
        with self.assertRaisesRegex(Refused, message):
            self.assemble(current)

    def each(self, cases, bind=True):
        """Applies each change to a fresh example, and binds the documents again so that the rule itself must refuse it."""
        for label, message, change in cases:
            with self.subTest(label):
                self.setUp()
                change(self)
                if bind:
                    self.bind()
                self.refused(message)

    def test_the_example(self):
        self.assertEqual(written(self.assemble()), (handoffs.FOLDER / "handoff.json").read_bytes())

    def test_open_questions_of_both_roles_stay_with_their_owner(self):
        for number, document in enumerate((self.plan, self.decision)):
            document["questions"].append({"id": f"open{number}", "text": "Later?", "blocking": False, "owner": "module owner"})
        self.bind()
        found = self.assemble()["open_questions"]
        self.assertEqual([(item["id"], item["owner"]) for item in found], [("open0", "module owner"), ("open1", "module owner")])

    def test_the_handoff_holds_the_criteria_of_its_task_only(self):
        self.plan["acceptance"].append({"id": "A3", "text": "Later."})
        self.plan["tasks"].append({"id": "T2", "title": "Next", "acceptance": ["A3"], "depends_on": ["T1"]})
        self.bind()
        self.assertEqual([item["id"] for item in self.assemble()["acceptance"]], ["A1", "A2"])

    def test_the_planner_output_is_checked_before_the_architect_runs(self):
        check_plan(self.plan, self.current())
        check_answers(self.answers, self.plan, self.current())
        with self.assertRaisesRegex(Refused, "blocking question of the plan is open"):
            check_answers([], self.plan, self.current())

    def test_stale_documents(self):
        self.each((
            ("request", "plan: it is stale", lambda t: t.request.update(description="Another text.")),
            ("title", "plan: it is stale", lambda t: t.request.update(title="Another title")),
            ("ticket", "plan: it is stale", lambda t: t.request.update(ticket=13)),
            ("project", "plan: it is stale", lambda t: t.request.update(project_id=102)),
            ("base", "plan: it is stale", lambda t: t.request.update(base_commit="2" * 40)),
            ("policy", "plan: it is stale", lambda t: t.request.update(policy_revision="5" * 40)),
            ("file", "plan: it is stale", lambda t: t.request["files"].update({"src/orders/total.py": "f" * 40})),
            ("selection", "plan: it is stale", lambda t: t.request["files"].update({"src/orders/new.py": None})),
            ("classification", "plan: it has another classification", lambda t: t.request.update(classification="public")),
            ("plan", "decision: it is stale", lambda t: t.plan.update(goal="Another goal.")),
            ("answer", "decision: it is stale", lambda t: t.answers[0].update(answer="Reduce it.")),
            ("decision", "for another decision", lambda t: t.decision["constraints"].append("More")),
            ("topic", "for another decision", lambda t: t.decision["choices"][1].update(topic="Another question?")),
        ), bind=False)

    def test_shape_and_types(self):
        self.each((
            ("version", "decision: the version", lambda t: t.decision.update(version=True)),
            ("kind", "plan: it is another kind", lambda t: t.plan.update(kind="decision")),
            ("top field", "decision: a field", lambda t: t.decision.update(approved=True)),
            ("nested field", "decision.choices: a field", lambda t: t.decision["choices"][0].update(approved=True)),
            ("missing field", "plan.questions: a field", lambda t: t.plan["questions"][0].pop("owner")),
            ("flag", "not true or false", lambda t: t.decision["choices"][1].update(needs_human=1)),
            ("list", "not a list", lambda t: t.decision.update(tests="make")),
            ("text", "not plain text", lambda t: t.decision["paths"].append(["src"])),
            ("blank text", "not plain text", lambda t: t.plan.update(goal=" ")),
            ("hidden text", "not plain text", lambda t: t.plan.update(goal="Refuse \u202e it")),
            ("boolean attempt", "attempt", lambda t: t.decision["identity"].update(attempt=True)),
            ("fourth attempt", "attempt", lambda t: t.plan["identity"].update(attempt=4)),
            ("identity field", "identity has other fields", lambda t: t.plan["identity"].update(approved="yes")),
            ("incomplete role", "status", lambda t: t.decision.update(status="incomplete")),
            ("complete while it waits", "status", lambda t: t.decision.update(status="complete")),
        ))
        self.each((
            ("decimal", "plan: it is stale", lambda t: t.plan["identity"].update(project_id=101.0)),
            ("identity", "identity has other fields", lambda t: t.plan.update(identity=[])),
            ("not an object", "plan: a field", lambda t: t.documents.update(plan=[])),
        ), bind=False)

    def test_references(self):
        def depend(test):
            test.plan["tasks"].append({"id": "T0", "title": "First", "acceptance": ["A1"], "depends_on": []})
            test.plan["tasks"][0]["depends_on"] = ["T0"]

        question = {"id": "D1", "text": "Which?", "blocking": True, "owner": "module owner"}
        self.each((
            ("no criterion", "no criterion", lambda t: t.plan.update(acceptance=[])),
            ("no task", "no criterion or no task", lambda t: t.plan.update(tasks=[])),
            ("task without a criterion", "a task has no criterion", lambda t: t.plan["tasks"][0].update(acceptance=[])),
            ("unknown criterion", "do not match", lambda t: t.plan["tasks"][0]["acceptance"].append("A9")),
            ("criterion without a task", "do not match", lambda t: t.plan["tasks"][0]["acceptance"].pop()),
            ("criterion twice", "an ID is there twice", lambda t: t.plan["acceptance"].append(t.plan["acceptance"][0])),
            ("unknown dependency", "unknown or circular", lambda t: t.plan["tasks"][0].update(depends_on=["T9"])),
            ("circular dependency", "unknown or circular", lambda t: t.plan["tasks"][0].update(depends_on=["T1"])),
            ("open dependency", "depends on another", depend),
            ("unknown task", "no such task", lambda t: t.decision.update(task="T9")),
            ("ID of a plan question", "decision: an ID", lambda t: t.decision["choices"][0].update(id="Q1")),
            ("no path", "no path or no test", lambda t: t.decision.update(paths=[])),
            ("no test", "no path or no test", lambda t: t.decision.update(tests=[])),
            ("path", "not selected", lambda t: t.decision["paths"].append("src/orders/other.py")),
            ("context path", "not selected", lambda t: t.decision["context_paths"].append("src/orders/other.py")),
            ("open question of the decision", "Put its answer in the request", lambda t: t.decision["questions"].append(question)),
        ))

    def test_owners_and_their_decisions(self):
        invented = {"id": "Q9", "question": "May it be skipped?", "answer": "Yes.", "by": "example-owner"}
        self.each((
            ("unknown owner", "no such owner", lambda t: t.decision["choices"][1].update(owner="anyone")),
            ("answer of another role", "answer: the person does not own", lambda t: t.answers[0].update(by="example-developer")),
            ("confirmation of another role", "confirmation: the person does not own", lambda t: t.confirmations[0].update(by="example-owner")),
            ("open plan question", "blocking question of the plan is open", lambda t: t.answers.clear()),
            ("invented answer", "no such question", lambda t: t.answers.append(invented)),
            ("another question", "another text", lambda t: t.answers[0].update(question="May it be skipped?")),
            ("answer twice", "an ID is there twice", lambda t: t.answers.append(t.answers[0])),
            ("open choice", "do not match the choices", lambda t: t.confirmations.clear()),
            ("choice that needs nobody", "do not match the choices", lambda t: t.confirmations[0].update(id="C1")),
            ("another choice", "differs from the proposed choice", lambda t: t.confirmations[0].update(answer="Return a code")),
        ))

    def test_a_decision_needs_the_record_of_its_owner(self):
        good = self.current()
        for kind, item in (("answer", self.answers[0]), ("confirmation", self.confirmations[0])):
            key = (kind, digest(item["id"]))
            others = {name: value for name, value in good.records.items() if name != key}
            for label, changed in (
                ("none", others), ("other content", others | {key: (digest("x"), item["by"])}),
                ("other person", others | {key: (digest(item), "someone-else")}),
            ):
                with self.subTest(kind=kind, label=label):
                    self.refused(f"{kind}: there is no current record", replace(good, records=changed))

    def test_size(self):
        self.plan["goal"] = "é" * 25_000
        self.bind()
        handoff = self.assemble()
        self.assertEqual(load("handoff", written(handoff)), handoff)
        self.plan["goal"] = "x" * MAX_DOCUMENT_BYTES
        self.bind()
        self.refused("too large")

    def test_a_file_that_is_no_document(self):
        self.assertEqual(load("x", b"{}" + b" " * (MAX_DOCUMENT_BYTES - 2)), {})
        for label, data in {
            "empty": b"", "too large": b"{}" + b"\r\n" * (MAX_DOCUMENT_BYTES // 2), "key twice": b'{"a":1,"a":2}',
            "NaN": b'{"a":NaN}', "not UTF-8": b'"\xff"', "BOM": b"\xef\xbb\xbf{}", "surrogate": json.dumps("\ud800").encode(),
            "deep": b"[" * 60_000,
        }.items():
            with self.subTest(label), self.assertRaisesRegex(Refused, "not valid JSON"):
                load("x", data)
