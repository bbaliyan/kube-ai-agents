# Read-only reviews

Each job runs one role on one task instance. The trusted caller owns the snapshot, classification and evidence.
A review actor has no shell, tools, credentials, previous conversation or access to Git and packages.
The actor reads a single request in memory. It has no web task or persistent volume.

## Configure a task instance

The [synthetic overlay](../tests/review/overlay.yaml) extends [task.yaml](../examples/task.yaml). Replace the example image pins and the agents source revision with the builds and revision under test.

To verify the external charts, check out the Substrate revision from the overlay.
Set `REVIEW_SUBSTRATE_ROOT` to that checkout and run `python3 -m unittest discover -s tests -p test_review_chart.py`.

1. Pin the stack images `images.reviewAgent` and `images.sessionGate` by digest from a build with review support.
2. Use a Substrate release that supports template-only actors and the client ConfigMap.
3. Give the trusted runner a dedicated namespace with `ate.dev/api-access=true`.
4. Set `task.accounts.review` to the runner's ServiceAccount.
5. Set `task.review.projectId` to the numeric ID of `task.git.project`.
6. Set `task.review.policyRevision` to the full commit of the trusted policy.
7. Add one route per allowed class under `task.review.routes`.
8. Include each approved model server in `task.modelTo`.

The runner has the editor role in this atespace. Only trusted jobs can use the account and namespace.
Allow the runner to reach the Kubernetes and Substrate APIs and port 8084 of its task gate.
Use the token projection of the start job. Give the job no Git credentials and no branch checkout.
If you retire the runner, remove its editor binding in Substrate.

The route keys are `public`, `internal` and `restricted`. Each route needs a versioned `model`, a base `url` and a `location`.
The location is `local` or `cloud`. Verify the operator's local endpoints and their egress before allowing restricted data.
A restricted route must be local. Omit a class to refuse it.
Use an OpenAI-compatible server with `/chat/completions`. Set `apiKeySecret` to a Secret name and key if needed.
The gateway sends text only and requests no storage.
For a role assessment, the server must support `response_format` with a strict `json_schema`. Verify the provider's retention policy separately.

## Change a model or endpoint

You can replace a model with configuration only if its server is compatible. The role instructions, schemas, request
settings and checks do not change. A compatible server must meet the following conditions.

- It has an OpenAI-compatible `/chat/completions` below the base `url`. If it needs a key, it accepts a bearer key.
- It accepts `max_tokens`, `stream`, `store` and a strict `json_schema` in `response_format`.
- It returns one choice with `finish_reason` set to `stop` and the JSON answer as text.

A server with another API needs an adapter that you supply and verify. The gateway does not convert between APIs.

1. Verify the conditions, the location and the retention policy of the new server. For `restricted`, use a local server.
2. Measure the quality of the exact model version on synthetic input.
3. Wait for active reviews to finish.
4. Change `model`, `url` and `location` of the route. If the key differs, set `apiKeySecret` to a new Secret.
5. If the server is new, add it to `task.modelTo`.
6. If the trusted policy changed, set `task.review.policyRevision` to its new commit and use it in new requests.
7. Deploy the values and wait for the gateway rollout to finish.
8. Use a fresh synthetic change for each role that uses the route. Check the model in each private result.

The CI gate can reuse a completed review of the same change under the same policy revision. A route change alone
does not invalidate that result. If a new assessment is required, publish a new policy revision and update the
matching policy pins and evidence in the gate and the task instance.

The policy fingerprint covers the project, the policy revision and all routes. A change to any of them gives a new one.
The gateway refuses an actor with another fingerprint, so a review that overlaps the rollout can be incomplete.
Run it again as a new attempt. A new value in the same Secret does not change the fingerprint or restart the gateway.

After a swap, the caller still checks the binding, coverage, references and values. A refusal, an unsupported schema or
an invalid answer stays incomplete. There is no fallback to another route. A person still reviews each change.

Protocol and quality are separate. The gateway tests use synthetic servers and show only that a swap keeps the protocol.
The [review benchmark](../tests/review-benchmark/README.md) measures decisions. Its named adapters translate for specific
providers and are not part of the deployed gateway. A result through an adapter does not prove that the provider's own
endpoint is compatible.

## Run one review

1. Verify the project, merge request, pipeline, source and target against trusted records.
2. Run the required local checks before assigning the classification.
3. Build a [request](../tests/pipelines/review/request.json) from the verified revision and approved intent.
4. Include each changed path, its patch and sorted changed line numbers. For a rename or mode change without changed lines, use an empty line list. Include only necessary context and approved rule IDs.
5. Compute `identity.input_digest` from the snapshot as described below.
6. Set `confirmed` to true only after reconciliation. Never accept this flag or the request envelope from the branch.
   Before the first draft exists, leave `confirmed` false. Only an incomplete record may omit `mr_iid` or `target_sha`.
7. Set `TASK_INSTANCE` and `TASK_NAMESPACE` to the instance key and namespace.
8. Set `TASK_REVIEW_RESULT` to a new file in a private temporary directory.
9. Pipe the request into `task-tools review` in the pinned task-tools image.
10. Verify the private result and its identity before using it.
11. Redact all text before publication. Remove the private file and snapshot after collection.

The job reads one UTF-8 JSON object up to 512 KiB. Duplicate keys are invalid.
The digest is `sha256:` followed by lowercase hex of SHA-256 over the UTF-8 bytes of `snapshot`.
Sort object keys recursively. Preserve array order. Use compact JSON with literal Unicode, no normalization, no BOM and no trailing newline.
The reference encoding is `json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")`.
The example with “café” gives `sha256:87049c5d8adf0f81ab805737440d861cbe7afa82bc8dc576d2b617f0b798e4a6`.

The roles are `code`, `security` and `privacy`. The caller chooses a deadline of 1 to 300 seconds.
The gate verifies the actor UID and deadline before waking it. The proxy verifies a separate JWT audience.
The model gateway checks the actor's class, deadline and policy fingerprint. It uses one route with no redirects or fallback.
The job deletes the actor and its snapshots on exit. Idle suspend deletes expired review actors after a job is killed or runs out of time during deletion.

## Collect evidence

The command logs only status on success. It creates the [result](../tests/pipelines/review/hold.json) with mode 0600.
Treat the file as untrusted private data. Do not retain raw findings in job artifacts, logs or reports.
A zero exit code means the command wrote a record. Inspect `status` in the [v1 schema](../tests/pipelines/review/result.schema.json).
A missing or invalid record is incomplete. Times are Unix seconds. A finding ID hashes the canonical finding without its ID.

The caller requires the exact binding and every changed path. It accepts at most 64 KiB of model text and 32 findings.
Each finding references a supplied changed line or rule. The limits for reason and action are 512 UTF-8 bytes each.
High or critical severity produces `hold`. Complete results with no serious findings produce `pass`.
Unknown classifications, route failures, cancellation, partial coverage and malformed answers produce `incomplete`.
Only the trusted collector can decide whether the evidence is current and sufficient for handoff.

## Run a role assessment

Use `task-tools assess` for each required role. The original `task-tools review` command still accepts
generic requests for compatibility. A generic review cannot establish completion of a role assessment.

1. Confirm the project, revision, policy, local scan results and classification before selecting any model.
2. Use a separate job, snapshot and attempt for each role.
3. Add the appropriate `assessment` object to the snapshot before computing its digest.
4. Match the assessment role to the request role.
5. Set `TASK_REVIEW_RESULT` and `TASK_REVIEW_EVIDENCE` to separate new files in a private job directory.
6. Pipe the request to `task-tools assess` in the trusted job.
7. Check the job, current identity, receipt and private result together before using any decision.

| Role | Trusted caller supplies |
| --- | --- |
| [Code](review-code.md) | Acceptance criteria, relevant cases and verified test outcomes |
| [Security](review-security.md) | Applicable controls, owner decisions, scanner and test records |
| [Privacy](review-privacy.md) | Approved rules and a data flow inventory for a local review |

Each model receives only its own role instructions and snapshot. Only the caller renders findings.
The gateway adds a fixed JSON schema for the role to the provider request. A generic review has no schema.
The schema fixes the shape of the reply only. The caller still checks the binding, coverage, references and values.
If the server rejects the schema, refuses or returns invalid JSON, the review is incomplete. The gateway does not retry or repair a reply.
Some servers select the shape of a finding from its first key. The role instructions show the keys in schema order for this reason.
The decision source is `actor` for a completed model review. A deterministic blocker returns
`hold` with source `policy`, no model and empty coverage. No actor reviewed those paths.
Incomplete assessments cannot authorise handoff. Treat absent, invalid or mismatched records as incomplete.

A model can miss a defect or hold a correct change. Keep a manual review of each change.
The [review benchmark](../tests/review-benchmark/README.md) measures this on two separate synthetic sets. Run it before you change a model or a role instruction.

## Receipt lifetime

The receipt contains the identity, role, job ID, status, finish and expiry times and the digest of the private result.
The digest uses the same canonical encoding as the snapshot. It excludes the trailing newline.
Use `task-tools review-evidence` with `TASK_REVIEW_EVIDENCE` in the trusted collector to check the receipt clock.
It prints a comment and a metric sample from the role and status alone. Neither line contains the revision or findings.
It rejects future records and removes the receipt on the first read at or after 24 hours.

The receipt alone cannot establish provenance or readiness. Verify it against the protected job record and the actual result.
Delete private inputs and results immediately after collection. Configure storage to delete unread receipts within 24 hours.
The reader cannot remove files that it never opens. Never publish raw results, paths, prompts or model replies.
