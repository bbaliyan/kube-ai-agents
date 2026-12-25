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
# The parts use different groups, so they run at the same time.
consumer() { # group, archived or kept
  export TF_VAR_group="$1"
  local state="$work/$1.tfstate" commit issue
  commit="$(gitlab "projects/$1%2Fdemo/repository/commits/main" | jq -er .id)" || return 1
  issue="$(gitlab "projects/$1%2Fdemo/issues" | jq -er '.[] | select(.title == "Work").id')" || return 1
  tofu -chdir="$here" apply -no-color -auto-approve -state="$state" || return 1
  # The exit code is 2 when the plan has a change.
  tofu -chdir="$here" plan -no-color -detailed-exitcode -state="$state" || { echo "The second plan is not empty" >&2; return 1; }
  if [ "$2" = kept ]; then tofu -chdir="$here" state rm -state="$state" 'module.tasks.gitlab_project.this["repository"]' || return 1; fi
  tofu -chdir="$here" destroy -no-color -auto-approve -suppress-forget-errors -state="$state" || return 1
  work_is_there "$1" "$commit" "$issue" || return 1
  if [ "$2" = kept ]; then
    want "the repo is archived" "projects/$1%2Fdemo" '.archived == false and .marked_for_deletion_on == null'
  else
    want "the repo is not archived" "projects/$1%2Fdemo" '.archived and .marked_for_deletion_on == null'
  fi
}
consumer existing archived >"$work/existing.log" 2>&1 &
existing_pid=$!
consumer kept kept >"$work/kept.log" 2>&1 &
kept_pid=$!
failed=0
tofu -chdir="$here" test -no-color || failed=1
if wait "$existing_pid"; then echo "consumer existing: pass"; else cat "$work/existing.log" >&2; failed=1; fi
if wait "$kept_pid"; then echo "consumer kept: pass"; else cat "$work/kept.log" >&2; failed=1; fi
echo "The tests took $((SECONDS - started)) seconds, and GitLab has $(docker stats --no-stream --format '{{.MemUsage}}' "$container")"
[ "$failed" = 0 ]
