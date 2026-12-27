"""Evaluate a trusted inventory before dispatch. Only emit fixed vocabulary."""

import re

TAGS = {
    "data_class": ("personal", "confidential_code", "business_data", "internal_identifier", "customer_material"),
    "source": ("request", "database", "repository", "support", "log", "telemetry", "fixture", "build_artifact",
               "model_prompt", "trace", "review_output", "third_party"),
    "purpose": ("delivery", "support", "diagnostics", "analytics", "testing", "build", "review"),
    "access": ("service", "support", "engineering", "reviewer", "public"),
    "sharing": ("none", "internal", "processor", "external"),
    "destination": ("database", "service", "support_export", "log", "telemetry", "fixture", "build_artifact",
                    "model_prompt", "trace", "review_output", "third_party"),
}

# A single high finding per affected flow keeps even the largest inventory in budget.
ACTIONS = {
    "unknown": ("The purpose or destination is unknown.", "Ask the data owner to confirm the purpose and destination."),
    "collection": ("Collection exceeds the stated need.", "Remove unnecessary fields at collection."),
    "scope": ("The source or data class is outside policy.", "Use a source and data class covered by the rule."),
    "purpose": ("The use exceeds the approved purpose.", "Limit use to the approved purpose."),
    "destination": ("The destination is not approved.", "Stop the transfer or use the approved destination."),
    "access": ("Access exceeds the approved audience.", "Restrict access to the approved audience."),
    "sharing": ("Sharing exceeds the approved scope.", "Remove the unapproved sharing path."),
    "redaction": ("Required redaction is missing.", "Remove sensitive values before transfer and verify redaction."),
    "retention": ("Expiry is absent or exceeds policy.", "Set an expiry within the rule's retention limit."),
    "deletion": ("Deletion is not enforced.", "Enforce deletion of all copies at expiry and test it."),
    "owner": ("The change needs a data owner decision.", "Ask the data owner to reconcile the change and inventory."),
}


def _require(condition):
    if not condition:
        raise ValueError("incomplete privacy assessment")


def _fields(item, names):
    _require(isinstance(item, dict) and set(item) == set(names.split()))


def _days(value):
    _require(type(value) is int and value >= 0)


def _inventory(snapshot):
    _require(isinstance(snapshot, dict) and isinstance(snapshot.get("rules"), list))
    assessment = snapshot.get("assessment")
    _fields(assessment, "role policy flows")
    _require(assessment["role"] == "privacy")
    policy, flows = assessment["policy"], assessment["flows"]
    _require(isinstance(flows, list) and 1 <= len(flows) <= 31)
    _require(isinstance(policy, dict) and 1 <= len(policy) <= len(flows))
    changes = snapshot.get("changes")
    _require(isinstance(changes, list) and changes)
    _require(all(isinstance(change, dict) and isinstance(change.get("path"), str) for change in changes))
    paths = {change["path"] for change in changes}
    tags = " ".join(TAGS)
    for rule, limits in policy.items():
        _require(isinstance(rule, str) and re.fullmatch(r"PRIVACY-[1-9][0-9]{0,3}", rule) and rule in snapshot["rules"])
        _fields(limits, tags + " max_days require_redaction")
        for key, choices in TAGS.items():
            _require(limits[key] in choices)
        _days(limits["max_days"])
        _require(type(limits["require_redaction"]) is bool)
    for flow in flows:
        _fields(flow, tags + " path rule necessary redacted retention_days deletion")
        _require(isinstance(flow["path"], str) and flow["path"] in paths)
        _require(isinstance(flow["rule"], str) and flow["rule"] in policy)
        for key, choices in TAGS.items():
            _require(flow[key] in choices or (key in ("purpose", "destination") and flow[key] == "unknown"))
        for key in ("necessary", "redacted", "deletion"):
            _require(type(flow[key]) is bool)
        if flow["retention_days"] is not None:
            _days(flow["retention_days"])
    prompts = {flow["path"] for flow in flows if flow["source"] == "repository"
               and flow["data_class"] == "confidential_code" and flow["destination"] == "model_prompt"
               and flow["purpose"] == "review"}
    _require(paths == prompts)
    _require(set(policy) == {flow["rule"] for flow in flows})
    _require(set(snapshot["rules"]) == set(policy) | {"PRIVACY-INVENTORY"})
    return policy, flows


def _violation(flow, limits):
    if "unknown" in (flow["purpose"], flow["destination"]):
        return "unknown"
    if not flow["necessary"]:
        return "collection"
    if flow["data_class"] != limits["data_class"] or flow["source"] != limits["source"]:
        return "scope"
    for key in ("purpose", "destination", "access", "sharing"):
        if flow[key] != limits[key]:
            return key
    if limits["require_redaction"] and not flow["redacted"]:
        return "redaction"
    if flow["retention_days"] is None or flow["retention_days"] > limits["max_days"]:
        return "retention"
    if not flow["deletion"]:
        return "deletion"
    return None


def _finding(index, flow, decision):
    reason, action = ACTIONS[decision]
    route = f"Flow {index} ({flow['data_class']} from {flow['source']} to {flow['destination']})"
    return dict(rule=flow["rule"], severity="high", reason=f"{route}. {reason}", action=action)


def validate(snapshot, classification):
    """Require a local route even when the proposed change redacts its output."""
    _require(classification == "restricted")
    policy, flows = _inventory(snapshot)
    result = []
    for index, flow in enumerate(flows, 1):
        violation = _violation(flow, policy[flow["rule"]])
        if violation:
            result.append(_finding(index, flow, violation))
    return result


def assess(snapshot, answer):
    """The caller authenticates the binding and checks exact changed-path coverage."""
    policy, flows = _inventory(snapshot)
    _fields(answer, "binding coverage findings")
    _require(isinstance(answer["binding"], str) and answer["binding"])
    _require(isinstance(answer["coverage"], list) and all(isinstance(path, str) for path in answer["coverage"]))
    _require(sorted(answer["coverage"]) == sorted(change["path"] for change in snapshot["changes"]))
    items = answer["findings"]
    _require(isinstance(items, list) and len(items) == len(flows) + 1)
    _fields(items[-1], "inventory")
    _require(items[-1]["inventory"] in ("complete", "unlisted"))
    result = []
    for index, (flow, item) in enumerate(zip(flows, items), 1):
        _fields(item, "flow decision")
        _require(type(item["flow"]) is int and item["flow"] == index)
        decision = item["decision"]
        _require(isinstance(decision, str) and (decision == "clear" or decision in ACTIONS))
        violation = _violation(flow, policy[flow["rule"]])
        if violation or decision != "clear":
            result.append(_finding(index, flow, violation or decision))
    if items[-1]["inventory"] == "unlisted":
        result.append(dict(rule="PRIVACY-INVENTORY", severity="high",
                           reason="A transfer in this change is missing from the inventory.",
                           action="Ask the data owner to identify the transfer and supply its policy and retention rules."))
    return result
