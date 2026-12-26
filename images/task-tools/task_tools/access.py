"""Who may use a step. Each step with a right checks this for its own job."""

from . import settings
from .errors import Refused
from .identity import person_of_this_job


def require_requester(requester_id):
    if person_of_this_job().id != requester_id:
        raise Refused("only the person who started the task can publish it")


def require_developer():
    """A person of the platform values, and nobody else. Their role in GitLab does not count."""
    person = person_of_this_job()
    developers = settings.text("TASK_DEVELOPERS", "", r"[0-9 ]*").split()
    if person.id not in developers:
        raise Refused("only a person of the list `developers` can do this")
    return person
