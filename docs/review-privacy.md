# Privacy review

Run `task-tools assess` with the [trusted review request](review.md), role `privacy` and classification `restricted`.
Use a verified local endpoint even for a redaction fix. The removed lines can still contain the original data.
Run local checks first and keep unclassified material out of the request. Never fetch policy or accept a
completed inventory from the change under review.

## Build the inventory

Resolve the applicable rules from the operator's pinned policy revision. Give them opaque aliases
`PRIVACY-1` through `PRIVACY-9999` without leading zeros. Keep the alias mapping and the actual field
names in the trusted inventory outside the repository. Set `snapshot.rules` to the used aliases plus `PRIVACY-INVENTORY`.
Include `snapshot.assessment` before hashing the snapshot.

For each changed path, follow every relevant field from collection to each subsequent use or copy.
Include the data sent for review itself, including source code in prompts. Record each transfer as a
separate flow. Its one-based position identifies the observation in the trusted inventory. Include
the approved policy tuple and the observed tuple separately. The following synthetic assessment
covers one redacted event and the source sent to the local reviewer.
For every changed path, include a `confidential_code` transfer from `repository` to `model_prompt` for purpose `review`.
Verify actual prompt redaction and retention before submitting the snapshot.
Distinguish this transfer from any model call in the change. Give each call a separate flow.
If the reviewer cannot distinguish those transfers, it must request an owner decision.

```json
{
  "role": "privacy",
  "policy": {
    "PRIVACY-1": {
      "data_class": "personal", "source": "request", "purpose": "diagnostics",
      "access": "service", "sharing": "internal", "destination": "telemetry",
      "max_days": 7, "require_redaction": true
    },
    "PRIVACY-2": {
      "data_class": "confidential_code", "source": "repository", "purpose": "review",
      "access": "reviewer", "sharing": "internal", "destination": "model_prompt",
      "max_days": 0, "require_redaction": true
    }
  },
  "flows": [{
    "path": "src/order.py", "rule": "PRIVACY-1",
    "data_class": "personal", "source": "request", "purpose": "diagnostics",
    "access": "service", "sharing": "internal", "destination": "telemetry",
    "necessary": true, "redacted": true, "retention_days": 7, "deletion": true
  }, {
    "path": "src/order.py", "rule": "PRIVACY-2",
    "data_class": "confidential_code", "source": "repository", "purpose": "review",
    "access": "reviewer", "sharing": "internal", "destination": "model_prompt",
    "necessary": true, "redacted": true, "retention_days": 0, "deletion": true
  }]
}
```

| Field | Allowed tags |
| --- | --- |
| `data_class` | `personal`, `confidential_code`, `business_data`, `internal_identifier`, `customer_material` |
| `source` | `request`, `database`, `repository`, `support`, `log`, `telemetry`, `fixture`, `build_artifact`, `model_prompt`, `trace`, `review_output`, `third_party` |
| `purpose` | `delivery`, `support`, `diagnostics`, `analytics`, `testing`, `build`, `review` |
| `access` | `service`, `support`, `engineering`, `reviewer`, `public` |
| `sharing` | `none`, `internal`, `processor`, `external` |
| `destination` | `database`, `service`, `support_export`, `log`, `telemetry`, `fixture`, `build_artifact`, `model_prompt`, `trace`, `review_output`, `third_party` |

All six tags must match the cited policy. A flow may also report `unknown` for purpose or destination.
The operator must verify necessity, removal of values before transfer and enforced deletion of copies.
Record these as booleans. A rule can require redaction. Retention and maximum duration are nonnegative
whole days, with zero for no persistent copy. An observed `null` duration means confirmed absence of
expiry and causes a hold. If the observation is missing, leave the review incomplete.

## Interpret the result

The runner checks the entire inventory before dispatch. Missing evidence, extra fields, uncovered
paths, unused rules, an inventory outside 1–31 flows or a disallowed route prevent model review.
A complete inventory with a policy violation produces a high finding for the first violation per
affected flow and skips the model. Correct the issues and rerun all checks.

For a clean inventory the actor checks the patch and context against the observations. It returns
`binding`, `coverage` and `findings`. Each flow needs one ordered item such as
`{"flow":1,"decision":"clear"}`. Supported decisions are `clear`, `unknown`, `collection`, `scope`,
`purpose`, `destination`, `access`, `sharing`, `redaction`, `retention`, `deletion` and `owner`.
Only `clear` yields no finding. Trusted code supplies the reason, action and rule reference.
After the flow decisions, append one item with `{"inventory":"complete"}` or `{"inventory":"unlisted"}`.
An unlisted transfer triggers a separate hold under `PRIVACY-INVENTORY`. Refer that rule to the inventory owner.
Keep raw input, model text, paths and field values out of comments, logs and metrics. Use status
counts for metrics. The shared review receipt expires after 24 hours independently of flow retention.

An unknown purpose or destination, an unlisted transfer or conflicting evidence needs a data owner.
Keep handoff on hold. Use the operator's private ownership directory for the rule alias to open a
restricted case with the revision, rule, flow number and redacted finding. If the owner is missing,
route it to the operator's data governance queue. Record the decision there, correct the policy or
inventory as needed and rerun on the current revision. The review makes no legal determination.

## Synthetic checks

[Privacy tests](../tests/pipelines/test_review_privacy.py) build the example with `privacy_request()`.
They cover excessive collection, missing expiry, an unapproved support export, confidential telemetry,
safe redaction, owner escalation, invalid answers and a seeded value. Run them from the repository root.

```sh
TASK_TOOLS=$PWD/images/task-tools python3 -B -m unittest discover -s tests/pipelines -p test_review_privacy.py
```
