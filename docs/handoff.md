# Handoffs

A handoff is one bounded task for a developer with an Assistant. Code makes it from a plan, the answers to its questions, a decision and the confirmations of its choices.
`task-tools handoff` validates these documents against approved sources and writes the handoff. `task-tools handoff-verify` verifies an existing one.

No pipeline runs these steps yet. They start no role, call no model, make no ticket and start no task.

## Sources

The documents are untrusted. The protected job sets the variables, and the step reads the rest itself.

| Value | Source |
|---|---|
| Project ID, ticket title and description | GitLab. The ticket must be open. |
| Blob IDs of the selected files | Git, at the base commit and at the head of the default branch. They must be equal. |
| Classification, owners and routes | The policy file in another repo, at a full commit |
| Allowed and protected paths | The variables of the [publisher](../pipelines/README.md#settings), with the same rules. A handoff also refuses every hidden path. |
| Who gave an answer or a confirmation | Owner records on the confidential audit issue |

## Run it

**Do not let a branch, a document or a person who starts a pipeline set these variables.**

1. Set `TASK_GITLAB_URL`, `TASK_PROJECT`, `TASK_GITLAB_TOKEN_FILE` and `TASK_AUDIT_ISSUE` as for the [task pipelines](../pipelines/README.md).
2. Set the variables of the table below.
3. Put `plan.json`, `answers.json`, `decision.json` and `confirmations.json` in a private directory. The [example](../tests/pipelines/handoff/) shows each one. Use `[]` for no answers or no confirmations.
4. Run `task-tools handoff` in the pinned task-tools image.
5. If the exit code is not 0, treat the handoff as incomplete. Do not start a model or a task.
6. Before you use a handoff later, run `task-tools handoff-verify` with the same variables.

| Variable | Default | Meaning |
|---|---|---|
| `TASK_HANDOFF_DIR` | required | The directory of the documents. The result is `handoff.json` with mode 0600. The step does not replace a file. |
| `TASK_TICKET` | required | The number of the request ticket |
| `TASK_BASE_COMMIT` | required | The commit that the files were read at |
| `TASK_SELECTED_PATHS` | required | Every selected path, with a space between them |
| `TASK_POLICY_PROJECT` | required | The repo of the policy. It must differ from `TASK_PROJECT`. |
| `TASK_POLICY_REVISION` | required | The full commit of the approved policy |
| `TASK_POLICY_FILE` | `handoff-policy.json` | The path of the policy |
| `TASK_POLICY_TOKEN_FILE` | `/var/run/task/policy/token` | A file with a token that reads the policy repo |

The log holds the digest of the handoff or the rule that failed. It holds no text of a document.

## Policy

```json
{
  "version": 1,
  "project_id": 101,
  "classification": "internal",
  "owners": {"product owner": ["example-owner"], "module owner": ["example-developer"]},
  "routes": {"internal": {"model": "example-1", "url": "https://models.example.test/v1", "location": "local"}}
}
```

The classification needs a route. Omit a class to refuse it. A `restricted` route must be `local`.
The step verifies the approved routes only. It does not verify the model that a task instance uses.

## Owner records

`by` in a document is a claim. The step accepts an answer or a confirmation only with a record on the audit issue. The user of `TASK_GITLAB_TOKEN_FILE` must be the author of the note.
A protected job must write the record after it verified the owner. That job does not exist yet, so a handoff with an answer or a confirmation is refused until something trusted writes the records.

The body of the note is `handoff-owner-v1:` and one JSON object:

| Field | Value |
|---|---|
| `version` | 1 |
| `kind` | `answer` or `confirmation` |
| `identity` | Digest of the shared identity: `project_id`, `ticket`, `request_digest`, `base_commit`, `files_digest` and `policy_revision` |
| `item` | Digest of the `id` of the item, as a JSON string |
| `content` | Digest of the whole item of `answers.json` or `confirmations.json` |
| `by` | The verified GitLab login |

A digest uses the encoding of the [review contract](review.md#run-one-review). For the same kind, identity and item, the newest record counts.

## Limits

- Valid does not mean correct. A person must read the content.
- The step cannot tell whether a choice must have `needs_human`, or whether the named role is the right one for it. It verifies that the role exists and that the person has it.
- A GitLab Maintainer can edit the notes of other users. Limit who has this role in the project of the audit issue.
- `attempt` must be 1, 2 or 3. The step does not count the runs of a role.
- The sources can change after the step. Verify the handoff again before each use.

## Test it

```sh
make image-task-tools
IMAGE=task-tools:local bash tests/images/task-tools.sh
```

The tests use synthetic documents, a local GitLab stub and real Git objects.
