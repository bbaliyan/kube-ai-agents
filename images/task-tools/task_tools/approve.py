"""Packages, step 2: verifies the person who approves the request, and records it.

The audit issue gets the person, the digest and the request. The later jobs get a file with the digest. GitLab names the
person who started or retried this job, so a retry verifies that person and writes a second note.

It also hands this program to the step `resolve`, which runs in the image of the stack. No job checks anything out, and
that image does not hold the program.
"""

import json
import os
import sys
import zipapp

from . import request, settings
from .access import require_developer
from .gitlab import GitLab
from .log import say
from .start import as_data
from .tickets import check_audit_issue


def main():
    person = require_developer()
    found, digest = request.read_request(), request.approved_digest()
    gitlab, issue = GitLab.from_environment(), settings.number("TASK_AUDIT_ISSUE")
    check_audit_issue(gitlab, issue)
    subject = f"Task `{found['task']}`" if found["task"] else "The default branch"
    gitlab.add_note(issue, "\n".join((
        f"{subject}: packages approved", "",
        f"- Approved by: `{person.login}` (ID {person.id})", f"- Digest: `{digest}`", "",
        "The request:", "", "```json", as_data(found), "```",
    )))
    os.makedirs("approve", exist_ok=True)
    zipapp.create_archive(sys.path[0], request.PROGRAM)
    with open(request.APPROVAL, "w") as file:
        json.dump({"digest": digest, "person": person.id}, file)
    say(f"The person {person.id} approved the request {digest}.")
