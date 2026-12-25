output "project_ids" {
  description = "The IDs of the projects: repository, control and pipelines."
  value       = { for key in keys(local.projects) : key => gitlab_project.this[key].id }
}

output "control_project_id" {
  description = "The input control-project-id of the pipeline."
  value       = gitlab_project.this["control"].id
}

output "audit_issue" {
  description = "The input audit-issue of the pipeline."
  value       = gitlab_project_issue.audit.iid
}

output "bot_user_id" {
  value = local.bot_id
}

output "step_tokens" {
  description = "The GitLab token of each step: start and base, and push and clean-up when the module makes the bot."
  sensitive   = true
  value = merge(
    { for step, token in gitlab_project_access_token.step : step => token.token },
    { for step, token in gitlab_personal_access_token.bot : step => token.token },
  )
}

output "runner_tokens" {
  description = "The token of each runner: start, base, fetch, rebuild, push, clean-up and build."
  sensitive   = true
  value       = { for step, runner in gitlab_user_runner.step : step => runner.token }
}

output "deploy_token" {
  description = "The user name and the token that the instance reads the repo with."
  sensitive   = true
  value = {
    username = gitlab_project_deploy_token.instance.username
    token    = gitlab_project_deploy_token.instance.token
  }
}

output "other_members" {
  description = "The members that the inputs do not name, or who have another role than the inputs say. Empty is good."
  value       = local.other_members
}

output "other_rules" {
  description = "The branch rules that also match main. Empty is good."
  value       = local.other_rules
}
