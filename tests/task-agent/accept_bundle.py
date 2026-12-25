"""Reads a bundle as the step "rebuild" of the publisher does, and prints the tree that it gets.

Arguments: the pack of the base commit, the base commit and the bundle. PYTHONPATH holds images/task-tools.
"""
import sys
import tempfile
import types

# The import of the bundle needs no sandbox, and this image does not have its library.
sys.modules["task_tools.isolation"] = types.SimpleNamespace(enter=None, limit_job=None)

from task_tools.changes import Rules
from task_tools.git import Repo
from task_tools.rebuild import import_bundle

base_pack, base, bundle = sys.argv[1:]
with tempfile.TemporaryDirectory() as work:
    repo = Repo(work)
    with open(base_pack, "rb") as pack:
        base_objects = repo.import_base(pack, base)
    print(repo.tree(import_bundle(repo, bundle, base, base_objects, Rules(), 20 << 20, 20000)))
