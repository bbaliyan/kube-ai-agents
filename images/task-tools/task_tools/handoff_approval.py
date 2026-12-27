"""Verifies that a handoff ticket has a current approval, before a task starts from it.

The protected handoff job of the platform writes the records on the audit issue, and this module only reads them. The
ticket is trusted for nothing: its marker shows that an approval is necessary, and never that there is one.

The settings come from the instance, which only the platform can change. No variable of the job replaces one of them.
"""

import base64
import hashlib
import os
import re
import tempfile

from . import settings
from .gitlab import GitLab
from .handoff_contract import is_text, load, need
from .handoff_sources import DIGEST, LOGIN, RECORD, Sources
from .identity import USER_ID
from .log import say
from .review import digest, encode
from .tickets import check_audit_issue, open_ticket, text_of

POLICY_TOKEN_FILE = "/var/run/task/policy/token"
TICKET, TICKET_RECORD = "handoff-v1:", "handoff-ticket-v1:"
# Also on a later line or after spaces, so an edited handoff does not pass as an ordinary ticket.
MARKER = re.compile(rf"^\s*{TICKET}", re.MULTILINE)
CONFIG = {"projectId", "auditAuthorId", "policyProject", "policyRevision", "policyFile", "alias", "route"}
ROUTE = {"model", "url", "location"}
TICKET_FIELDS = {"version", "kind", "handoff", "identity", "answers_digest", "task", "route",
                 "owner_records", "issue", "text", "by", "by_id", "job"}
IDENTITY_FIELDS = {"project_id", "ticket", "request_digest", "base_commit", "files_digest", "policy_revision",
                   "plan_digest", "decision_digest", "confirmations_digest"}


def is_number(value):
    return type(value) is int and value > 0


def is_digest(value):
    return isinstance(value, str) and bool(DIGEST.fullmatch(value))


def is_commit(value):
    return isinstance(value, str) and bool(settings.COMMIT.fullmatch(value))


def read_config(config):
    """The handoff settings of the instance, or None when it takes no handoff."""
    if "handoff" not in config:
        return None
    value = load("the handoff settings of the instance", config["handoff"].encode(errors="surrogatepass"))
    need(isinstance(value, dict) and set(value) == CONFIG and is_number(value["projectId"]) and is_number(value["auditAuthorId"])
         and is_commit(value["policyRevision"]) and all(is_text(value[name]) for name in ("policyProject", "policyFile", "alias"))
         and isinstance(value["route"], dict) and set(value["route"]) == ROUTE and all(map(is_text, value["route"].values())),
         "the handoff settings of the instance are not valid")
    need(value["alias"] == config["model"], "the handoff settings are for another model than the one of the instance")
    return value


def approval_of(ticket, config, audit_issue):
    """None for an ordinary ticket. A ticket of the audit author stays a handoff when a person removes its marker."""
    handoff, marked = read_config(config), MARKER.search(ticket.get("description") or "")
    if handoff is None:
        need(not marked, "the ticket holds a handoff, and this instance takes none")
        return None
    if not marked and ticket["author"]["id"] != handoff["auditAuthorId"]:
        return None
    return Approval(ticket["iid"], text_of(ticket), config, handoff, audit_issue)


def is_ticket_record(value):
    if not (isinstance(value, dict) and set(value) == TICKET_FIELDS and type(value["version"]) is int and value["version"] == 1):
        return False
    identity = value["identity"]
    return (isinstance(identity, dict) and set(identity) == IDENTITY_FIELDS
            and is_number(identity["project_id"]) and is_number(identity["ticket"])
            and all(is_digest(identity[name]) for name in IDENTITY_FIELDS if name.endswith("_digest"))
            and is_commit(identity["base_commit"]) and is_commit(identity["policy_revision"])
            and all(is_digest(value[name]) for name in ("handoff", "answers_digest", "task", "route", "owner_records", "text"))
            and (value["kind"] == "reserved" and value["issue"] is None or value["kind"] == "approved" and is_number(value["issue"]))
            and isinstance(value["by"], str) and bool(LOGIN.fullmatch(value["by"]))
            and all(isinstance(value[name], str) and USER_ID.fullmatch(value[name]) for name in ("by_id", "job")))


def records_of(notes, prefix, name):
    """The note ID and the record, oldest first."""
    return sorted(((note["id"], load(name, note["body"].removeprefix(prefix).encode(errors="surrogatepass")))
                   for note in notes if note["body"].startswith(prefix)), key=lambda item: item[0])


def ticket_records(notes):
    found = records_of(notes, TICKET_RECORD, "a ticket record")
    need(all(is_ticket_record(value) for _, value in found), "a ticket record is not valid")
    return found


def owner_pin(notes, identity):
    """Changes with each new, changed or removed owner record of the plan or the decision, and with no other note."""
    found = records_of(notes, RECORD, "an owner record")
    need(all(isinstance(value, dict) and "document" in value for _, value in found), "an owner record is not valid")
    return digest([[note, value] for note, value in found
                   if value["document"] in (identity["plan_digest"], identity["decision_digest"])])


def scope_of(value):
    return value["identity"]["project_id"], value["identity"]["ticket"], value["task"]


def is_superseded(records, approval):
    """The order is that of the first record of each handoff, so no later approval brings an old handoff back."""
    first = {}
    for note, value in records:
        first.setdefault(value["handoff"], note)
    return any(value["kind"] == "approved" and scope_of(value) == scope_of(approval)
               and first[value["handoff"]] > first[approval["handoff"]] for _, value in records)


def current_approval(notes, issue):
    """The note ID and the record of the newest approval of the ticket."""
    records = ticket_records(notes)
    approvals = [(note, value) for note, value in records if value["kind"] == "approved"]
    found = [(note, value) for note, value in approvals if value["issue"] == issue]
    need(found, "the ticket has no approval")
    note, approval = found[-1]
    need({value["issue"] for _, value in approvals if value["handoff"] == approval["handoff"]} == {issue},
         "the audit issue has approvals of this handoff for two tickets")
    # The handoff job reserves a handoff before it makes the ticket.
    need(any(value["kind"] == "reserved" and value["handoff"] == approval["handoff"] and at < note for at, value in records),
         "the approval has no reservation before it")
    need(not is_superseded(records, approval), "a newer handoff of the same task is approved")
    return note, approval


def read_handoff(text):
    description = text.partition("\n")[2]
    need(description.startswith(TICKET), "the ticket holds no handoff")
    try:
        data = base64.b64decode(description.removeprefix(TICKET), altchars=b"-_", validate=True)
    except ValueError:
        data = b""  # load refuses it
    handoff = load("the handoff", data)
    need(isinstance(handoff, dict) and TICKET + base64.urlsafe_b64encode(encode(handoff)).decode() == description,
         "the ticket holds no handoff")
    return handoff


class Approval:
    def __init__(self, issue, text, config, handoff, audit_issue):
        self.issue, self.text, self.config, self.settings, self.audit_issue = issue, text, config, handoff, audit_issue
        self.approved = None  # the note ID and the record of the first verification

    def sources(self, work, identity, handoff):
        """Sources reads variables, so each one that selects a source gets its approved value here."""
        os.environ.update(
            TASK_TICKET=str(identity["ticket"]), TASK_BASE_COMMIT=identity["base_commit"],
            TASK_SELECTED_PATHS=" ".join(handoff["selected_paths"]), TASK_POLICY_PROJECT=self.settings["policyProject"],
            TASK_POLICY_REVISION=self.settings["policyRevision"], TASK_POLICY_FILE=self.settings["policyFile"],
            TASK_POLICY_TOKEN_FILE=POLICY_TOKEN_FILE)
        sources = Sources(os.path.join(work, "repo"))
        sources.gitlab.me = self.settings["auditAuthorId"]
        return sources

    def check_ticket(self, gitlab):
        ticket = open_ticket(gitlab, self.issue)
        need(ticket["author"]["id"] == self.settings["auditAuthorId"], "the handoff ticket has another author")
        need(ticket.get("confidential") is True, "the handoff ticket is not confidential")
        need(text_of(ticket) == self.text, "the handoff ticket changed during the start")

    def snapshot(self, gitlab):
        """The ticket and the audit issue are as they must be, and these are the notes of the audit author."""
        self.check_ticket(gitlab)
        check_audit_issue(gitlab, self.audit_issue)
        return list(gitlab.my_notes(self.audit_issue))

    def verify(self, cluster):
        """Returns the approved base commit. It reads everything again on each call, and accepts only the first approval."""
        gitlab = GitLab.from_environment()
        gitlab.me = self.settings["auditAuthorId"]
        approved = current_approval(self.snapshot(gitlab), self.issue)
        need(self.approved in (None, approved), "the approval changed during the start")
        _, approval = approved
        identity = approval["identity"]
        need("sha256:" + hashlib.sha256(self.text.encode()).hexdigest() == approval["text"],
             "the ticket has another text than the approved one")
        handoff = read_handoff(self.text)
        need(digest(handoff) == approval["handoff"] and encode(handoff["identity"]) == encode(identity)
             and digest(handoff["task"]) == approval["task"], "the approval is for another handoff")
        need(identity["project_id"] == self.settings["projectId"], "the approval is for another project")
        with tempfile.TemporaryDirectory() as work:
            current = self.sources(work, identity, handoff).current()
        need(encode({name: identity[name] for name in current.identity}) == encode(current.identity)
             and handoff["classification"] == current.classification, "the handoff is stale")
        need(approval["by"] in current.assigners, "the approver is no assigner of the policy")
        need(approval["route"] == digest({"classification": current.classification, **current.route}),
             "the policy has another model route than the approved one")
        need(self.settings["route"] == current.route, "the instance has another model route than the approved one")
        # The sources take time to read. One last snapshot decides.
        need(cluster.instance_config() == self.config, "the settings of the instance changed during the start")
        notes = self.snapshot(gitlab)
        need(current_approval(notes, self.issue) == approved, "the approval changed during the start")
        need(owner_pin(notes, identity) == approval["owner_records"], "an owner record changed after the approval")
        self.approved = approved
        say(f"The ticket {self.issue} holds the approved handoff {approval['handoff']}")
        return identity["base_commit"]
