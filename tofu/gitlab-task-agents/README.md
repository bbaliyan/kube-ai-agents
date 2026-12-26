# gitlab-task-agents

This OpenTofu module makes the GitLab side of the task agents. It needs OpenTofu 1.12 or later. The [pipelines](../../pipelines/README.md) need it.

It makes, in a group that exists, for each repo:

| Object | What it is |
|---|---|
| the repo | The repo that the agents work on. It can exist before. Only a Maintainer merges into `main`, and only after a pipeline that passed. Nobody pushes to `main`. |
| `task-control-<key>` | The control project, where a person starts and publishes a task. Nobody pushes to `main`. |
| `task-bot-<key>` | The bot: the user that pushes, cleans up and owns the schedule of the clean-up. |
| members | Maintainers and developers, each with the role that they need in each project. |
| nine runners | One for each step (`start`, `base`, `fetch`, `rebuild`, `push`, `clean-up`, `resolve` and `fill`) and `build` for the jobs of the repo. Each is locked to its project, with the tag `task-<step>`. |
| tokens | One for each step that calls GitLab, a deploy token that the instance reads the repo with, and two that the module reads the runners with. |
| the audit issue | A confidential issue in the repo. Its author is the user who runs OpenTofu. |

All repos share one project, `task-pipelines`. It holds the CI files. The bots and the people of all repos read it and
cannot change it. No repo shares a token, a runner or a bot with another one.

The module does not know Kubernetes. Write the Secrets from its outputs.

## Use it

```hcl
locals {
  # The key of each repo and its bot.
  bots = { demo = "task-bot-demo", shop = "task-bot-shop" }
}

provider "gitlab" {
  base_url = "https://gitlab.example.test/api/v4/"
  token    = var.gitlab_token
}

# A schedule belongs to the user who makes it, so each of these acts as one bot.
provider "gitlab" {
  alias            = "bot"
  for_each         = local.bots
  base_url         = "https://gitlab.example.test/api/v4/"
  token            = var.gitlab_token
  headers          = { Sudo = each.value }
  early_auth_check = false # The bot does not exist before the first apply.
}

module "tasks" {
  source = "git::https://github.com/bbaliyan/kube-ai-agents.git//tofu/gitlab-task-agents?ref=<commit>"

  gitlab_url    = "https://gitlab.example.test"
  group         = "team"
  group_members = { kim = { id = 3, role = "owner" } } # A role in the group reaches every project.

  repos = {
    demo = {
      repository = "demo"
      # User name to user ID. Only the ID counts, because a user name can move to another person.
      maintainers = { alex = 12 }
      developers  = { robin = 15, sam = 16 }
      first_files = { ".gitlab/task-agents.yml" = "# The agents can work on this repo.\n" }
    }
    shop = {
      repository  = "shop"
      maintainers = { alex = 12 }
    }
  }

  ci_files = { for key in ["demo", "shop"] : key => {
    repository = file("${key}/repository.gitlab-ci.yml")
    control    = templatefile("${key}/control.gitlab-ci.yml", module.tasks.repos[key])
  } }
}

# The clean-up of each repo.
module "clean_up" {
  source    = "git::https://github.com/bbaliyan/kube-ai-agents.git//tofu/gitlab-task-agents/clean-up?ref=<commit>"
  for_each  = module.tasks.repos
  providers = { gitlab = gitlab.bot[each.key] }
  repo      = each.value
}
```

- The key of a repo is the key of its instance in the cluster.
- `control` is the file of [example.gitlab-ci.yml](../../pipelines/example.gitlab-ci.yml). The module stores the
  `task.gitlab-ci.yml` of its own commit in `task-pipelines`, so include it with `local: task.gitlab-ci.yml`.
- `ci_files` can use the output `repos`. The input `repos` cannot.
- The ID of a person is on their profile page in GitLab.
- `gitlab_url` must answer where OpenTofu runs. For a private CA, set `SSL_CERT_FILE`.

| Output | What it holds |
|---|---|
| `repos[<key>]` | `repository_project_id`, `control_project_id`, `audit_issue`, `bot_user_id` |
| `runner_tokens[<key>][<step>]` | The token of each of the nine runners |
| `step_tokens[<key>][<step>]` | The GitLab token of `start` and `base`, and of `push` and `clean-up` when the module makes the bot |
| `deploy_tokens[<key>]` | `username` and `token` |
| `other_members`, `other_rules`, `other_runners` | What a person added, see [What the provider cannot do](#what-the-provider-cannot-do) |

> **Warning:** do not change a key, `repository`, `control_project`, `bot.username` or `group` later. A new key makes a new
> repo and archives the old one. A new `bot.username` renames the bot, and the provider `gitlab.bot` then acts as a user that is gone. A new name renames the real project, and a new `group` moves all projects.

### A repo that exists

The default branch of the repo must be `main`. The module does not cover another name.

1. Leave `first_files` out.
2. Add an import block to your root module:

   ```hcl
   import {
     to = module.tasks.module.repo["demo"].module.project["repository"].gitlab_project.this
     id = "team/demo"
   }
   ```
3. Add one more import block for each person in `maintainers` and `developers` who is a member of the repo already.
   Without it, the apply stops with `Member already exists`.

   ```hcl
   import {
     to = module.tasks.module.repo["demo"].gitlab_project_membership.people["repository/12"] # The ID of the user.
     id = "34:12"                                                                            # The ID of the repo and the ID of the user.
   }
   ```
4. Read the plan. The module changes the settings of the repo, and must not replace it. It does not change its
   description and its templates.
5. Add the opt-in file `.gitlab/task-agents.yml` with a merge request.

### Take a repo out

1. Take the repo out of `repos` and `ci_files`. **Keep its entry in `bots`**, because OpenTofu needs that provider to delete the schedule.
2. Apply. This archives the repo, and deletes its control project, its bot, its tokens and its runners.
3. Take the entry out of `bots`.

The module refuses an empty `repos`, because that is mostly a mistake. To take the last repo out on purpose, see
[Remove the module](#remove-the-module).

### From one repo to several

The first version of this module took one repo. To keep all its objects, do the steps below.

> **Warning:** put the new revision, the new inputs and all `moved` blocks in one commit. An apply of the new revision without
> the blocks archives the repo and replaces every token. If your pipeline applies by itself, turn that off until step 7.

1. Write the inputs in the new form. Keep the old names in the entry of the repo: `control_project = "task-control"` and
   `bot = { username = "task-bot" }`, or your `user_id`. Use the old name of the bot in `bots` too.
   `repository_files` is now `first_files`. `clean_up_cron` is now the input `cron` of the module `clean-up`.
2. Add these blocks, with the key of your repo:

   ```hcl
   moved {
     from = module.tasks.module.single
     to   = module.tasks.module.repo["demo"]
   }

   moved {
     from = module.tasks.gitlab_pipeline_schedule.clean_up
     to   = module.clean_up["demo"].gitlab_pipeline_schedule.this
   }
   ```
3. Add one more block for each user ID in `maintainers` and `developers`:

   ```hcl
   moved {
     from = module.tasks.module.repo["demo"].gitlab_project_membership.people["pipelines/12"]
     to   = module.tasks.gitlab_project_membership.readers["12"]
   }
   ```
4. Change the addresses of your import blocks to the ones above.
5. Run `tofu init`, and commit the changed `.terraform.lock.hcl`. The module needs the provider `hashicorp/http` now, so
   `tofu init -lockfile=readonly` stops until you do this. If your pipeline runs on another platform, run
   `tofu providers lock` with a `-platform` for each one.
6. Read the plan. **It must destroy nothing.** It updates three objects of the old repo: the CI file path of the repo and of
   `task-control`, and the files in `task-pipelines`. It adds two runners and two tokens.
7. Apply when no pipeline starts. A pipeline that starts in the seconds between the new path and the new file fails. Start it again.
8. Remove the moved blocks.

## The state holds secrets

The state holds every token and runner token. Encrypt it with the
[state encryption](https://opentofu.org/docs/language/state/encryption/) of OpenTofu, and limit who can read it.

## Rights

| You are | The token needs | You supply |
|---|---|---|
| Administrator | `api` and `sudo` | nothing more. The module makes the bots and their tokens. |
| Owner of the group | `api` | a bot for each repo, see below |

GitLab has service accounts on the free tier from 18.11, but not in every image. The API is missing in the image
`gitlab-ce` 18.11.0, and it is there in `gitlab-ce` 19.7.0. If the apply says `Unable to create service account: 404`, supply the bots.

To supply a bot:

1. Get a user for the bot of this repo only. It must not be an administrator, and must not have a role in the group.
2. Make three tokens of the bot: `task-push` with `api` and `write_repository`, `task-clean-up` with `api`, and one with `api` for the provider.
3. Set `bot = { user_id = <ID> }` in the entry of the repo.
4. Give the third token to the provider `gitlab.bot` of this key, and remove `headers`.
5. Renew the three tokens before they expire. The module does not know them.

## Tokens

A token lives 364 days. An apply in the last 30 days replaces it, so run an apply at least every 4 weeks.
The old token stops at once. Write the Secrets in the same apply. A change of `token_rotation` also replaces the tokens of the steps.

## A person who leaves

Take the person out of `maintainers` and `developers` of each repo, and apply. This does not close their open tasks: the person keeps
the web access to a task until it expires. So also delete the records of their tasks:

```sh
kubectl -n <namespace of the instance> get agenttasks -o json |
  jq -r '.items[] | select(.spec.requesterId == "<ID of the user>") | .metadata.name' |
  xargs -r kubectl -n <namespace of the instance> delete agenttasks
```

The gate then closes their connections, and the next clean-up removes the actors. Changes that are not published are lost.

## What the provider cannot do

The provider sees only what it made. The module reports the rest as a warning of `plan` and `apply`, and in three outputs:

- `other_members`: a member that the inputs do not name, or with another role than the inputs say. It includes the members
  from the group. Remove the member in Manage > Members, or add the person to the inputs. GitLab also keeps the member
  `project_<ID>_bot_...` of a revoked project token for some time.
- `other_rules`: a branch rule that a person added and that matches `main`. The loosest rule wins, so it can open `main`.
  Remove it in Settings > Repository > Protected branches.
- `other_runners`: a runner that is not locked, that is in several projects, or that is not of this module. A Maintainer can
  unlock a runner of their project and enable it for another one. Remove the runner from the project that it does not
  belong to, in Settings > CI/CD > Runners. The apply locks a runner again, and the next run does not name it any more.
  A run that replaces a runner names the old one once.

**A warning does not stop an apply**, because a stop would lose the new tokens of a rotation. So let your pipeline do this:

1. Apply.
2. Store the tokens.
3. Fail when `other_members`, `other_rules` or `other_runners` is not empty.

Run it on a schedule, so that you see a change soon.

**After you remove a person from the group, run the apply again.** GitLab can remove their roles in the projects too: the API
does it by default, and the web form does it when you select "Also remove direct user membership from subgroups and projects".

GitLab Free cannot change the levels of a branch rule, so the provider deletes the rule and makes it again. A second rule,
`mai*`, lets nobody in and stays. So `main` is closed in between. Do not remove this rule.

## Remove the module

Each repo outlives the module. `tofu destroy` archives it, with its issues and merge requests, and closes the audit issue.
It deletes the control projects and `task-pipelines`, the bots, the tokens, the runners and the members that the module knows.

`tofu destroy` ends with `left behind forgotten instances` and exit code 1, because the first files stay on `main`. This
is not an error. To get exit code 0, add `-suppress-forget-errors`.

To keep a repo in use:

1. Run `tofu state rm 'module.tasks.module.repo["demo"].module.project["repository"].gitlab_project.this'`.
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

> **Warning:** do not destroy a control project and make it again in the same group. GitLab 19 gives no ID token to a project
> whose path belonged to a deleted project. The jobs then fail with `id_token_burned_project_path`. Use another group, or
> let an administrator turn off the setting `block_jwt_for_reclaimed_paths`.

## Test

`make test-integration-gitlab` starts a GitLab CE in Docker and tests the module against it. It needs Docker, tofu, curl,
jq and about 4 GB of memory, and takes 5 to 12 minutes.
