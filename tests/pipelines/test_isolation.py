"""The isolation of the step `rebuild`, through its real entry point. `git` is tests/pipelines/git-probe here."""

import os
import subprocess
import sys
from unittest.mock import patch

from support import TASK, Project, TestCase
from task_tools.isolation import enter


class Isolation(TestCase):
    def setUp(self):
        super().setUp()
        project = Project(self.file("project"))
        for name in ("base", "fetch"):
            os.makedirs(self.file(f"job/{name}"))
        project.base_pack(self.file("job/base/pack"))
        with open(self.file("job/base/commit"), "w") as file:
            file.write(project.base)
        with open(self.file("job/secret"), "w") as file:
            file.write("secret")
        project.bundle(project.change({"src/app.py": "new\n"}), self.file("job/fetch/bundle"))

    def run_step(self, *before, **variables):
        return subprocess.run([*before, "task-tools", "rebuild"], cwd=self.file("job"), text=True, capture_output=True, check=False,
                              env=os.environ | {"TASK_ID": TASK, "CI_JOB_TOKEN": "secret"} | variables)

    def test_a_process_of_the_step_reaches_nothing(self):
        result = self.run_step()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        with open(self.file("job/rebuild/probe")) as file:
            self.assertEqual(
                file.read().splitlines(),
                ["socket EPERM", "environments 0", "write EACCES", "read EACCES", "token False"])

    def test_the_probe_can_do_all_of_it_without_the_isolation(self):
        """The control of the test above."""
        os.makedirs(self.file("job/rebuild"))
        subprocess.run(["git", "--version"], cwd=self.file("job"), check=True, capture_output=True, env=os.environ | {"X_TOKEN": "1"})
        with open(self.file("job/rebuild/probe")) as file:
            lines = file.read().splitlines()
        self.assertEqual([lines[0], *lines[2:]], ["socket ok", "write ok", "read ok", "token True"])
        self.assertNotEqual(lines[1], "environments 0")

    def test_a_job_cannot_skip_the_isolation(self):
        result = self.run_step(TASK_WORK="/tmp")
        self.assertEqual((result.returncode, result.stderr), (1, "REFUSED: the file system filter does not work here\n"))

    def test_a_kernel_without_landlock_is_refused(self):
        code = (
            "import errno, os, seccomp\nrules = seccomp.SyscallFilter(defaction=seccomp.ALLOW)\n"
            "rules.add_rule(seccomp.ERRNO(errno.ENOSYS), 'landlock_create_ruleset')\nrules.load()\n"
            "os.execvp('task-tools', ['task-tools', 'rebuild'])")
        result = self.run_step(sys.executable, "-c", code, "ignored")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("landlock", result.stderr)
        self.assertFalse(os.path.exists(self.file("job/rebuild/pack")))

    def test_the_program_itself_gets_no_token(self):
        """Git never sees the environment of the program, so the probe cannot prove this."""
        given = {"TASK_ID": TASK, "TASK_API_TOKEN": "secret", "CI_JOB_TOKEN": "secret", "LD_PRELOAD": "x"}
        with patch.dict(os.environ, given, clear=True), patch("os.execvpe") as run:
            enter("rebuild", read=(), write=self.file("out"))
        environment = run.call_args.args[2]
        self.assertEqual(set(environment), {"TASK_ID", "TASK_WORK", "PATH", "HOME", "TMPDIR"})

    def test_the_other_system_calls(self):
        code = (
            "import ctypes, os\nfrom task_tools.isolation import drop_network\ndrop_network()\n"
            "libc = ctypes.CDLL(None, use_errno=True)\n"
            "for number in (425, 438, {'x86_64': 101, 'aarch64': 117}[os.uname().machine]):\n"
            "    assert libc.syscall(number, 0, 0, 0, 0) == -1 and ctypes.get_errno() == 1, number\n")
        result = subprocess.run([sys.executable, "-c", code], text=True, capture_output=True, check=False,
                                env=os.environ | {"PYTHONPATH": sys.path[0]})
        self.assertEqual(result.returncode, 0, result.stderr)
