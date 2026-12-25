# gitlab-task-agents

This OpenTofu module makes the GitLab side of the task agents. It needs OpenTofu 1.12 or later. The [pipelines](../../pipelines/README.md) need it.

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

  group      = "team"
  repository = "demo"
  # User name to user ID. Only the ID counts, because a user name can move to another person.
  maintainers   = { alex = 12 }
  developers    = { robin = 15, sam = 16 }
  group_members = { kim = { id = 3, role = "owner" } } # A role in the group reaches every project.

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

The ID of a person is on their profile page in GitLab.

> **Warning:** do not change `repository` or `group` later. A new `repository` renames the real repo, and a new `group`
> moves all three projects.

### A repo that exists

The default branch of the repo must be `main`. The module does not cover another name.

1. Leave `repository_files` empty.
2. Add an import block to your root module:

   ```hcl
   import {
     to = module.tasks.gitlab_project.this["repository"]
     id = "team/demo"
   }
   ```
3. Add one more import block for each person in `maintainers` and `developers` who is a member of the repo already.
   Without it, the apply stops with `Member already exists`.

   ```hcl
   import {
     to = module.tasks.gitlab_project_membership.people["repository/12"] # The ID of the user.
     id = "34:12"                                                        # The ID of the repo and the ID of the user.
   }
   ```
4. Read the plan. The module changes the settings of the repo, and must not replace it. It does not change its
   description and its templates.
5. Add the opt-in file `.gitlab/task-agents.yml` with a merge request.

## The state holds secrets

The state holds every token and runner token. Encrypt it with the
[state encryption](https://opentofu.org/docs/language/state/encryption/) of OpenTofu, and limit who can read it.

## Rights

| You are | The token needs | You supply |
|---|---|---|
| Administrator | `api` and `sudo` | nothing more. The module makes the bot and its tokens. |
| Owner of the group | `api` | the bot, see below |

GitLab has service accounts on the free tier from 18.11, but not in every image. The API is missing in the image
`gitlab-ce` 18.11.0, and it is there in `gitlab-ce` 19.7.0. If the apply says `Unable to create service account: 404`, supply the bot.

To supply the bot:

1. Get a user for the bot. It must not be an administrator, and must not have a role in the group.
2. Make three tokens of the bot: `task-push` with `api` and `write_repository`, `task-clean-up` with `api`, and one with `api` for the provider.
3. Set `bot = { user_id = <ID> }`.
4. Give the third token to the provider `gitlab.bot`, and remove `headers`.
5. Renew the three tokens before they expire. The module does not know them.

## Tokens

A token lives 364 days. An apply in the last 30 days replaces it, so run an apply at least every 4 weeks.
The old token stops at once. Write the Secrets in the same apply. A change of `token_rotation` also replaces the tokens.

## A person who leaves

Take the person out of `maintainers` and `developers`, and apply. This does not close their open tasks: the person keeps
the web access to a task until it expires. So also delete the records of their tasks:

```sh
kubectl -n <namespace of the instance> get agenttasks -o json |
  jq -r '.items[] | select(.spec.requesterId == "<ID of the user>") | .metadata.name' |
  xargs -r kubectl -n <namespace of the instance> delete agenttasks
```

The gate then closes their connections, and the next clean-up removes the actors. Changes that are not published are lost.

## What the provider cannot do

The provider sees only what it made. The module reports the rest as a warning of `plan` and `apply`, and in two outputs:

- `other_members`: a member that the inputs do not name, or with another role than the inputs say. It includes the members
  from the group. Remove the member in Manage > Members, or add the person to the inputs. GitLab also keeps the member
  `project_<ID>_bot_...` of a revoked project token for some time.
- `other_rules`: a branch rule that a person added and that matches `main`. The loosest rule wins, so it can open `main`.
  Remove it in Settings > Repository > Protected branches.

**A warning does not stop an apply**, because a stop would lose the new tokens of a rotation. So let your pipeline do this:

1. Apply.
2. Store the tokens.
3. Fail when `other_members` or `other_rules` is not empty.

Run it on a schedule, so that you see a new member soon.

**After you remove a person from the group, run the apply again.** GitLab can remove their roles in the projects too: the API
does it by default, and the web form does it when you select "Also remove direct user membership from subgroups and projects".

GitLab Free cannot change the levels of a branch rule, so the provider deletes the rule and makes it again. A second rule,
`mai*`, lets nobody in and stays. So `main` is closed in between. Do not remove this rule.

## Remove the module

The repo outlives the module. `tofu destroy` archives it, with its issues and merge requests, and closes the audit issue.
It deletes `task-control` and `task-pipelines`, the bot, the tokens, the runners and the members that the module knows.

`tofu destroy` ends with `left behind forgotten instances` and exit code 1, because the first files stay on `main`. This
is not an error. To get exit code 0, add `-suppress-forget-errors`.

To keep the repo in use:

1. Run `tofu state rm 'module.tasks.gitlab_project.this["repository"]'`.
2. Run `tofu destroy -suppress-forget-errors`.
3. Put these settings back in the repo:

| Setting | What the module leaves |
|---|---|
| Protected branches | No rule, also for `main`. **Do this first: every Developer can push to `main`.** |
| Protected tags | No rule for `*` |
| CI/CD configuration file | A path in `task-pipelines`, which is gone |
| Pipelines must succeed | On, so nobody can merge before the CI file works |
| Members | The people of the inputs are no members of the repo |
| Instance runners, group runners, Auto DevOps | Off |
| Minimum role for pipeline variables | No one allowed |
| Job token: allowlist, push to the repository | On and empty, off |
| Keep the latest artifacts | Off |
| Visibility, forks | Private, off |

If the repo is archived already, unarchive it in Settings > General > Advanced, and then do step 3.

> **Warning:** do not destroy `task-control` and make it again in the same group. GitLab 19 gives no ID token to a project
> whose path belonged to a deleted project. The jobs then fail with `id_token_burned_project_path`. Use another group, or
> let an administrator turn off the setting `block_jwt_for_reclaimed_paths`.

## Test

`make test-integration-gitlab` starts a GitLab CE in Docker and tests the module against it. It needs Docker, tofu, curl,
jq and about 4 GB of memory, and takes about 6 minutes.
