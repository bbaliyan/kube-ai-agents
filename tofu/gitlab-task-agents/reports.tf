# The provider sees only what it made, so what a person added is only reported. Each report also names what the inputs do
# not know.
locals {
  projects = merge(
    { pipelines = {
      id   = module.pipelines.id
      name = "task-pipelines"
      members = concat(
        [for id in local.people : "${id} reporter"],
        [for repo in values(module.repo) : "${repo.bot_user_id} reporter"],
      )
    } },
    { for item in flatten([for key in keys(var.repos) : [
      for project in ["repository", "control"] : { key = key, project = project }
    ]]) : "${item.key}/${item.project}" => module.repo[item.key].projects[item.project] },
  )
}

# With the members from the group: a Maintainer there is a Maintainer here.
data "gitlab_project_membership" "this" {
  for_each   = local.projects
  project    = each.value.id
  inherited  = true
  depends_on = [module.repo, gitlab_project_membership.readers]
}

data "gitlab_project_protected_branches" "this" {
  for_each   = local.projects
  project_id = each.value.id
  depends_on = [module.repo, module.pipelines]
}

# The provider cannot read the projects of a runner, and the REST API shows a Maintainer only the projects that they are
# in. The count of GraphQL has all of them. There is no depends_on here: this reads before the apply locks a runner again.
data "http" "runners" {
  for_each = { for key, project in local.projects : key => project if key != "pipelines" }

  url             = "${trimsuffix(var.gitlab_url, "/")}/api/graphql"
  method          = "POST"
  request_headers = { Content-Type = "application/json", PRIVATE-TOKEN = module.repo[split("/", each.key)[0]].report_tokens[split("/", each.key)[1]] }
  request_body = jsonencode({
    query     = "query($path: ID!) { project(fullPath: $path) { runners { nodes { id locked projectCount } } } }"
    variables = { path = "${data.gitlab_group.this.full_path}/${each.value.name}" }
  })
  retry { attempts = 2 }
}

locals {
  accepted = [for member in values(var.group_members) : "${member.id} ${member.role}"]
  other_members = flatten([for key, list in data.gitlab_project_membership.this : [
    for member in list.members : "${local.projects[key].name}: ${member.username} (${member.access_level})"
    if !contains(concat(local.projects[key].members, local.accepted), "${member.id} ${member.access_level}")
  ]])

  other_rules = flatten([for key, list in data.gitlab_project_protected_branches.this : [
    for rule in list.protected_branches : "${local.projects[key].name}: ${rule.name}"
    if !contains(["main", "mai*"], rule.name) && can(regex("^${replace(replace(rule.name, ".", "\\."), "*", ".*")}$", "main"))
  ]])

  runners = { for key, answer in data.http.runners : key => try([
    for runner in jsondecode(answer.response_body).data.project.runners.nodes : {
      id = element(split("/", runner.id), -1), locked = runner.locked, projects = runner.projectCount
    }
  ], null) }
  other_runners = flatten([for key, list in local.runners : list == null ? ["${local.projects[key].name}: GitLab did not list the runners"] : [
    for runner in list : [for problem, found in {
      "is not of this module"  = !contains(local.projects[key].runners, runner.id)
      "is not locked"          = runner.locked != true
      "is in several projects" = runner.projects != 1
    } : "${local.projects[key].name}: runner ${runner.id} ${problem}" if found]
  ]])
}

check "no_other_member" {
  assert {
    condition     = length(local.other_members) == 0
    error_message = "Remove these members, or add them to the inputs: ${join(", ", local.other_members)}"
  }
}

check "main_has_no_other_rule" {
  assert {
    condition     = length(local.other_rules) == 0
    error_message = "Remove these rules. They also match main, and the loosest rule wins: ${join(", ", local.other_rules)}"
  }
}

check "no_other_runner" {
  assert {
    condition     = length(local.other_runners) == 0
    error_message = "Another project or another runner can take jobs. Remove the runner from the project that it does not belong to: ${join(", ", local.other_runners)}"
  }
}
