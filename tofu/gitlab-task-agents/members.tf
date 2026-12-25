resource "gitlab_instance_service_account" "bot" {
  count    = var.bot.user_id == null ? 1 : 0
  name     = var.bot.username
  username = var.bot.username
}

locals {
  bot_id = var.bot.user_id == null ? tonumber(one(gitlab_instance_service_account.bot[*].service_account_id)) : var.bot.user_id

  maintainers = toset([for id in values(var.maintainers) : tostring(id)])
  developers  = toset([for id in values(var.developers) : tostring(id)])

  roles = {
    repository = merge({ for id in local.developers : id => "developer" }, { for id in local.maintainers : id => "maintainer" })
    control    = { for id in local.developers : id => "developer" }
    # To make a pipeline, a person must read the project of the CI file, also for a pipeline of the repo.
    pipelines = { for id in setunion(local.maintainers, local.developers) : id => "reporter" }
  }
  members = merge([for project, people in local.roles : {
    for id, role in people : "${project}/${id}" => { project = project, id = id, role = role }
  }]...)
}

resource "gitlab_project_membership" "people" {
  for_each = local.members

  project      = gitlab_project.this[each.value.project].id
  user_id      = tonumber(each.value.id)
  access_level = each.value.role
}

resource "gitlab_project_membership" "bot" {
  for_each = local.bot_roles

  project      = gitlab_project.this[each.key].id
  user_id      = local.bot_id
  access_level = each.value
}

# With the members from the group: a Maintainer there is a Maintainer here.
data "gitlab_project_membership" "this" {
  for_each   = local.projects
  project    = gitlab_project.this[each.key].id
  inherited  = true
  depends_on = [gitlab_project_membership.people, gitlab_project_membership.bot, gitlab_project_access_token.step]
}

locals {
  bot_roles = { repository = "developer", control = "developer", pipelines = "reporter" }

  expected_members = { for project, people in local.roles : project => concat(
    [for id, role in people : "${id} ${role}"],
    [for member in values(var.group_members) : "${member.id} ${member.role}"],
    ["${local.bot_id} ${local.bot_roles[project]}"],
    # GitLab makes a member for each project token.
    project == "repository" ? [for token in gitlab_project_access_token.step : "${token.user_id} reporter"] : [],
  ) }
  other_members = flatten([for project, list in data.gitlab_project_membership.this : [
    for member in list.members : "${local.projects[project].name}: ${member.username} (${member.access_level})"
    if !contains(local.expected_members[project], "${member.id} ${member.access_level}")
  ]])
}

check "no_other_member" {
  assert {
    condition     = length(local.other_members) == 0
    error_message = "Remove these members, or add them to the inputs: ${join(", ", local.other_members)}"
  }
}
