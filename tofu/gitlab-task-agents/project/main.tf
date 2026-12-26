# Only the runners of this module take a job, and no run can replace a variable of the CI file. A job cannot push with
# its token, GitLab keeps no artifact longer than its expiry, and nobody forks a project.
resource "gitlab_project" "this" {
  name                   = var.name
  path                   = var.name
  namespace_id           = var.namespace_id
  visibility_level       = "private"
  default_branch         = "main"
  initialize_with_readme = true

  ci_config_path                              = var.ci_config_path
  builds_access_level                         = var.builds_access_level
  only_allow_merge_if_pipeline_succeeds       = var.merge_needs_pipeline
  allow_merge_on_skipped_pipeline             = false
  shared_runners_enabled                      = false
  group_runners_enabled                       = false
  auto_devops_enabled                         = false
  public_jobs                                 = false
  keep_latest_artifact                        = false
  ci_push_repository_for_job_token_allowed    = false
  ci_pipeline_variables_minimum_override_role = "no_one_allowed"
  forking_access_level                        = "disabled"

  archive_on_destroy = var.archive_on_destroy

  # GitLab protects main in a job of its own, which can come late or never. The rules below do not need it: when one of
  # them exists, the job adds nothing, and the rule of main replaces the one of an early job.
  skip_wait_for_default_branch_protection = true

  lifecycle {
    ignore_changes = [
      # These have a meaning only when GitLab makes the project.
      initialize_with_readme, skip_wait_for_default_branch_protection,
      # The provider clears these in a repo that exists, because the module does not set them.
      description, issues_template, merge_requests_template, merge_commit_template, squash_commit_template,
      suggestion_commit_message, issue_branch_template, mr_default_title_template, resolve_outdated_diff_discussions,
      external_authorization_classification_label,
    ]
  }
}

# No job token of another project or group reaches this project.
resource "gitlab_project_job_token_scopes" "this" {
  project            = gitlab_project.this.id
  enabled            = true
  target_project_ids = []
  target_group_ids   = []
}

# The first commit, before nobody can push. GitLab reports success when the commit of its own README fails, and a project
# without main runs no pipeline.
resource "gitlab_repository_files" "first" {
  count = length(var.first_files) > 0 ? 1 : 0

  project        = gitlab_project.this.id
  branch         = "main"
  commit_message = "chore: add the first files"
  file           = [for path, content in var.first_files : { file_path = path, content = content, encoding = "text" }]

  lifecycle {
    ignore_changes = all
    # The people changed these files since then.
    destroy = false
  }
}

# The free edition cannot change the levels of a rule, so the provider deletes the rule and makes it again. This second
# rule holds main in between, or when an apply stops there. A branch gets the loosest of its rules, and this one lets
# nobody in, so it changes nothing while the rule of main exists.
resource "gitlab_branch_protection" "cover" {
  project            = gitlab_project.this.id
  branch             = "mai*"
  push_access_level  = "no one"
  merge_access_level = "no one"
  allow_force_push   = false

  # It also refuses the first files.
  depends_on = [gitlab_repository_files.first]
}

resource "gitlab_branch_protection" "main" {
  project            = gitlab_project.this.id
  branch             = "main"
  push_access_level  = var.main.push
  merge_access_level = var.main.merge
  allow_force_push   = false

  depends_on = [gitlab_branch_protection.cover]
}

output "id" {
  value = gitlab_project.this.id
  # So no person, bot or token gets into the project before main is closed.
  depends_on = [gitlab_branch_protection.main]
}
