"""The approved sources of a handoff: the ticket and Git from GitLab, the policy at a pinned commit and the owner records.

The protected job sets which ticket, base commit, paths and policy commit count. Everything else is read here, so no
document can state its own ticket text, blob ID, owner or classification. This module only reads.
"""

import base64
import hashlib
import re

from . import settings
from .changes import Rules, is_file
from .git import Repo
from .gitlab import GitLab
from .handoff_contract import Current, is_text, load, need
from .review import CLASSES, digest
from .start import check_audit_issue, ticket_text
from .trees import TREE, TreeReader

LOGIN = re.compile(r"[A-Za-z0-9_.-]{1,255}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MAX_PATH = 1024
RECORD = "handoff-owner-v1:"
RECORD_FIELDS = {"version", "kind", "identity", "item", "content", "by"}


def selected_paths(text, rules):
    paths = text.split()
    need(paths and len(set(paths)) == len(paths), "TASK_SELECTED_PATHS is empty or names a path twice")
    for path in paths:
        need(len(path) <= MAX_PATH, "a selected path is too long")
        # The publisher accepts one hidden path, the lock file of Maven. A handoff accepts none.
        need(not any(part.startswith(".") for part in path.split("/")), "a selected path is hidden")
        rule = rules.path_violation(path)
        need(rule is None, f"the publisher refuses a selected path: {rule}")
    return paths


def blob_of(reader, tree, path):
    """The blob ID, or None when the file does not exist yet."""
    mode, item = TREE, tree
    for part in path.split("/"):
        need(mode == TREE, "a selected path goes through a file")
        entries = reader.read(item)
        if part not in entries:
            need(part.casefold() not in map(str.casefold, entries), "a selected path differs from another one only in upper and lower case")
            return None
        mode, item = entries[part]
    need(is_file(mode), "a selected path is not a regular file")
    return item


def check_policy(policy, project_id):
    """Returns the classification and the owners. The route is for the class, so a missing one means no permission."""
    need(isinstance(policy, dict) and set(policy) == {"version", "project_id", "classification", "owners", "routes"},
         "policy: a field is missing or unknown")
    need(type(policy["version"]) is int and policy["version"] == 1, "policy: the version is not 1")
    need(type(policy["project_id"]) is int and policy["project_id"] == project_id, "policy: it is for another project")
    classification, owners, routes = policy["classification"], policy["owners"], policy["routes"]
    need(isinstance(classification, str) and classification in CLASSES, "policy: the classification is unknown")
    need(isinstance(owners, dict) and all(map(is_text, owners)), "policy: the owners are not valid")
    for logins in owners.values():
        need(isinstance(logins, list) and logins and all(isinstance(login, str) and LOGIN.fullmatch(login) for login in logins),
             "policy: a role has no valid list of logins")
    need(isinstance(routes, dict) and set(routes) <= set(CLASSES), "policy: a route is for an unknown classification")
    for name, route in routes.items():
        need(isinstance(route, dict) and set(route) == {"model", "url", "location"} and all(map(is_text, route.values())),
             "policy: a route is not valid")
        need(route["location"] in (("local",) if name == "restricted" else ("local", "cloud")),
             "policy: a route has a location that its classification does not allow")
    need(classification in routes, "policy: the classification has no approved route")
    return classification, owners


def owner_records(gitlab, issue, identity):
    """The newest record of each answer and confirmation for these inputs. Only the notes of our own token count."""
    newest, bound = {}, digest(identity)
    for note in gitlab.my_notes(issue):
        if not note["body"].startswith(RECORD):
            continue
        record = load("an owner record", note["body"].removeprefix(RECORD).encode(errors="surrogatepass"))
        need(isinstance(record, dict) and set(record) == RECORD_FIELDS and type(record["version"]) is int and record["version"] == 1
             and record["kind"] in ("answer", "confirmation") and isinstance(record["by"], str) and LOGIN.fullmatch(record["by"])
             and all(isinstance(record[name], str) and DIGEST.fullmatch(record[name]) for name in ("identity", "item", "content")),
             "an owner record is not valid")
        key = record["kind"], record["item"]
        if record["identity"] == bound and note["id"] > newest.get(key, (0,))[0]:
            newest[key] = note["id"], record["content"], record["by"]
    return {key: (content, by) for key, (_, content, by) in newest.items()}


class Sources:
    def __init__(self, work):
        self.repo, self.fetched = Repo(work), set()
        self.gitlab = GitLab.from_environment()
        self.policy = GitLab(
            self.gitlab.url, settings.text("TASK_POLICY_PROJECT", pattern=r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+"),
            settings.secret("TASK_POLICY_TOKEN_FILE", "/var/run/task/policy/token"), self.gitlab.ca_file)
        need(self.policy.project.casefold() != self.gitlab.project.casefold(), "the policy must be in another repo than the work")
        self.revision = settings.text("TASK_POLICY_REVISION", pattern=settings.COMMIT)
        self.policy_file = settings.text("TASK_POLICY_FILE", "handoff-policy.json", r"[A-Za-z0-9_./-]+")
        self.ticket, self.audit_issue = settings.number("TASK_TICKET"), settings.number("TASK_AUDIT_ISSUE")
        self.base = settings.text("TASK_BASE_COMMIT", pattern=settings.COMMIT)
        self.paths = selected_paths(settings.text("TASK_SELECTED_PATHS"), Rules.from_environment())

    def read_policy(self, project_id):
        file = self.policy.call("the policy", "repository", "files", self.policy_file, ref=self.revision)
        need(file["commit_id"] == self.revision, "GitLab gave the policy of another commit")
        try:
            data = base64.b64decode(file["content"], validate=True)
        except ValueError:
            data = b""  # load refuses it
        return check_policy(load("the policy", data), project_id)

    def files_at(self, commit):
        if commit not in self.fetched:
            self.repo.fetch_commit(self.gitlab.remote, commit)
            self.fetched.add(commit)
        with TreeReader(self.repo) as reader:
            tree = self.repo.tree(commit)
            return {path: blob_of(reader, tree, path) for path in self.paths}

    def read_files(self):
        head = self.gitlab.default_commit()
        if head != self.base:
            common = self.gitlab.call("the history of the base commit", "repository", "merge_base", **{"refs[]": [self.base, head]})
            need(common["id"] == self.base, "the base commit is not on the default branch")
        files = self.files_at(self.base)
        need(files == self.files_at(head), "a selected file changed on the default branch")
        return files

    def current(self):
        project_id = self.gitlab.call("the repo")["id"]
        # First, so an unknown classification stops the job before it reads the request.
        classification, owners = self.read_policy(project_id)
        files = self.read_files()
        request = ticket_text(self.gitlab, self.ticket)
        identity = {
            "project_id": project_id, "ticket": self.ticket,
            "request_digest": "sha256:" + hashlib.sha256(request.encode()).hexdigest(),
            "base_commit": self.base, "files_digest": digest(files), "policy_revision": self.revision,
        }
        check_audit_issue(self.gitlab, self.audit_issue)
        return Current(identity, classification, owners, files, owner_records(self.gitlab, self.audit_issue, identity))
