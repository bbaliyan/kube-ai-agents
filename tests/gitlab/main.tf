# A consumer of the module, against the GitLab of tests/gitlab/run.sh.
terraform {
  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "19.7.0"
    }
  }
}

variable "gitlab_url" { type = string }

variable "admin_token" {
  type      = string
  sensitive = true
}

variable "developers" {
  type    = set(string)
  default = ["test-developer", "test-leaver"]
}

variable "token_rotation" {
  type    = map(number)
  default = {}
}

provider "gitlab" {
  base_url = "${var.gitlab_url}/api/v4/"
  token    = var.admin_token
}

provider "gitlab" {
  alias            = "bot"
  base_url         = "${var.gitlab_url}/api/v4/"
  token            = var.admin_token
  headers          = { Sudo = "task-bot" }
  early_auth_check = false
}

module "tasks" {
  source    = "../../tofu/gitlab-task-agents"
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }

  group               = "team"
  repository          = "demo"
  repository_files    = { ".gitlab/task-agents.yml" = "# The agents can work on this repo.\n" }
  repository_pipeline = "test:\n  script: [\"true\"]\n"
  control_pipeline    = "# ${module.tasks.control_project_id} ${module.tasks.audit_issue}\ntest:\n  script: [\"true\"]\n"
  maintainers         = ["test-maintainer"]
  developers          = var.developers
  token_rotation      = var.token_rotation
}

output "tasks" {
  value     = module.tasks
  sensitive = true
}
