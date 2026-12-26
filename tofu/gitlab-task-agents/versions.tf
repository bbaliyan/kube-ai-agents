terraform {
  # 1.12 is the first release with `destroy = false`.
  required_version = ">= 1.12"

  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "~> 19.7"
    }
    http = {
      source  = "hashicorp/http"
      version = "~> 3.5"
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.13"
    }
  }
}
