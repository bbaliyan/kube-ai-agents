# Calls to the REST API of GitLab, as a person or a tool makes them by hand. The result is the status and the body of each.
terraform {
  required_providers {
    # Not in use. `tofu test` hands each run the providers of the test file, and looks for them under these names.
    gitlab = { source = "gitlabhq/gitlab" }
    http = {
      source  = "hashicorp/http"
      version = "~> 3.5"
    }
  }
}

variable "gitlab_url" { type = string }

variable "token" {
  description = "The token of the caller. With sudo, the token of an administrator who acts as this user."
  type        = string
  sensitive   = true
}

variable "calls" {
  description = "A path that starts with / is not one of the REST API."
  type = map(object({
    method = optional(string, "GET")
    path   = string
    sudo   = optional(string)
    body   = optional(string, "{}")
  }))
}

data "http" "this" {
  for_each = var.calls

  url    = startswith(each.value.path, "/") ? "${var.gitlab_url}${each.value.path}" : "${var.gitlab_url}/api/v4/${each.value.path}"
  method = each.value.method == "GET" ? "GET" : "POST"
  # The data source knows GET and POST only. GitLab reads the real method from this header.
  request_headers = merge(
    { PRIVATE-TOKEN = var.token, Content-Type = "application/json" },
    contains(["GET", "POST"], each.value.method) ? {} : { X-HTTP-Method-Override = each.value.method },
    each.value.sudo == null ? {} : { Sudo = each.value.sudo },
  )
  request_body = each.value.method == "GET" ? null : each.value.body
}

output "status" {
  value = nonsensitive({ for name, call in data.http.this : name => call.status_code })
}

output "body" {
  value = nonsensitive({ for name, call in data.http.this : name => try(jsondecode(call.response_body), null) })
}
