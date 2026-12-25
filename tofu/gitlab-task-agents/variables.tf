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
  description = "The people who can merge into main of the repo: user name to user ID. Only the ID counts, because a user name can move to another person. Leave out a person who has the role from the group, and accept them in group_members."
  type        = map(number)
  validation {
    condition     = !contains(values(var.maintainers), coalesce(var.bot.user_id, 0))
    error_message = "The bot cannot be a Maintainer: its tokens are in job pods."
  }
}

variable "developers" {
  description = "The people who start and publish tasks: user name to user ID. Only the ID counts."
  type        = map(number)
  default     = {}
  validation {
    condition     = !contains(values(var.developers), coalesce(var.bot.user_id, 0))
    error_message = "The bot has its own role. Do not list it."
  }
}

variable "group_members" {
  description = "The people whose role comes from the group, and whom you accept in the three projects with exactly that role: user name to user ID and role. An example is the Owner of the group. The output other_members names everybody else."
  type        = map(object({ id = number, role = string }))
  default     = {}
  validation {
    condition     = alltrue([for member in values(var.group_members) : contains(["guest", "planner", "reporter", "security_manager", "developer", "maintainer", "owner"], member.role)])
    error_message = "A role is guest, planner, reporter, security_manager, developer, maintainer or owner."
  }
}

variable "bot" {
  description = "The user that pushes, cleans up and owns the schedule. Without a user_id the module makes a service account with this username and its tokens, which needs an administrator. With the user_id of a user that exists, you make its tokens."
  type = object({
    username = optional(string, "task-bot")
    user_id  = optional(number)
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
