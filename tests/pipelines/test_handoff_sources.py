"""The steps handoff and handoff-verify against a GitLab and real Git objects."""

import json
import os
import unittest

import handoffs
from task_tools.changes import Rules
from task_tools.errors import Refused
from task_tools.handoff_sources import RECORD, check_policy, selected_paths
from task_tools.review import digest
from world import WorldCase

POLICY_COMMIT = "4" * 40
SECRET = "Refuse it."


def policy(**changes):
    return {
        "version": 1, "project_id": 101, "classification": "internal", "owners": handoffs.example("request")["owners"],
        "assigners": [handoffs.ASSIGNER],
        "routes": {"internal": handoffs.ROUTE}} | changes


class Steps(WorldCase):
    def setUp(self):
        super().setUp()
        self.project.files |= {"src/orders/discount.py": "limit\n", "src/orders/total.py": "total\n"}
        self.base = self.move(self.project.files)
        self.request = handoffs.example("request")
        self.gitlab.tickets[7] = {"state": "opened", "title": self.request["title"], "description": self.request["description"]}
        self.request |= {"ticket": 7, "base_commit": self.base, "files": {
            path: blob and self.project.git("rev-parse", f"{self.base}:{path}") for path, blob in self.request["files"].items()}}
        self.set_policy(policy())
        self.documents = handoffs.documents()
        self.identity = handoffs.identity_of(self.request)
        handoffs.bind(self.documents, self.identity)
        self.save()
        self.add_owner_records()

    def move(self, files, *parents):
        """A new head of the default branch."""
        commit = self.project.commit(files, *(parents or (self.project.base,)))
        self.project.git("update-ref", "refs/heads/main", commit)
        return commit

    def set_policy(self, value):
        self.gitlab.policies["platform/policy", "handoff-policy.json", POLICY_COMMIT] = json.dumps(value).encode()

    def save(self):
        for name, document in self.documents.items():
            with open(self.file(f"job/{name}.json"), "w") as file:
                json.dump(document, file)

    def add_owner_records(self):
        for (kind, document, item), (content, by) in handoffs.records(self.documents).items():
            self.add_owner_record(kind=kind, document=document, item=item, content=content, by=by)

    def add_owner_record(self, author=900, **fields):
        self.gitlab.next_id += 1
        record = {"version": 1} | fields
        self.gitlab.notes[self.gitlab.next_id] = {
            "id": self.gitlab.next_id, "issue": 1, "body": RECORD + json.dumps(record), "author": {"id": author}}

    def step(self, name, token=None, **variables):
        return super().step(name, token, **{
            "TASK_HANDOFF_DIR": ".", "TASK_BASE_COMMIT": self.base, "TASK_SELECTED_PATHS": " ".join(self.request["files"]),
            "TASK_POLICY_PROJECT": "platform/policy", "TASK_POLICY_REVISION": POLICY_COMMIT,
            "TASK_POLICY_TOKEN_FILE": self.file("token")} | variables)

    def result(self):
        return self.file("job/handoff.json")

    def stopped(self, message, **variables):
        """Refused, with no result, no write to GitLab, no call to the cluster and no text of a document in the log."""
        result = self.refused("handoff", message, **variables)
        self.assertFalse(os.path.exists(self.result()))
        self.assertEqual({method for method, _ in self.gitlab.calls} - {"GET"}, set())
        self.assertEqual(self.cluster.read()["calls"], [])
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_a_handoff_from_the_sources(self):
        result = self.ok("handoff")
        with open(self.result(), "rb") as file:
            handoff = json.load(file)
        self.assertEqual(handoff["identity"], self.identity | {
            f"{name}_digest": digest(self.documents[name]) for name in ("plan", "decision", "confirmations")})
        self.assertEqual(handoff["selected_paths"], sorted(self.request["files"]))
        self.assertEqual(result.stdout, f"The handoff is ready: {digest(handoff)}\n")
        self.assertEqual(os.stat(self.result()).st_mode & 0o777, 0o600)
        self.assertEqual({method for method, _ in self.gitlab.calls}, {"GET"})
        self.assertEqual(self.cluster.read()["calls"], [])
        self.ok("handoff-verify")
        self.refused("handoff", "handoff.json exists")
        with open(self.result(), "w") as file:
            json.dump(handoff | {"title": "Another title"}, file)
        self.refused("handoff-verify", "not the assembly of its inputs")

    def test_another_file_can_change(self):
        self.move(self.project.files | {"src/app.py": "new\n"}, self.base)
        self.ok("handoff")

    def test_the_ticket(self):
        ticket = self.gitlab.tickets[7]
        for change, message in (({"description": "Another text."}, "plan: it is stale"), ({"state": "closed"}, "the ticket is closed")):
            with self.subTest(message):
                self.gitlab.tickets[7] = ticket | change
                self.stopped(message)

    def test_the_repo(self):
        files = self.project.files
        for label, message, change in (
            ("a selected file", "a selected file changed", lambda: self.move(files | {"src/orders/total.py": "new\n"}, self.base)),
            ("a new file", "a selected file changed", lambda: self.move(files | {"tests/test_discount.py": "new\n"}, self.base)),
            ("another mode", "a selected file changed",
             lambda: self.move(files | {"src/orders/total.py": ("total\n", "100755")}, self.base)),
            ("another history", "not on the default branch", lambda: self.move(files)),
        ):
            with self.subTest(label):
                change()
                self.stopped(message)

    def test_a_selected_path_must_be_a_file(self):
        for path, message in (
            ("src/link", "not a regular file"), ("src/module", "not a regular file"), ("src/orders", "not a regular file"),
            ("src/app.py/x.py", "goes through a file"), ("src/App.py", "upper and lower case"), ("src/AGENTS.md", "a protected file"),
            ("Makefile", "outside the allowed list"), ("src/../x.py", "hidden"),
        ):
            with self.subTest(path):
                self.stopped(message, TASK_SELECTED_PATHS=path)

    def test_the_rules_of_the_instance(self):
        self.stopped("outside the allowed list", TASK_ALLOWED_PATHS="docs/**")
        self.stopped("a protected file", TASK_PROTECTED_PATHS="src/orders/**")

    def test_the_policy(self):
        for label, message, change in (
            ("class", "classification is unknown", {"classification": "secret"}),
            ("route", "no approved route", {"classification": "restricted"}),
            ("project", "for another project", {"project_id": 102}),
            ("owners", "does not own", {"owners": {"product owner": ["someone-else"], "module owner": ["example-developer"]}}),
        ):
            with self.subTest(label):
                self.gitlab.calls.clear()
                self.set_policy(policy(**change))
                self.stopped(message)
                if label != "owners":
                    self.assertFalse(any("issues" in path for _, path in self.gitlab.calls), "the request was read")
        self.stopped("GitLab answered 404", TASK_POLICY_REVISION="5" * 40)
        self.stopped("TASK_POLICY_REVISION is not valid", TASK_POLICY_REVISION="main")
        self.stopped("another repo than the work", TASK_POLICY_PROJECT="Group/repo")

    def test_the_owner_records(self):
        notes = dict(self.gitlab.notes)
        answer = self.documents["answers"][0]
        fields = {"kind": "answer", "document": digest(self.documents["plan"]), "item": digest(answer["id"]), "content": digest(answer), "by": answer["by"]}
        with self.subTest("a newer answer"):
            self.add_owner_record(**fields | {"content": digest("another answer")})
            self.stopped("answer: there is no current record")
        first = next(name for name, note in notes.items() if '"answer"' in note["body"])
        for label, change in (("another author", {"author": 43}), ("another plan", {"document": digest("other")})):
            with self.subTest(label):
                self.gitlab.notes = {name: note for name, note in notes.items() if name != first}
                self.add_owner_record(**fields | change)
                self.stopped("answer: there is no current record")
        with self.subTest("a bad record"):
            self.gitlab.notes = dict(notes)
            self.add_owner_record(**fields | {"by": ["x"]})
            self.stopped("an owner record is not valid")
        with self.subTest("a public audit issue"):
            self.gitlab.notes = dict(notes)
            self.gitlab.tickets[1]["confidential"] = False
            self.stopped("not confidential")

    def test_a_revised_plan_needs_new_records(self):
        self.documents["plan"]["goal"] = "Another goal."
        handoffs.bind(self.documents, self.identity)
        self.save()
        self.stopped("plan: there is no current record that an assigner")
        self.add_owner_records()
        self.ok("handoff")

    def test_an_answer_that_only_the_records_hold(self):
        self.documents["plan"]["questions"].append({"id": "Q2", "text": "Log it?", "blocking": False, "owner": "product owner"})
        handoffs.bind(self.documents, self.identity)
        self.save()
        self.add_owner_records()
        self.add_owner_record(kind="answer", document=digest(self.documents["plan"]), item=digest("Q2"), content=digest("No."), by="example-owner")
        self.stopped("answer: a recorded one is missing")

    def test_new_names(self):
        for paths, message in (
            ("src/New/a.py src/new/b.py", "two selected paths differ only"),
            ("src/new.py src/New.py", "two selected paths differ only"),
            ("src/new src/new/a.py", "goes through another one that is a new file"),
        ):
            with self.subTest(paths):
                self.stopped(message, TASK_SELECTED_PATHS=paths)

    def select(self, *paths):
        """Binds the example to another selection at the present base."""
        def blob(path):
            return self.project.git("ls-tree", "--format=%(objectname)", self.base, path) or None

        self.request |= {"base_commit": self.base, "files": {path: blob(path) for path in paths}}
        self.identity = handoffs.identity_of(self.request)
        self.documents["decision"].update(paths=[paths[0]], context_paths=[])
        handoffs.bind(self.documents, self.identity)
        self.save()
        self.add_owner_records()

    def test_directories_of_the_base_can_differ_only_in_case(self):
        self.base = self.move(self.project.files | {"src/Foo/b.py": "b\n", "src/foo/a.py": "a\n"})
        self.select("src/Foo/new.py", "src/foo/a.py", "src/foo/new.py")
        self.ok("handoff")
        os.remove(self.result())
        self.stopped("two selected paths differ only", TASK_SELECTED_PATHS="src/Foo/Sub/a.py src/Foo/sub/b.py")

    def test_a_new_directory_on_the_default_branch(self):
        """Another file made the directory of a file that is still missing."""
        self.select("src/new/a.py", "src/app.py")
        self.move(self.project.files | {"src/new/b.py": "b\n"}, self.base)
        self.ok("handoff")

    def test_a_source_that_changes_during_the_run(self):
        self.on_second_read(lambda: self.gitlab.tickets[7].update(description="Another text."))
        self.stopped("plan: it is stale")

    def test_a_record_of_another_ticket_during_the_run(self):
        self.on_second_read(lambda: self.add_owner_record(
            kind="answer", document=digest("other"), item=digest("Q1"), content=digest("x"), by="example-owner"))
        self.ok("handoff")

    def on_second_read(self, change):
        reads = []

        def call(method, path):
            if path == "issues/7":
                reads.append(path)
                if len(reads) == 2:
                    change()

        self.gitlab.on_call = call

    def test_the_documents_cannot_state_a_source(self):
        """An owner, a file or a class that only the documents know has no effect."""
        self.documents["plan"]["classification"] = "public"
        handoffs.bind(self.documents, self.identity)
        self.save()
        self.stopped("another classification than the policy")

    def test_a_missing_or_large_document(self):
        with open(self.file("job/plan.json"), "wb") as file:
            file.write(b" " * 65_537)
        self.stopped("plan.json is too large")
        os.remove(self.file("job/plan.json"))
        self.stopped("plan.json cannot be read")


class ContentsCaching(unittest.TestCase):
    def test_identical_blobs_are_fetched_once(self):
        """Two paths sharing a blob must call text_of exactly once, not once per path."""
        from unittest.mock import MagicMock
        from task_tools.handoff_sources import Sources

        blob = "a" * 40
        files = {"a.py": blob, "b.py": blob}

        sources = object.__new__(Sources)
        sources.repo = MagicMock()
        sources.repo.describe.return_value = {blob: ("blob", 10)}
        calls = []
        sources.text_of = lambda b: (calls.append(b), "content")[1]

        result = sources.contents(files)

        self.assertEqual(calls, [blob], f"expected one fetch, got {len(calls)}")
        self.assertEqual(result["a.py"], result["b.py"])

    def test_duplicate_blobs_are_counted_per_path_for_size(self):
        """The size limit must sum per selected path so that two paths sharing a blob both count."""
        from unittest.mock import MagicMock
        from task_tools.errors import Refused
        from task_tools.handoff_sources import Sources
        from task_tools.review import MAX_INPUT

        blob = "a" * 40
        # One copy fits; two copies of the same blob exceed the limit.
        half_plus = MAX_INPUT // 2 + 1
        files = {"a.py": blob, "b.py": blob}

        sources = object.__new__(Sources)
        sources.repo = MagicMock()
        sources.repo.describe.return_value = {blob: ("blob", half_plus)}
        sources.text_of = lambda b: "x"

        with self.assertRaisesRegex(Refused, "too large"):
            sources.contents(files)


class Trusted(unittest.TestCase):
    def test_paths(self):
        everything = Rules("** *")
        self.assertEqual(selected_paths("src/a.py tests/b.py", Rules()), ["src/a.py", "tests/b.py"])
        for path in (" ", "src/a src/a", "src/.hidden", ".mvn/checksums/checksums.sha256", "src/opencode.json", "src/GEMINI.md",
                     "src/x.gitlab-ci.yaml", "src/con.py", ":(top)", "src//a", "/src/a", "-x", "src/é", "src/" + "a/" * 600 + "b"):
            with self.subTest(path[:40]), self.assertRaises(Refused):
                selected_paths(path, everything)

    def test_policy(self):
        route = policy()["routes"]["internal"]
        local = {"restricted": route | {"location": "local"}}
        self.assertEqual(check_policy(policy(classification="restricted", routes=local), 101)[0], "restricted")
        for label, value in {
            "list": [], "extra field": policy(approved=True), "version": policy(version=True), "project": policy(project_id=101.0),
            "class": policy(classification=[]), "owners": policy(owners=[]), "no login": policy(owners={"a": []}), "no assigner": policy(assigners=[]),
            "bad login": policy(owners={"a": ["x y"]}), "routes": policy(routes=[]), "unknown class": policy(routes={"secret": route}),
            "restricted cloud": policy(classification="restricted", routes={"restricted": route}),
            "other restricted cloud": policy(routes={"internal": route, "restricted": route}),
            "location": policy(routes={"internal": route | {"location": "moon"}}), "model": policy(routes={"internal": route | {"model": ""}}),
        }.items():
            with self.subTest(label), self.assertRaisesRegex(Refused, "^policy: "):
                check_policy(value, 101)
