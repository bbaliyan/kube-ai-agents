#!/usr/bin/env bash
# Starts a GitLab of its own in Docker, runs `tofu test` against it, then removes it.
# Why a script: a server, a test and a clean-up in order need a sequence, and no declarative tool gives one.
# Needs docker, tofu and curl, and about 4 GB of memory. GITLAB_VERSION picks another release.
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
tokens="$(tofu -chdir="$here/people" output -json -state="$work/people.tfstate" tokens)"

# The two parts use different groups, so they run at the same time.
consumer() {
  export TF_VAR_tokens="$tokens"
  tofu -chdir="$here" apply -no-color -auto-approve -state="$work/consumer.tfstate" || return 1
  # The exit code is 2 when the plan has a change.
  tofu -chdir="$here" plan -no-color -detailed-exitcode -state="$work/consumer.tfstate" || { echo "The second plan is not empty" >&2; return 1; }
  tofu -chdir="$here" destroy -no-color -auto-approve -state="$work/consumer.tfstate"
}
consumer >"$work/consumer.log" 2>&1 &
consumer_pid=$!
failed=0
tofu -chdir="$here" test -no-color || failed=1
if wait "$consumer_pid"; then echo "The consumer without administrator rights has an empty second plan, and the destroy works"; else cat "$work/consumer.log" >&2; failed=1; fi
echo "The tests took $((SECONDS - started)) seconds, and GitLab has $(docker stats --no-stream --format '{{.MemUsage}}' "$container")"
[ "$failed" = 0 ]
