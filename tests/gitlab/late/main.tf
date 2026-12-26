# A project of each kind while no background job of GitLab runs, so the default protection of main comes after the module.
# run.sh stops the jobs, applies this, and compares the rules before and after the jobs.
terraform {
  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "19.7.0"
    }
  }
}

variable "user_ids" { type = map(number) }

data "gitlab_group" "this" {
  full_path = "late"
}

module "project" {
  source = "../../../tofu/gitlab-task-agents/project"
  for_each = {
    repository = { first_files = { "FIRST.md" = "first\n" }, main = { push = "no one", merge = "maintainer" } }
    pipelines  = { first_files = {}, main = { push = "maintainer", merge = "maintainer" } }
  }

  namespace_id = data.gitlab_group.this.id
  name         = each.key
  first_files  = each.value.first_files
  main         = each.value.main
}

resource "gitlab_project_membership" "developer" {
  for_each = module.project

  project      = each.value.id
  user_id      = var.user_ids["team-developer"]
  access_level = "developer"
}
