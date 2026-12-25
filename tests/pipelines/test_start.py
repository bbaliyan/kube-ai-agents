import hashlib
import json
import re
import time

from mocks import OTHER_KEY
from world import WorldCase


class Start(WorldCase):
    def assert_nothing_left(self):
        state = self.cluster.read()
        self.assertEqual((state["actors"], state["policies"], state["tasks"]), ({}, {}, {}))
        self.assertEqual(self.gitlab.notes, {})

    def test_makes_the_actor_the_policy_and_the_record_in_this_order(self):
        result = self.ok("start")
        state = self.cluster.read()
        [(task, record)] = state["tasks"].items()
        self.assertRegex(task, r"^t[0-9a-f]{12}$")
        [actor] = state["actors"]
        self.assertEqual(actor, f"{task}-{self.project.base}")
        self.assertEqual(state["actors"][actor]["template"], "demo-template")
        self.assertEqual(state["policies"], {actor: "rules: []\n"})
        verbs = [" ".join(word for word in args if not word.startswith("--")).split()[:2] for _, args, _ in state["calls"]]
        self.assertEqual(verbs[-3:], [["create", "actor"], ["create", "egress-policy"], ["create"]])
        spec = record["spec"]
        self.assertRegex(spec.pop("expiresAt"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(spec, {
            "webUser": "42", "requesterId": "42", "requesterLogin": "ann", "actorUID": state["actors"][actor]["metadata"]["uid"],
            "baseCommit": self.project.base, "ticket": 7, "model": "mock",
            "ticketHash": self.hash("Fix it\nPlease"),
            "image": "registry.example.test/task-agent@sha256:" + "0" * 64})
        audit, ticket = (next(n["body"] for n in self.gitlab.notes.values() if n["issue"] == issue) for issue in (1, 7))
        self.assertIn(f"https://{task}.tasks.example.test", ticket)
        for value in ("`ann` (ID 42)", spec["ticketHash"], self.project.base, "`mock`", spec["image"], "#7"):
            self.assertIn(value, audit)
        self.assertNotIn("Fix it", result.stdout)

    def hash(self, text):
        return "sha256:" + hashlib.sha256(text.encode()).hexdigest()

    def test_the_claim_of_the_web_user(self):
        for claim, user in (("user_login", "ann"), ("user_email", "ann@example.test")):
            self.ok("start", TASK_WEB_USER_CLAIM=claim)
            self.assertIn(user, [record["spec"]["webUser"] for record in self.cluster.read()["tasks"].values()])
        self.refused("start", "no valid user_email", self.token(user_email="a b"), TASK_WEB_USER_CLAIM="user_email")
        self.refused("start", "no valid user_email", self.token(user_email=None), TASK_WEB_USER_CLAIM="user_email")
        self.refused("start", "not valid", TASK_WEB_USER_CLAIM="sub")

    def test_a_forged_login_has_no_effect(self):
        self.ok("start", GITLAB_USER_LOGIN="root", GITLAB_USER_ID="1", CI_PROJECT_ID="1")
        [record] = self.cluster.read()["tasks"].values()
        self.assertEqual((record["spec"]["requesterId"], record["spec"]["requesterLogin"]), ("42", "ann"))

    def test_tokens_that_are_not_valid(self):
        now = int(time.time())
        for label, token in {
            "another key": self.token(key=OTHER_KEY), "unknown key ID": self.token(kid="k2"),
            "no signature": self.token(key=None, algorithm="none"), "shared secret": self.token(key="x" * 32, algorithm="HS256"),
            "audience": self.token(aud="task-agents:other"), "issuer": self.token(iss="https://evil.example.test"),
            "expired": self.token(exp=now - 60), "not yet": self.token(nbf=now + 600), "no expiry": self.token(drop=("exp",)),
            "project": self.token(project_id="21"), "ref": self.token(ref="evil"), "tag": self.token(ref_type="tag"),
            "not protected": self.token(ref_protected="false"), "no protected claim": self.token(drop=("ref_protected",)),
            "project as a number": self.token(project_id=20), "ref in another case": self.token(ref="Main"),
            "protected in another case": self.token(ref_protected="True"), "protected as a boolean": self.token(ref_protected=True),
            "user as a number": self.token(user_id=42), "no login": self.token(drop=("user_login",)),
            "empty login": self.token(user_login=None), "user": self.token(user_id="42 or 1"), "login": self.token(user_login="ann\n@all"), "no user": self.token(drop=("user_id",)),
            "garbage": "x.y.z",
        }.items():
            with self.subTest(label=label):
                self.refused("start", "ID token of the job", token)
        self.assert_nothing_left()

    def test_the_address_and_the_issuer_of_gitlab(self):
        for address in (
            "http://localhost:1", "http://gitlab.example.test", "http://x.svc.example.test", "http://gitlab.example.test/x.svc",
            "http://a.svc@gitlab.example.test", "http://asvc", "ftp://gitlab.demo.svc", "file:///x.svc",
        ):
            with self.subTest(address=address):
                self.refused("start", "TASK_GITLAB_URL is not valid", TASK_GITLAB_URL=address, TASK_GITLAB_ISSUER=self.gitlab.url)
        service = {"TASK_GITLAB_URL": "http://gitlab.demo.svc:1"}
        self.refused("start", "TASK_GITLAB_ISSUER is not set", **service)
        self.refused("start", "TASK_GITLAB_ISSUER is not valid", TASK_GITLAB_ISSUER="http://gitlab.demo.svc", **service)
        self.refused("start", "InvalidIssuerError", TASK_GITLAB_ISSUER="https://gitlab.example.test")
        self.assert_nothing_left()

    def test_people_who_cannot_start(self):
        for member in (None, {"state": "active", "access_level": 20}, {"state": "blocked", "access_level": 40}):
            with self.subTest(member=member):
                self.gitlab.members = {"42": member} if member else {}
                self.refused("start", "active member")
        self.assert_nothing_left()

    def test_the_limit_counts_the_tasks_of_the_person(self):
        for number in range(5):
            self.add_record(f"t{number:012x}", requesterId="42" if number < 4 else "43")
        self.ok("start")
        self.refused("start", "5 open tasks")
        self.assertEqual(len(self.cluster.read()["actors"]), 1)

    def test_the_repo_must_opt_in(self):
        self.refused("start", "opt-in", TASK_OPT_IN_FILE="missing.yml")

    def test_the_ticket(self):
        self.gitlab.tickets[8] = {"state": "closed", "title": "x", "description": ""}
        self.refused("start", "closed", TASK_TICKET="8")
        self.refused("start", "404", TASK_TICKET="9")
        for value in ("", "0", "7;id", "$(id)", "7\n8", "../1", "-1"):
            with self.subTest(value=value):
                self.refused("start", "TASK_TICKET", TASK_TICKET=value)
        self.assertEqual(self.cluster.read()["calls"], [])

    def test_shell_characters_in_a_ticket_reach_no_command(self):
        title, text = "$(touch /tmp/owned) `id`; '\"", "/close\n${CI_JOB_TOKEN}\n\u202e'; rm -rf / #"
        self.gitlab.tickets[7] = {"state": "opened", "title": title, "description": text}
        result = self.ok("start")
        [record] = self.cluster.read()["tasks"].values()
        self.assertEqual(record["spec"]["ticketHash"], self.hash(f"{title}\n{text}"))
        on_ticket = [note["body"] for note in self.gitlab.notes.values() if note["issue"] == 7]
        everything = repr((self.cluster.read()["calls"], on_ticket, result.stdout))
        self.assertIsNone(re.search("touch|/close|rm -rf", everything))
        self.gitlab.tickets[7] = {"state": "opened", "title": "x", "description": None}
        self.ok("start")

    def test_the_audit_note_keeps_the_text_of_the_ticket_without_its_effects(self):
        title, text = "Fix `it`", "/close\n```\n/confidential\n~~~\n@all #3 !4 <!-- <b>&lt; caf\u00e9 \u202e \u2028/close"
        self.gitlab.tickets[7] = {"state": "opened", "title": title, "description": text}
        self.ok("start")
        [body] = [note["body"] for note in self.gitlab.notes.values() if note["issue"] == 1]
        lines = body.splitlines()
        self.assertEqual((lines[-3], lines[-1], body.count("```")), ("```json", "```", 2))
        self.assertEqual(json.loads(lines[-2]), f"{title}\n{text}")
        self.assertRegex(lines[-2], r'^"[ -~]*"$')
        self.assertNotRegex(lines[-2], "[`@<>&]")
        self.assertFalse([line for line in lines if line.startswith("/")])
        [record] = self.cluster.read()["tasks"].values()
        self.assertEqual(record["spec"]["ticketHash"], self.hash(json.loads(lines[-2])))

    def test_a_ticket_that_is_too_long_for_the_audit_note(self):
        for text, step in (("\u00e9" * 71_000, self.ok), ("\u00e9" * 72_000, self.refused)):
            self.gitlab.tickets[7] = {"state": "opened", "title": "x", "description": text}
            step("start", *(["too long"] if step == self.refused else []))
        self.assertEqual(len(self.cluster.read()["actors"]), 1)

    def test_an_audit_issue_that_everyone_can_read(self):
        for issue in ({"state": "opened"}, {"state": "opened", "confidential": False}):
            self.gitlab.tickets[1] = issue
            self.refused("start", "not confidential")
        self.assert_nothing_left()

    def test_a_failure_removes_what_the_run_made(self):
        error = "Error from server (Forbidden): secret detail"
        for message, cluster, gitlab in (
            ("the new actor", {"kubectl-ate create actor": error}, {}),
            ("the new actor", {"kubectl-ate create actor": "after:" + error}, {}),
            ("the egress policy", {"kubectl-ate create egress-policy": error}, {}),
            ("GitLab answered 500", {}, {("POST", "issues/1/"): 500}),
            ("GitLab answered 403", {}, {("POST", "issues/7/"): 403}),
            ("the new task record", {"kubectl create": error}, {}),
        ):
            with self.subTest(message=message, cluster=cluster):
                self.cluster.change(fail=cluster)
                self.gitlab.fail = gitlab
                result = self.refused("start", message)
                self.assertNotIn("secret detail", result.stderr)
                self.assert_nothing_left()

    def test_a_record_without_an_answer_has_no_actor(self):
        """start cannot delete a record. The gate refuses a record without its actor, and the clean-up removes it."""
        self.cluster.change(fail={"kubectl create": "after:timeout"})
        self.refused("start", "record")
        self.assertEqual(self.cluster.read()["actors"], {})
        self.assertEqual([note["issue"] for note in self.gitlab.notes.values()], [1])

    def test_an_actor_that_already_runs_is_removed(self):
        self.cluster.change(new_state="ACTOR_STATE_RUNNING")
        self.refused("start", "not suspended")
        self.assert_nothing_left()

    def test_a_redirect_of_gitlab_is_not_followed(self):
        self.gitlab.fail = {("GET", "members"): 302}
        self.refused("start", "GitLab answered 302")

    def test_a_missing_credential(self):
        self.refused("start", "TASK_GITLAB_TOKEN_FILE", TASK_GITLAB_TOKEN_FILE="/missing")
