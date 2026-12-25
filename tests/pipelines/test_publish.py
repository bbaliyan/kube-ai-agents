"""base, fetch, rebuild and push with a real Git server over TLS."""

from support import TASK
from world import BRANCH, PublishCase


class Publish(PublishCase):
    def test_the_work_becomes_a_draft_merge_request(self):
        secret = self.actor.change({".gitlab-ci.yml": "evil\n"})
        tip = self.offer({"src/app.py": "new\n"}, secret)
        for step in ("base", "fetch", "rebuild", "push"):
            self.ok(step)
        git = self.project.git
        self.assertEqual(git("show", f"{BRANCH}:src/app.py"), "new")
        self.assertEqual(git("show", "-s", "--format=%P %an", BRANCH), f"{self.project.base} Task agent")
        for item in (secret, tip):
            with self.assertRaises(AssertionError):
                git("cat-file", "-e", item)
        [request] = self.gitlab.merge_requests
        self.assertEqual((request["target_branch"], request["source_branch"], request["assignee_id"]), ("main", BRANCH, 42))
        self.assertTrue(request["title"].startswith("Draft: "))
        self.assertIn("Requested by @ann for #7", request["description"])
        self.assertEqual(sorted(note["issue"] for note in self.gitlab.notes.values()), [1, 7])
        [(path, headers)] = self.gate.requests
        self.assertEqual(path, f"/tasks/{TASK}/bundle")
        self.assertFalse({"Authorization", "Private-Token", "Cookie"} & {name.title() for name in headers})

    def test_a_second_publish_replaces_the_commit_and_makes_the_request_a_draft_again(self):
        self.publish({"src/app.py": "1\n"})
        first = self.branch()
        self.gitlab.merge_requests[0] |= {"draft": False, "title": "Ready"}
        drafts = []
        self.gitlab.on_push = lambda: drafts.append(self.gitlab.merge_requests[0]["draft"])
        self.publish({"src/app.py": "2\n"})
        self.assertEqual(drafts, [True])
        self.assertNotEqual(self.branch(), first)
        self.assertEqual(self.project.git("show", "-s", "--format=%P", BRANCH), self.project.base)
        [request] = self.gitlab.merge_requests
        self.assertEqual((request["draft"], request["title"]), (True, "Draft: Ready"))
        self.assertEqual(len(self.gitlab.notes), 2)

    def test_a_request_marked_ready_during_the_push_is_a_draft_again(self):
        self.publish({"src/app.py": "1\n"})
        self.prepare({"src/app.py": "2\n"})
        self.gitlab.on_push = lambda: self.gitlab.merge_requests[0].update(draft=False, title="Ready")
        self.ok("push")
        self.assertTrue(self.gitlab.merge_requests[0]["draft"])

    def test_a_merged_or_closed_request_ends_the_task(self):
        self.publish({"src/app.py": "1\n"})
        first = self.branch()
        for state in ("merged", "closed", "locked"):
            self.gitlab.merge_requests[0]["state"] = state
            self.refused("push", "merged or closed")
        self.assertEqual(self.branch(), first)

    def test_a_request_of_a_fork_does_not_count(self):
        self.gitlab.merge_requests.append({"iid": 1, "source_branch": BRANCH, "state": "closed", "source_project_id": 9, "target_project_id": 1})
        self.publish({"src/app.py": "1\n"})
        self.assertIsNotNone(self.branch())

    def test_the_commit_of_a_person_is_not_removed(self):
        by_hand = self.project.change({"src/app.py": "by hand\n"})
        self.project.git("update-ref", f"refs/heads/{BRANCH}", by_hand)
        self.prepare()
        self.refused("push", "a person pushed")
        self.assertEqual(self.branch(), by_hand)

    def test_a_push_of_a_person_at_the_same_time_wins(self):
        by_hand = self.project.change({"src/app.py": "by hand\n"})
        self.prepare()
        for moment in ("before_push", "on_push"):
            with self.subTest(moment=moment):
                setattr(self.gitlab, moment, lambda: self.project.git("update-ref", f"refs/heads/{BRANCH}", by_hand))
                self.refused("push", "refused the push")
                self.assertEqual(self.branch(), by_hand)
                setattr(self.gitlab, moment, lambda: None)
                self.project.git("update-ref", "-d", f"refs/heads/{BRANCH}")
