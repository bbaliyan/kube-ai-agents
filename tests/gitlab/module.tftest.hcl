# OpenTofu 1.12 leaves the objects of a run that passes, and does not say so. So run.sh tests the destroy with main.tf.
variables {
  group = "team"
  # The control file is the example, with the include that the README of the module names.
  ci_files = { for key in ["demo", "shop", "api"] : key => {
    repository = "test:\n  script: [\"true\"]\n"
    control    = replace(file("../../pipelines/example.gitlab-ci.yml"), "/- project: .*\\n.*\\n.*\\n/", "- local: task.gitlab-ci.yml\n")
  } }
}

# The address and the token of GitLab come from the environment, see run.sh.
provider "gitlab" {}

run "users" {
  module { source = "./users" }
}

run "two_repos_cannot_share_a_project" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos = merge(run.users.repos, { shop = merge(run.users.repos.shop, { repository = "demo" }) })
  }
  expect_failures = [data.gitlab_group.this]
}

run "two_repos_cannot_share_a_bot" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos = merge(run.users.repos, { for key in ["shop", "api"] : key => merge(run.users.repos[key], { bot = { user_id = run.users.ids["team-stranger"] } }) })
  }
  expect_failures = [data.gitlab_group.this]
}

run "a_bot_cannot_be_a_developer_of_another_repo" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos = merge(run.users.repos, { api = merge(run.users.repos.api, { bot = { user_id = run.users.ids["team-developer"] } }) })
  }
  expect_failures = [data.gitlab_group.this]
}

run "two_repos_cannot_name_the_same_bot" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos = merge(run.users.repos, { shop = merge(run.users.repos.shop, { bot = { username = "task-bot" } }) })
  }
  expect_failures = [data.gitlab_group.this]
}

run "a_supplied_bot_cannot_be_a_group_member" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos         = merge(run.users.repos, { api = merge(run.users.repos.api, { bot = { user_id = run.users.ids["team-stranger"] } }) })
    group_members = { team-stranger = { id = run.users.ids["team-stranger"], role = "developer" } }
  }
  expect_failures = [data.gitlab_group.this]
}

run "a_key_must_be_a_name_in_the_cluster" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos = { Demo_1 = run.users.repos.demo }
  }
  expect_failures = [var.repos]
}

run "an_empty_map_is_refused" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos = {}
  }
  expect_failures = [var.repos]
}

run "apply" {
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    repos         = run.users.repos
    group_members = { root = { id = run.users.ids["root"], role = "owner" } }
  }
  assert {
    condition     = length(output.other_members) + length(output.other_rules) + length(output.other_runners) == 0
    error_message = "The module does not know its own members, rules or runners: ${jsonencode([output.other_members, output.other_rules, output.other_runners])}"
  }
  assert {
    condition = alltrue([for key in ["demo", "shop", "api"] : (
      join(",", keys(output.step_tokens[key])) == "base,clean-up,push,start" &&
      join(",", keys(output.runner_tokens[key])) == "base,build,clean-up,fetch,fill,push,rebuild,resolve,start"
    )])
    error_message = "A token is missing."
  }
  assert {
    condition     = length(distinct(flatten([for tokens in concat(values(output.step_tokens), values(output.runner_tokens)) : values(tokens)]))) == 3 * (4 + 9)
    error_message = "Two steps or two repos share a token."
  }
}

run "schedules" {
  module { source = "./schedules" }
  variables {
    bots  = { demo = "task-bot", shop = "task-bot-shop", api = "task-bot-api" }
    repos = run.apply.repos
  }
}

run "state_of_gitlab" {
  module { source = "./call" }
  variables {
    calls = merge(
      { for name in ["demo", "shop", "api", "task-control-demo", "task-control-shop", "task-control-api", "task-pipelines"] : name => { path = "projects/team%2F${name}" } },
      { for name in ["demo", "shop", "api", "task-control-demo", "task-control-shop", "task-control-api"] : "runners/${name}" => { path = "projects/team%2F${name}/runners?type=project_type" } },
      { for name in ["task-control-demo", "task-control-shop", "task-control-api"] : "schedules/${name}" => { path = "projects/team%2F${name}/pipeline_schedules" } },
      {
        issue         = { path = "projects/team%2Fdemo/issues/${run.apply.repos.demo.audit_issue}" }
        job_tokens    = { path = "projects/team%2Fdemo/job_token_scope" }
        opt_in        = { path = "projects/team%2Fdemo/repository/files/.gitlab%2Ftask-agents.yml?ref=main" }
        task_pipeline = { path = "projects/team%2Ftask-pipelines/repository/files/task.gitlab-ci.yml?ref=main" }
        deploy_tokens = { path = "projects/team%2Fdemo/deploy_tokens" }
      }
    )
  }
  assert {
    condition = alltrue([for name in ["demo", "shop", "api", "task-control-demo", "task-control-shop", "task-control-api", "task-pipelines"] : (
      output.body[name].visibility == "private" &&
      output.body[name].shared_runners_enabled == false && output.body[name].group_runners_enabled == false &&
      output.body[name].keep_latest_artifact == false && output.body[name].public_jobs == false &&
      output.body[name].ci_push_repository_for_job_token_allowed == false &&
      output.body[name].forking_access_level == "disabled"
    )])
    error_message = "A project has a wrong setting."
  }
  assert {
    condition = alltrue([for name in ["demo", "shop", "api", "task-control-demo", "task-control-shop", "task-control-api", "task-pipelines"] :
    output.body[name].ci_pipeline_variables_minimum_override_role == "no_one_allowed"])
    error_message = "A person can set a variable for a pipeline."
  }
  assert {
    condition     = output.body.demo.only_allow_merge_if_pipeline_succeeds && !coalesce(output.body.demo.allow_merge_on_skipped_pipeline, false)
    error_message = "The repo merges without a pipeline."
  }
  assert {
    condition = alltrue([for name, bot in { task-control-demo = "task-bot", task-control-shop = "task-bot-shop", task-control-api = "task-bot-api" } :
    length(output.body["schedules/${name}"]) == 1 && output.body["schedules/${name}"][0].owner.username == bot && output.body["schedules/${name}"][0].active])
    error_message = "A clean-up does not run as the bot of its repo."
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
    condition     = output.body.deploy_tokens[0].scopes == ["read_repository"]
    error_message = "The deploy token is wrong."
  }
  assert {
    condition = alltrue([for name in ["demo", "shop", "api"] : length(output.body["runners/${name}"]) == 1]) && alltrue([
    for name in ["task-control-demo", "task-control-shop", "task-control-api"] : length(output.body["runners/${name}"]) == 8])
    error_message = "A project does not have its runners."
  }
}

run "before" {
  module { source = "./keep" }
  variables {
    value = {
      step_tokens   = run.apply.step_tokens
      deploy_tokens = run.apply.deploy_tokens
      demo_id       = run.state_of_gitlab.body.demo.id
      runners       = [for runner in run.state_of_gitlab.body["runners/task-control-demo"] : runner.id]
    }
  }
}

run "a_task_branch_of_the_bot" {
  module { source = "./call" }
  variables {
    token = run.before.value.step_tokens.demo.push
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
    token = run.before.value.step_tokens.demo.push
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
    token = run.before.value.step_tokens.demo.push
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
        method = "PUT", path = "projects/team%2Ftask-pipelines/repository/files/demo%2Fcontrol.gitlab-ci.yml"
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

run "a_repo_does_not_reach_another_repo" {
  module { source = "./call" }
  variables {
    token = run.before.value.step_tokens.shop.push
    calls = { for name in ["shop", "task-control-shop", "demo", "task-control-demo", "api", "task-control-api"] : name => { path = "projects/team%2F${name}" } }
  }
  assert {
    condition     = output.status == { shop = 200, task-control-shop = 200, demo = 404, task-control-demo = 404, api = 404, task-control-api = 404 }
    error_message = "The bot of a repo reaches another repo: ${jsonencode(output.status)}"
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
        sudo = "team-developer", method = "POST", path = "projects/team%2Ftask-control-demo/repository/commits"
        body = jsonencode({
          branch  = "main", commit_message = "feat: change"
          actions = [{ action = "create", file_path = "change.txt", content = "change" }]
        })
      }
      maintainer_run  = { sudo = "team-maintainer", method = "POST", path = "projects/team%2Fdemo/pipeline", body = jsonencode({ ref = "main" }) }
      maintainer_role = { sudo = "team-maintainer", method = "PUT", path = "projects/team%2Fdemo", body = jsonencode({ ci_pipeline_variables_minimum_override_role = "maintainer" }) }
      admin_variable  = { method = "POST", path = "projects/team%2Fdemo/pipeline", body = jsonencode({ ref = "main", variables = [{ key = "TASK_ID", value = "x" }] }) }
      stranger        = { sudo = "team-stranger", path = "projects/team%2Fdemo" }
      developer_api   = { sudo = "team-developer", path = "projects/team%2Fapi" }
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
    condition     = output.status.maintainer_role == 400 && output.status.admin_variable == 400
    error_message = "A Maintainer can allow variables for a pipeline, or an administrator can set one: ${jsonencode(output.status)}"
  }
  assert {
    condition     = output.status.stranger == 404 && output.status.developer_api == 404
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
      runner    = { method = "DELETE", path = "runners/${nonsensitive(run.before.value.runners[0])}" }
      unlock    = { method = "PUT", path = "runners/${nonsensitive(run.before.value.runners[1])}", body = jsonencode({ locked = false }) }
      # An administrator can do this with a locked runner too. A Maintainer must unlock it first.
      enable     = { method = "POST", path = "projects/team%2Ftask-control-shop/runners", body = jsonencode({ runner_id = nonsensitive(run.before.value.runners[2]) }) }
      new_runner = { method = "POST", path = "user/runners", body = jsonencode({ runner_type = "project_type", project_id = nonsensitive(run.before.value.demo_id), locked = true }) }
      rule       = { method = "POST", path = "projects/team%2Ftask-control-demo/protected_branches", body = jsonencode({ name = "m*", push_access_level = 30 }) }
      setting    = { method = "PUT", path = "projects/team%2Fdemo", body = jsonencode({ only_allow_merge_if_pipeline_succeeds = false, ci_pipeline_variables_minimum_override_role = "maintainer" }) }
    }
  }
  assert {
    condition     = output.status == { accepted = 201, raised = 201, member = 201, manager = 201, developer = 201, unprotect = 204, runner = 204, unlock = 200, enable = 201, new_runner = 201, rule = 201, setting = 200 }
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
  variables {
    repos = merge(run.users.repos, { demo = merge(run.users.repos.demo, {
      first_files = {}
      # Only the ID counts: an old name and a second spelling are the same person.
      developers = { old-name = run.users.ids["team-developer"], Team-Developer = run.users.ids["team-developer"] }
    }) })
    group_members = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
  }
  plan_options {
    # The time of the deploy tokens cannot pass in a test.
    replace = [
      module.repo["demo"].time_rotating.deploy_token,
      module.repo["shop"].time_rotating.deploy_token,
      module.repo["api"].time_rotating.deploy_token,
    ]
  }
  expect_failures = [check.no_other_member, check.main_has_no_other_rule, check.no_other_runner]
  assert {
    condition = alltrue([for member in ["demo: team-stranger (maintainer)", "demo: team-manager (maintainer)", "demo: team-accepted (maintainer)", "demo: team-developer (maintainer)"] :
    contains(output.other_members, member)]) && !strcontains(join(" ", output.other_members), "root")
    error_message = "The output does not name the right people: ${jsonencode(output.other_members)}"
  }
  assert {
    condition     = join(",", output.other_rules) == "task-control-demo: m*"
    error_message = "The output does not name the other rule: ${jsonencode(output.other_rules)}"
  }
  assert {
    condition = join(", ", sort([for problem in output.other_runners : replace(problem, "/[0-9]+/", "N")])) == join(", ", sort([
      "demo: runner N is not of this module",
      "task-control-shop: runner N is in several projects",
      "task-control-shop: runner N is not of this module",
      "task-control-demo: runner N is in several projects",
      "task-control-demo: runner N is not locked",
    ]))
    error_message = "The output does not name the right runners: ${jsonencode(output.other_runners)}"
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
      other_rule = { method = "DELETE", path = "projects/team%2Ftask-control-demo/protected_branches/m%2A" }
      enabled    = { method = "DELETE", path = "projects/team%2Ftask-control-shop/runners/${nonsensitive(run.before.value.runners[2])}" }
      new_runner = { method = "DELETE", path = "runners/${one([for problem in run.repair.other_runners : regex("runner ([0-9]+)", problem)[0] if startswith(problem, "demo: ")])}" }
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
  variables {
    repos = merge(run.users.repos, { demo = merge(run.users.repos.demo, {
      first_files = {}
      developers  = { team-developer = run.users.ids["team-developer"] }
    }) })
    group_members = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
  }
  assert {
    condition     = length(output.other_members) + length(output.other_rules) + length(output.other_runners) == 0
    error_message = "The outputs still name something: ${jsonencode([output.other_members, output.other_rules, output.other_runners])}"
  }
}

# No list of runners is not an empty list.
run "no_answer_about_the_runners" {
  command = plan
  module { source = "../../tofu/gitlab-task-agents" }
  variables {
    gitlab_url = "${var.gitlab_url}/nothing"
    repos = merge(run.users.repos, { demo = merge(run.users.repos.demo, {
      first_files = {}
      developers  = { team-developer = run.users.ids["team-developer"] }
    }) })
    group_members = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
  }
  expect_failures = [check.no_other_runner]
  assert {
    condition     = length(output.other_runners) == 6 && alltrue([for problem in output.other_runners : endswith(problem, ": GitLab did not list the runners")])
    error_message = "The output hides that nobody read the runners: ${jsonencode(output.other_runners)}"
  }
}

run "after_the_repair" {
  module { source = "./call" }
  variables {
    calls = {
      role       = { path = "projects/team%2Ftask-control-demo/members/all/${run.users.ids["team-developer"]}" }
      rule       = { path = "projects/team%2Fdemo/protected_branches/main" }
      runners    = { path = "projects/team%2Ftask-control-demo/runners?type=project_type" }
      repository = { path = "projects/team%2Fdemo" }
      opt_in     = { path = "projects/team%2Fdemo/repository/files/.gitlab%2Ftask-agents.yml?ref=main" }
      leaver     = { sudo = "team-leaver", path = "projects/team%2Fdemo" }
      # The form "New pipeline" sends this, and the start needs it: its source is web.
      developer_run = {
        sudo = "team-developer", method = "POST", path = "/api/graphql"
        body = jsonencode({ operationName = "internalPipelineCreate", query = <<-Q
          mutation internalPipelineCreate { pipelineCreate(input: {projectPath: "team/task-control-demo", ref: "main",
            inputs: [{name: "action", value: "start"}, {name: "ticket", value: "1"}]}) { errors pipeline { id } } }
          Q
        })
      }
      developer_variable = {
        sudo = "team-developer", method = "POST", path = "/api/graphql"
        body = jsonencode({ operationName = "internalPipelineCreate", query = <<-Q
          mutation internalPipelineCreate { pipelineCreate(input: {projectPath: "team/task-control-demo", ref: "main",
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
    condition     = length(output.body.runners) == 8 && output.body.repository.only_allow_merge_if_pipeline_succeeds
    error_message = "The runner or the setting did not come back."
  }
  assert {
    condition     = output.body.repository.ci_pipeline_variables_minimum_override_role == "no_one_allowed"
    error_message = "A Maintainer can still set a variable for a pipeline."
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
  variables {
    repos          = merge(run.users.repos, { demo = merge(run.users.repos.demo, { developers = { team-developer = run.users.ids["team-developer"] } }) })
    group_members  = { root = { id = run.users.ids["root"], role = "owner" }, team-accepted = { id = run.users.ids["team-accepted"], role = "reporter" } }
    token_rotation = { rotate_before_days = 363 }
  }
  assert {
    condition     = length(output.other_members) + length(output.other_rules) + length(output.other_runners) == 0
    error_message = "The outputs still name something: ${jsonencode([output.other_members, output.other_rules, output.other_runners])}"
  }
}

run "every_token_is_new" {
  module { source = "./keep" }
  variables {
    value = {
      old = merge([for key, tokens in run.before.value.step_tokens : merge({ for step, token in tokens : "${key}/${step}" => token }, { "${key}/deploy" = run.before.value.deploy_tokens[key].token })]...)
      new = merge([for key, tokens in run.rotation.step_tokens : merge({ for step, token in tokens : "${key}/${step}" => token }, { "${key}/deploy" = run.rotation.deploy_tokens[key].token })]...)
    }
  }
  assert {
    condition     = length(var.value.new) == 15 && alltrue([for step, token in var.value.new : token != var.value.old[step]])
    error_message = "A token was not replaced."
  }
}

run "the_old_token_is_dead" {
  module { source = "./call" }
  variables {
    token = run.every_token_is_new.value.old["demo/push"]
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
    token = run.rotation.step_tokens.demo.push
    calls = { self = { path = "personal_access_tokens/self" } }
  }
  assert {
    condition     = output.status.self == 200
    error_message = "The new token does not work."
  }
}
