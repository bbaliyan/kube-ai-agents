"""What the steps read from an issue of the repo."""

from .errors import Refused


def open_ticket(gitlab, number):
    ticket = gitlab.call("the ticket", "issues", number)
    if ticket["state"] != "opened":
        raise Refused("the ticket is closed")
    return ticket


def text_of(ticket):
    return f"{ticket['title']}\n{ticket.get('description') or ''}"


def ticket_text(gitlab, number):
    return text_of(open_ticket(gitlab, number))


def check_audit_issue(gitlab, number):
    if gitlab.call("the audit issue", "issues", number).get("confidential") is not True:
        raise Refused("the audit issue is not confidential, and it gets a private text")
