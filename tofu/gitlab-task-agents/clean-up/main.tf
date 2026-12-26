# The schedule belongs to the user who makes it, so the provider of this module must act as the bot. OpenTofu cannot
# hand a module one provider for each repo, so the caller calls this module once for each repo.
terraform {
  required_providers {
    gitlab = { source = "gitlabhq/gitlab" }
  }
}

variable "repo" {
  description = "The entry of the repo in the output repos of gitlab-task-agents."
  type        = object({ control_project_id = string, bot_user_id = number })
}

variable "cron" {
  description = "When the clean-up runs, in UTC."
  type        = string
  default     = "17 * * * *"
}

resource "gitlab_pipeline_schedule" "this" {
  project       = var.repo.control_project_id
  description   = "task clean-up"
  ref           = "refs/heads/main"
  cron          = var.cron
  cron_timezone = "UTC"
  active        = true

  lifecycle {
    postcondition {
      condition     = self.owner == var.repo.bot_user_id
      error_message = "The schedule does not belong to the bot. The provider must act as the bot of this repo."
    }
  }
}
