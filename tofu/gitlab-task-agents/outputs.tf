output "repos" {
  description = "For each repo: repository_project_id, control_project_id, audit_issue and bot_user_id."
  value = { for key, repo in module.repo : key => {
    repository_project_id = repo.repository_project_id
    control_project_id    = repo.control_project_id
    audit_issue           = repo.audit_issue
    bot_user_id           = repo.bot_user_id
  } }
}

output "runner_tokens" {
  description = "For each repo, the token of each runner: start, base, fetch, rebuild, push, clean-up, resolve, fill and build."
  sensitive   = true
  value       = { for key, repo in module.repo : key => repo.runner_tokens }
}

output "step_tokens" {
  description = "For each repo, the GitLab token of each step: start and base, and push and clean-up when the module makes the bot."
  sensitive   = true
  value       = { for key, repo in module.repo : key => repo.step_tokens }
}

output "deploy_tokens" {
  description = "For each repo, the username and the token that its instance reads the repo with."
  sensitive   = true
  value       = { for key, repo in module.repo : key => repo.deploy_token }
}

output "other_members" {
  description = "The members that the inputs do not name, or who have another role than the inputs say. Empty is good."
  value       = local.other_members
}

output "other_rules" {
  description = "The branch rules that also match main. Empty is good."
  value       = local.other_rules
}

output "other_runners" {
  description = "The runners that are not locked, are in several projects, or are not of this module. Empty is good."
  value       = local.other_runners
}
