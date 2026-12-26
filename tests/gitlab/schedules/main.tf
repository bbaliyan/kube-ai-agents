# The clean-up schedules as the README of the module makes them. It is a root module of its own, because a test file
# cannot make one provider for each bot.
terraform {
  required_providers {
    gitlab = { source = "gitlabhq/gitlab" }
  }
}

variable "bots" { type = map(string) }

variable "repos" { type = map(object({ control_project_id = string, bot_user_id = number })) }

provider "gitlab" {
  alias    = "bot"
  for_each = var.bots
  headers  = { Sudo = each.value }
}

module "clean_up" {
  source    = "../../../tofu/gitlab-task-agents/clean-up"
  for_each  = var.repos
  providers = { gitlab = gitlab.bot[each.key] }
  repo      = each.value
}
