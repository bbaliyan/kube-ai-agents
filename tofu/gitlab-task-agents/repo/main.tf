module "project" {
  source = "../project"
  for_each = {
    repository = {
      name        = var.repository
      builds      = "enabled"
      first_files = var.first_files
      main        = { push = "no one", merge = "maintainer" }
    }
    control = {
      name        = "task-control-${var.key}"
      builds      = "private"
      first_files = { "ABOUT.md" = "Start and publish the tasks of the agents here: Build > Pipelines > New pipeline.\n" }
      # It holds nothing that a run changes. A Developer who can merge into main can run a pipeline on it.
      main = { push = "no one", merge = "developer" }
    }
  }

  namespace_id         = var.group.id
  name                 = each.value.name
  ci_config_path       = "${var.key}/${each.key}.gitlab-ci.yml@${var.group.full_path}/task-pipelines"
  builds_access_level  = each.value.builds
  merge_needs_pipeline = each.key == "repository"
  first_files          = each.value.first_files
  main                 = each.value.main
  # The people own the work in the repo, so it outlives the module.
  archive_on_destroy = each.key == "repository"
}

resource "gitlab_tag_protection" "repository" {
  project             = module.project["repository"].id
  tag                 = "*"
  create_access_level = "maintainer"
}

# The notes on this issue hold the text of each ticket. Its author can delete it, so the author must be a platform owner.
resource "gitlab_project_issue" "audit" {
  project      = module.project["repository"].id
  title        = "Audit record of the task agents"
  confidential = true
}
