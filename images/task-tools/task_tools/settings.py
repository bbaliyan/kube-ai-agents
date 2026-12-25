"""Settings of a job. The CI template sets them as TASK_* variables from the inputs of the consumer."""

import os
import re

from .errors import Refused

COMMIT = re.compile(r"[0-9a-f]{40}")
TASK_ID = re.compile(r"t[0-9a-f]{12}")


def text(name, default=None, pattern=None):
    value = os.environ.get(name, "") or default
    if value is None:
        raise Refused(f"{name} is not set")
    if pattern and not re.fullmatch(pattern, value):
        raise Refused(f"{name} is not valid")
    return value


def number(name, default):
    return int(text(name, str(default), r"[1-9][0-9]{0,11}"))
