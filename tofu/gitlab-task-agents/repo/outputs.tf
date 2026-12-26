output "control_project_id" {
  value = module.project["control"].id
  # Whoever uses the project as the bot needs its role and the rule of main.
  depends_on = [gitlab_project_membership.bot, module.project]
}

output "repository_project_id" {
  value = module.project["repository"].id
}

output "audit_issue" {
  value = gitlab_project_issue.audit.iid
}

output "bot_user_id" {
  value = local.bot_id
}

output "step_tokens" {
  sensitive = true
  value = merge(
    { for step, token in gitlab_project_access_token.step : step => token.token },
    { for step, token in gitlab_personal_access_token.bot : step => token.token },
  )
}

output "runner_tokens" {
  sensitive = true
  value     = { for step, runner in gitlab_user_runner.step : step => runner.token }
}

output "deploy_token" {
  sensitive = true
  value = {
    username = gitlab_project_deploy_token.instance.username
    token    = gitlab_project_deploy_token.instance.token
  }
}

output "projects" {
  description = "What GitLab must show for each project, for the reports."
  value = { for project, name in { repository = var.repository, control = "task-control-${var.key}" } : project => {
    id   = module.project[project].id
    name = name
    members = concat(
      [for id, role in local.roles[project] : "${id} ${role}"],
      ["${local.bot_id} ${local.bot_roles[project]}"],
      # GitLab makes a member for each project token.
      ["${gitlab_project_access_token.report[project].user_id} maintainer"],
      project == "repository" ? [for token in gitlab_project_access_token.step : "${token.user_id} reporter"] : [],
    )
    runners = [for step, runner in gitlab_user_runner.step : runner.id if(step == "build") == (project == "repository")]
  } }
}

output "report_tokens" {
  sensitive = true
  value     = { for project, token in gitlab_project_access_token.report : project => token.token }
}
