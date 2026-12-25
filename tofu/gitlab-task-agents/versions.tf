terraform {
  required_version = ">= 1.11"

  required_providers {
    gitlab = {
      source  = "gitlabhq/gitlab"
      version = "~> 19.7"
      # gitlab.bot acts as the bot: the user who makes a schedule owns it.
      configuration_aliases = [gitlab.bot]
    }
    time = {
      source  = "hashicorp/time"
      version = "~> 0.13"
    }
  }
}
