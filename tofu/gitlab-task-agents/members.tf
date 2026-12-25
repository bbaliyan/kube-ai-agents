data "gitlab_user" "people" {
  for_each = setunion(var.maintainers, var.developers)
  username = each.value
}

data "gitlab_user" "bot" {
  count    = var.bot.create ? 0 : 1
  username = var.bot.username
}

resource "gitlab_instance_service_account" "bot" {
  count    = var.bot.create ? 1 : 0
  name     = var.bot.username
  username = var.bot.username
}

locals {
  bot_id = var.bot.create ? one(gitlab_instance_service_account.bot[*].service_account_id) : one(data.gitlab_user.bot[*].id)

  members = merge(
    { for name in var.maintainers : "repository/${name}" => { project = "repository", user = name, role = "maintainer" } },
    { for name in setsubtract(var.developers, var.maintainers) : "repository/${name}" => { project = "repository", user = name, role = "developer" } },
    { for name in var.developers : "control/${name}" => { project = "control", user = name, role = "developer" } },
    # To make a pipeline, a person must read the project of the CI file.
    { for name in var.developers : "pipelines/${name}" => { project = "pipelines", user = name, role = "reporter" } },
  )
}

resource "gitlab_project_membership" "people" {
  for_each = local.members

  project      = gitlab_project.this[each.value.project].id
  user_id      = data.gitlab_user.people[each.value.user].id
  access_level = each.value.role
}

resource "gitlab_project_membership" "bot" {
  for_each = { repository = "developer", control = "developer", pipelines = "reporter" }

  project      = gitlab_project.this[each.key].id
  user_id      = local.bot_id
  access_level = each.value
}

data "gitlab_project_membership" "this" {
  for_each   = local.projects
  project    = gitlab_project.this[each.key].id
  depends_on = [gitlab_project_membership.people, gitlab_project_membership.bot, gitlab_project_access_token.step]
}

locals {
  # GitLab makes a member for each project token.
  wanted_member_ids = {
    for key in keys(local.projects) : key => concat(
      [for member in local.members : tonumber(data.gitlab_user.people[member.user].id) if member.project == key],
      [tonumber(local.bot_id)],
      key == "repository" ? [for token in gitlab_project_access_token.step : token.user_id] : [],
    )
  }
  other_members = flatten([for key, list in data.gitlab_project_membership.this : [
    for member in list.members : "${local.projects[key].name}: ${member.username}"
    if !contains(local.wanted_member_ids[key], member.id)
  ]])
}

check "no_other_member" {
  assert {
    condition     = length(local.other_members) == 0
    error_message = "Remove these members, or add them to the inputs: ${join(", ", local.other_members)}"
  }
}
