"""Task records through kubectl, and actors through kubectl-ate."""

import json
import re
import subprocess
from datetime import UTC, datetime

from . import settings
from .errors import Refused

# The API server gives these when it did not store the object. After any other error it can exist.
CERTAIN = {"AlreadyExists", "BadRequest", "Forbidden", "Invalid", "NotFound", "Unauthorized"}


def _run(command, what, data=None):
    try:
        result = subprocess.run(command, input=data, capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired:
        raise Refused(f"{what}: it took too long") from None
    if result.returncode != 0:
        # The rest of the message can hold a value of the record.
        errors = result.stderr.decode(errors="replace")
        reason = re.search(r"\(([A-Z][A-Za-z]+)\)|code = ([A-Z][A-Za-z]+)", errors)
        raise ClusterError(what, next(filter(None, reason.groups())) if reason else "unknown reason")
    return result.stdout


class ClusterError(Refused):
    def __init__(self, what, reason):
        super().__init__(f"{what}: {reason}")
        self.reason, self.is_certain = reason, reason in CERTAIN


class Cluster:
    def __init__(self, namespace, atespace, endpoint, token_file):
        self.namespace, self.atespace, self.endpoint, self.token_file = namespace, atespace, endpoint, token_file

    @classmethod
    def from_environment(cls):
        return cls(
            settings.text("TASK_NAMESPACE", pattern=r"[a-z0-9]([a-z0-9-]*[a-z0-9])?"), settings.instance(),
            settings.text("TASK_ATE_ENDPOINT", "dns:///api.ate-system.svc:443", r"dns:///[a-z0-9.-]+:[0-9]+"),
            settings.text("TASK_ATE_TOKEN_FILE", "/var/run/ate/token"),
        )

    def kubectl(self, what, *args, data=None):
        return _run(["kubectl", f"--namespace={self.namespace}", "--request-timeout=60s", *args], what, data)

    def ate(self, what, *args, data=None):
        # Without --endpoint, kubectl-ate forwards a port to a pod. That right also opens the gateway that gives out the
        # credentials of every actor, so no account of a pipeline has it.
        client = ["kubectl-ate", "--preview", f"--endpoint={self.endpoint}", f"--token-file={self.token_file}"]
        return _run([*client, *args, f"--atespace={self.atespace}"], what, data)

    def instance_config(self):
        name = f"{self.atespace}-task"
        return json.loads(self.kubectl("the settings of the instance", "get", "configmap", name, "--output=json"))["data"]

    def tasks(self):
        return json.loads(self.kubectl("the list of tasks", "get", "agenttasks.bbaliyan.github.io", "--output=json"))["items"]

    def open_task(self, task):
        """The spec of a valid record."""
        record = json.loads(self.kubectl("the task record", "get", "agenttasks.bbaliyan.github.io", task, "--output=json"))
        if record["metadata"].get("deletionTimestamp") or is_expired(record):
            raise Refused("the task is closed or expired")
        if not settings.COMMIT.fullmatch(record["spec"]["baseCommit"]):
            raise Refused("the task record has no valid base commit")
        return record["spec"]

    def create_task(self, task, spec):
        record = {"apiVersion": "bbaliyan.github.io/v1alpha1", "kind": "AgentTask", "metadata": {"name": task}, "spec": spec}
        self.kubectl("the new task record", "create", "--filename=-", data=json.dumps(record).encode())

    def create_actor(self, name, template):
        what = "the new actor"
        actor = json.loads(self.ate(what, "create", "actor", name, f"--template={template}", "--output=json"))
        if actor["status"]["state"] != "ACTOR_STATE_SUSPENDED":
            raise Refused("the new actor is not suspended")
        return actor["metadata"]["uid"]

    def create_egress_policy(self, name, policy):
        self.ate("the egress policy", "create", "egress-policy", name, "--filename=-", data=policy.encode())

    def delete_actor(self, name):
        """Also releases the snapshots of the actor. An actor that does not exist is no error."""
        try:
            self.ate("the removal of the actor", "delete", "actor", name)
        except ClusterError as error:
            if error.reason != "NotFound":
                raise


def parse_time(text):
    return datetime.fromisoformat(text)


def is_expired(record):
    return parse_time(record["spec"]["expiresAt"]) <= datetime.now(UTC)
