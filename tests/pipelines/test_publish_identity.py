"""Who can publish, and what the step fetch takes from the gate."""

import os

from world import PublishCase


class Identity(PublishCase):
    def test_a_retry_by_another_person_is_refused_in_every_step_with_a_right(self):
        other = self.token(user_id="43", user_login="ann")
        self.refused("base", "only the person who started", other)
        self.prepare()
        self.gate.requests.clear()
        os.remove(self.file("job/fetch/bundle"))
        self.refused("fetch", "only the person who started", other)
        self.assertEqual(self.gate.requests, [])
        self.refused("push", "only the person who started", other, GITLAB_USER_ID="42")
        self.assertIsNone(self.branch())

    def test_a_task_that_is_not_open(self):
        for label, change in {
            "expired": {"expiresAt": "2020-01-01T00:00:00Z"}, "closing": {"metadata": {"deletionTimestamp": "2020-01-01T00:00:00Z"}},
        }.items():
            with self.subTest(label=label):
                self.add_record(**change)
                self.refused("base", "closed or expired")
                self.refused("push", "closed or expired")
        self.cluster.change(tasks={})
        self.refused("base", "NotFound")

    def test_a_task_id_with_other_characters(self):
        for value in ("", "t0123456789a", "../x", "t0123456789ab\n", "T0123456789AB", "$(id)", "--all"):
            with self.subTest(value=value):
                for step in ("base", "push"):
                    self.refused(step, "TASK_ID", TASK_ID=value)
        self.assertEqual(self.cluster.read()["calls"], [])


class Fetch(PublishCase):
    def setUp(self):
        super().setUp()
        self.ok("base")

    def test_a_large_answer(self):
        self.gate.answers = [(200, b"x" * 2_000_000)]
        self.refused("fetch", "too large", TASK_MAX_BUNDLE_BYTES="1000000")
        self.assertFalse(os.path.exists(self.file("job/fetch/bundle")))

    def test_an_answer_that_stops_early(self):
        for chunked in (True, False):
            self.gate.answers = [("truncated", chunked)]
            self.refused("fetch", "server")
            self.assertFalse(os.path.exists(self.file("job/fetch/bundle")))

    def test_a_redirect_and_a_refusal(self):
        for status in (302, 403, 404, 500):
            with self.subTest(status=status):
                self.gate.answers = [(status, b"secret answer")]
                self.assertNotIn("secret answer", self.refused("fetch", f"answered {status}").stderr)
        self.assertEqual(len(self.gate.requests), 4)

    def test_an_actor_that_wakes_slowly(self):
        self.gate.answers = [(503, b""), (200, b"x")]
        self.ok("fetch")
        self.gate.answers = [(503, b"")]
        self.refused("fetch", "did not wake", TASK_FETCH_SECONDS="2")
