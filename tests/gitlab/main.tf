# A consumer whose first repo exists. It is an administrator, and the module makes the bots, or it is an Owner of the
# group who supplies them. run.sh applies it, and asserts what `tofu test` cannot: the move from the version for one repo,
# an empty second plan, a bot in the wrong place, a repo that leaves, and what is left after the destroy.
terraform {
  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "19.7.0"
    }
  }
}

variable "group" { type = string }

variable "gitlab_url" { type = string }

variable "user_ids" { type = map(number) }

variable "tokens" {
  description = "The tokens of the Owner and of the bots."
  type        = map(string)
  sensitive   = true
}

variable "repos" {
  description = "The keys of the repos that the consumer has now."
  type        = set(string)
  default     = ["demo", "shop"]
}

variable "administrator" {
  description = "Whether the consumer is an administrator."
  type        = bool
  default     = false
}

variable "shop_developers" {
  type    = map(number)
  default = {}
}

# The address of GitLab and the token of the administrator come from the environment, see run.sh.
provider "gitlab" {
  token = var.administrator ? null : var.tokens["existing-owner"]
}

provider "gitlab" {
  alias    = "bot"
  for_each = toset(["demo", "shop"])
  token    = var.administrator ? null : var.tokens["supplied-bot-${each.key}"]
  headers  = var.administrator ? { Sudo = "${var.group}-bot-${each.key}" } : null
  # The bot does not exist before the first apply.
  early_auth_check = !var.administrator
}

import {
  to = module.tasks.module.repo["demo"].module.project["repository"].gitlab_project.this
  id = "${var.group}/demo"
}

# A person who is a member of the repo already.
import {
  to = module.tasks.module.repo["demo"].gitlab_project_membership.people["repository/${var.user_ids["existing-maintainer"]}"]
  id = "${data.gitlab_project.existing.id}:${var.user_ids["existing-maintainer"]}"
}

data "gitlab_project" "existing" {
  path_with_namespace = "${var.group}/demo"
}

# From old/main.tf. run.sh adds a block for each person, because their addresses hold an ID.
moved {
  from = module.tasks.module.single
  to   = module.tasks.module.repo["demo"]
}

moved {
  from = module.tasks.gitlab_pipeline_schedule.clean_up
  to   = module.clean_up["demo"].gitlab_pipeline_schedule.this
}

module "tasks" {
  source = "../../tofu/gitlab-task-agents"

  gitlab_url    = var.gitlab_url
  group         = var.group
  group_members = { root = { id = 1, role = "owner" }, existing-owner = { id = var.user_ids["existing-owner"], role = "owner" } }
  repos = { for key, repo in {
    demo = {
      repository      = "demo"
      control_project = "task-control"
      maintainers     = { existing-maintainer = var.user_ids["existing-maintainer"] }
      developers      = { existing-developer = var.user_ids["existing-developer"] }
      bot             = var.administrator ? { username = "${var.group}-bot-demo" } : { user_id = var.user_ids["supplied-bot-demo"] }
      first_files     = { "FIRST.md" = "first\n" }
    }
    shop = {
      repository = "shop"
      # The same person as in the first repo, so both need this person in task-pipelines.
      maintainers = { existing-maintainer = var.user_ids["existing-maintainer"] }
      developers  = var.shop_developers
      bot         = var.administrator ? { username = "${var.group}-bot-shop" } : { user_id = var.user_ids["supplied-bot-shop"] }
    }
  } : key => repo if contains(var.repos, key) }
  ci_files = { for key in var.repos : key => {
    repository = "test:\n  script: [\"true\"]\n"
    control    = "# ${module.tasks.repos[key].control_project_id} ${module.tasks.repos[key].audit_issue}\ntest:\n  script: [\"true\"]\n"
  } }
}

module "clean_up" {
  source    = "../../tofu/gitlab-task-agents/clean-up"
  for_each  = module.tasks.repos
  providers = { gitlab = gitlab.bot[each.key] }
  repo      = each.value
}

output "reports" {
  value = concat(module.tasks.other_members, module.tasks.other_rules, module.tasks.other_runners)
}
