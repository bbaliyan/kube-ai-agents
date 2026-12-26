"""Settings of a job. The CI template sets them as TASK_* variables from the inputs of the consumer."""

import os
import re

from .errors import Refused

COMMIT = re.compile(r"[0-9a-f]{40}")
TASK_ID = re.compile(r"t[0-9a-f]{12}")
ACTOR_NAME = re.compile(r"t[0-9a-f]{12}-[0-9a-f]{40}")


HTTPS_URL = r"https://[A-Za-z0-9.:/-]+"
# Clear text only to a Service of the cluster.
SERVICE_URL = r"http://[a-z0-9.-]+\.svc(\.cluster\.local)?(:[0-9]+)?(/[A-Za-z0-9./-]*)?"


def text(name, default=None, pattern=None):
    value = os.environ.get(name, "") or default
    if value is None:
        raise Refused(f"{name} is not set")
    if pattern and not re.fullmatch(pattern, value):
        raise Refused(f"{name} is not valid")
    return value


def number(name, default=None):
    return int(text(name, None if default is None else str(default), r"[1-9][0-9]{0,11}"))


def secret(name, default):
    """The content of the file that the variable names."""
    try:
        with open(text(name, default)) as file:
            return file.read().strip()
    except OSError:
        raise Refused(f"the file of {name} cannot be read") from None


def address(name):
    return text(name, pattern=f"{HTTPS_URL}|{SERVICE_URL}").rstrip("/")


def directory(name):
    """An address that ends with /, because a name follows it."""
    return text(name, pattern=f"({HTTPS_URL}|{SERVICE_URL})(?<=/)")


def gitlab_url():
    return address("TASK_GITLAB_URL")


def registry_url():
    """The npm registry, the service index of NuGet or the Maven repository."""
    return address("TASK_REGISTRY_URL")


def gitlab_issuer():
    """GitLab signs its external address into the ID tokens. A job can use another address to reach it."""
    url = gitlab_url()
    return text("TASK_GITLAB_ISSUER", url if url.startswith("https:") else None, HTTPS_URL).rstrip("/")


def instance():
    return text("TASK_INSTANCE", pattern=r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")


def task_id():
    return text("TASK_ID", pattern=TASK_ID)
