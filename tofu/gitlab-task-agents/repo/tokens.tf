# Each step has a token of its own, with the rights of that step only.
resource "gitlab_project_access_token" "step" {
  for_each = { start = "api", base = "read_repository" }

  project                = module.project["repository"].id
  name                   = "task-${each.key}"
  access_level           = "reporter"
  scopes                 = [each.value]
  rotation_configuration = var.token_rotation
}

resource "gitlab_personal_access_token" "bot" {
  for_each = var.bot.user_id == null ? { push = ["api", "write_repository"], clean-up = ["api"] } : {}

  user_id                = local.bot_id
  name                   = "task-${each.key}"
  scopes                 = each.value
  rotation_configuration = var.token_rotation
}

# The report of the runners reads with these. GitLab shows the runners of a project to a Maintainer only.
resource "gitlab_project_access_token" "report" {
  for_each = module.project

  project                = each.value.id
  name                   = "task-report"
  access_level           = "maintainer"
  scopes                 = ["read_api"]
  rotation_configuration = var.token_rotation
}

# A deploy token has no rotation of its own.
resource "time_rotating" "deploy_token" {
  rotation_days = var.token_rotation.expiration_days - var.token_rotation.rotate_before_days
}

resource "gitlab_project_deploy_token" "instance" {
  project    = module.project["repository"].id
  name       = "task-agents"
  scopes     = ["read_repository"]
  expires_at = timeadd(time_rotating.deploy_token.id, "${var.token_rotation.expiration_days * 24}h")

  lifecycle {
    create_before_destroy = true
  }
}

# One runner for each step. A protected runner takes the jobs of protected branches only.
resource "gitlab_user_runner" "step" {
  for_each = merge(
    { for step in ["start", "base", "fetch", "rebuild", "push", "clean-up", "resolve", "fill"] : step => { project = "control", access_level = "ref_protected", untagged = false } },
    # Every job of the repo goes to the isolated runner, also a job without a tag.
    { build = { project = "repository", access_level = "not_protected", untagged = true } },
  )

  runner_type     = "project_type"
  project_id      = module.project[each.value.project].id
  description     = "task-${each.key}"
  tag_list        = ["task-${each.key}"]
  access_level    = each.value.access_level
  untagged        = each.value.untagged
  locked          = true
  paused          = false
  maximum_timeout = 3600
}
