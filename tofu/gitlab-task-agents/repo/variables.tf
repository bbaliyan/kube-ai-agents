# The descriptions and the validations are in the module that calls this one.
variable "key" { type = string }

variable "group" { type = object({ id = number, full_path = string }) }

variable "pipelines_project_id" { type = string }

variable "repository" { type = string }

variable "control_project" { type = string }

variable "first_files" { type = map(string) }

variable "maintainers" { type = map(number) }

variable "developers" { type = map(number) }

variable "bot" { type = object({ username = string, user_id = optional(number) }) }

variable "other_user_ids" { type = set(string) }

variable "token_rotation" { type = object({ expiration_days = number, rotate_before_days = number }) }
