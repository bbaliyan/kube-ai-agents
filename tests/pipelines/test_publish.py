"""base, fetch, rebuild and push with a real Git server over TLS."""

from support import TASK
from world import BRANCH, PublishCase, foreign_request

AGENT = {"GIT_AUTHOR_NAME": "Task agent", "GIT_AUTHOR_EMAIL": "task-agent@noreply.invalid"}
BOTH = AGENT | {name.replace("AUTHOR", "COMMITTER"): value for name, value in AGENT.items()}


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

    def test_a_gitlab_that_the_jobs_reach_through_its_service(self):
        """The mock over http stands for the Service. The links are references, so no text names the Service."""
        external = "https://gitlab.example.test"
        self.gitlab = self.new_gitlab(None)
        self.gitlab.url = self.gitlab.url.replace("localhost", "gitlab.demo.svc")
        settings = {"TASK_GITLAB_ISSUER": external}
        self.cluster.change(tasks={})
        self.refused("start", "InvalidIssuerError", self.token(), **settings)
        self.ok("start", self.token(iss=external), **settings)
        self.add_record()
        self.offer({"src/app.py": "new\n"})
        for step in ("base", "fetch", "rebuild", "push"):
            self.ok(step, self.token(iss=external), **settings)
        self.assertIsNotNone(self.branch())
        [request] = self.gitlab.merge_requests
        self.assertIn("for #7", request["description"])
        notes = [note["body"] for note in self.gitlab.notes.values()]
        self.assertEqual(len(notes), 4)
        for note in notes[2:]:
            self.assertIn(f"!{request['iid']}", note)
        self.assertNotIn(".svc", repr((self.gitlab.notes, self.gitlab.merge_requests)))

    def test_git_follows_no_redirect(self):
        """The other server wants no credential, because curl does not hand it on."""
        other = self.new_gitlab(self.server_file)
        other.git_is_public = True
        self.gitlab.git_redirect = other.url
        self.refused("base", "cannot be fetched")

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
        self.gitlab.merge_requests.append(foreign_request("closed", source_project_id=9, author={"id": 900}))
        self.publish({"src/app.py": "1\n"})
        self.assertIsNotNone(self.branch())

    def test_a_closed_request_of_another_person_does_not_count(self):
        self.gitlab.merge_requests.append(foreign_request("closed"))
        self.publish({"src/app.py": "1\n"})
        self.assertIsNotNone(self.branch())

    def move_branch(self, commit):
        self.project.git("update-ref", f"refs/heads/{BRANCH}", commit)

    def amended(self, content):
        """`git commit --amend` of a person: the author and the parent stay, the committer is the person."""
        tree = self.project.tree(self.project.files | {"src/app.py": content})
        return self.project.git("commit-tree", tree, "-p", self.project.base, data=f"Task {TASK}\n", env=AGENT)

    def test_the_commit_of_a_person_is_not_removed(self):
        self.publish({"src/app.py": "1\n"})
        self.prepare({"src/app.py": "2\n"})
        ours = self.branch()
        for label, commit in (
            ("new commit", self.project.change({"src/app.py": "by hand\n"})), ("amend", self.amended("by hand\n")),
            ("on top", self.project.git("commit-tree", f"{ours}^{{tree}}", "-p", ours, data="x\n", env=BOTH)),
        ):
            with self.subTest(label=label):
                self.move_branch(commit)
                self.refused("push", "a person pushed")
                self.assertEqual(self.branch(), commit)

    def test_a_branch_that_this_pipeline_did_not_make(self):
        """Its request can have another target, and its commit can look like ours."""
        bait = self.project.git("commit-tree", self.project.tree(self.project.files), "-p", self.project.base, data="x\n", env=BOTH)
        self.move_branch(bait)
        self.prepare()
        self.refused("push", "opened no merge request")
        self.gitlab.merge_requests.append(foreign_request("opened", target_branch="release", description="/merge"))
        self.refused("push", "another person opened !50")
        self.assertEqual((self.branch(), self.gitlab.notes), (bait, {}))

    def test_an_open_request_of_another_person_without_a_branch(self):
        self.gitlab.merge_requests.append(foreign_request("opened", target_branch="main"))
        self.prepare()
        pushes = []
        self.gitlab.before_push = lambda: pushes.append(1)
        self.refused("push", "another person opened !50 .* Close it")
        self.assertEqual(pushes, [])
        self.gitlab.merge_requests[0]["state"] = "closed"
        self.ok("push")

    def test_the_title_of_a_draft_fits(self):
        self.publish({"src/app.py": "1\n"})
        self.gitlab.merge_requests.append(foreign_request("opened", title="T" * 250))
        self.publish({"src/app.py": "2\n"})
        self.assertEqual(self.gitlab.merge_requests[1]["title"], "Draft: " + "T" * 248)

    def test_our_request_disappears(self):
        self.publish({"src/app.py": "1\n"})
        first = self.branch()
        for moment, count in (("on_fetch", 0), ("on_push", 2)):
            with self.subTest(moment=moment):
                self.prepare({"src/app.py": f"{moment}\n"})
                saved, pushes = list(self.gitlab.merge_requests), []

                def end(pushes=pushes):
                    self.gitlab.merge_requests.clear()

                setattr(self.gitlab, moment, end)
                on_push = self.gitlab.on_push
                self.gitlab.on_push = lambda on_push=on_push, pushes=pushes: (pushes.append(1), on_push())
                self.refused("push", "!1 of this task is gone")
                self.assertEqual((self.branch(), len(pushes)), (first, count))
                self.gitlab.on_fetch = self.gitlab.on_push = lambda: None
                self.gitlab.merge_requests[:] = saved

    def test_the_old_commit_comes_back_when_the_api_fails(self):
        self.publish({"src/app.py": "1\n"})
        first = self.branch()
        self.prepare({"src/app.py": "2\n"})

        def on_push():
            self.gitlab.merge_requests[0]["state"] = "closed"
            self.gitlab.fail = {("GET", "repository/branches"): 503}

        self.gitlab.on_push = on_push
        self.refused("push", "merged or closed")
        self.assertEqual(self.branch(), first)

    def test_a_deleted_ticket(self):
        del self.gitlab.tickets[7]
        self.publish({"src/app.py": "1\n"})
        self.assertEqual([note["issue"] for note in self.gitlab.notes.values()], [1])
        self.gitlab.fail = {("GET", "issues/7/"): 500}
        self.refused("push", "GitLab answered 500")
        self.gitlab.fail = {}
        del self.gitlab.tickets[1]
        self.refused("push", "GitLab answered 404")

    def test_a_ticket_that_is_deleted_while_its_note_is_written(self):
        def on_call(method, path):
            if (method, path) == ("POST", "issues/7/notes"):
                self.gitlab.tickets.pop(7, None)

        self.gitlab.on_call = on_call
        self.publish({"src/app.py": "1\n"})
        self.assertEqual([note["issue"] for note in self.gitlab.notes.values()], [1])

    def test_an_audit_issue_with_the_longest_notes(self):
        self.gitlab.notes = {
            number: {"id": number, "issue": 1, "body": "\U0001f600" * 1_000_000, "author": {"id": 900}} for number in range(6)}
        self.publish({"src/app.py": "1\n"})
        self.assertEqual(len(self.gitlab.notes), 8)

    def test_every_open_request_of_the_branch_is_a_draft_before_and_after_the_push(self):
        self.publish({"src/app.py": "1\n"})
        requests = self.gitlab.merge_requests
        requests[0] |= {"draft": False, "title": "Ready"}
        requests.insert(0, foreign_request("opened", title="Draft: decoy", draft=True))
        requests += [foreign_request("opened", iid=60 + number) for number in range(120)]
        requests.append(foreign_request("closed", iid=300))
        self.prepare({"src/app.py": "2\n"})
        drafts = []

        def on_push():
            drafts.append([item["draft"] for item in requests if item["state"] == "opened"])
            for item in requests:
                item |= {"draft": False, "title": "Ready"}

        self.gitlab.on_push = on_push
        self.ok("push")
        self.assertEqual(drafts, [[True] * 122])
        self.assertEqual({item["draft"] for item in requests if item["state"] == "opened"}, {True})
        self.assertFalse(requests[-1]["draft"])

    def test_a_request_that_ends_just_before_the_push(self):
        self.publish({"src/app.py": "1\n"})
        first = self.branch()
        self.prepare({"src/app.py": "2\n"})
        self.gitlab.on_fetch = lambda: self.gitlab.merge_requests[0].update(state="merged")
        pushes = []
        self.gitlab.on_push = lambda: pushes.append(1)
        self.refused("push", "merged or closed")
        self.assertEqual((self.branch(), pushes), (first, []))

    def test_a_task_that_ends_just_before_the_push(self):
        self.prepare()
        self.gitlab.on_fetch = lambda: self.cluster.change(tasks={})
        pushes = []
        self.gitlab.on_push = lambda: pushes.append(1)
        self.refused("push", "NotFound")
        self.assertEqual((self.branch(), pushes), (None, []))

    def test_a_request_or_a_task_that_ends_during_the_push_brings_the_old_commit_back(self):
        self.publish({"src/app.py": "1\n"})
        first, tasks = self.branch(), self.cluster.read()["tasks"]
        for label, end, message in (
            ("closed", lambda: self.gitlab.merge_requests[0].update(state="closed"), "merged or closed"),
            ("clean-up", lambda: self.cluster.change(tasks={}), "NotFound"),
        ):
            with self.subTest(label=label):
                self.prepare({"src/app.py": f"{label}\n"})
                tips = []

                def on_push(end=end, tips=tips):
                    tips.append(self.branch())
                    end()

                self.gitlab.on_push = on_push
                self.refused("push", message)
                # One push for the new commit and one for the way back.
                self.assertEqual((len(tips), tips[0], self.branch()), (2, first, first))
                self.assertNotEqual(tips[1], first)
                self.gitlab.on_push = lambda: None
                self.gitlab.merge_requests[0]["state"] = "opened"
                self.cluster.change(tasks=tasks)

    def test_the_way_back_does_not_remove_a_later_commit_of_a_person(self):
        self.publish({"src/app.py": "1\n"})
        by_hand = self.amended("by hand\n")
        self.prepare({"src/app.py": "2\n"})
        pushes = []

        def before_push():
            pushes.append(1)
            if len(pushes) == 1:
                self.gitlab.on_push = lambda: self.gitlab.merge_requests[0].update(state="closed")
            else:
                self.move_branch(by_hand)

        self.gitlab.before_push = before_push
        self.assertIn("was not put back", self.refused("push", "merged or closed").stdout)
        self.assertEqual((len(pushes), self.branch()), (2, by_hand))

    def test_a_first_publish_that_fails_leaves_no_branch_and_can_run_again(self):
        self.prepare()
        self.gitlab.fail = {("POST", "merge_requests"): 500}
        self.refused("push", "GitLab answered 500")
        self.assertIsNone(self.branch())
        self.gitlab.fail = {}
        self.ok("push")
        self.assertIsNotNone(self.branch())

    def test_a_missing_note_is_written_on_the_next_publish(self):
        self.prepare()
        self.gitlab.fail = {("POST", "issues/1/"): 500}
        self.refused("push", "GitLab answered 500")
        self.assertEqual((len(self.gitlab.merge_requests), self.gitlab.notes), (1, {}))
        self.gitlab.fail = {}
        # The same text of another person, on a full first page, is not our note.
        text = f"Task `{TASK}`: merge request !1"
        self.gitlab.notes = {number: {"id": number, "issue": 1, "body": text, "author": {"id": 43}} for number in range(100)}
        for _ in range(2):
            self.ok("push")
            ours = [(note["issue"], note["body"]) for note in self.gitlab.notes.values() if note["author"]["id"] == 900]
            self.assertEqual(ours, [(1, text), (7, text)])

    def test_a_push_of_a_person_at_the_same_time_wins(self):
        by_hand = self.project.change({"src/app.py": "by hand\n"})
        self.prepare()
        for moment in ("before_push", "on_push"):
            with self.subTest(moment=moment):
                setattr(self.gitlab, moment, lambda: self.move_branch(by_hand))
                self.refused("push", "refused the push")
                self.assertEqual(self.branch(), by_hand)
                setattr(self.gitlab, moment, lambda: None)
                self.project.git("update-ref", "-d", f"refs/heads/{BRANCH}")
