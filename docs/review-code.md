# Behaviour and test review

Use `task-tools assess` with the [review request](review.md) and role `code`.
The caller supplies the approved intent, patch, changed lines and necessary test context.
Give each acceptance criterion a rule ID and an entry for each relevant changed path.
Cover every changed path and every supplied rule. Use at most 32 distinct rule and path pairs.

For example, an order with exactly one item should be accepted. The synthetic patch changes
the condition to exclude that boundary. Include this object in the snapshot before hashing it.

```json
{
  "role": "code",
  "criteria": [
    {
      "rule": "ORDER-1",
      "path": "src/order.py",
      "expected": "one item is accepted",
      "test_case": "a one-item order",
      "test_status": "not_run"
    }
  ]
}
```

Keep each approved description within 300 UTF-8 bytes. Use `passed`, `failed` or `not_run` from the trusted test record.
A failed test holds the change before dispatch. A review cannot certify a test run. The collector checks test jobs independently.

The actor compares the patch with each criterion and relevant tests. It excludes style and unrelated defects.
It returns one item per pair in `findings`. For example, a missed boundary on changed line 3 gives
`{"line":3,"rule":"ORDER-1","path":"src/order.py","observation":"boundary"}`.
A satisfied pair uses `ok` without a line. Use `incomplete` without a line when you cannot decide.
Other observations require a changed line.
Missing evidence, uncertain observations or an incomplete response leave the review incomplete.

For `wrong_result`, include the observed return category in `actual`.
Allowed strings are `true`, `false`, `null`, `empty`, `zero`, `too_small`, `too_large` and `unchanged`.
They distinguish incorrect values without reproducing private data. If none fits, return `incomplete`.
Failed tests remain separate for each rule and path. The private reason identifies the path by its one-based position and prefix.

The caller uses the criterion and observation to explain a mismatch and suggest a focused test.
Incorrect results, side effects, boundaries, error handling and compatibility regressions hold the change.
A missing regression test alone produces medium advice. Model prose and model-reported test outcomes are rejected.

The [synthetic tests](../tests/pipelines/test_review_code.py) include examples for Python, TypeScript, C# and Java.
They use controlled model replies. Evaluate review accuracy separately with the approved model before enabling handoff.
