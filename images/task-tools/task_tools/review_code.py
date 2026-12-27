"""The model selects a changed line and an observation. Only the caller can report test outcomes."""

from .review import fields, number, require, text

# Keep model prose and claims about test execution out of the result.
OBSERVATIONS = {
    "wrong_result": ("The change returns a different result.", "Check the return value"),
    "missing_effect": ("The change skips a required update.", "Check the state after the call"),
    "extra_effect": ("The change adds an unintended effect.", "Check that other state stays unchanged"),
    "boundary": ("The condition excludes a required boundary.", "Test both sides and the exact boundary"),
    "error": ("The failure path violates the expected behaviour.", "Exercise the failure path"),
    "compatibility": ("The change breaks an existing caller.", "Exercise the previous calling convention"),
    "missing_test": ("The change lacks regression coverage for this case.", "Add a regression test"),
}


def validate(snapshot, classification):
    policy = snapshot["assessment"]
    fields(policy, "role criteria")
    criteria = policy["criteria"]
    require(isinstance(criteria, list) and 1 <= len(criteria) <= 32)
    paths = {change["path"] for change in snapshot["changes"]}
    seen, failed = set(), {}
    for case in criteria:
        fields(case, "rule path expected test_case test_status")
        rule, path = case["rule"], case["path"]
        require(rule in snapshot["rules"] and path in paths and (rule, path) not in seen)
        seen.add((rule, path))
        text(case["expected"], 300)
        text(case["test_case"], 300)
        require(case["test_status"] in ("passed", "failed", "not_run"))
        if case["test_status"] == "failed":
            failed[rule] = dict(rule=rule, severity="high",
                                reason="The caller reported a failed test for this criterion.",
                                action="Correct the failure and rerun the test.")
    require({p for _, p in seen} == paths and {r for r, _ in seen} == set(snapshot["rules"]))
    return list(failed.values())


def assess(snapshot, answer):
    cases = {(c["rule"], c["path"]): c for c in snapshot["assessment"]["criteria"]}
    lines = {change["path"]: change["lines"] for change in snapshot["changes"]}
    decisions = answer["findings"]
    require(isinstance(decisions, list) and len(decisions) == len(cases))
    result = []
    for decision in decisions:
        observation = decision["observation"]
        fields(decision, "rule path observation" + ("" if observation == "ok" else " line"))
        rule, path = decision["rule"], decision["path"]
        case = cases.pop((rule, path))
        if observation == "ok":
            continue
        number(decision["line"])
        require(decision["line"] in lines[path])
        detail, suggestion = OBSERVATIONS[observation]
        result.append(dict(path=path, line=decision["line"], severity="medium" if observation == "missing_test" else "high",
                           reason=f'{rule} expects {case["expected"]}. {detail}',
                           action=f'{suggestion} for {case["test_case"]}.'))
    return result
