# OpenTofu forgets the outputs of a run when a later run uses the same module. This keeps what a later run compares with.
terraform {
  required_providers {
    # Not in use, see call/main.tf.
    gitlab = { source = "gitlabhq/gitlab" }
  }
}

variable "value" {
  type      = any
  sensitive = true
}

output "value" {
  value     = var.value
  sensitive = true
}
