"""Only the person who started a task can publish it. Each step with a right checks this for its own job."""

from .errors import Refused
from .identity import person_of_this_job


def require_requester(requester_id):
    if person_of_this_job().id != requester_id:
        raise Refused("only the person who started the task can publish it")
