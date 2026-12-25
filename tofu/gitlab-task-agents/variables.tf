variable "group" {
  description = "The full path of the GitLab group that holds the three projects. It must exist."
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$", var.group))
    error_message = "The group must be a full path, such as team or platform/team."
  }
}

variable "repository" {
  description = "The name of the repo that the agents work on. Import a repo that exists, see the README."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9_-]*$", var.repository)) && !contains(["task-control", "task-pipelines"], var.repository)
    error_message = "The repository must be a name of lowercase letters, digits, - and _, and not the name of another project of this module."
  }
}

variable "repository_files" {
  description = "The first files of a new repo, in one commit: path to content. Later changes belong to the people of the repo. Leave it empty for a repo that exists."
  type        = map(string)
  default     = {}
}

variable "repository_pipeline" {
  description = "The CI file of the repo. It is stored in task-pipelines, where the bot and the developers cannot change it."
  type        = string
}

variable "control_pipeline" {
  description = "The CI file of task-control. It includes task.gitlab-ci.yml of task-pipelines. It can use the outputs control_project_id and audit_issue of this module."
  type        = string
}

variable "maintainers" {
  description = "The user names that can merge into main of the repo. Leave out a person who has the role from the group."
  type        = set(string)
  validation {
    condition     = !contains([for name in var.maintainers : lower(name)], lower(var.bot.username))
    error_message = "The bot cannot be a Maintainer: its tokens are in job pods."
  }
}

variable "developers" {
  description = "The user names that start and publish tasks."
  type        = set(string)
  default     = []
  validation {
    condition     = !contains([for name in var.developers : lower(name)], lower(var.bot.username))
    error_message = "The bot has its own role. Do not list it."
  }
}

variable "bot" {
  description = "The user that pushes, cleans up and owns the schedule. With create = true the module makes a service account and its tokens, which needs an administrator. With create = false the user exists, and you make its tokens."
  type = object({
    username = optional(string, "task-bot")
    create   = optional(bool, true)
  })
  default = {}
}

variable "clean_up_cron" {
  description = "When the clean-up runs, in UTC."
  type        = string
  default     = "17 * * * *"
}

variable "token_rotation" {
  description = "The life of a token in days, and how many days before its end an apply replaces it."
  type = object({
    expiration_days    = optional(number, 364)
    rotate_before_days = optional(number, 30)
  })
  default = {}
  validation {
    condition     = var.token_rotation.expiration_days <= 364 && var.token_rotation.rotate_before_days >= 1 && var.token_rotation.rotate_before_days < var.token_rotation.expiration_days
    error_message = "A token lives at most 364 days, and its replacement must come before its end."
  }
}
