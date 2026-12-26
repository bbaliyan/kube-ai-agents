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
  # `tofu test` uses the group team, main.tf the next two, and late/main.tf the last one.
  for_each = toset(["team", "existing", "kept", "late"])

  name             = each.key
  path             = each.key
  visibility_level = "private"

  # Here GitLab does not protect main. The provider waits for that protection when it makes the repos below, and in
  # old/main.tf, and on a busy machine it can wait for ever.
  dynamic "default_branch_protection_defaults" {
    for_each = contains(["existing", "kept"], each.key) ? [true] : []
    content {
      allowed_to_push  = ["developer"]
      allowed_to_merge = ["developer"]
      allow_force_push = true
    }
  }
}

resource "gitlab_user" "this" {
  for_each = toset(["team-maintainer", "team-developer", "team-leaver", "team-stranger", "team-manager", "team-accepted", "existing-maintainer", "existing-developer", "supplied-bot-demo", "supplied-bot-shop", "existing-owner"])

  name                  = each.key
  username              = each.key
  email                 = "${each.key}@example.test"
  force_random_password = true
  skip_confirmation     = true
}

# A repo in use: with settings that the module does not name, a commit and an issue.
resource "gitlab_project" "existing" {
  for_each = toset(["existing", "kept"])

  name                      = "demo"
  namespace_id              = gitlab_group.this[each.key].id
  initialize_with_readme    = true
  description               = "The work of the team"
  topics                    = [each.key]
  merge_commit_template     = "merge %%{title}"
  squash_commit_template    = "squash %%{title}"
  suggestion_commit_message = "suggestion"
}

resource "gitlab_project_membership" "existing" {
  for_each = gitlab_project.existing

  project      = each.value.id
  user_id      = gitlab_user.this["existing-maintainer"].id
  access_level = "developer"
}

resource "gitlab_project_issue" "existing" {
  for_each = gitlab_project.existing

  project = each.value.id
  title   = "Work"
}

resource "gitlab_group_membership" "owner" {
  for_each = toset(["existing", "kept"])

  group_id     = gitlab_group.this[each.key].id
  user_id      = gitlab_user.this["existing-owner"].id
  access_level = "owner"
}

resource "gitlab_personal_access_token" "this" {
  for_each = toset(["existing-owner", "supplied-bot-demo", "supplied-bot-shop"])

  user_id    = gitlab_user.this[each.key].id
  name       = "test"
  scopes     = ["api"]
  expires_at = formatdate("YYYY-MM-DD", timeadd(plantimestamp(), "48h"))
}

output "tokens" {
  value     = { for name, token in gitlab_personal_access_token.this : name => token.token }
  sensitive = true
}

output "user_ids" {
  value = { for name, user in gitlab_user.this : name => user.id }
}
