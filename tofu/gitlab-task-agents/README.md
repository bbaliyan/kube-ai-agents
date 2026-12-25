# gitlab-task-agents

This OpenTofu module makes the GitLab side of the task agents. The [pipelines](../../pipelines/README.md) need it.

It makes, in a group that exists:

| Object | What it is |
|---|---|
| the repo | The repo that the agents work on. It can exist before. Only a Maintainer merges into `main`, and only after a pipeline that passed. Nobody pushes to `main`. |
| `task-control` | The project where a person starts and publishes a task. Nobody pushes to `main`. |
| `task-pipelines` | The CI files of both. The bot and the developers read it and cannot change it. |
| the bot | The user that pushes, cleans up and owns the schedule of the clean-up. |
| members | Maintainers and developers, each with the role that they need in each project. |
| runners | One for each step, and `task-build` for the jobs of the repo. |
| tokens | One for each step that calls GitLab, and a deploy token that the instance reads the repo with. |
| the audit issue | A confidential issue in the repo. Its author is the user who runs OpenTofu. |

The module does not know Kubernetes. Write the Secrets from its outputs.

## Use it

```hcl
provider "gitlab" {
  base_url = "https://gitlab.example.test/api/v4/"
  token    = var.gitlab_token
}

# The schedule belongs to the user who makes it, so this provider acts as the bot.
provider "gitlab" {
  alias            = "bot"
  base_url         = "https://gitlab.example.test/api/v4/"
  token            = var.gitlab_token
  headers          = { Sudo = "task-bot" }
  early_auth_check = false # The bot does not exist before the first apply.
}

module "tasks" {
  source    = "git::https://github.com/bbaliyan/kube-ai-agents.git//tofu/gitlab-task-agents?ref=<commit>"
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }

  group       = "team"
  repository  = "demo"
  maintainers = ["alex"]
  developers  = ["robin", "sam"]

  repository_files    = { ".gitlab/task-agents.yml" = "# The agents can work on this repo.\n" }
  repository_pipeline = file("repository.gitlab-ci.yml")
  control_pipeline = templatefile("control.gitlab-ci.yml", {
    control_project_id = module.tasks.control_project_id
    audit_issue        = module.tasks.audit_issue
  })
}
```

`control_pipeline` is the file of [example.gitlab-ci.yml](../../pipelines/example.gitlab-ci.yml). The module stores the
`task.gitlab-ci.yml` of its own commit in `task-pipelines`, so include it with `local: task.gitlab-ci.yml`.

### A repo that exists

1. Leave `repository_files` empty.
2. Add an import block to your root module:

   ```hcl
   import {
     to = module.tasks.gitlab_project.this["repository"]
     id = "team/demo"
   }
   ```
3. Read the plan. The module changes the settings of the repo, and must not replace it.
4. Add the opt-in file `.gitlab/task-agents.yml` with a merge request.

## The state holds secrets

The state holds every token and runner token. Encrypt it with the
[state encryption](https://opentofu.org/docs/language/state/encryption/) of OpenTofu, and limit who can read it.

## Rights

| You are | The token needs | You supply |
|---|---|---|
| Administrator | `api` and `sudo` | nothing more. The module makes the bot and its tokens. |
| Owner of the group | `api` | the bot, see below |

GitLab CE has the service accounts of the bot in 19.7, and not in 18.11. On a release without them, supply the bot.

To supply the bot:

1. Get a user for the bot. It must not be an administrator, and must not have a role in the group.
2. Make three tokens of the bot: `task-push` with `api` and `write_repository`, `task-clean-up` with `api`, and one with `api` for the provider.
3. Set `bot = { username = "<user>", create = false }`.
4. Give the third token to the provider `gitlab.bot`, and remove `headers`.
5. Renew the three tokens before they expire. The module does not know them.

## Tokens

A token lives 364 days. An apply in the last 30 days replaces it, so run an apply at least every 4 weeks.
The old token stops at once. Write the Secrets in the same apply. A change of `token_rotation` also replaces the tokens.

## What the provider cannot do

The provider sees only what it made. The module reports the rest as a warning of `plan` and `apply`:

- **A member that a person added.** The warning `no_other_member` names them. Remove the member in Manage > Members, or
  add the user name to the inputs.
- **A branch rule that a person added and that matches `main`.** The loosest rule wins, so it can open `main`. The
  warning `main_has_no_other_rule` names it. Remove it in Settings > Repository > Protected branches.

A warning does not change the exit code. Run a plan on a schedule, and read its warnings.

It also does not see these:

- A role from the group. A Maintainer or an Owner of the group has this role in the projects too. Look at the members of the group.
- A user who has no account yet. The plan stops at the user name. Let the person sign in first.

GitLab Free cannot change the levels of a branch rule, so the provider deletes the rule and makes it again. A second rule,
`mai*`, lets nobody in and stays. So `main` is closed in between. Do not remove this rule.

## Destroy

`tofu destroy` also deletes the repo of the agents. GitLab keeps a deleted project for some days. To keep the repo, first
run `tofu state rm 'module.tasks.gitlab_project.this["repository"]'`.

> **Warning:** do not destroy `task-control` and make it again in the same group. GitLab 19 gives no ID token to a project
> whose path belonged to a deleted project. The jobs then fail with `id_token_burned_project_path`. Use another group, or
> let an administrator turn off the setting `block_jwt_for_reclaimed_paths`.

## Test

`make test-integration-gitlab` starts a GitLab CE in Docker and tests the module against it. It needs Docker, tofu, curl
and about 4 GB of memory, and takes about 6 minutes.
