"""The few calls to the GitLab API. The project is a setting, and every value in a path is quoted."""

import json
from urllib.parse import quote, urlencode

from . import settings
from .errors import Refused
from .git import Remote
from .web import request

MAX_BYTES = 16 << 20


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

    def call(self, what, *path, method="GET", body=None, **query):
        address = "/".join(quote(str(part), safe="") for part in ("projects", self.project, *path))
        status, answer = request(
            f"{self.url}/api/v4/{address}" + (f"?{urlencode(query)}" if query else ""), method=method,
            headers={"PRIVATE-TOKEN": self.token, "Content-Type": "application/json"},
            data=None if body is None else json.dumps(body).encode(), ca_file=self.ca_file, max_bytes=MAX_BYTES, seconds=60,
        )
        if not 200 <= status < 300:
            raise GitLabError(status, what)
        try:
            return json.loads(answer) if answer else None
        except ValueError:
            raise Refused(f"GitLab gave no JSON for: {what}") from None

    def find(self, what, *path, **query):
        """None when GitLab answers 404."""
        try:
            return self.call(what, *path, **query)
        except GitLabError as error:
            if error.status == 404:
                return None
            raise

    def add_note(self, ticket, text):
        return self.call("a new note", "issues", ticket, "notes", method="POST", body={"body": text})["id"]

    def delete_note(self, ticket, note):
        self.call("the removal of a note", "issues", ticket, "notes", note, method="DELETE")

    def merge_requests(self, branch):
        found = self.call("the merge requests", "merge_requests", source_branch=branch, state="all", per_page=100)
        # A fork can use the same name for its branch.
        return [item for item in found if item["source_project_id"] == item["target_project_id"]]
