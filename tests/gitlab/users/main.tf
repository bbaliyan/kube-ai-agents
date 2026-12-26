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

output "repos" {
  description = "The input repos of the module. The first one has the names of a consumer that had one repo."
  value = {
    demo = {
      repository      = "demo"
      control_project = "task-control"
      bot             = { username = "task-bot" }
      first_files     = { ".gitlab/task-agents.yml" = "# The agents can work on this repo.\n" }
      maintainers     = { team-maintainer = tonumber(data.gitlab_user.this["team-maintainer"].id) }
      developers      = { for name in ["team-developer", "team-leaver"] : name => tonumber(data.gitlab_user.this[name].id) }
    }
    # Its people also have the first repo.
    shop = {
      repository  = "shop"
      maintainers = { team-maintainer = tonumber(data.gitlab_user.this["team-maintainer"].id) }
      developers  = { team-developer = tonumber(data.gitlab_user.this["team-developer"].id) }
    }
    api = {
      repository  = "api"
      maintainers = { team-maintainer = tonumber(data.gitlab_user.this["team-maintainer"].id) }
    }
  }
}
