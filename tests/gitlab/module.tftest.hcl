run "people" {
  module { source = "./people" }
}

run "apply" {
  assert {
    condition     = length(output.tasks.step_tokens) == 4 && length(output.tasks.runner_tokens) == 7
    error_message = "A token is missing."
  }
}
