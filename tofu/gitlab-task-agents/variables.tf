variable "gitlab_url" {
  description = "The address of GitLab, the same as in the provider but without /api/v4. The report of the runners reads from it."
  type        = string
  validation {
    condition     = can(regex("^https?://[A-Za-z0-9.:/_-]+$", var.gitlab_url)) && !strcontains(var.gitlab_url, "/api/")
    error_message = "The address must be a URL without /api/v4, such as https://gitlab.example.test."
  }
}

variable "group" {
  description = "The full path of the GitLab group that holds all projects. It must exist."
  type        = string
  validation {
    condition     = can(regex("^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$", var.group))
    error_message = "The group must be a full path, such as team or platform/team."
  }
}

variable "repos" {
  description = <<-D
    The repos that the agents work on. The key is the key of the instance in the cluster.
    - repository: the name of the repo. Import a repo that exists, see the README.
    - maintainers: the people who can merge into main of the repo: user name to user ID. Only the ID counts, because a user name can move to another person. Leave out a person who has the role from the group, and accept them in group_members.
    - developers: the people who start and publish tasks: user name to user ID.
    - first_files: the first files of a new repo, in one commit: path to content. Later changes belong to the people of the repo. Leave it out for a repo that exists.
    - control_project: the name of the control project. The default is task-control-<key>.
    - bot: the user that pushes, cleans up and owns the schedule. Without a user_id the module makes a service account with this username (the default is task-bot-<key>) and its tokens, which needs an administrator. With the user_id of a user that exists, you make its tokens.
  D
  type = map(object({
    repository      = string
    maintainers     = map(number)
    developers      = optional(map(number), {})
    first_files     = optional(map(string), {})
    control_project = optional(string)
    bot = optional(object({
      username = optional(string)
      user_id  = optional(number)
    }), {})
  }))
  validation {
    condition     = length(var.repos) > 0
    error_message = "The map is empty, which would take every repo away. To do that on purpose, remove the module, see the README."
  }
  validation {
    # task-clean-up-<key> is a namespace, and a namespace has at most 63 characters.
    condition     = alltrue([for key in keys(var.repos) : can(regex("^[a-z0-9]([a-z0-9-]{0,47}[a-z0-9])?$", key))])
    error_message = "A key has at most 49 lowercase letters, digits and -, and starts and ends with a letter or a digit."
  }
}

variable "ci_files" {
  description = "The CI files of each repo. Each key of repos needs an entry. They are stored in task-pipelines, where the bots and the developers cannot change them. repository is the CI file of the repo. control is the one of its control project: it includes task.gitlab-ci.yml, and can use the output repos of this module."
  type        = map(object({ repository = string, control = string }))
}

variable "group_members" {
  description = "The people whose role comes from the group, and whom you accept in every project with exactly that role: user name to user ID and role. An example is the Owner of the group. The output other_members names everybody else."
  type        = map(object({ id = number, role = string }))
  default     = {}
  validation {
    condition     = alltrue([for member in values(var.group_members) : contains(["guest", "planner", "reporter", "security_manager", "developer", "maintainer", "owner"], member.role)])
    error_message = "A role is guest, planner, reporter, security_manager, developer, maintainer or owner."
  }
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
