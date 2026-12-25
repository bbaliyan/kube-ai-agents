from datetime import UTC, datetime, timedelta

from support import TASK
from world import WorldCase, foreign_request

UID = "0b0e6c1a-8f3e-4a57-9d0c-3b6a1f2e4d5c"


def ago(**period):
    """As Agent Substrate writes a time, with nanoseconds."""
    return (datetime.now(UTC) - timedelta(**period)).strftime("%Y-%m-%dT%H:%M:%S.%f123Z")


class CleanUp(WorldCase):
    def setUp(self):
        super().setUp()
        self.add_record()
        self.actor = f"{TASK}-{self.project.base}"
        self.add_actor(self.actor)

    def add_actor(self, name, used=None, created=None, uid=UID, state="ACTOR_STATE_SUSPENDED"):
        actors = self.cluster.read()["actors"]
        actors[name] = {
            "metadata": {"name": name, "uid": uid, "createTime": created or ago(days=20), "updateTime": used or ago(hours=1)},
            "status": {"state": state}}
        self.cluster.change(actors=actors)

    def merge_request(self, state, **more):
        self.gitlab.merge_requests.append(foreign_request(state, author={"id": 900}, closed_at=None, updated_at=ago(hours=1)) | more)

    def add_notice(self, days, author=900):
        """Makes the notice of an earlier run `days` old."""
        for note in self.gitlab.notes.values():
            note |= {"created_at": ago(days=days), "updated_at": ago(days=days), "author": {"id": author}}

    def bodies(self, issue):
        return [note["body"] for note in self.gitlab.notes.values() if note["issue"] == issue]

    def assert_open(self):
        state = self.cluster.read()
        self.assertEqual((list(state["tasks"]), list(state["actors"])), ([TASK], [self.actor]))

    def assert_closed(self, reason):
        state = self.cluster.read()
        self.assertEqual((state["tasks"], state["actors"]), ({}, {}))
        deleted = [args[args.index("delete") + 1] for _, args, _ in state["calls"] if "delete" in args]
        self.assertEqual(deleted, ["agenttasks.bbaliyan.github.io", "actor"])
        for issue in (1, 7):
            self.assertIn(reason, self.bodies(issue)[-1])

    def test_a_task_in_use_stays(self):
        self.merge_request("opened")
        self.ok("clean-up")
        self.assert_open()
        self.assertEqual(self.gitlab.notes, {})
        name, patch = self.cluster.read()["lease"]
        self.assertEqual(name, "demo-task-clean-up")
        self.assertRegex(patch["spec"]["renewTime"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")

    def test_a_merged_request_closes_the_task(self):
        self.merge_request("closed", closed_at=ago(hours=1))
        self.merge_request("merged")
        self.ok("clean-up")
        self.assert_closed("is merged")

    def test_a_closed_request_closes_the_task_a_day_after_the_notice(self):
        """The first run sees the close days later. The task still gets its day."""
        self.merge_request("closed", closed_at=ago(days=30))
        self.merge_request("closed", closed_at=ago(days=9))
        for _ in range(2):
            self.ok("clean-up")
        self.assert_open()
        self.assertEqual((len(self.bodies(7)), self.bodies(1)), (1, []))
        self.assertIn("closes 24 hours after this note", self.bodies(7)[0])
        self.add_notice(days=23 / 24)
        self.ok("clean-up")
        self.assert_open()
        self.add_notice(days=25 / 24)
        self.ok("clean-up")
        self.assert_closed("is closed")

    def test_an_old_note_that_was_edited_into_the_notice_is_a_new_notice(self):
        self.merge_request("closed", closed_at=ago(days=9))
        self.ok("clean-up")
        [note] = self.gitlab.notes.values()
        note["created_at"] = ago(days=30)
        self.ok("clean-up")
        self.assert_open()

    def test_the_time_after_the_notice_is_a_setting(self):
        self.merge_request("closed", closed_at=ago(days=9))
        self.ok("clean-up", TASK_CLOSED_HOURS="26")
        self.assertIn("closes 26 hours after this note", self.bodies(7)[0])

    def test_a_closed_request_of_a_deleted_ticket(self):
        del self.gitlab.tickets[7]
        self.merge_request("closed", closed_at=ago(days=9))
        self.ok("clean-up")
        self.assert_open()
        self.assertEqual(len(self.bodies(1)), 1)
        self.add_notice(days=2)
        self.ok("clean-up")
        self.assertEqual(self.cluster.read()["tasks"], {})

    def test_a_request_that_opens_again_keeps_the_task_and_a_new_close_needs_a_new_notice(self):
        self.merge_request("closed", closed_at=ago(days=30))
        self.merge_request("closed", closed_at=ago(days=3))
        self.ok("clean-up")
        self.add_notice(days=2)
        [_, request] = self.gitlab.merge_requests
        request["state"] = "opened"
        self.ok("clean-up")
        self.assert_open()
        request |= {"state": "closed", "closed_at": ago(hours=1)}
        self.ok("clean-up")
        self.assert_open()
        self.assertEqual(len(self.bodies(7)), 2)

    def test_a_closed_request_without_its_time(self):
        self.merge_request("closed", updated_at=ago(hours=1))
        self.ok("clean-up")
        self.add_notice(days=2)
        self.ok("clean-up")
        self.assert_closed("is closed")

    def test_a_closed_request_beside_an_open_one_changes_nothing(self):
        self.merge_request("closed")
        self.merge_request("opened")
        self.ok("clean-up")
        self.assert_open()

    def test_a_request_that_merges_now_changes_nothing(self):
        for other in ("locked", "closed"):
            self.merge_request("locked")
            self.merge_request(other)
            self.ok("clean-up")
            self.assert_open()

    def test_a_request_of_another_person_does_not_close_the_task(self):
        self.gitlab.merge_requests.append(foreign_request("closed"))
        self.ok("clean-up")
        self.assert_open()

    def test_an_expired_task_closes_even_when_it_runs_and_gitlab_fails(self):
        self.add_record(expiresAt=ago(minutes=1))
        self.add_actor(self.actor, state="ACTOR_STATE_RUNNING")
        self.gitlab.fail = {("GET", "merge_requests"): 500, ("POST", "issues"): 500}
        self.refused("clean-up", "could not be handled")
        state = self.cluster.read()
        self.assertEqual((state["tasks"], state["actors"], state["lease"]), ({}, {}, None))

    def test_a_task_without_use_gets_one_notice_and_closes_after_it(self):
        self.add_actor(self.actor, used=ago(days=12))
        self.ok("clean-up")
        self.ok("clean-up")
        self.assert_open()
        self.assertEqual(len(self.bodies(7)), 1)
        self.assertIn("3 more days", self.bodies(7)[0])
        # The notice names the day of the last use, so both change together here.
        used = ago(days=15)
        self.gitlab.notes.clear()
        self.add_actor(self.actor, used=used)
        self.ok("clean-up")
        self.assert_open()
        self.add_notice(days=4)
        self.ok("clean-up")
        self.assert_closed("nobody used it")

    def test_no_task_closes_without_a_notice_long_enough_before(self):
        self.add_actor(self.actor, used=ago(days=60))
        self.ok("clean-up")
        self.add_notice(days=2)
        self.ok("clean-up")
        self.assert_open()

    def test_an_old_notice_closes_nothing_before_the_idle_time_ends(self):
        self.add_actor(self.actor, used=ago(days=12))
        self.ok("clean-up")
        self.add_notice(days=4)
        self.ok("clean-up")
        self.assert_open()

    def test_a_notice_of_another_person_does_not_count(self):
        self.add_actor(self.actor, used=ago(days=60))
        self.ok("clean-up")
        self.add_notice(days=10, author=42)
        self.ok("clean-up")
        self.assert_open()
        self.assertEqual(len(self.bodies(7)), 2)

    def test_a_task_that_was_used_after_the_notice_stays(self):
        self.add_actor(self.actor, used=ago(days=60))
        self.ok("clean-up")
        self.add_notice(days=4)
        self.add_actor(self.actor, used=ago(days=1))
        self.ok("clean-up")
        self.assert_open()

    def test_an_actor_that_runs_is_in_use(self):
        self.add_actor(self.actor, used=ago(days=60), state="ACTOR_STATE_RUNNING")
        self.ok("clean-up")
        self.assert_open()
        self.assertEqual(self.gitlab.notes, {})

    def test_a_notice_before_the_expiry(self):
        self.add_record(expiresAt=(datetime.now(UTC) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.ok("clean-up")
        self.assert_open()
        self.assertIn("its time ends", self.bodies(7)[0])

    def test_a_long_ticket_still_shows_the_notice(self):
        self.gitlab.notes = {number: {"id": number, "issue": 7, "body": "x", "author": {"id": 42}} for number in range(100)}
        self.add_actor(self.actor, used=ago(days=12))
        self.ok("clean-up")
        self.ok("clean-up")
        self.assertEqual(len(self.bodies(7)), 101)

    def test_a_record_whose_actor_is_gone_or_another_one(self):
        self.add_actor(self.actor, uid="1" + UID[1:])
        self.ok("clean-up")
        self.assert_closed("actor is gone")
        self.add_record()
        self.ok("clean-up")
        self.assertEqual(self.cluster.read()["tasks"], {})

    def test_actors_without_a_record(self):
        old, new, golden = f"t{'1' * 12}-{'a' * 40}", f"t{'2' * 12}-{'a' * 40}", "5b0e6c1a-8f3e-4a57-9d0c-3b6a1f2e4d5c"
        other_base = f"{TASK}-{'b' * 40}"
        for name in (old, golden, other_base):
            self.add_actor(name)
        self.add_actor(new, created=ago(minutes=30))
        self.ok("clean-up")
        self.assertEqual(sorted(self.cluster.read()["actors"]), sorted([self.actor, new, golden, other_base]))

    def test_an_actor_stays_when_its_record_cannot_be_deleted(self):
        self.merge_request("merged")
        self.cluster.change(fail={"kubectl delete": "Error from server (Forbidden): x"})
        self.refused("clean-up", "could not be handled")
        self.assert_open()

    def test_one_failure_does_not_stop_the_others_but_stops_the_lease(self):
        second = "t" + "9" * 12
        self.add_record(second, actorUID=UID, expiresAt=ago(days=1))
        self.gitlab.fail = {("GET", "merge_requests"): 500}
        self.refused("clean-up", "1 tasks or actors")
        state = self.cluster.read()
        self.assertEqual((list(state["tasks"]), state["lease"]), ([TASK], None))

    def test_a_failed_lookup_of_an_actor_does_not_stop_the_others(self):
        """The actor of the first task is not in the list, so it is read alone."""
        first, orphan = "t" + "0" * 12, f"t{'1' * 12}-{'a' * 40}"
        self.add_record(first)
        self.merge_request("merged")
        self.add_actor(orphan)
        self.cluster.change(tasks=dict(sorted(self.cluster.read()["tasks"].items())), fail={
            "kubectl-ate get actor t000": "rpc error: code = Unavailable desc = x"})
        self.assertIn(f"{first}: the actor: Unavailable", self.refused("clean-up", "1 tasks or actors").stdout)
        state = self.cluster.read()
        self.assertEqual((list(state["tasks"]), state["actors"], state["lease"]), ([first], {}, None))

    def test_a_deleted_ticket(self):
        del self.gitlab.tickets[7]
        self.add_actor(self.actor, used=ago(days=60))
        for _ in range(2):
            self.ok("clean-up")
        self.assert_open()
        self.assertEqual(len(self.bodies(1)), 1)
        self.assertIn("was last used", self.bodies(1)[0])
        self.assertIsNotNone(self.cluster.read()["lease"])
        self.add_notice(days=4)
        self.ok("clean-up")
        self.assertEqual((self.cluster.read()["tasks"], self.cluster.read()["actors"]), ({}, {}))
        self.assertIn("nobody used it", self.bodies(1)[-1])
        self.assertEqual((len(self.bodies(1)), self.bodies(7)), (2, []))

    def test_a_ticket_that_cannot_be_read_is_not_a_deleted_one(self):
        self.add_actor(self.actor, used=ago(days=60))
        self.gitlab.fail = {("GET", "issues/7"): 500}
        self.refused("clean-up", "could not be handled")
        self.assertEqual(self.gitlab.notes, {})

    def test_a_record_that_names_another_actor_deletes_nothing(self):
        self.add_actor("golden-main")
        self.add_record("golden", baseCommit="main", expiresAt=ago(days=1))
        self.refused("clean-up", "1 tasks or actors")
        state = self.cluster.read()
        self.assertEqual((set(state["tasks"]), set(state["actors"])), ({TASK, "golden"}, {self.actor, "golden-main"}))

    def test_a_record_with_an_invalid_base_keeps_its_actor(self):
        self.add_record(baseCommit="not-a-commit")
        self.refused("clean-up", "1 tasks or actors")
        self.assert_open()

    def test_an_answer_that_stops_early_does_not_stop_the_others(self):
        self.add_record("t" + "9" * 12, actorUID=UID, expiresAt=ago(days=1))
        self.gitlab.fail = {("GET", "merge_requests"): "truncated"}
        self.refused("clean-up", "1 tasks or actors")
        self.assertEqual(list(self.cluster.read()["tasks"]), [TASK])

    def test_a_list_that_fails_removes_nothing(self):
        for command in ("kubectl get", "kubectl-ate get actors"):
            self.cluster.change(fail={command: "Error from server (Forbidden): x"})
            self.refused("clean-up", "Forbidden")
            self.assert_open()

    def test_another_project_cannot_run_it(self):
        self.refused("clean-up", "ID token", self.token(project_id="21"))
