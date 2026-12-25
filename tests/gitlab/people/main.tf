# The group and the people exist before the module, as with a real consumer.
terraform {
  required_providers {
    gitlab = { source = "gitlabhq/gitlab" }
  }
}

resource "gitlab_group" "this" {
  name             = "team"
  path             = "team"
  visibility_level = "private"
}

resource "gitlab_user" "this" {
  for_each = toset(["maintainer", "developer", "leaver", "stranger"])

  name                  = each.key
  username              = "test-${each.key}"
  email                 = "${each.key}@example.test"
  force_random_password = true
  skip_confirmation     = true
}

output "user_ids" {
  value = { for name, user in gitlab_user.this : name => user.id }
}
