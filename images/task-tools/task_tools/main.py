import importlib
import sys
import traceback

from .errors import Refused
from .log import say

STEPS = ("start", "base", "fetch", "rebuild", "push", "clean-up", "list", "approve", "resolve", "fill",
         "review", "assess", "review-evidence", "planner", "architect", "handoff", "handoff-verify")


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in STEPS:
        say(f"usage: task-tools {'|'.join(STEPS)}", file=sys.stderr)
        return 2
    try:
        importlib.import_module(f".{sys.argv[1].replace('-', '_')}", __package__).main()
    except Refused as refusal:
        say(f"REFUSED: {refusal}", file=sys.stderr)
        return 1
    except Exception as error:
        # The message of an unknown error can hold task data, so the log gets its type and its place.
        place = traceback.extract_tb(error.__traceback__)[-1]
        say(f"FAILED: {type(error).__name__} at {place.filename}:{place.lineno}", file=sys.stderr)
        return 1
    return 0
