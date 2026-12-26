data "gitlab_group" "this" {
  full_path = var.group

  # The rules of the input repos. A validation of a variable cannot use a local value that comes from it.
  lifecycle {
    precondition {
      condition     = alltrue([for name in local.project_names : can(regex("^[a-z0-9][a-z0-9_-]*$", name))])
      error_message = "The name of a project has lowercase letters, digits, - and _ only."
    }
    precondition {
      condition     = length(distinct(local.project_names)) == length(local.project_names)
      error_message = "Two projects have the same name. The names of the repos, of the control projects and task-pipelines must all differ."
    }
    precondition {
      condition     = length(distinct(values(local.bot_names))) == length(var.repos) && length(distinct(local.bot_ids)) == length(local.bot_ids)
      error_message = "Each repo needs a bot of its own, because the tokens of a bot reach all of its repos."
    }
    # The ID of a bot that the module makes is not here. The module repo compares it.
    precondition {
      condition     = length(setintersection(local.accepted_ids, [for id in local.bot_ids : tostring(id)])) == 0
      error_message = "A bot cannot be a maintainer, a developer or a group member. It has its own role, and its tokens are in job pods."
    }
  }
}

# The CI files of all repos.
module "pipelines" {
  source = "./project"

  namespace_id = data.gitlab_group.this.id
  name         = "task-pipelines"
  main         = { push = "maintainer", merge = "maintainer" }
}

module "repo" {
  source   = "./repo"
  for_each = var.repos

  key                  = each.key
  group                = { id = data.gitlab_group.this.id, full_path = data.gitlab_group.this.full_path }
  pipelines_project_id = module.pipelines.id
  repository           = each.value.repository
  control_project      = local.control_projects[each.key]
  first_files          = each.value.first_files
  maintainers          = each.value.maintainers
  developers           = each.value.developers
  bot                  = { username = local.bot_names[each.key], user_id = each.value.bot.user_id }
  token_rotation       = var.token_rotation
  # A bot that the module makes is none of these, in any repo.
  other_user_ids = setunion(local.accepted_ids, [for id in local.bot_ids : tostring(id)])
}

locals {
  control_projects = { for key, repo in var.repos : key => coalesce(repo.control_project, "task-control-${key}") }
  project_names    = concat(["task-pipelines"], [for repo in values(var.repos) : repo.repository], values(local.control_projects))
  bot_names        = { for key, repo in var.repos : key => coalesce(repo.bot.username, "task-bot-${key}") }
  bot_ids          = [for repo in values(var.repos) : repo.bot.user_id if repo.bot.user_id != null]

  people = toset(flatten([for repo in values(var.repos) : [
    for id in concat(values(repo.maintainers), values(repo.developers)) : tostring(id)
  ]]))
  accepted_ids = setunion(local.people, [for member in values(var.group_members) : tostring(member.id)])
}

# To make a pipeline, a person must read the project of the CI file, also for a pipeline of the repo.
resource "gitlab_project_membership" "readers" {
  for_each = local.people

  project      = module.pipelines.id
  user_id      = tonumber(each.key)
  access_level = "reporter"
}

resource "gitlab_repository_files" "pipelines" {
  project        = module.pipelines.id
  branch         = "main"
  commit_message = "chore: set the CI files"
  file = [for path, content in merge(
    { "task.gitlab-ci.yml" = file("${path.module}/../../pipelines/task.gitlab-ci.yml") },
    { for key in keys(var.repos) : "${key}/control.gitlab-ci.yml" => var.ci_files[key].control },
    { for key in keys(var.repos) : "${key}/repository.gitlab-ci.yml" => var.ci_files[key].repository },
  ) : { file_path = path, content = content, encoding = "text" }]

  # Nobody can push while the provider makes the rule of main.
  depends_on = [module.pipelines]
}
