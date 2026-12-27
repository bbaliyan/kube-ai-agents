"""Check operator-supplied control records and bind decisions to their evidence."""

REQUIRED = {
    "access": {"authorisation"},
    "permissions": {"authorisation", "least_privilege"},
    "isolation": {"isolation"},
    "dependency": {"dependency_approval"},
    "configuration": {"configuration"},
}


def _require(condition):
    if not condition:
        raise ValueError("incomplete security review")


def _fields(obj, names):
    _require(isinstance(obj, dict) and set(obj) == set(names.split()))


def _reference(value):
    _require(type(value) is int and 0 < value <= 2**31 - 1)


def _record(record, rules, seen):
    _require(isinstance(record["rule"], str) and record["rule"] in rules)
    _require(record["result"] in ("pass", "fail"))
    for key in record.keys() & {"evidence", "test"}:
        ref = record[key]
        _reference(ref)
        _require(ref not in seen)
        seen.add(ref)


def _finding(name, record, reason, action, severity="high"):
    refs = f'evidence {record["evidence"]}'
    if "test" in record:
        refs += f', test {record["test"]}'
    return dict(rule=record["rule"], severity=severity, reason=f"{name.replace('_', ' ').capitalize()} ({refs}) {reason}.", action=action)


def _control_failures(name, check, kinds, rules, seen):
    needs_owner = name == "authorisation" and "permissions" in kinds
    keys = "rule evidence result test test_result"
    if needs_owner:
        keys += " owner"
    if name == "dependency_approval":
        keys += " requested_record approved_record"
    _fields(check, keys)
    _record(check, rules, seen)
    _require(check["test_result"] in ("pass", "fail"))

    failures = []
    if check["result"] == "fail":
        failures.append("failed the control check")
    if check["test_result"] == "fail":
        failures.append("failed the required test")
    if needs_owner:
        _require(check["owner"] in ("approved", "required"))
        if check["owner"] == "required":
            failures.append("requires owner approval")
    if name == "dependency_approval":
        _reference(check["requested_record"])
        _reference(check["approved_record"])
        if check["requested_record"] != check["approved_record"]:
            failures.append("does not match the approved package record")
    return failures


def _checks(snapshot):
    assessment = snapshot.get("assessment")
    _fields(assessment, "role scanner components")
    _require(assessment["role"] == "security")
    components = assessment["components"]
    paths = {change["path"] for change in snapshot["changes"]}
    _require(isinstance(components, dict) and components and set(components) == paths)

    holds, checks, seen = [], {}, set()
    scanner = assessment["scanner"]
    _fields(scanner, "rule evidence result")
    _record(scanner, snapshot["rules"], seen)
    if scanner["result"] == "fail":
        holds.append(_finding("Scanner", scanner, "failed", "Resolve the scanner result and rerun the check."))

    # Check every component before returning holds. Missing evidence is incomplete.
    for path in sorted(components):
        component = components[path]
        _fields(component, "kinds controls")
        kinds, controls = component["kinds"], component["controls"]
        _require(isinstance(kinds, list) and kinds)
        _require(all(isinstance(kind, str) and kind in REQUIRED for kind in kinds))
        _require(len(set(kinds)) == len(kinds))
        required = set().union(*(REQUIRED[kind] for kind in kinds))
        _require(isinstance(controls, dict) and set(controls) == required)
        for name in sorted(required):
            check = controls[name]
            failures = _control_failures(name, check, kinds, snapshot["rules"], seen)
            checks[check["evidence"]] = (name, check)
            if failures:
                holds.append(_finding(name, check, " and ".join(failures),
                                      "Refer the cited records to the control owner and rerun the checks."))
    _require(len(checks) <= 32 and len(holds) <= 32)
    return holds, checks


def validate(snapshot, classification):
    """Return deterministic holds before dispatch. Only complete clean inputs proceed."""
    _require(classification in ("public", "internal", "restricted"))
    holds, _ = _checks(snapshot)
    return holds


def assess(snapshot, answer):
    """Accept one anchored decision per control. The caller verifies the exact binding."""
    holds, checks = _checks(snapshot)
    _require(not holds)
    _fields(answer, "binding coverage findings")
    _require(isinstance(answer["binding"], str) and answer["binding"])
    coverage = answer["coverage"]
    _require(isinstance(coverage, list) and all(isinstance(path, str) for path in coverage))
    _require(sorted(coverage) == sorted(snapshot["assessment"]["components"]))
    items = answer["findings"]
    _require(isinstance(items, list) and len(items) == len(checks))
    decisions = {}
    for item in items:
        _fields(item, "control rule evidence test decision")
        ref = item["evidence"]
        _reference(ref)
        _reference(item["test"])
        _require(ref in checks and ref not in decisions)
        name, check = checks[ref]
        _require(item["control"] == name and item["rule"] == check["rule"] and item["test"] == check["test"])
        _require(item["decision"] in ("supported", "human"))
        decisions[ref] = item["decision"]

    result = []
    for ref, (name, check) in checks.items():
        if decisions[ref] == "human":
            result.append(_finding(name, check, "needs a human decision", "Ask the control owner to review the evidence."))
        else:
            result.append(_finding(name, check, "has passing control and test records", "Retain the cited references.", "low"))
    return result
