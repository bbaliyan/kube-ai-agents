# The free edition cannot change the levels of a rule, so the provider deletes the rule and makes it again. This second
# rule holds main in between, or when an apply stops there. A branch gets the loosest of its rules, and this one lets
# nobody in, so it changes nothing while the rule of main exists.
resource "gitlab_branch_protection" "cover" {
  for_each = local.projects

  project            = gitlab_project.this[each.key].id
  branch             = "mai*"
  push_access_level  = "no one"
  merge_access_level = "no one"
  allow_force_push   = false
}

resource "gitlab_branch_protection" "main" {
  for_each = {
    repository = { push = "no one", merge = "maintainer" }
    # It holds nothing that a run changes. A Developer who can merge into main can run a pipeline on it.
    control   = { push = "no one", merge = "developer" }
    pipelines = { push = "maintainer", merge = "maintainer" }
  }

  project            = gitlab_project.this[each.key].id
  branch             = "main"
  push_access_level  = each.value.push
  merge_access_level = each.value.merge
  allow_force_push   = false

  depends_on = [gitlab_branch_protection.cover, gitlab_repository_files.repository]
}

resource "gitlab_tag_protection" "repository" {
  project             = gitlab_project.this["repository"].id
  tag                 = "*"
  create_access_level = "maintainer"
}

# The provider sees the rules that it made and no others, so a rule or a member that a person added is only reported.
data "gitlab_project_protected_branches" "this" {
  for_each   = local.projects
  project_id = gitlab_project.this[each.key].id
  depends_on = [gitlab_branch_protection.cover, gitlab_branch_protection.main]
}

locals {
  other_rules = flatten([for key, list in data.gitlab_project_protected_branches.this : [
    for rule in list.protected_branches : "${local.projects[key].name}: ${rule.name}"
    if !contains(["main", "mai*"], rule.name) && can(regex("^${replace(replace(rule.name, ".", "\\."), "*", ".*")}$", "main"))
  ]])
}

check "main_has_no_other_rule" {
  assert {
    condition     = length(local.other_rules) == 0
    error_message = "Remove these rules. They also match main, and the loosest rule wins: ${join(", ", local.other_rules)}"
  }
}
