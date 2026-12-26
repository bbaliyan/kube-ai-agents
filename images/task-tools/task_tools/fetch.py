"""Publisher, step 2: asks the gate for the bundle of one task. It has no GitLab credential and no Kubernetes account.

The bundle is hostile, so this step only copies its bytes. Why a program and not curl: it first compares the person of
this job with the one that the step `base` read from the record, because another person can retry this job.
"""

import os
import time

from . import settings
from .access import require_requester
from .errors import Refused
from .log import say
from .web import request


def fetch(address, max_bytes, seconds, pause=5):
    end = time.monotonic() + seconds
    while True:
        left = end - time.monotonic()
        if left <= 0:
            raise Refused("the assistant did not wake in time")
        status, body = request(address, max_bytes=max_bytes, seconds=left)
        if status == 200:
            return body
        # The router answers 503 while an actor wakes.
        if status != 503:
            raise Refused(f"the gate answered {status}. Is the task open, and has the assistant made a commit?")
        time.sleep(pause)


def main():
    with open("base/requesterId") as file:
        require_requester(file.read())
    gate = settings.text("TASK_GATE_URL", pattern=r"https?://[A-Za-z0-9.:-]+")
    max_bytes = settings.number("TASK_MAX_BUNDLE_BYTES", 20 << 20)
    body = fetch(f"{gate}/tasks/{settings.task_id()}/bundle", max_bytes, settings.number("TASK_FETCH_SECONDS", 180))
    os.makedirs("fetch", exist_ok=True)
    with open("fetch/bundle", "wb") as file:
        file.write(body)
    say("The bundle is here.")
