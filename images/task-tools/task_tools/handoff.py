"""Makes a handoff from its documents, when each of them fits the approved sources.

It calls no model and writes nothing to GitLab. Its one output is handoff.json, after every rule passed.
"""

import os
import tempfile

from . import settings
from .errors import Refused
from .handoff_contract import MAX_DOCUMENT_BYTES, assemble, load, written
from .handoff_sources import Sources
from .log import say
from .request import read_limited
from .review import digest, encode

DOCUMENTS = ("plan", "answers", "decision", "confirmations")


def read_document(folder, name):
    return load(name, read_limited(os.path.join(folder, f"{name}.json"), MAX_DOCUMENT_BYTES))


def assembled(folder):
    documents = [read_document(folder, name) for name in DOCUMENTS]
    with tempfile.TemporaryDirectory() as work:
        sources = Sources(os.path.join(work, "repo"))
        current = sources.current()
        handoff = assemble(current, *documents)
        # A person can change the ticket or merge while this runs.
        if sources.current() != current:
            raise Refused("an approved source changed while this ran")
    return handoff


def main(*, verify=False):
    folder = settings.text("TASK_HANDOFF_DIR")
    if verify:
        given = read_document(folder, "handoff")
    handoff = assembled(folder)
    if verify:
        if encode(given) != encode(handoff):
            raise Refused("handoff: it is not the assembly of its inputs")
    else:
        try:
            with open(os.open(os.path.join(folder, "handoff.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(written(handoff))
        except OSError:
            raise Refused("handoff.json exists or cannot be written") from None
    say(f"The handoff is {'valid' if verify else 'ready'}: {digest(handoff)}")
