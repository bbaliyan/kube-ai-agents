# The administrator of main.tf with the last version of the module for one repo. run.sh applies it, and then plans main.tf on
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

# The address of GitLab and the token of the administrator come from the environment, see run.sh.
provider "gitlab" {}

provider "gitlab" {
  alias            = "bot"
  headers          = { Sudo = "${var.group}-bot-demo" }
  early_auth_check = false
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
  bot                 = { username = "${var.group}-bot-demo" }
  repository_files    = { "FIRST.md" = "first\n" }
}
