"""Who runs this job. Only the signed ID token of the job says so. A variable such as GITLAB_USER_LOGIN does not count.

The token of a job names the person who started that job. So when another person retries a job, its token names them.
"""

import re
from dataclasses import dataclass

import jwt

from . import settings
from .errors import Refused
from .web import tls_context

USER_ID = re.compile(r"[1-9][0-9]{0,18}")
LOGIN = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]{0,254}")


@dataclass(frozen=True)
class Person:
    id: str
    login: str
    claims: dict


def verify(token, *, issuer, audience, project_id, ref, ca_file=""):
    if not issuer.startswith("https://"):
        raise Refused("the address of GitLab must start with https://")
    try:
        keys = jwt.PyJWKClient(f"{issuer}/oauth/discovery/keys", ssl_context=tls_context(ca_file))
        claims = jwt.decode(
            token, keys.get_signing_key_from_jwt(token).key, algorithms=["RS256"], audience=audience, issuer=issuer,
            leeway=30, options={"require": ["aud", "exp", "iat", "iss", "nbf"]},
        )
    except jwt.PyJWTError as error:
        raise Refused(f"the ID token of the job is not valid ({type(error).__name__})") from None
    expected = {"project_id": project_id, "ref": ref, "ref_type": "branch", "ref_protected": "true"}
    for name, value in expected.items():
        if claims.get(name) != value:
            raise Refused(f"the ID token of the job has another {name}")
    user, login = claims.get("user_id"), claims.get("user_login")
    # GitLab writes both as strings. A missing one must not become the text "None".
    if not (isinstance(user, str) and USER_ID.fullmatch(user) and isinstance(login, str) and LOGIN.fullmatch(login)):
        raise Refused("the ID token of the job names no person")
    return Person(user, login, claims)


def person_of_this_job():
    return verify(
        settings.text("TASK_ID_TOKEN"),
        issuer=settings.gitlab_url(),
        audience=f"task-agents:{settings.instance()}",
        project_id=settings.text("TASK_CONTROL_PROJECT_ID", pattern=r"[1-9][0-9]*"),
        ref=settings.text("TASK_CONTROL_REF", "main"),
        ca_file=settings.text("TASK_CA_FILE", ""),
    )
