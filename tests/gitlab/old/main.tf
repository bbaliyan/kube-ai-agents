# The consumer of main.tf with the last version of the module for one repo. run.sh applies it, and then plans main.tf on
# the same state. Remove this directory with the moved blocks of the module.
terraform {
  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "19.7.0"
    }
  }
}

variable "group" { type = string }

variable "user_ids" { type = map(number) }

variable "tokens" {
  description = "The tokens of the Owner and of the bot."
  type        = map(string)
  sensitive   = true
}

# The address of GitLab comes from the environment, see run.sh.
provider "gitlab" {
  token = var.tokens["existing-owner"]
}

provider "gitlab" {
  alias = "bot"
  token = var.tokens["existing-bot-demo"]
}

import {
  to = module.tasks.gitlab_project.this["repository"]
  id = "${var.group}/demo"
}

# A person who is a member of the repo already.
import {
  to = module.tasks.gitlab_project_membership.people["repository/${var.user_ids["existing-maintainer"]}"]
  id = "${data.gitlab_project.existing.id}:${var.user_ids["existing-maintainer"]}"
}

data "gitlab_project" "existing" {
  path_with_namespace = "${var.group}/demo"
}

module "tasks" {
  source    = "git::https://github.com/bbaliyan/kube-ai-agents.git//tofu/gitlab-task-agents?ref=63b00067164096761ae7c3ca10190a3732335e12"
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }

  group               = var.group
  repository          = "demo"
  repository_pipeline = "test:\n  script: [\"true\"]\n"
  control_pipeline    = "# ${module.tasks.control_project_id} ${module.tasks.audit_issue}\ntest:\n  script: [\"true\"]\n"
  maintainers         = { existing-maintainer = var.user_ids["existing-maintainer"] }
  developers          = { existing-developer = var.user_ids["existing-developer"] }
  group_members       = { root = { id = 1, role = "owner" }, existing-owner = { id = var.user_ids["existing-owner"], role = "owner" } }
  bot                 = { user_id = var.user_ids["existing-bot-demo"] }
}
