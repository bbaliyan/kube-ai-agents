# The IDs of the people, which the module takes.
terraform {
  required_providers {
    gitlab = { source = "gitlabhq/gitlab" }
  }
}

data "gitlab_user" "this" {
  for_each = toset(["root", "team-maintainer", "team-developer", "team-leaver", "team-stranger", "team-manager", "team-accepted"])
  username = each.key
}

output "ids" {
  value = { for name, user in data.gitlab_user.this : name => tonumber(user.id) }
}
