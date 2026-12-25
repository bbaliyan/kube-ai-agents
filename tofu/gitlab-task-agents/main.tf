data "gitlab_group" "this" {
  full_path = var.group
}

locals {
  # Only the runners of this module take a job, and no run can replace a variable of the CI file. A job cannot push with
  # its token, GitLab keeps no artifact longer than its expiry, and nobody forks a project.
  projects = {
    repository = {
      name                                  = var.repository
      ci_config_path                        = "repository.gitlab-ci.yml@${data.gitlab_group.this.full_path}/task-pipelines"
      builds_access_level                   = "enabled"
      only_allow_merge_if_pipeline_succeeds = true
    }
    control = {
      name                                  = "task-control"
      ci_config_path                        = "control.gitlab-ci.yml@${data.gitlab_group.this.full_path}/task-pipelines"
      builds_access_level                   = "private"
      only_allow_merge_if_pipeline_succeeds = false
    }
    pipelines = {
      name                                  = "task-pipelines"
      ci_config_path                        = ""
      builds_access_level                   = "enabled"
      only_allow_merge_if_pipeline_succeeds = false
    }
  }
}

resource "gitlab_project" "this" {
  for_each = local.projects

  name                   = each.value.name
  path                   = each.value.name
  namespace_id           = data.gitlab_group.this.id
  visibility_level       = "private"
  default_branch         = "main"
  initialize_with_readme = true

  ci_config_path                              = each.value.ci_config_path
  builds_access_level                         = each.value.builds_access_level
  only_allow_merge_if_pipeline_succeeds       = each.value.only_allow_merge_if_pipeline_succeeds
  allow_merge_on_skipped_pipeline             = false
  shared_runners_enabled                      = false
  group_runners_enabled                       = false
  auto_devops_enabled                         = false
  public_jobs                                 = false
  keep_latest_artifact                        = false
  ci_push_repository_for_job_token_allowed    = false
  ci_pipeline_variables_minimum_override_role = "no_one_allowed"
  forking_access_level                        = "disabled"

  # The people own the work in the repo, so it outlives the module.
  archive_on_destroy = each.key == "repository"

  lifecycle {
    ignore_changes = [
      # It has a meaning only when GitLab makes the project.
      initialize_with_readme,
      # The provider clears these in a repo that exists, because the module does not set them.
      description, issues_template, merge_requests_template, merge_commit_template, squash_commit_template,
      suggestion_commit_message, issue_branch_template, mr_default_title_template, resolve_outdated_diff_discussions,
      external_authorization_classification_label,
    ]
  }
}

# No job token of another project or group reaches these projects.
resource "gitlab_project_job_token_scopes" "this" {
  for_each = local.projects

  project            = gitlab_project.this[each.key].id
  enabled            = true
  target_project_ids = []
  target_group_ids   = []
}

# The first commit of a project, before nobody can push. GitLab reports success when the commit of its own README fails,
# and a project without main runs no pipeline, so the control project gets a file from here.
resource "gitlab_repository_files" "first" {
  for_each = merge(
    { control = { "ABOUT.md" = "Start and publish the tasks of the agents here: Build > Pipelines > New pipeline.\n" } },
    length(var.repository_files) > 0 ? { repository = var.repository_files } : {},
  )

  project        = gitlab_project.this[each.key].id
  branch         = "main"
  commit_message = "chore: add the first files"
  file           = [for path, content in each.value : { file_path = path, content = content, encoding = "text" }]

  lifecycle {
    ignore_changes = all
    # The people changed these files since then.
    destroy = false
  }
}

resource "gitlab_repository_files" "pipelines" {
  project        = gitlab_project.this["pipelines"].id
  branch         = "main"
  commit_message = "chore: set the CI files"
  file = [for path, content in {
    "control.gitlab-ci.yml"    = var.control_pipeline
    "repository.gitlab-ci.yml" = var.repository_pipeline
    "task.gitlab-ci.yml"       = file("${path.module}/../../pipelines/task.gitlab-ci.yml")
  } : { file_path = path, content = content, encoding = "text" }]

  # Nobody can push while the provider makes the rule of main.
  depends_on = [gitlab_branch_protection.main]
}

# The notes on this issue hold the text of each ticket. Its author can delete it, so the author must be a platform owner.
resource "gitlab_project_issue" "audit" {
  project      = gitlab_project.this["repository"].id
  title        = "Audit record of the task agents"
  confidential = true
}

resource "gitlab_pipeline_schedule" "clean_up" {
  provider = gitlab.bot

  project       = gitlab_project.this["control"].id
  description   = "task clean-up"
  ref           = "refs/heads/main"
  cron          = var.clean_up_cron
  cron_timezone = "UTC"
  active        = true

  # The bot must be a member, and must be able to run a pipeline on main.
  depends_on = [gitlab_project_membership.bot, gitlab_branch_protection.main]

  lifecycle {
    postcondition {
      condition     = self.owner == local.bot_id
      error_message = "The schedule does not belong to the bot. The provider gitlab.bot must act as the bot."
    }
  }
}
