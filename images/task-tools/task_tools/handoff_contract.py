"""The contracts of a handoff: a plan, its answers, a decision, its confirmations and the handoff that code makes of them.

Why a program: the rules bind several documents by digest and derive one from the others, which JSON Schema cannot
express. This module reads and writes nothing. `Current` holds what the approved sources say now, and the documents
are data that a model or a person wrote. A message names the rule only, because it goes to the job log.
"""

import json
import unicodedata
from dataclasses import dataclass

from .errors import Refused
from .review import decode, digest, encode

MAX_DOCUMENT_BYTES = 64 << 10
MAX_ATTEMPTS = 3

TEXT, FLAG, TEXTS = "text", "flag", "texts"
QUESTION = {"id": TEXT, "text": TEXT, "blocking": FLAG, "owner": TEXT}
PLAN = {
    "goal": TEXT, "out_of_scope": TEXTS, "questions": [QUESTION],
    "acceptance": [{"id": TEXT, "text": TEXT}],
    "tasks": [{"id": TEXT, "title": TEXT, "acceptance": TEXTS, "depends_on": TEXTS}],
}
DECISION = {
    "task": TEXT, "constraints": TEXTS, "paths": TEXTS, "context_paths": TEXTS, "tests": TEXTS, "questions": [QUESTION],
    "choices": [{"id": TEXT, "topic": TEXT, "choice": TEXT, "reason": TEXT, "rejected": TEXTS, "needs_human": FLAG,
                 "owner": TEXT}],
}
ANSWER = {"id": TEXT, "question": TEXT, "answer": TEXT, "by": TEXT}
CONFIRMATION = {"id": TEXT, "decision_digest": TEXT, "answer": TEXT, "by": TEXT}
ENVELOPE = {"version", "kind", "identity", "classification", "status"}


@dataclass(frozen=True)
class Current:
    """The approved values, from their sources and never from a document."""
    identity: dict  # the fields that each document repeats
    classification: str
    owners: dict  # role -> logins
    assigners: list  # logins that approve which role owns each question and choice
    files: dict  # selected path -> blob ID, or None for a file that does not exist
    request: dict  # title and description of the ticket
    route: dict  # the approved model route of the classification
    records: dict  # (kind, digest of the plan or the decision, digest of the item ID) -> (digest of the item, login)


def need(condition, reason):
    if not condition:
        raise Refused(reason)


def load(name, data):
    try:
        document = decode(data, MAX_DOCUMENT_BYTES)
        encode(document)  # Refuses NaN and a lone surrogate, which have no digest.
    except (ValueError, RecursionError):
        raise Refused(f"{name}: it is empty, too large or not valid JSON, or a key is there twice") from None
    return document


def written(document):
    """The bytes of a document file. The size limit applies to these."""
    return (json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def is_text(value):
    """A person reads the text before it is used, so it has no control character and none that hides or reorders a part."""
    return isinstance(value, str) and bool(value.strip()) and not any(
        unicodedata.category(character).startswith("C") and character not in "\n\t" for character in value)


def shape(value, form, where):
    if form == TEXT:
        need(is_text(value), f"{where}: a value is not plain text, or it is empty")
    elif form == FLAG:
        need(type(value) is bool, f"{where}: a value is not true or false")
    elif form == TEXTS:
        shape(value, [TEXT], where)
    elif isinstance(form, list):
        need(isinstance(value, list), f"{where}: a value is not a list")
        for item in value:
            shape(item, form[0], where)
    else:
        need(isinstance(value, dict) and set(value) == set(form), f"{where}: a field is missing or unknown")
        for name, inner in form.items():
            shape(value[name], inner, f"{where}.{name}")


def ids(items, where):
    found = {item["id"] for item in items}
    need(len(found) == len(items), f"{where}: an ID is there twice")
    return found


def check_common(document, kind, fields, bound, current):
    need(isinstance(document, dict) and set(document) == ENVELOPE | set(fields), f"{kind}: a field is missing or unknown")
    shape({name: document[name] for name in fields}, fields, kind)
    need(type(document["version"]) is int and document["version"] == 1, f"{kind}: the version is not 1")
    need(document["kind"] == kind, f"{kind}: it is another kind of document")
    identity, expected = document["identity"], current.identity | bound
    need(isinstance(identity, dict) and set(identity) == set(expected) | {"attempt"}, f"{kind}: the identity has other fields")
    # Compared as JSON, because Python takes 101.0 as equal to 101.
    need(encode({name: identity[name] for name in expected}) == encode(expected), f"{kind}: it is stale or bound to other inputs")
    need(type(identity["attempt"]) is int and 1 <= identity["attempt"] <= MAX_ATTEMPTS, f"{kind}: the attempt is not 1 to {MAX_ATTEMPTS}")
    need(document["classification"] == current.classification, f"{kind}: it has another classification than the policy")
    waits = any(item.get("blocking") or item.get("needs_human") for item in owned_items(document))
    need(document["status"] == ("needs_human" if waits else "complete"), f"{kind}: the status does not fit its content")
    need(all(item["owner"] in current.owners for item in owned_items(document)), f"{kind}: the policy has no such owner")


def check_plan(plan, current):
    check_common(plan, "plan", PLAN, {}, current)
    criteria, tasks = ids(plan["acceptance"], "plan.acceptance"), ids(plan["tasks"], "plan.tasks")
    ids(plan["questions"], "plan.questions")
    need(criteria and tasks, "plan: it has no criterion or no task")
    need(all(task["acceptance"] for task in plan["tasks"]), "plan: a task has no criterion")
    need(set().union(*(task["acceptance"] for task in plan["tasks"])) == criteria, "plan: the criteria and the tasks do not match")
    done = set()
    while len(done) < len(tasks):
        ready = {task["id"] for task in plan["tasks"] if task["id"] not in done and set(task["depends_on"]) <= done}
        need(ready, "plan: a dependency is unknown or circular")
        done |= ready


def owned_items(document):
    return document["questions"] + document.get("choices", [])


def check_owners(document, current):
    """A role run only proposes the owners. An assigner approves all of them, for exactly this document."""
    owners = {item["id"]: item["owner"] for item in owned_items(document)}
    if owners:
        kind = document["kind"]
        content, by = current.records.get(("owners", digest(document), digest(kind)), (None, None))
        need(content == digest(owners) and by in current.assigners, f"{kind}: there is no current record that an assigner approved its owners")


def check_records(kind, items, owners, document, current):
    """`by` is a claim of the file. The records of the trusted job prove it, and none of them can be left out."""
    bound = digest(document)
    for item in items:
        need(item["by"] in current.owners[owners[item["id"]]], f"{kind}: the person does not own this decision")
        need(current.records.get((kind, bound, digest(item["id"]))) == (digest(item), item["by"]),
             f"{kind}: there is no current record that the owner gave it")
    recorded = {item for name, of, item in current.records if (name, of) == (kind, bound)}
    need(recorded == {digest(item["id"]) for item in items}, f"{kind}: a recorded one is missing from the file")


def check_answers(answers, plan, current):
    """The Architect can start after this check."""
    check_plan(plan, current)
    check_owners(plan, current)
    shape(answers, [ANSWER], "answers")
    answered = ids(answers, "answers")
    questions = {question["id"]: question for question in plan["questions"]}
    need(answered <= set(questions), "answers: the plan has no such question")
    for answer in answers:
        need(answer["question"] == questions[answer["id"]]["text"], "answers: the question has another text in the plan")
    check_records("answer", answers, {name: question["owner"] for name, question in questions.items()}, plan, current)
    need({question["id"] for question in plan["questions"] if question["blocking"]} <= answered,
         "answers: a blocking question of the plan is open")


def check_decision(decision, plan, answers, current):
    check_answers(answers, plan, current)
    check_common(decision, "decision", DECISION, {"plan_digest": digest(plan), "answers_digest": digest(answers)}, current)
    need(decision["task"] in ids(plan["tasks"], "plan.tasks"), "decision: the plan has no such task")
    ids(plan["questions"] + decision["choices"] + decision["questions"], "decision")
    need(decision["paths"] and decision["tests"], "decision: it has no path or no test")
    # The source has applied the rules of the publisher to each selected path.
    need({*decision["paths"], *decision["context_paths"]} <= set(current.files), "decision: a path is not selected")


def check_confirmations(confirmations, decision, current):
    check_owners(decision, current)
    shape(confirmations, [CONFIRMATION], "confirmations")
    waiting = {choice["id"]: choice for choice in decision["choices"] if choice["needs_human"]}
    need(ids(confirmations, "confirmations") == set(waiting), "confirmations: they do not match the choices that wait for a person")
    for confirmation in confirmations:
        need(confirmation["decision_digest"] == digest(decision), "confirmations: one is for another decision")
        need(confirmation["answer"] == waiting[confirmation["id"]]["choice"], "confirmations: one differs from the proposed choice. Change the request")
    check_records("confirmation", confirmations, {name: choice["owner"] for name, choice in waiting.items()}, decision, current)
    return waiting


def assemble(current, plan, answers, decision, confirmations):
    check_decision(decision, plan, answers, current)
    task = next(task for task in plan["tasks"] if task["id"] == decision["task"])
    need(not task["depends_on"], "decision: the task depends on another one. Merge that one and plan again")
    need(not any(question["blocking"] for question in decision["questions"]),
         "decision: a blocking question is open. Put its answer in the request")
    waiting = check_confirmations(confirmations, decision, current)
    answered = ids(answers, "answers")
    handoff = {
        "version": 1, "kind": "handoff", "classification": current.classification,
        "identity": current.identity | {
            "plan_digest": digest(plan), "decision_digest": digest(decision), "confirmations_digest": digest(confirmations)},
        "task": task["id"], "title": task["title"], "goal": plan["goal"], "out_of_scope": plan["out_of_scope"],
        "acceptance": [criterion for criterion in plan["acceptance"] if criterion["id"] in task["acceptance"]],
        "choices": [{"id": choice["id"], "choice": choice["choice"]} for choice in decision["choices"]],
        "answers": answers + [
            {"id": item["id"], "question": waiting[item["id"]]["topic"], "answer": item["answer"], "by": item["by"]}
            for item in confirmations],
        "open_questions": [item for item in plan["questions"] + decision["questions"] if item["id"] not in answered],
        "selected_paths": sorted(current.files),
        **{name: decision[name] for name in ("constraints", "paths", "context_paths", "tests")},
    }
    need(len(written(handoff)) <= MAX_DOCUMENT_BYTES, "handoff: it is too large")
    return handoff
