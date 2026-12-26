"""The steps list and approve for a sample project, for run.sh. GitLab is the one of the other tests."""

import os
import shutil
from pathlib import Path

from test_list import ListCase

STACK = os.environ["STACK"]
SAMPLE = Path(__file__).with_name(STACK)


class Approved(ListCase):
    base_files = {str(path.relative_to(SAMPLE)): path.read_text() for path in SAMPLE.rglob("*") if path.is_file()}

    def test(self):
        result = self.list(TASK_STACK=STACK)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        print(result.stdout)
        self.ok("approve", TASK_DEVELOPERS="42", TASK_APPROVE=self.request()[1])
        shutil.copytree(self.file("job"), f"/run/packages/{STACK}/job")
