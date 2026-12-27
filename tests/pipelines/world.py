"""One repo, one GitLab, one gate and one cluster for a test, and a way to run a step as its job does."""

import os
import shutil
import subprocess
import tempfile

from mocks import TOKEN, ClusterStub, GateMock, GitLabMock, certificate, id_token
from support import BASE_FILES, TASK, Project, TestCase

OPT_IN = {".gitlab/task-agents.yml": "{}\n"}


class WorldCase(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.ca, cls.server_file = certificate(directory.name)

    def setUp(self):
        super().setUp()
        self.project = Project(self.file("project"), BASE_FILES | OPT_IN)
        self.gitlab = self.new_gitlab(self.server_file)
        self.gate = GateMock()
        self.addCleanup(self.gate.server.stop)
        self.cluster = ClusterStub(self.work)
        os.makedirs(self.file("job"))
        with open(self.file("token"), "w") as file:
            file.write(TOKEN + "\n")

    def new_gitlab(self, server_file):
        gitlab = GitLabMock(self.project, server_file)
        self.addCleanup(gitlab.server.stop)
        return gitlab

    def token(self, **changes):
        return id_token(self.gitlab.url, **changes)

    def command(self, name):
        return ["python3", "-I", "-B", "approve/task-tools.pyz", name] if name == "resolve" else ["task-tools", name]

    def step(self, name, token=None, **variables):
        env = {
            "PATH": f"{self.cluster.bin}:{os.environ['PATH']}", "HOME": "/tmp", "STUB_STATE": self.cluster.file,
            "TASK_ID_TOKEN": token or self.token(), "TASK_GITLAB_URL": self.gitlab.url, "TASK_CA_FILE": self.ca,
            "TASK_CONTROL_PROJECT_ID": "20", "TASK_CONTROL_REF": "main", "TASK_INSTANCE": "demo", "TASK_NAMESPACE": "demo-ns",
            "TASK_PROJECT": "group/repo", "TASK_GITLAB_TOKEN_FILE": self.file("token"), "TASK_AUDIT_ISSUE": "1",
            "TASK_BASE_HOST": "tasks.example.test", "TASK_TICKET": "7", "TASK_ID": TASK, "TASK_GATE_URL": self.gate.url,
        } | variables
        return subprocess.run(
            self.command(name), cwd=self.file("job"), env=env, text=True, capture_output=True, check=False, timeout=60)

    def ok(self, name, *args, **variables):
        result = self.step(name, *args, **variables)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return result

    def refused(self, name, message, *args, **variables):
        result = self.step(name, *args, **variables)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stderr, f"^REFUSED: .*{message}")
        return result

    def record(self, **spec):
        """An open task of the person 42."""
        spec = {
            "webUser": "42", "requesterId": "42", "requesterLogin": "ann", "actorUID": "0b0e6c1a-8f3e-4a57-9d0c-3b6a1f2e4d5c",
            "baseCommit": self.project.base, "expiresAt": "2099-01-01T00:00:00Z", "ticket": 7, "ticketHash": "sha256:" + "0" * 64,
            "model": "mock", "image": "registry.example.test/task-agent@sha256:" + "0" * 64,
        } | spec
        return {"metadata": {"name": TASK}, "spec": spec}

    def add_record(self, name=TASK, metadata=None, **spec):
        tasks = self.cluster.read()["tasks"]
        record = self.record(**spec)
        record["metadata"] = {"name": name} | (metadata or {})
        self.cluster.change(tasks=tasks | {name: record})


BRANCH = f"agent/{TASK}"


def foreign_request(state, iid=50, **more):
    """A merge request of another person for the branch of the task."""
    return {"iid": iid, "source_branch": BRANCH, "state": state, "draft": False, "title": "Mine", "author": {"id": 43},
            "source_project_id": 1, "target_project_id": 1} | more


class PublishCase(WorldCase):
    def setUp(self):
        super().setUp()
        # The actor has its own clone, so nothing of its history is on the server.
        shutil.copytree(self.project.path, self.file("actor"))
        self.actor = object.__new__(type(self.project))
        self.actor.path, self.actor.files, self.actor.base = self.file("actor"), self.project.files, self.project.base
        self.add_record()

    def offer(self, changes, *parents):
        tip = self.actor.change(changes, *parents)
        with open(self.actor.bundle(tip, self.file("bundle")), "rb") as file:
            self.gate.answers = [(200, file.read())]
        return tip

    def publish(self, changes):
        self.offer(changes)
        for step in ("base", "fetch", "rebuild", "push"):
            self.ok(step)

    def prepare(self, changes=None):
        self.offer(changes or {"src/app.py": "new\n"})
        for step in ("base", "fetch", "rebuild"):
            self.ok(step)

    def branch(self):
        try:
            return self.project.git("rev-parse", "--verify", f"refs/heads/{BRANCH}")
        except AssertionError:
            return None
