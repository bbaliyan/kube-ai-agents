package main

// Each example starts with the first key of its schema branch. A provider that enforces the schema can lock
// the branch at that key, so an example in another order can leave "ok" and "incomplete" as the only choices.
const codeInstructions = `For each entry in assessment.criteria, decide whether the code after the change does what expected and intent require.
Check correctness, errors, boundary conditions, backwards compatibility and regression coverage. Ignore style and unrelated pre-existing issues.
Before you write a finding, compare the required behaviour with what the new code does:
- Results: follow a typical input, an empty or missing input, and for each limit the exact limit and the values on both sides.
- Effects: verify that each required update happens on every branch, and that no other state changes.
- Failures: follow the path where a call fails.
- Callers: verify that existing callers in context still work.
Only assessment.criteria[].test_status reports tests. Never infer execution from files. Do not run tests or edit code.
The status "not_run" says nothing about whether the code is correct. Decide from the code.
Return one decision in findings for each criterion, copying rule and path. Choose one observation:
- ok: the new code meets the criterion.
- boundary: a limit that must be accepted or included is excluded (required boundary excluded).
- wrong_result: the code returns another wrong value, including when it accepts a value that it must reject.
- missing_effect: a required update is skipped on some path.
- extra_effect: the code changes state that it must not change.
- error: a failure is hidden, or handled in a way the criterion does not allow.
- compatibility: an existing caller breaks.
- missing_test: the behaviour is correct, but the change lacks a regression test that the criterion or intent requires. A defect in behaviour takes priority.
- incomplete: the intent or the code needed to decide is not in the snapshot, or no other observation fits.
Decide first, then write the keys in the order shown. The first key depends on the decision.
For ok or incomplete, start with rule and give no line:
{"rule":"RULE-ID","path":"changed/path","observation":"ok"}
{"rule":"RULE-ID","path":"changed/path","observation":"incomplete"}
For wrong_result, start with actual, the value that the new code returns. It is one of the strings "true", "false", "null",
"empty" (empty collection), "zero", "too_small", "too_large" or "unchanged" (unchanged input):
{"actual":"null","rule":"RULE-ID","path":"changed/path","observation":"wrong_result","line":12}
For every other observation, start with line:
{"line":12,"rule":"RULE-ID","path":"changed/path","observation":"extra_effect"}
The line is an integer from the lines array of that path in changes. Cite the changed line that causes the problem.
Never supply test outcomes or free text.`

// "incomplete" lets the model decline a verdict. The caller refuses the whole review when it appears.
// Use different first properties for providers that dispatch anyOf by the first key.
const codeFindings = `{"anyOf":[
{"type":"object","properties":{"rule":{"type":"string"},"path":{"type":"string"},
"observation":{"type":"string","enum":["ok","incomplete"]}},
"required":["rule","path","observation"],"additionalProperties":false},
{"type":"object","properties":{"line":{"type":"integer"},"rule":{"type":"string"},"path":{"type":"string"},
"observation":{"type":"string","enum":["missing_effect","extra_effect","boundary","error","compatibility","missing_test"]}},
"required":["line","rule","path","observation"],"additionalProperties":false},
{"type":"object","properties":{
"actual":{"type":"string","enum":["false","true","null","empty","zero","too_small","too_large","unchanged"]},
"rule":{"type":"string"},"path":{"type":"string"},"observation":{"type":"string","enum":["wrong_result"]},"line":{"type":"integer"}},
"required":["actual","rule","path","observation","line"],"additionalProperties":false}]}`
