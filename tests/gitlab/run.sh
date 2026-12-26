#!/usr/bin/env bash
# Starts a GitLab of its own in Docker, runs `tofu test` against it, then removes it.
# Why a script: a server, a test and a clean-up in order need a sequence, and no declarative tool gives one.
# Needs docker, tofu, curl and jq, and about 4 GB of memory. GITLAB_VERSION picks another release.
# Run: tests/gitlab/run.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
# renovate: datasource=docker depName=gitlab/gitlab-ce
image="gitlab/gitlab-ce:${GITLAB_VERSION:-19.7.0}-ce.0"
token="glpat-$(od -An -N10 -tx1 /dev/urandom | tr -d ' \n')"
# The Dev box caps and removes the containers on this network.
network="${KIND_EXPERIMENTAL_DOCKER_NETWORK:-bridge}"
container=""
work="$(mktemp -d)"

cleanup() {
  local status=$?
  [ -z "$container" ] || docker rm --force --volumes "$container" >/dev/null 2>&1 || true
  rm -rf "$work"
  exit "$status"
}
trap cleanup EXIT

# The files go in as a copy, because the Docker host can be another machine than this one.
container="$(docker create --network "$network" --memory 5g --shm-size 256m --publish 127.0.0.1::80 \
  --env TEST_ADMIN_TOKEN="$token" "$image")"
docker cp "$here/gitlab.rb" "$container:/etc/gitlab/gitlab.rb" >/dev/null
docker cp "$here/seed.rb" "$container:/opt/gitlab/embedded/service/gitlab-rails/db/fixtures/production/999_test.rb" >/dev/null
docker start "$container" >/dev/null
url="http://$(docker port "$container" 80/tcp | head -n 1)"

# GitLab needs some minutes, so the downloads happen now.
tofu -chdir="$here/people" init -no-color -input=false >/dev/null
tofu -chdir="$here" init -no-color -input=false >/dev/null
tofu -chdir="$here/late" init -no-color -input=false >/dev/null
# The consumer that moves gets a copy, because its moved blocks hold the IDs of the people.
mkdir -p "$work/copy/tests"
cp -R "$here/../../tofu" "$here/../../pipelines" "$work/copy/"
cp -R "$here" "$work/copy/tests/gitlab"
moving="$work/copy/tests/gitlab"
tofu -chdir="$moving/old" init -no-color -input=false >/dev/null

not_started() { docker logs --tail 30 "$container" >&2; echo "GitLab did not start" >&2; exit 1; }
started=$SECONDS
until curl --silent --fail --max-time 5 --output /dev/null --header "PRIVATE-TOKEN: $token" "$url/api/v4/user"; do
  [ "$(docker inspect --format '{{.State.Running}}' "$container")" = true ] || not_started
  [ $((SECONDS - started)) -lt 600 ] || not_started
  sleep 2
done
echo "GitLab answered after $((SECONDS - started)) seconds, with $(docker stats --no-stream --format '{{.MemUsage}}' "$container")"

started=$SECONDS
export GITLAB_BASE_URL="$url/api/v4/" GITLAB_TOKEN="$token" TF_VAR_gitlab_url="$url" TF_VAR_token="$token"
tofu -chdir="$here/people" apply -no-color -auto-approve -state="$work/people.tfstate" >"$work/people.log" || { cat "$work/people.log" >&2; exit 1; }
TF_VAR_tokens="$(tofu -chdir="$here/people" output -json -state="$work/people.tfstate" tokens)"
TF_VAR_user_ids="$(tofu -chdir="$here/people" output -json -state="$work/people.tfstate" user_ids)"
export TF_VAR_tokens TF_VAR_user_ids

want() { # what it means, path of the API, jq condition
  local body
  body="$(curl --silent --show-error --max-time 60 --header "PRIVATE-TOKEN: $token" "$url/api/v4/$2")"
  jq -e "$3" <<<"$body" >/dev/null || { echo "Wrong: $1. GitLab says: $body" >&2; return 1; }
}
gitlab() { curl --silent --show-error --fail --max-time 60 --header "PRIVATE-TOKEN: $token" "$url/api/v4/$1"; } # path of the API
work_is_there() { # group, SHA of the commit, ID of the issue
  want "the commit is gone" "projects/$1%2Fdemo/repository/commits?ref_name=main" "any(.id == \"$2\")" &&
    want "the issue is gone" "projects/$1%2Fdemo/issues?state=opened" "any(.id == $3)" &&
    want "the audit issue is not closed" "projects/$1%2Fdemo/issues?state=closed" 'any(.title == "Audit record of the task agents")' &&
    want "a text is gone" "projects/$1%2Fdemo" '.description == "The work of the team" and .merge_commit_template == "merge %{title}"
      and .squash_commit_template == "squash %{title}" and .suggestion_commit_message == "suggestion"'
}
# GitLab protects main in a background job. On a slow GitLab the job comes after the rules of the module, or never. The
# result must be the same, and a Developer must not be able to push at any time.
main_is_closed() {
  local status
  want "the rules of the repo" "projects/late%2Frepository/protected_branches" \
    'map([.name, .push_access_levels[].access_level, .merge_access_levels[].access_level]) | sort == [["mai*", 0, 0], ["main", 0, 40]]' &&
    want "the rules of the shared project" "projects/late%2Fpipelines/protected_branches" \
      'map([.name, .push_access_levels[].access_level, .merge_access_levels[].access_level]) | sort == [["mai*", 0, 0], ["main", 40, 40]]' &&
    want "the first file is missing" "projects/late%2Frepository/repository/files/FIRST.md?ref=main" '.file_path == "FIRST.md"' || return 1
  status="$(curl --silent --max-time 60 --output /dev/null --write-out '%{http_code}' --header "PRIVATE-TOKEN: $token" --header "Sudo: team-developer" \
    --json '{"branch": "main", "commit_message": "x", "actions": [{"action": "create", "file_path": "x", "content": "x"}]}' \
    "$url/api/v4/projects/late%2Frepository/repository/commits")"
  [ "$status" = 403 ] || { echo "A Developer pushed to main: $status" >&2; return 1; }
}
jobs_of_gitlab() { docker exec "$container" pkill "-$1" -f '^sidekiq [0-9]'; } # STOP or CONT
late_protection() {
  jobs_of_gitlab STOP
  local start closed=0
  if timeout 120 tofu -chdir="$here/late" apply -no-color -auto-approve -state="$work/late.tfstate" &&
    want "no job waits, so this proves nothing" sidekiq/job_stats '.jobs.enqueued > 0' && main_is_closed; then closed=1; fi
  jobs_of_gitlab CONT
  [ "$closed" = 1 ] || return 1
  start=$SECONDS
  # The job that protects main also makes the event of the push.
  until want "a job still waits" sidekiq/job_stats '.jobs.enqueued == 0' 2>/dev/null &&
    want "the push has no event" "projects/late%2Frepository/events?action=pushed" 'length > 0' 2>/dev/null; do
    [ $((SECONDS - start)) -lt 120 ] || { echo "The jobs of GitLab did not end" >&2; return 1; }
    sleep 1
  done
  main_is_closed
}
# From the version for one repo. Every object of the old state must move and stay. New are the runners and the tokens that
# the old version did not have. An update is allowed only for the place of the CI files.
move() { # state
  local old id
  tofu -chdir="$moving/old" apply -no-color -auto-approve -state="$1" || return 1
  old="$(jq '[.resources[] | select(.mode == "managed") | .instances[]] | length' "$1")"
  for id in $(jq -r '."existing-maintainer", ."existing-developer"' <<<"$TF_VAR_user_ids"); do
    printf 'moved {\n  from = module.tasks.module.repo["demo"].gitlab_project_membership.people["pipelines/%s"]\n  to   = module.tasks.gitlab_project_membership.readers["%s"]\n}\n' "$id" "$id"
  done >"$moving/people_moved.tf"
  tofu -chdir="$moving" plan -no-color -state="$1" -out="$work/move.plan" || return 1
  tofu -chdir="$moving" show -json "$work/move.plan" >"$work/move.json"
  jq -e --argjson old "$old" '[.resource_changes[] | select(.mode == "managed")]
    | ([.[] | select(.change.actions == ["no-op"] or .change.actions == ["update"])] | length == $old)
      and ([.[] | select(.change.actions | index("delete") or index("forget"))] == [])
      and ([.[] | select(.change.actions == ["update"]).address] | sort == [
        "module.tasks.gitlab_repository_files.pipelines",
        "module.tasks.module.repo[\"demo\"].module.project[\"control\"].gitlab_project.this",
        "module.tasks.module.repo[\"demo\"].module.project[\"repository\"].gitlab_project.this"])
      and ([.[] | select(.change.actions == ["create"]).address | select(contains("\"shop\"") | not)] | sort == [
        "module.tasks.module.repo[\"demo\"].gitlab_project_access_token.report[\"control\"]",
        "module.tasks.module.repo[\"demo\"].gitlab_project_access_token.report[\"repository\"]",
        "module.tasks.module.repo[\"demo\"].gitlab_user_runner.step[\"fill\"]",
        "module.tasks.module.repo[\"demo\"].gitlab_user_runner.step[\"resolve\"]"])' "$work/move.json" ||
    { echo "The move from one repo changes more than it should" >&2; return 1; }
}
# The module knows the ID of a bot that it made only after the first apply. `tofu test` cannot expect an error of a module
# inside the module.
bot_in_the_wrong_place() { # state
  local id output
  id="$(jq -er '[.resources[] | select(.type == "gitlab_instance_service_account") | .instances[] | select(.attributes.username | endswith("-demo"))][0].attributes.service_account_id' "$1")" || return 1
  if output="$(TF_VAR_shop_developers="{\"wrong\": $id}" tofu -chdir="$moving" plan -no-color -state="$1" 2>&1)"; then
    echo "The bot of one repo can be a developer of another repo" >&2
    return 1
  fi
  grep -q "cannot be a maintainer, a developer" <<<"$output" || { echo "$output" >&2; return 1; }
}
# The parts use different groups, so they run at the same time.
consumer() { # directory, group, archived or kept
  export TF_VAR_group="$2"
  local state="$work/$2.tfstate" commit issue
  commit="$(gitlab "projects/$2%2Fdemo/repository/commits/main" | jq -er .id)" || return 1
  issue="$(gitlab "projects/$2%2Fdemo/issues" | jq -er '.[] | select(.title == "Work").id')" || return 1
  if [ "$1" = "$moving" ]; then
    export TF_VAR_administrator=true
    move "$state" || return 1
  fi
  tofu -chdir="$1" apply -no-color -auto-approve -state="$state" || return 1
  # The exit code is 2 when the plan has a change.
  tofu -chdir="$1" plan -no-color -detailed-exitcode -state="$state" || { echo "The second plan is not empty" >&2; return 1; }
  tofu -chdir="$1" output -json -state="$state" reports | jq -e '. == []' || { echo "The reports are not empty" >&2; return 1; }
  if [ "$1" = "$moving" ]; then bot_in_the_wrong_place "$state" || return 1; fi
  if [ "$3" = kept ]; then
    TF_VAR_repos='["demo"]' tofu -chdir="$1" apply -no-color -auto-approve -state="$state" || return 1
    want "the repo that left is not archived" "projects/$2%2Fshop" .archived &&
      want "the other repo changed" "projects/$2%2Fdemo" '.archived == false' || return 1
    tofu -chdir="$1" state rm -state="$state" 'module.tasks.module.repo["demo"].module.project["repository"].gitlab_project.this' || return 1
  fi
  tofu -chdir="$1" destroy -no-color -auto-approve -suppress-forget-errors -state="$state" || return 1
  work_is_there "$2" "$commit" "$issue" || return 1
  if [ "$3" = kept ]; then
    want "the repo is archived" "projects/$2%2Fdemo" '.archived == false and .marked_for_deletion_on == null'
  else
    want "the repo is not archived" "projects/$2%2Fdemo" '.archived and .marked_for_deletion_on == null'
  fi
}
# It stops the jobs of the whole GitLab, so it runs alone.
if late_protection >"$work/late.log" 2>&1; then echo "late protection: pass"; else cat "$work/late.log" >&2; exit 1; fi
consumer "$moving" existing archived >"$work/existing.log" 2>&1 &
existing_pid=$!
consumer "$here" kept kept >"$work/kept.log" 2>&1 &
kept_pid=$!
failed=0
tofu -chdir="$here" test -no-color || failed=1
if wait "$existing_pid"; then echo "consumer existing: pass"; else cat "$work/existing.log" >&2; failed=1; fi
if wait "$kept_pid"; then echo "consumer kept: pass"; else cat "$work/kept.log" >&2; failed=1; fi
echo "The tests took $((SECONDS - started)) seconds, and GitLab has $(docker stats --no-stream --format '{{.MemUsage}}' "$container")"
[ "$failed" = 0 ]
