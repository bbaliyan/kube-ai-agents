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


def save(folder, name, document):
    target = os.path.join(folder, f"{name}.json")
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            os.chmod(file.fileno(), 0o600)
            file.write(written(document))
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise Refused(f"{name}.json cannot be written") from None
    try:
        os.link(tmp, target)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise Refused(f"{name}.json exists or cannot be written") from None
    try:
        os.unlink(tmp)
    except OSError:
        pass


def assembled(folder):
    documents = [read_document(folder, name) for name in DOCUMENTS]
    with tempfile.TemporaryDirectory() as work:
        sources = Sources(os.path.join(work, "repo"))
        assemble(sources.current(), *documents)
        # Again, because a person can change the ticket, merge or answer while this runs.
        return assemble(sources.current(), *documents)


def main(*, verify=False):
    folder = settings.text("TASK_HANDOFF_DIR")
    if verify:
        given = read_document(folder, "handoff")
    handoff = assembled(folder)
    if verify:
        if encode(given) != encode(handoff):
            raise Refused("handoff: it is not the assembly of its inputs")
    else:
        save(folder, "handoff", handoff)
    say(f"The handoff is {'valid' if verify else 'ready'}: {digest(handoff)}")
