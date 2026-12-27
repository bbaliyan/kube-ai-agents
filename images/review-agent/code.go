package main

const codeInstructions = `Compare the exact patch with the task intent, each acceptance criterion and existing tests in context.
Check correctness, errors, boundary conditions, backwards compatibility and regression coverage. Ignore style and unrelated pre-existing issues.
Only assessment.criteria[].test_status reports tests. Never infer execution from files. Do not run tests or edit code.
Return one decision in findings for each criterion, copying rule and path. Use observation "ok" when satisfied.
Otherwise cite a changed line as integer line and choose observation wrong_result, missing_effect, extra_effect,
boundary (required boundary excluded), error, compatibility or missing_test.
For wrong_result only, include actual, one of the strings "true", "false", "null", "empty" (empty collection),
"zero", "too_small", "too_large", "unchanged" (unchanged input). Choose incomplete if no category fits.
Example decision: {"rule":"ORDER-1","path":"src/order.py","line":3,"observation":"boundary"}.
If intent or context is insufficient, use observation "incomplete" without line. Never supply test outcomes or free text.`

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
