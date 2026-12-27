"""A short-lived receipt for a trusted collector. Only the private result has review text."""

import os
import re
import time
from pathlib import Path

from . import review
from .errors import Refused
from .log import say

LIFETIME = 24 * 60 * 60


def validate(receipt):
    review.fields(receipt, "version identity role job_id status finished_at expires_at result_digest")
    review.require(type(receipt["version"]) is int and receipt["version"] == 1)
    review.require(receipt["role"] in review.ROLES)
    review.require(receipt["status"] in ("pass", "hold", "incomplete"))
    review.identity(receipt["identity"], confirmed=receipt["status"] != "incomplete")
    for key in ("job_id", "finished_at", "expires_at"):
        review.number(receipt[key])
    review.require(receipt["expires_at"] == receipt["finished_at"] + LIFETIME)
    review.require(re.fullmatch(r"sha256:[0-9a-f]{64}", receipt["result_digest"]))


def save(record):
    receipt = {k: record[k] for k in ("version", "identity", "role", "job_id", "status", "finished_at")}
    receipt.update(expires_at=record["finished_at"] + LIFETIME, result_digest=review.digest(record))
    validate(receipt)
    data = review.encode(receipt)
    review.require(len(data) <= 4096)
    with os.fdopen(os.open(os.environ["TASK_REVIEW_EVIDENCE"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        output.write(data)


def read(path):
    with path.open("rb") as source:
        receipt = review.decode(source.read(4097), 4096)
    validate(receipt)
    now = int(time.time())
    if now >= receipt["expires_at"]:
        path.unlink()
        raise Refused("review receipt expired")
    review.require(now >= receipt["finished_at"])
    return receipt


def publication(receipt):
    """Expose only two validated labels. The gate owns publication and aggregation."""
    validate(receipt)
    role, status = receipt["role"], receipt["status"]
    return f"Review receipt for {role} is {status}.", f"review_receipt_{role}_{status} 1"


def main():
    try:
        receipt = read(Path(os.environ["TASK_REVIEW_EVIDENCE"]))
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        raise Refused("invalid or missing review receipt") from None
    for line in publication(receipt):
        say(line)
