resource "gitlab_instance_service_account" "bot" {
  count    = var.bot.user_id == null ? 1 : 0
  name     = var.bot.username
  username = var.bot.username

  lifecycle {
    # After the first apply the ID is known, so this stops the plan, before any repo gets a member.
    postcondition {
      condition     = !contains(var.other_user_ids, tostring(self.service_account_id))
      error_message = "The bot ${self.username} cannot be a maintainer, a developer, a group member or the bot of another repo. Take the ID ${self.service_account_id} out of the inputs."
    }
  }
}

locals {
  bot_id = var.bot.user_id == null ? tonumber(one(gitlab_instance_service_account.bot[*].service_account_id)) : var.bot.user_id

  maintainers = toset([for id in values(var.maintainers) : tostring(id)])
  developers  = toset([for id in values(var.developers) : tostring(id)])

  # The calling module lets the people read the project of the CI files, because they are in several repos.
  roles = {
    repository = merge({ for id in local.developers : id => "developer" }, { for id in local.maintainers : id => "maintainer" })
    control    = { for id in local.developers : id => "developer" }
  }
  members = merge([for project, people in local.roles : {
    for id, role in people : "${project}/${id}" => { project = project, id = id, role = role }
  }]...)

  bot_roles = { repository = "developer", control = "developer", pipelines = "reporter" }
}

resource "gitlab_project_membership" "people" {
  for_each = local.members

  project      = module.project[each.value.project].id
  user_id      = tonumber(each.value.id)
  access_level = each.value.role
}

resource "gitlab_project_membership" "bot" {
  for_each = local.bot_roles

  project      = each.key == "pipelines" ? var.pipelines_project_id : module.project[each.key].id
  user_id      = local.bot_id
  access_level = each.value
}
