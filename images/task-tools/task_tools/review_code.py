"""The model selects a changed line and an observation. Only the caller can report test outcomes."""

from .review import fields, number, require, text

# Keep model prose and claims about test execution out of the result.
OBSERVATIONS = {
    "missing_effect": ("The change skips a required update.", "Check the state after the call"),
    "extra_effect": ("The change adds an unintended effect.", "Check that other state stays unchanged"),
    "boundary": ("The condition excludes a required boundary.", "Test both sides and the exact boundary"),
    "error": ("The failure path violates the expected behaviour.", "Exercise the failure path"),
    "compatibility": ("The change breaks an existing caller.", "Exercise the previous calling convention"),
    "missing_test": ("The change lacks regression coverage for this case.", "Add a regression test"),
}
RESULTS = {
    "false": "false", "true": "true", "null": "no value", "empty": "an empty collection",
    "zero": "zero", "too_small": "a value below the expected minimum",
    "too_large": "a value above the expected maximum", "unchanged": "the unchanged input",
}


def validate(snapshot, classification):
    policy = snapshot["assessment"]
    fields(policy, "role criteria")
    criteria = policy["criteria"]
    require(isinstance(criteria, list) and 1 <= len(criteria) <= 32)
    paths = {change["path"] for change in snapshot["changes"]}
    seen, failed = set(), []
    for case in criteria:
        fields(case, "rule path expected test_case test_status")
        rule, path = case["rule"], case["path"]
        require(rule in snapshot["rules"] and path in paths and (rule, path) not in seen)
        seen.add((rule, path))
        text(case["expected"], 300)
        text(case["test_case"], 300)
        require(case["test_status"] in ("passed", "failed", "not_run"))
        if case["test_status"] == "failed":
            index = next(i for i, change in enumerate(snapshot["changes"], 1) if change["path"] == path)
            failed.append(dict(rule=rule, severity="high",
                               reason=f'The caller reported a failed test for changed path {index} ({path[:90]}).',
                               action=f'Correct the failure and rerun the test for {case["test_case"]}.'))
    require({p for _, p in seen} == paths and {r for r, _ in seen} == set(snapshot["rules"]))
    return failed


def assess(snapshot, answer):
    cases = {(c["rule"], c["path"]): c for c in snapshot["assessment"]["criteria"]}
    lines = {change["path"]: change["lines"] for change in snapshot["changes"]}
    decisions = answer["findings"]
    require(isinstance(decisions, list) and len(decisions) == len(cases))
    result = []
    for decision in decisions:
        observation = decision["observation"]
        keys = "rule path observation" + ("" if observation == "ok" else " line")
        fields(decision, keys + (" actual" if observation == "wrong_result" else ""))
        rule, path = decision["rule"], decision["path"]
        case = cases.pop((rule, path))
        if observation == "ok":
            continue
        number(decision["line"])
        require(decision["line"] in lines[path])
        if observation == "wrong_result":
            detail = f'The change returns {RESULTS[decision["actual"]]}.'
            suggestion = "Check the return value"
        else:
            detail, suggestion = OBSERVATIONS[observation]
        result.append(dict(path=path, line=decision["line"], severity="medium" if observation == "missing_test" else "high",
                           reason=f'{rule} expects {case["expected"]}. {detail}',
                           action=f'{suggestion} for {case["test_case"]}.'))
    return result
