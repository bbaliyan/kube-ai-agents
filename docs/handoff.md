# Handoffs

A handoff is one bounded task for a developer with an Assistant. Code makes it from a plan, the answers to its questions, a decision and the confirmations of its choices.
`task-tools handoff` validates these documents against approved sources and writes the handoff. `task-tools handoff-verify` verifies an existing one.

These two steps start no role, call no model, make no ticket and start no task.
`task-tools start` can start a task from an approved handoff ticket. See [Start a task from a handoff](#start-a-task-from-a-handoff).

## Sources

The documents are untrusted. The protected job sets the variables, and the step reads the rest itself.

| Value | Source |
|---|---|
| Project ID, ticket title and description | GitLab. The ticket must be open. |
| Blob IDs of the selected files | Git, at the base commit and at the head of the default branch. The file mode must be equal too. |
| Classification, owners and routes | The policy file in another repo, at a full commit |
| Allowed and protected paths | The variables of the [publisher](../pipelines/README.md#settings), with the same rules. A handoff also refuses every hidden path. |
| Who owns each question and choice, and who gave an answer or a confirmation | Owner records on the confidential audit issue |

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
  "assigners": ["example-assigner"],
  "routes": {"internal": {"model": "example-1", "url": "https://models.example.test/v1", "location": "local"}}
}
```

`owners` maps each role to its logins. `assigners` are the people who approve which role owns each question and choice.
The classification needs a route. Omit a class to refuse it. A `restricted` route must be `local`.
The steps `handoff` and `handoff-verify` verify the approved routes only. The step `start` also compares the route with the one of its instance.

## Owner records

`owner` in a plan or a decision is a proposal of a role run, and `by` in an answer or a confirmation is a claim. The step accepts them only with a record on the audit issue. The user of `TASK_GITLAB_TOKEN_FILE` must be the author of the note.
A protected job of the platform must write each record after it verified the person. This repo does not hold that job. Without it, a handoff with a question or a choice is refused.

1. The Planner returns a plan. An assigner reads the owner of each question and approves all of them.
2. The owners answer. Then the Architect can run.
3. The Architect returns a decision. An assigner reads the owner of each question and choice, also one without `needs_human`, and approves all of them.
4. The owners confirm the choices that have `needs_human`.

If an owner is wrong, the assigner must not approve. Make the document again.

The body of the note is `handoff-owner-v1:` and one JSON object:

| Field | Value |
|---|---|
| `version` | 1 |
| `kind` | `owners`, `answer` or `confirmation` |
| `document` | Digest of the plan for its owners and answers. Digest of the decision for its owners and confirmations |
| `item` | For `owners`, the digest of the JSON string `"plan"` or `"decision"`. Otherwise the digest of the `id` of the item, as a JSON string |
| `content` | For `owners`, the digest of one object that maps the `id` of every question and choice to its `owner`. Otherwise the digest of the whole item of `answers.json` or `confirmations.json` |
| `by` | The verified GitLab login: an assigner for `owners`, otherwise a login of the owner |

A digest uses the encoding of the [review contract](review.md#run-one-review). For the same kind, document and item, the newest record counts.
A new plan or decision needs new records. A document without a question and a choice needs no `owners` record.
Each recorded answer and confirmation must be in its file, also for a question that does not block. A record that is not valid refuses every handoff.

## Start a task from a handoff

This is off by default. Then `start` refuses a ticket with a line that begins with `handoff-v1:`, and ordinary tickets work as before.

A protected job of the platform makes the confidential ticket and records its approval on the audit issue. **The marker in the ticket is no approval.** It only shows that `start` must find one.

### Turn it on

1. Mount a token that reads the policy repo as the file `/var/run/task/policy/token` in the runner `task-start`. Give it the scope `read_api` and the role Reporter.
2. Allow the runner `task-start` to read the repo of the work over Git. Its token with the scope `api` has this right.
3. If the publisher does not use the default paths, set `TASK_ALLOWED_PATHS` and `TASK_PROTECTED_PATHS` of the job `start` to the values of the publisher.
4. Add the key `handoff` to the ConfigMap `<instance>-task`. Its value is one JSON object as a string.

```json
{
  "projectId": 101,
  "auditAuthorId": 901,
  "policyProject": "platform/policy",
  "policyRevision": "4444444444444444444444444444444444444444",
  "policyFile": "handoff-policy.json",
  "alias": "assistant",
  "route": {"model": "example-1", "url": "https://models.example.test/v1", "location": "local"}
}
```

| Field | Value |
|---|---|
| `projectId` | The ID of the repo of the work |
| `auditAuthorId` | The GitLab user ID of the account that makes the tickets and writes the records. It is not the account of the runner `task-start`. |
| `policyProject`, `policyRevision`, `policyFile` | The repo, the full commit and the path of the approved policy |
| `alias` | The same value as `model` of the ConfigMap |
| `route` | The model, the address and the location that the gateway of the instance really uses. It must equal the approved route. |

All fields are required. If the key exists and its value is not valid, `start` refuses every ticket. No CI/CD variable replaces a field or the place of the policy token.

There is no other setting. A person starts the pipeline with the number of the handoff ticket, as for any other ticket.

### What it verifies

A ticket is a handoff when a line begins with the marker or when `auditAuthorId` wrote it. So a handoff without its marker is still refused.

| Source | Rule |
|---|---|
| Ticket | It is open and confidential, `auditAuthorId` wrote it, and its text is the approved one. |
| Approval | It is the newest one for this ticket, `auditAuthorId` wrote it, and a reservation is before it. The handoff has no other ticket, and no newer handoff of the same task is approved. |
| Handoff | Its digest, identity and task are the approved ones. |
| Request, files and policy | The request ticket, the selected files and the policy commit are the approved ones. The approver is still an assigner. |
| Base commit | It is on the default branch, and no selected file changed after it. The head of the default branch has the opt-in file. |
| Owner records | None of the plan or the decision was added, changed or removed after the approval. |
| Model route | The approval, the policy and the instance have the same route. |

**The task starts at the approved base commit**, not at the head of the default branch. Another file can change on the default branch.

`start` verifies all of this before it makes the actor, and again immediately before it writes the task record. It also verifies that the ConfigMap did not change, that the approval is still the same note and that the head of the default branch still has the opt-in file. A new approval during the start or a change of the default branch during the final file check also stops it. Then start the pipeline again. If something changed, it removes the actor, its egress policy and its notes.

The rules for people, the limit of open tasks, the publisher and the merge by a person stay the same.

## Limits

- GitLab and Kubernetes share no transaction. A change in the moment between the last verification and the task record is not seen.
- A change after the start does not stop the task. The publisher does not compare the work with the handoff.
- `start` trusts `route` of the ConfigMap. The platform must make it from the same values as its gateway.
- `auditAuthorId` must write no ordinary ticket, because `start` takes each of its tickets as a handoff.
- Valid does not mean correct. A person must read the content.
- The step cannot tell whether a choice must have `needs_human`. The assigner decides whether the owner is the right one.
- A GitLab Maintainer can edit the notes of other users. Limit who has this role in the project of the audit issue.
- `attempt` must be 1, 2 or 3. The step does not count the runs of a role.
- The sources can change after the step. Verify the handoff again before each use.

## Test it

```sh
make image-task-tools
IMAGE=task-tools:local bash tests/images/task-tools.sh
```

The tests use synthetic documents, a local GitLab stub, stubs of the cluster and real Git objects. They do not test the tokens, the runners or a real GitLab.
