# Planning roles

Two separate read-only jobs make the documents of a [handoff](handoff.md).

| Step | Question | Result |
|---|---|---|
| `task-tools planner` | What must be true when the work is done? | `plan.json` |
| `task-tools architect` | How must one task of the plan fit this code? | `decision.json` |

No pipeline runs these steps yet. They write nothing to GitLab, make no ticket and start no task.

## What a role gets

The step reads each value from its approved source, as `task-tools handoff` does. The role gets one snapshot and can ask for nothing else.

| Input | Planner | Architect |
|---|---|---|
| Title and description of the ticket | yes | yes |
| Text of the selected files at the base commit | yes | yes |
| Names of the owner roles, without the logins | yes | yes |
| The plan, the text of its answers and the ID of one task | no | yes |

The role runs in the actor of a [read-only review](review.md). It has no tool, credential, history or access to Git.
The step holds the tokens and never sends them. All text in the snapshot is data, also an instruction in a ticket or a file.

## Prepare the instance

1. Configure a task instance for [reviews](review.md#configure-a-task-instance). Use images that support the roles `planner` and `architect`.
2. Set `task.review.policyRevision` to the full commit of the [handoff policy](handoff.md#policy).
3. For the classification of the policy, set the same `model`, `url` and `location` in `task.review.routes` and in `routes` of the policy.

If a project, policy revision or route differs, the step refuses before it makes an actor.

## Run it

**Do not let a branch, a document or a person who starts a pipeline set these variables.**
**Do not select a file that holds a secret. The step does not scan the text.**

1. Set the variables of the [handoff](handoff.md#run-it), and `TASK_INSTANCE` and `TASK_NAMESPACE` of the instance.
2. Give the trusted job the access of the [review runner](review.md#configure-a-task-instance) and the read tokens of the handoff.
3. Run `task-tools planner` in the pinned task-tools image.
4. If the exit code is not 0, stop. No document was written.
5. Read the plan. Let the assigner approve its owners and let the owners give their answers, as in [Owner records](handoff.md#owner-records).
6. Put `answers.json` next to `plan.json`. Use `[]` for no answers.
7. In a separate job, set `TASK_PLAN_TASK` to the ID of one task with an empty `depends_on`.
8. Run `task-tools architect`.
9. Read the decision. Continue with the [handoff](handoff.md#run-it).

| Variable | Default | Meaning |
|---|---|---|
| `TASK_HANDOFF_DIR` | required | A private directory for the documents. A step does not replace a file. |
| `TASK_PLAN_TASK` | required for the Architect | The ID of the task in the plan |
| `TASK_PLANNING_SECONDS` | 300 | The time of one attempt, 30 to 300 seconds. The last 10 seconds are for the removal of the actor. |

The log holds the status, the digest and the rule that failed. It holds no text of a document or an answer.

## Attempts

- Each attempt has a fresh actor. The step deletes the actor before the next attempt.
- A step makes at most 3 attempts with the same input and the same route. There is no fallback to another model.
- A timeout, a failed model call or an answer that is not valid leads to the next attempt.
- The step stops at once if the role needs more input, a source changed, the job was canceled, or the actor could not be made or deleted.
- The step reads all sources again after a valid answer. A stale answer is discarded.
- If a job is killed, idle suspend deletes the actor after its deadline.

## Change a model

The instructions, schemas and rules do not depend on the model. The [conditions for a model server](review.md#change-a-model-or-endpoint) apply.

1. Commit the new route to the handoff policy.
2. Set the same route and the new commit in the values of the instance. Deploy them.
3. Set `TASK_POLICY_REVISION` to the new commit.
4. Make new documents. Documents of the old revision are stale.

## Limits

- Valid does not mean correct. A person must read each document.
- The request with all selected files can have at most 512 KiB as JSON. Each file must be UTF-8 text.
- The answer can have at most 64 KiB. The model gateway can set a lower limit.
- The limit of 3 attempts is for one job. The step does not know about an earlier job with the same input.
- The step does not verify who started it. The protected job must do that.

## Test it

```sh
make image-task-tools
IMAGE=task-tools:local bash tests/images/task-tools.sh
```

The tests use a synthetic role, a local GitLab stub and real Git objects. They call no model.
