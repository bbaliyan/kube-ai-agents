"""The few calls to the GitLab API. The project is a setting, and every value in a path is quoted."""

import json
from functools import cached_property
from urllib.parse import quote, urlencode

from . import settings
from .errors import Refused
from .git import Remote
from .web import request

MAX_BYTES = 64 << 20
PAGE = 100
# A note has up to 1,000,000 characters, and JSON has up to 12 bytes for each. So a full page always fits.
NOTES_PAGE = 5


class GitLabError(Refused):
    def __init__(self, status, what):
        super().__init__(f"GitLab answered {status} for: {what}")
        self.status = status


class GitLab:
    def __init__(self, url, project, token, ca_file=""):
        self.url, self.project, self.token, self.ca_file = url, project, token, ca_file

    @classmethod
    def from_environment(cls):
        return cls(
            settings.gitlab_url(), settings.text("TASK_PROJECT", pattern=r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)+"),
            settings.secret("TASK_GITLAB_TOKEN_FILE", "/var/run/task/gitlab/token"), settings.text("TASK_CA_FILE", ""),
        )

    @property
    def remote(self):
        return Remote(f"{self.url}/{self.project}.git", self.token, self.ca_file)

    def call(self, what, *path, **options):
        return self.send(what, "projects", self.project, *path, **options)

    def send(self, what, *path, method="GET", body=None, **query):
        address = "/".join(quote(str(part), safe="") for part in path)
        status, answer = request(
            f"{self.url}/api/v4/{address}" + (f"?{urlencode(query, doseq=True)}" if query else ""), method=method,
            headers={"PRIVATE-TOKEN": self.token, "Content-Type": "application/json"},
            data=None if body is None else json.dumps(body).encode(), ca_file=self.ca_file, max_bytes=MAX_BYTES, seconds=60,
        )
        if not 200 <= status < 300:
            raise GitLabError(status, what)
        try:
            return json.loads(answer) if answer else None
        except ValueError:
            raise Refused(f"GitLab gave no JSON for: {what}") from None

    def default_commit(self):
        branch = self.call("the repo")["default_branch"]
        commit = self.call("the default branch", "repository", "branches", branch)["commit"]["id"]
        if not settings.COMMIT.fullmatch(commit):
            raise Refused("the default branch has no valid commit")
        return commit

    def find(self, what, *path, **query):
        """None when GitLab answers 404."""
        try:
            return self.call(what, *path, **query)
        except GitLabError as error:
            if error.status == 404:
                return None
            raise

    def pages(self, what, *path, per_page=PAGE, **query):
        page = 1
        while found := self.call(what, *path, per_page=per_page, page=page, **query):
            yield from found
            page += 1

    @cached_property
    def me(self):
        """The ID of the user of this token."""
        return self.send("the user of the token", "user")["id"]

    def my_notes(self, issue):
        """Another person can write the same text, so only our notes count."""
        found = self.pages("the notes", "issues", issue, "notes", per_page=NOTES_PAGE)
        return (note for note in found if note["author"]["id"] == self.me)

    def ensure_note(self, issue, text):
        """Writes the note once, also when an earlier run stopped before it."""
        if not any(note["body"] == text for note in self.my_notes(issue)):
            self.add_note(issue, text)

    def add_note(self, ticket, text):
        return self.call("a new note", "issues", ticket, "notes", method="POST", body={"body": text})["id"]

    def delete_note(self, ticket, note):
        self.call("the removal of a note", "issues", ticket, "notes", note, method="DELETE")

    def merge_requests(self, branch, **query):
        found = self.pages("the merge requests", "merge_requests", source_branch=branch, **query)
        # A fork can use the same name for its branch.
        return [item for item in found if item["source_project_id"] == item["target_project_id"]]

    def my_merge_requests(self, branch):
        """The ID of a task is public on its ticket, so any person can open and close a merge request for its branch."""
        found = self.merge_requests(branch, state="all", author_id=self.me)
        return [item for item in found if item["author"]["id"] == self.me]
