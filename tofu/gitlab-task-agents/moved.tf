# From the version for one repo. OpenTofu knows no key here, so the objects of that repo go to module.single, and one
# moved block of the caller gives them their key. See "From one repo to several" in the README.

moved {
  from = gitlab_project.this["pipelines"]
  to   = module.pipelines.gitlab_project.this
}

moved {
  from = gitlab_project_job_token_scopes.this["pipelines"]
  to   = module.pipelines.gitlab_project_job_token_scopes.this
}

moved {
  from = gitlab_branch_protection.cover["pipelines"]
  to   = module.pipelines.gitlab_branch_protection.cover
}

moved {
  from = gitlab_branch_protection.main["pipelines"]
  to   = module.pipelines.gitlab_branch_protection.main
}

moved {
  from = gitlab_project.this["repository"]
  to   = module.single.module.project["repository"].gitlab_project.this
}

moved {
  from = gitlab_project_job_token_scopes.this["repository"]
  to   = module.single.module.project["repository"].gitlab_project_job_token_scopes.this
}

moved {
  from = gitlab_branch_protection.cover["repository"]
  to   = module.single.module.project["repository"].gitlab_branch_protection.cover
}

moved {
  from = gitlab_branch_protection.main["repository"]
  to   = module.single.module.project["repository"].gitlab_branch_protection.main
}

moved {
  from = gitlab_repository_files.first["repository"]
  to   = module.single.module.project["repository"].gitlab_repository_files.first[0]
}

moved {
  from = gitlab_project.this["control"]
  to   = module.single.module.project["control"].gitlab_project.this
}

moved {
  from = gitlab_project_job_token_scopes.this["control"]
  to   = module.single.module.project["control"].gitlab_project_job_token_scopes.this
}

moved {
  from = gitlab_branch_protection.cover["control"]
  to   = module.single.module.project["control"].gitlab_branch_protection.cover
}

moved {
  from = gitlab_branch_protection.main["control"]
  to   = module.single.module.project["control"].gitlab_branch_protection.main
}

moved {
  from = gitlab_repository_files.first["control"]
  to   = module.single.module.project["control"].gitlab_repository_files.first[0]
}

moved {
  from = gitlab_tag_protection.repository
  to   = module.single.gitlab_tag_protection.repository
}

moved {
  from = gitlab_project_issue.audit
  to   = module.single.gitlab_project_issue.audit
}

moved {
  from = gitlab_instance_service_account.bot
  to   = module.single.gitlab_instance_service_account.bot
}

moved {
  from = gitlab_project_membership.people
  to   = module.single.gitlab_project_membership.people
}

moved {
  from = gitlab_project_membership.bot
  to   = module.single.gitlab_project_membership.bot
}

moved {
  from = gitlab_project_access_token.step
  to   = module.single.gitlab_project_access_token.step
}

moved {
  from = gitlab_personal_access_token.bot
  to   = module.single.gitlab_personal_access_token.bot
}

moved {
  from = time_rotating.deploy_token
  to   = module.single.time_rotating.deploy_token
}

moved {
  from = gitlab_project_deploy_token.instance
  to   = module.single.gitlab_project_deploy_token.instance
}

moved {
  from = gitlab_user_runner.step
  to   = module.single.gitlab_user_runner.step
}
