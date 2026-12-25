# What a consumer has before the module: the groups, the people and one repo. The first apply of run.sh makes it, and it
# goes with the container, because GitLab needs a minute or more to delete a user.
terraform {
  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "19.7.0"
    }
  }
}

resource "gitlab_group" "this" {
  # `tofu test` uses the group team, and main.tf the group existing.
  for_each = toset(["team", "existing"])

  name             = each.key
  path             = each.key
  visibility_level = "private"
}

resource "gitlab_user" "this" {
  for_each = toset(["team-maintainer", "team-developer", "team-leaver", "team-stranger", "existing-maintainer", "existing-developer", "existing-bot"])

  name                  = each.key
  username              = each.key
  email                 = "${each.key}@example.test"
  force_random_password = true
  skip_confirmation     = true
}

resource "gitlab_project" "existing" {
  name                   = "demo"
  namespace_id           = gitlab_group.this["existing"].id
  initialize_with_readme = true
}
