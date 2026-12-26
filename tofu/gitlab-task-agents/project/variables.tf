variable "namespace_id" { type = number }

variable "name" { type = string }

variable "ci_config_path" {
  type    = string
  default = ""
}

variable "builds_access_level" {
  type    = string
  default = "enabled"
}

variable "merge_needs_pipeline" {
  type    = bool
  default = false
}

variable "archive_on_destroy" {
  type    = bool
  default = false
}

variable "first_files" {
  description = "The first commit of the project: path to content."
  type        = map(string)
  default     = {}
}

variable "main" {
  description = "Who can push to main and merge into it."
  type        = object({ push = string, merge = string })
}
