# A consumer whose repo and bot exist. run.sh applies it and wants an empty second plan, which `tofu test` cannot assert.
terraform {
  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "19.7.0"
    }
  }
}

# The address and the token of GitLab come from the environment, see run.sh.
provider "gitlab" {}

provider "gitlab" {
  alias   = "bot"
  headers = { Sudo = "existing-bot" }
}

import {
  to = module.tasks.gitlab_project.this["repository"]
  id = "existing/demo"
}

module "tasks" {
  source    = "../../tofu/gitlab-task-agents"
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }

  group               = "existing"
  repository          = "demo"
  repository_pipeline = "test:\n  script: [\"true\"]\n"
  control_pipeline    = "# ${module.tasks.control_project_id} ${module.tasks.audit_issue}\ntest:\n  script: [\"true\"]\n"
  maintainers         = ["existing-maintainer"]
  developers          = ["existing-developer"]
  bot                 = { username = "existing-bot", create = false }
}
