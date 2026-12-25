# OpenTofu 1.12 leaves the objects of a run that passes, and does not say so. So run.sh tests the destroy with main.tf.
variables {
  group               = "team"
  repository          = "demo"
  repository_files    = { ".gitlab/task-agents.yml" = "# The agents can work on this repo.\n" }
  repository_pipeline = "test:\n  script: [\"true\"]\n"
  # The example, with the include that the README of the module names.
  control_pipeline = replace(file("../../pipelines/example.gitlab-ci.yml"), "/- project: .*\\n.*\\n.*\\n/", "- local: task.gitlab-ci.yml\n")
}

# The address and the token of GitLab come from the environment, see run.sh.
provider "gitlab" {}

provider "gitlab" {
  alias   = "bot"
  headers = { Sudo = "task-bot" }
  # The bot does not exist before the first apply.
  early_auth_check = false
}

run "users" {
  module { source = "./users" }
}

run "apply" {
  module { source = "../../tofu/gitlab-task-agents" }
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }
  variables {
    maintainers   = { team-maintainer = run.users.ids["team-maintainer"] }
    developers    = { team-developer = run.users.ids["team-developer"], team-leaver = run.users.ids["team-leaver"] }
    group_members = { root = { id = run.users.ids["root"], role = "owner" } }
  }
  assert {
    condition     = length(output.other_members) + length(output.other_rules) == 0
    error_message = "The module does not know its own members or rules: ${jsonencode([output.other_members, output.other_rules])}"
  }
  assert {
    condition     = length(output.step_tokens) == 4 && length(output.runner_tokens) == 7
    error_message = "A token is missing."
  }
}

run "state_of_gitlab" {
  module { source = "./call" }
  variables {
    calls = {
      repository    = { path = "projects/team%2Fdemo" }
      control       = { path = "projects/team%2Ftask-control" }
      pipelines     = { path = "projects/team%2Ftask-pipelines" }
      schedules     = { path = "projects/team%2Ftask-control/pipeline_schedules" }
      issue         = { path = "projects/team%2Fdemo/issues/${run.apply.audit_issue}" }
      job_tokens    = { path = "projects/team%2Fdemo/job_token_scope" }
      opt_in        = { path = "projects/team%2Fdemo/repository/files/.gitlab%2Ftask-agents.yml?ref=main" }
      task_pipeline = { path = "projects/team%2Ftask-pipelines/repository/files/task.gitlab-ci.yml?ref=main" }
      deploy_tokens = { path = "projects/team%2Fdemo/deploy_tokens" }
      runners       = { path = "projects/team%2Ftask-control/runners?type=project_type" }
    }
  }
  assert {
    condition = alltrue([for name in ["repository", "control", "pipelines"] : (
      output.body[name].visibility == "private" &&
      output.body[name].shared_runners_enabled == false && output.body[name].group_runners_enabled == false &&
      output.body[name].keep_latest_artifact == false && output.body[name].public_jobs == false &&
      output.body[name].ci_push_repository_for_job_token_allowed == false &&
      output.body[name].ci_pipeline_variables_minimum_override_role == "no_one_allowed" &&
      output.body[name].forking_access_level == "disabled"
    )])
    error_message = "A project has a wrong setting."
  }
  assert {
    condition     = output.body.repository.only_allow_merge_if_pipeline_succeeds && !coalesce(output.body.repository.allow_merge_on_skipped_pipeline, false)
    error_message = "The repo merges without a pipeline."
  }
  assert {
    condition     = output.body.schedules[0].owner.username == "task-bot" && output.body.schedules[0].active
    error_message = "The clean-up does not run as the bot."
  }
  assert {
    condition     = output.body.issue.confidential && output.body.issue.author.username == "root"
    error_message = "The audit issue is open to others, or a person can delete it."
  }
  assert {
    condition     = output.body.job_tokens.inbound_enabled
    error_message = "The job token of another project reaches the repo."
  }
  assert {
    condition     = output.status.opt_in == 200 && output.status.task_pipeline == 200
    error_message = "A file is missing."
  }
  assert {
    condition     = output.body.deploy_tokens[0].scopes == ["read_repository"] && length(output.body.runners) == 6
    error_message = "The deploy token or the runners are wrong."
  }
}

run "before" {
  module { source = "./keep" }
  variables {
    value = {
      step_tokens  = run.apply.step_tokens
      deploy_token = run.apply.deploy_token
      runner       = run.state_of_gitlab.body.runners[0].id
    }
  }
}

run "a_task_branch_of_the_bot" {
  module { source = "./call" }
  variables {
    token = run.before.value.step_tokens.push
    calls = {
      commit = {
        method = "POST", path = "projects/team%2Fdemo/repository/commits"
        body = jsonencode({
          branch  = "task/t1", start_branch = "main", commit_message = "feat: change"
          actions = [{ action = "create", file_path = "change.txt", content = "change" }]
        })
      }
    }
  }
  assert {
    condition     = output.status.commit == 201
    error_message = "The bot cannot push a task branch."
  }
}

run "a_merge_request_of_the_bot" {
  module { source = "./call" }
  variables {
    token = run.before.value.step_tokens.push
    calls = {
      open = {
        method = "POST", path = "projects/team%2Fdemo/merge_requests"
        body   = jsonencode({ source_branch = "task/t1", target_branch = "main", title = "feat: change" })
      }
    }
  }
  assert {
    condition     = output.status.open == 201
    error_message = "The bot cannot open a merge request."
  }
}

run "the_bot_has_no_other_right" {
  module { source = "./call" }
  variables {
    token = run.before.value.step_tokens.push
    calls = {
      merge = { method = "PUT", path = "projects/team%2Fdemo/merge_requests/1/merge" }
      push = {
        method = "POST", path = "projects/team%2Fdemo/repository/commits"
        body = jsonencode({
          branch  = "main", commit_message = "feat: change"
          actions = [{ action = "create", file_path = "change.txt", content = "change" }]
        })
      }
      setting   = { method = "PUT", path = "projects/team%2Fdemo", body = jsonencode({ only_allow_merge_if_pipeline_succeeds = false }) }
      unprotect = { method = "DELETE", path = "projects/team%2Fdemo/protected_branches/main" }
      member    = { method = "POST", path = "projects/team%2Fdemo/members", body = jsonencode({ user_id = run.users.ids["team-stranger"], access_level = 30 }) }
      ci_file = {
        method = "PUT", path = "projects/team%2Ftask-pipelines/repository/files/control.gitlab-ci.yml"
        body   = jsonencode({ branch = "main", content = "x", commit_message = "feat: change" })
      }
    }
  }
  assert {
    condition     = output.status.merge == 401
    error_message = "The bot is not refused as a person who cannot merge: ${output.status.merge}"
  }
  assert {
    condition     = output.status.push == 403 && strcontains(output.body.push.message, "not allowed to push")
    error_message = "The bot pushed to main."
  }
  assert {
    condition     = alltrue([for name in ["setting", "unprotect", "member", "ci_file"] : output.status[name] == 403])
    error_message = "The bot changed something: ${jsonencode(output.status)}"
  }
}

run "what_people_can_do" {
  module { source = "./call" }
  variables {
    calls = {
      # The merge request has no pipeline yet, so GitLab answers a Maintainer 405 and a person without the right 401.
      maintainer_merge = { sudo = "team-maintainer", method = "PUT", path = "projects/team%2Fdemo/merge_requests/1/merge" }
      developer_merge  = { sudo = "team-developer", method = "PUT", path = "projects/team%2Fdemo/merge_requests/1/merge" }
      developer_push = {
        sudo = "team-developer", method = "POST", path = "projects/team%2Ftask-control/repository/commits"
        body = jsonencode({
          branch  = "main", commit_message = "feat: change"
          actions = [{ action = "create", file_path = "change.txt", content = "change" }]
        })
      }
      maintainer_run = { sudo = "team-maintainer", method = "POST", path = "projects/team%2Fdemo/pipeline", body = jsonencode({ ref = "main" }) }
      stranger       = { sudo = "team-stranger", path = "projects/team%2Fdemo" }
    }
  }
  assert {
    condition     = output.status.maintainer_merge == 405 && output.status.developer_merge == 401
    error_message = "The right to merge is wrong: ${jsonencode(output.status)}"
  }
  assert {
    condition     = output.status.developer_push == 403 && strcontains(output.body.developer_push.message, "not allowed to push")
    error_message = "A Developer pushed to main of the control project."
  }
  assert {
    condition     = output.status.maintainer_run == 201
    error_message = "A person who is only a Maintainer cannot make a pipeline in the repo: ${jsonencode(output.body.maintainer_run)}"
  }
  assert {
    condition     = output.status.stranger == 404
    error_message = "A person who is not in the lists sees the repo."
  }
}

run "drift" {
  module { source = "./call" }
  variables {
    calls = {
      member = { method = "POST", path = "projects/team%2Fdemo/members", body = jsonencode({ user_id = run.users.ids["team-stranger"], access_level = 40 }) }
      # This person is accepted as a Reporter of the group, and then made a Maintainer of the repo.
      accepted = { method = "POST", path = "groups/team/members", body = jsonencode({ user_id = run.users.ids["team-accepted"], access_level = 20 }) }
      raised   = { method = "POST", path = "projects/team%2Fdemo/members", body = jsonencode({ user_id = run.users.ids["team-accepted"], access_level = 40 }) }
      # Their roles come from the group. The first one is in no list, and the second one is only a developer.
      manager   = { method = "POST", path = "groups/team/members", body = jsonencode({ user_id = run.users.ids["team-manager"], access_level = 40 }) }
      developer = { method = "POST", path = "groups/team/members", body = jsonencode({ user_id = run.users.ids["team-developer"], access_level = 40 }) }
      unprotect = { method = "DELETE", path = "projects/team%2Fdemo/protected_branches/main" }
      runner    = { method = "DELETE", path = "runners/${nonsensitive(run.before.value.runner)}" }
      rule      = { method = "POST", path = "projects/team%2Ftask-control/protected_branches", body = jsonencode({ name = "m*", push_access_level = 30 }) }
      setting   = { method = "PUT", path = "projects/team%2Fdemo", body = jsonencode({ only_allow_merge_if_pipeline_succeeds = false }) }
    }
  }
  assert {
    condition     = output.status == { accepted = 201, raised = 201, member = 201, manager = 201, developer = 201, unprotect = 204, runner = 204, rule = 201, setting = 200 }
    error_message = "The drift was not made: ${jsonencode(output.status)}"
  }
}

# The same state as between the two steps of a replacement of the rule.
run "main_is_closed_without_its_rule" {
  module { source = "./call" }
  variables {
    calls = {
      push = {
        sudo = "team-maintainer", method = "POST", path = "projects/team%2Fdemo/repository/commits"
        body = jsonencode({
          branch  = "main", commit_message = "feat: change"
          actions = [{ action = "create", file_path = "change.txt", content = "change" }]
        })
      }
      merge = { sudo = "team-maintainer", method = "PUT", path = "projects/team%2Fdemo/merge_requests/1/merge" }
    }
  }
  assert {
    condition     = output.status.push == 403 && output.status.merge == 401
    error_message = "main is open while its rule is made again: ${jsonencode(output.status)}"
  }
}

# This run also takes a person out of the list.
run "repair" {
  module { source = "../../tofu/gitlab-task-agents" }
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }
  variables {
    maintainers   = { team-maintainer = run.users.ids["team-maintainer"] }
    group_members = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
    # Only the ID counts: an old name and a second spelling are the same person.
    developers       = { old-name = run.users.ids["team-developer"], Team-Developer = run.users.ids["team-developer"] }
    repository_files = {}
  }
  plan_options {
    # The time of the deploy token cannot pass in a test.
    replace = [time_rotating.deploy_token]
  }
  expect_failures = [check.no_other_member, check.main_has_no_other_rule]
  assert {
    condition = alltrue([for member in ["demo: team-stranger (maintainer)", "demo: team-manager (maintainer)", "demo: team-accepted (maintainer)", "demo: team-developer (maintainer)"] :
    contains(output.other_members, member)]) && !strcontains(join(" ", output.other_members), "root")
    error_message = "The output does not name the right people: ${jsonencode(output.other_members)}"
  }
  assert {
    condition     = join(",", output.other_rules) == "task-control: m*"
    error_message = "The output does not name the other rule: ${jsonencode(output.other_rules)}"
  }
}

# What the provider can only report, a person removes.
run "the_manual_steps" {
  module { source = "./call" }
  variables {
    calls = {
      manager    = { method = "DELETE", path = "groups/team/members/${run.users.ids["team-manager"]}" }
      developer  = { method = "DELETE", path = "groups/team/members/${run.users.ids["team-developer"]}" }
      member     = { method = "DELETE", path = "projects/team%2Fdemo/members/${run.users.ids["team-stranger"]}" }
      other_rule = { method = "DELETE", path = "projects/team%2Ftask-control/protected_branches/m%2A" }
      raised     = { method = "DELETE", path = "projects/team%2Fdemo/members/${run.users.ids["team-accepted"]}" }
    }
  }
  assert {
    condition     = alltrue([for status in values(output.status) : status == 204])
    error_message = "The manual steps failed: ${jsonencode(output.status)}"
  }
}

# GitLab took the Developer out of the projects too, when the person left the group.
run "apply_again" {
  module { source = "../../tofu/gitlab-task-agents" }
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }
  variables {
    maintainers      = { team-maintainer = run.users.ids["team-maintainer"] }
    developers       = { team-developer = run.users.ids["team-developer"] }
    group_members    = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
    repository_files = {}
  }
  assert {
    condition     = length(output.other_members) + length(output.other_rules) == 0
    error_message = "The outputs still name somebody: ${jsonencode([output.other_members, output.other_rules])}"
  }
}

run "after_the_repair" {
  module { source = "./call" }
  variables {
    calls = {
      role       = { path = "projects/team%2Ftask-control/members/all/${run.users.ids["team-developer"]}" }
      rule       = { path = "projects/team%2Fdemo/protected_branches/main" }
      runners    = { path = "projects/team%2Ftask-control/runners?type=project_type" }
      repository = { path = "projects/team%2Fdemo" }
      opt_in     = { path = "projects/team%2Fdemo/repository/files/.gitlab%2Ftask-agents.yml?ref=main" }
      leaver     = { sudo = "team-leaver", path = "projects/team%2Fdemo" }
      # The form "New pipeline" sends this, and the start needs it: its source is web.
      developer_run = {
        sudo = "team-developer", method = "POST", path = "/api/graphql"
        body = jsonencode({ operationName = "internalPipelineCreate", query = <<-Q
          mutation internalPipelineCreate { pipelineCreate(input: {projectPath: "team/task-control", ref: "main",
            inputs: [{name: "action", value: "start"}, {name: "ticket", value: "1"}]}) { errors pipeline { id } } }
          Q
        })
      }
      developer_variable = {
        sudo = "team-developer", method = "POST", path = "/api/graphql"
        body = jsonencode({ operationName = "internalPipelineCreate", query = <<-Q
          mutation internalPipelineCreate { pipelineCreate(input: {projectPath: "team/task-control", ref: "main",
            inputs: [{name: "action", value: "start"}, {name: "ticket", value: "1"}], variables: [{key: "TASK_ID", value: "x"}]}) { errors pipeline { id } } }
          Q
        })
      }
    }
  }
  assert {
    condition     = output.body.role.access_level == 30
    error_message = "The person who starts the pipeline is not only a Developer."
  }
  assert {
    condition     = try(output.body.developer_run.data.pipelineCreate.pipeline.id, null) != null
    error_message = "A Developer cannot run the pipeline: ${jsonencode(output.body.developer_run)}"
  }
  assert {
    condition     = length(try(output.body.developer_variable.data.pipelineCreate.errors, [])) > 0
    error_message = "A Developer replaced a variable of the pipeline."
  }
  assert {
    condition     = output.body.rule.push_access_levels[0].access_level == 0 && output.body.rule.merge_access_levels[0].access_level == 40
    error_message = "main has no protection again."
  }
  assert {
    condition     = length(output.body.runners) == 6 && output.body.repository.only_allow_merge_if_pipeline_succeeds
    error_message = "The runner or the setting did not come back."
  }
  assert {
    condition     = output.status.opt_in == 200
    error_message = "The first files of the repo are gone from main."
  }
  assert {
    condition     = output.status.leaver == 404
    error_message = "A person who left the list still sees the repo."
  }
}

run "rotation" {
  module { source = "../../tofu/gitlab-task-agents" }
  providers = { gitlab = gitlab, gitlab.bot = gitlab.bot }
  variables {
    maintainers    = { team-maintainer = run.users.ids["team-maintainer"] }
    developers     = { team-developer = run.users.ids["team-developer"] }
    group_members  = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
    token_rotation = { rotate_before_days = 363 }
  }
  assert {
    condition     = length(output.other_members) + length(output.other_rules) == 0
    error_message = "The outputs still name somebody: ${jsonencode([output.other_members, output.other_rules])}"
  }
}

run "every_token_is_new" {
  module { source = "./keep" }
  variables {
    value = {
      old = merge(run.before.value.step_tokens, { deploy = run.before.value.deploy_token.token })
      new = merge(run.rotation.step_tokens, { deploy = run.rotation.deploy_token.token })
    }
  }
  assert {
    condition     = length(var.value.new) == 5 && alltrue([for step, token in var.value.new : token != var.value.old[step]])
    error_message = "A token was not replaced."
  }
}

run "the_old_token_is_dead" {
  module { source = "./call" }
  variables {
    token = run.every_token_is_new.value.old.push
    calls = { self = { path = "personal_access_tokens/self" } }
  }
  assert {
    condition     = output.status.self == 401
    error_message = "The old token still works."
  }
}

run "the_new_token_works" {
  module { source = "./call" }
  variables {
    token = run.rotation.step_tokens.push
    calls = { self = { path = "personal_access_tokens/self" } }
  }
  assert {
    condition     = output.status.self == 200
    error_message = "The new token does not work."
  }
}
