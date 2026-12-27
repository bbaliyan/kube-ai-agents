# Security control evidence

Use `task-tools assess` with the [review request](review.md) and role `security`.
The trusted caller classifies each changed path using the approved policy, verifies the records
for the current revision and adds `snapshot.assessment` **before** computing the input digest.
Only send approved rule IDs, numeric record references and the typed results below. Keep raw
records, credentials and approval details outside the request. The role cannot fetch records,
run checks, waive a result or approve a dependency.

## Map changes to controls

Use each changed path exactly once as a key in `components`, including paths with no changed lines.
Set `kinds` to a nonempty list of distinct applicable kinds. Supply exactly the union of the
required `controls`. The caller owns this mapping. If it cannot classify a change, leave the
review incomplete.

| Kind | Required controls | Additional fields |
| --- | --- | --- |
| `access` | `authorisation` | None |
| `permissions` | `authorisation`, `least_privilege` | Set `owner` on `authorisation` to `approved` or `required` from the owner record. |
| `isolation` | `isolation` | None |
| `dependency` | `dependency_approval` | Set `requested_record` and `approved_record` to immutable package record IDs covering the exact package, version and content. |
| `configuration` | `configuration` | None |

For example, a synthetic isolation change uses this assessment with `SCAN-1` and `SEC-3` in `snapshot.rules`.

```json
{
  "role": "security",
  "scanner": {"rule": "SCAN-1", "evidence": 50, "result": "pass"},
  "components": {
    "src/order.py": {
      "kinds": ["isolation"],
      "controls": {
        "isolation": {
          "rule": "SEC-3", "evidence": 3, "result": "pass",
          "test": 103, "test_result": "pass"
        }
      }
    }
  }
}
```

The scanner record represents the required deterministic checks. Each control needs its own
check and test record. All results are `pass` or `fail` and each rule must appear in `snapshot.rules`.
Use integers from 1 through 2147483647 for record IDs. Every `evidence` and `test` ID must
be unique across the assessment so a decision identifies exactly one check. Package record
IDs are compared separately. The shared limit of 32 findings applies to the control decisions
and to any policy holds, including a failed scanner.

## Interpret the result

Missing records, extra fields, unknown values or incomplete scope yield `incomplete` before
dispatch. With complete evidence, a failed scanner, control or test, a pending owner decision
or a package record mismatch produces a policy `hold` without creating an actor.

For clean inputs, the actor copies the binding and covers each changed path. It returns one
item in `findings` per control. The example above requires the following references.

```json
{"control":"isolation","rule":"SEC-3","evidence":3,"test":103,"decision":"supported"}
```

A `supported` decision records the passing evidence at low severity. A `human` decision requests
owner review at high severity and holds the change. The validator rejects omitted, repeated
or mismatched references and any additional claims. It renders fixed text from the trusted
records. The caller can resolve each finding to the path using the evidence ID in the bound
snapshot.

The [synthetic tests](../tests/pipelines/test_review_security.py) provide `security_request()`
and `security_answer(snapshot, binding)`. They cover all five controls, a permission change
awaiting approval, missing isolation evidence, inconsistent package records and a failing scanner.
Run them from the repository root.

```sh
TASK_TOOLS=$PWD/images/task-tools python3 -B -m unittest discover -s tests/pipelines -p test_review_security.py
```
