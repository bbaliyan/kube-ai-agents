#!/usr/bin/env bash
# Smoke test of the task-agent image ($IMAGE). Needs docker, curl and jq.
# The servers of tests/task-agent stand in for the access proxy: they answer 401 to a request without an Authorization
# header and record each request. The repo that they serve carries an OpenCode config that names another model and asks
# a person to approve each tool.
#
# Not covered here: the egress gateway that replaces the placeholders, and suspend and resume.
set -euo pipefail

: "${IMAGE:?set IMAGE}"
directory=$(cd "$(dirname "$0")/../task-agent" && pwd)
run=task-agent-$$
password=smoke-test-password
work=$(mktemp -d)
fail() { echo "FAIL: $*" >&2; exit 1; }

cleanup() {
  local status=$?
  if [ "$status" != 0 ]; then
    docker logs "$run" 2>&1 | tail -20 >&2 || true
    docker logs "$run-servers" 2>&1 | tail -40 >&2 || true
  fi
  docker rm -f "$run" "$run-servers" "$run-stalled" "$run-slow" "$run-default" >/dev/null 2>&1 || true
  docker network rm "$run" >/dev/null 2>&1 || true
  docker rmi "$run-servers" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# The records of the servers, one JSON object for each request, through a jq filter.
records() {
  docker logs "$run-servers" >"$work/records" 2>/dev/null
  jq -c "$1" "$work/records"
}

docker build --quiet --tag "$run-servers" "$directory" >/dev/null
docker network create "$run" >/dev/null
docker run -d --name "$run-servers" --network "$run" --network-alias access-proxy.test "$run-servers" >/dev/null
base=$(docker run --rm "$run-servers" cat /srv/base)

variables=(
  -e TASK_REPOSITORY_URL=http://access-proxy.test/group/shop.git
  -e TASK_PACKAGE_URLS=http://access-proxy.test/repository/shop-pypi/
  -e OPENCODE_GATEWAY_URL=http://access-proxy.test/v1 -e OPENCODE_MODEL=mock
  -e OPENCODE_CONTEXT_LENGTH=32000 -e OPENCODE_OUTPUT_LENGTH=4000
  -e OPENCODE_SERVER_PASSWORD="$password" -e OPENCODE_PORT=80
)

echo "== the tools run and the user is not root"
docker run --rm --entrypoint sh "$IMAGE" -euc '
  opencode --version; git --version; python3 --version; python3 -m pip --version; uv --version
  test "$(id -u)" != 0'

echo "== a name that is not a name of a task stops the actor"
# The first is the name of a golden actor, a UID. The last has a second line.
refused=0
while IFS= read -r name; do
  printf '%b' "$name" >"$work/bad"
  output=$(timeout 30 docker run --rm --network "$run" "${variables[@]}" -v "$work/bad:/run/ate/actor/name:ro" "$IMAGE" 2>&1) \
    && fail "the entrypoint accepted the name '$name'"
  grep -q 'is not <task id>-<base commit>' <<<"$output" || fail "the name '$name' failed for another reason: $output"
  refused=$((refused + 1))
done <<NAMES
0f8fad5b-d9cb-469f-a165-70867728950e
t0123456789ab
t0123456789ab-${base%?}
t0123456789ab-${base}0
T0123456789ab-$base
t0123456789ab-$base\\nx
NAMES
[ "$refused" = 6 ] || fail "$refused names were tried, not 6"
[ -z "$(records '.method // empty')" ] || fail "an actor with a bad name reached the git host"

printf 't0123456789ab-%s' "$base" >"$work/name"
# These two run until the clone gives up. The check is at the end.
for host in stalled slow; do
  docker run -d --name "$run-$host" --network "$run" "${variables[@]}" -e "TASK_REPOSITORY_URL=http://access-proxy.test/group/$host.git" \
    -v "$work/name:/run/ate/actor/name:ro" "$IMAGE" >/dev/null
done

echo "== the clone ends on the branch task at the base commit"
docker run -d --name "$run" --network "$run" -p 127.0.0.1::80 "${variables[@]}" -v "$work/name:/run/ate/actor/name:ro" "$IMAGE" >/dev/null
api() {
  local path=$1 port
  shift
  port=$(docker port "$run" 80/tcp | head -1 | cut -d: -f2)
  curl -fsS -u "opencode:$password" -H 'Content-Type: application/json' "$@" "http://127.0.0.1:$port$path"
}
ready() {
  for _ in $(seq 120); do
    api /api/info >/dev/null 2>&1 && return
    [ "$(docker inspect -f '{{.State.Running}}' "$run")" = true ] || break
    sleep 0.5
  done
  fail "the server did not answer"
}
in_repo() { docker exec -w /workspace/repo "$run" "$@"; }
ready
[ "$(in_repo git rev-parse HEAD refs/heads/task | sort -u)" = "$base" ] || fail "the branch task is not at the base commit"
[ "$(in_repo git symbolic-ref HEAD)" = refs/heads/task ] || fail "the workspace is not on the branch task"
[ -z "$(in_repo git status --porcelain)" ] || fail "the workspace is not clean"

echo "== a repo whose default branch is task starts too"
docker run -d --name "$run-default" --network "$run" "${variables[@]}" -e TASK_REPOSITORY_URL=http://access-proxy.test/group/default-task.git \
  -v "$work/name:/run/ate/actor/name:ro" "$IMAGE" >/dev/null
for _ in $(seq 60); do
  docker exec "$run-default" test -e /etc/opencode/opencode.json && break
  sleep 0.5
done
[ "$(docker exec -w /workspace/repo "$run-default" git rev-parse HEAD refs/heads/task | sort -u)" = "$base" ] ||
  fail "the branch task is not at the base commit: $(docker logs "$run-default" 2>&1 | tail -3)"
docker rm -f "$run-default" >/dev/null

echo "== the model of the values is used and no step waits for an approval"
session=$(api /api/session -d '{}' | jq -er .data.id)
api "/api/session/$session/prompt" -d '{"text":"run the steps"}' >/dev/null
for _ in $(seq 60); do
  idle=$(api "/api/session/$session/message" | jq -r '[.data[] | select(.type == "idle")][0].outcome // empty')
  [ -z "$idle" ] || break
  sleep 0.5
done
[ "$idle" = succeeded ] ||
  fail "the turn did not end: '$idle', approvals that wait: $(api /api/permission/request | jq -c .data)"
steps=$(api "/api/session/$session/message" | jq '[.data[] | select(.type == "assistant") | .content[] | select(.type == "tool" and .state.metadata.exit == 0)] | length')
[ "$steps" = 3 ] || fail "$steps of 3 steps ran"
requests=$(records 'select(.model_request.tools != null) | .model_request | {model, output: (.max_tokens // .max_completion_tokens)}' | sort -u)
[ "$requests" = '{"model":"mock","output":4000}' ] || fail "a request has another model or output limit: $requests"
context=$(api /api/model | jq -c '[(.data // .)[] | {provider: .providerID, id, context: .limit.context}]')
[ "$context" = '[{"provider":"gateway","id":"mock","context":32000}]' ] || fail "OpenCode has other models: $context"

echo "== the bundle follows the branch"
check_bundle() {
  local expected
  expected=$(in_repo git rev-parse refs/heads/task)
  api /api/fs/read/.task/bundle >"$work/bundle" || fail "$1: there is no bundle"
  docker cp -q "$work/bundle" "$run:/tmp/bundle"
  [ "$(in_repo git bundle list-heads /tmp/bundle)" = "$expected refs/heads/task" ] || fail "$1: the bundle does not hold only the branch task"
  # The header of a bundle ends with an empty line. A line with "-" is a prerequisite.
  [ "$(grep -aom1 '^-[0-9a-f]\{40\}' "$work/bundle")" = "-$base" ] || fail "$1: the prerequisite is not the base commit"
}
check_bundle "a commit in a session"
in_repo git commit --quiet --amend -m 'feat: another text'
check_bundle "an amend"
in_repo git commit --quiet --allow-empty -m 'second' && in_repo git reset --quiet --hard HEAD~1
check_bundle "a reset"
[ -z "$(in_repo git status --porcelain)" ] || fail "the bundle shows up in git status"
in_repo sh -euc 'git checkout --quiet -b fix; git commit --quiet --allow-empty -m renamed; git branch -M task'
check_bundle "a rename to task"
in_repo sh -euc 'git checkout --quiet -b fix; git commit --quiet --allow-empty -m pushed; git push --quiet . +HEAD:refs/heads/task; git checkout --quiet task; git branch -D fix'
check_bundle "a push to task"

echo "== there is no bundle when the hook cannot make a right one"
no_bundle() {
  [ -z "$(in_repo sh -c 'ls -A .task 2>/dev/null')" ] || fail "$1: there is still a file: $(in_repo ls -A .task)"
}
head=$(in_repo git rev-parse HEAD)
in_repo git branch -m other
no_bundle "the branch has another name"
in_repo git branch -m task
check_bundle "the branch has its name again"
in_repo sh -euc 'git checkout --quiet --detach; git branch -D task'
no_bundle "the branch is gone"
in_repo git checkout --quiet -B task "$head"
check_bundle "the branch is back"
# A history that does not hold the base commit.
in_repo sh -euc 'git checkout --quiet --orphan start; git commit --quiet -m start; git branch -M task'
no_bundle "the base commit is not in the branch"
in_repo git reset --quiet --hard "$head"
check_bundle "the base commit is in the branch again"
# A full disk or another fault of git bundle.
in_repo sh -euc 'mkdir /tmp/broken; printf "#!/bin/sh\n[ \"\$2\" != create ] || { echo half >\"\$4\"; exit 1; }\nexec /usr/bin/git \"\$@\"\n" >/tmp/broken/git
  chmod +x /tmp/broken/git; sed -i "2i PATH=/tmp/broken:\$PATH" .git/hooks/reference-transaction
  git commit --quiet --allow-empty -m full; sed -i 2d .git/hooks/reference-transaction'
no_bundle "git bundle fails"
in_repo git commit --quiet --amend --allow-empty -m 'after the fault'
check_bundle "the fault is gone"
# The hook cannot remove the old bundle here, so the start does.
in_repo sh -euc 'chmod a-w .task; git commit --quiet --allow-empty -m "not in the bundle"'

echo "== a restart keeps the work and the sessions"
head=$(in_repo git rev-parse HEAD)
docker restart --time 5 "$run" >/dev/null
ready
[ "$(in_repo git rev-parse refs/heads/task)" = "$head" ] || fail "the restart lost the commit"
check_bundle "a start after a directory that was not writable"
api "/api/session/$session" >/dev/null || fail "the restart lost the session"

echo "== the project builds and its tests run, with pip and with uv"
in_repo sh -euc '. /usr/local/share/task-agent/stack.sh
  python3 -m venv /tmp/venv
  /tmp/venv/bin/pip install --quiet ".[test]"
  /tmp/venv/bin/pytest -q'
in_repo sh -euc '. /usr/local/share/task-agent/stack.sh
  uv build --quiet --out-dir /tmp/dist
  uv run --quiet --extra test pytest -q'

echo "== the tools of a session have the package variables"
environment=$(in_repo sh -c 'tr "\0" "\n" </proc/1/environ')
grep -q '^UV_DEFAULT_INDEX=http://placeholder:placeholder@access-proxy.test/' <<<"$environment" ||
  fail "the server does not have the package variables"

echo "== git, the model provider, pip and uv send the header on each request, the first one included"
for client in git/ pip/ uv/ opencode/; do
  first=$(records "select(.method != null and (.agent | startswith(\"$client\"))) | .authorization != null" | uniq)
  [ "$first" = true ] || fail "$client: no request, or one without the header: '$first'"
done
missing=$(records 'select(.method != null and .authorization == null)')
[ -z "$missing" ] || fail "requests without the header: $missing"

echo "== a clone that stands still or does not end stops the actor before the wakeup probe does"
for host in stalled slow; do
  [ "$(timeout 100 docker wait "$run-$host")" = 1 ] || fail "$host: the clone did not give up"
  seconds=$(docker inspect "$run-$host" | jq '.[0].State | [.FinishedAt, .StartedAt] | map(sub("[.][0-9]+"; "") | fromdateiso8601) | .[0] - .[1]')
  [ "$seconds" -le 105 ] || fail "$host: the clone gave up after $seconds seconds"
done
[ "$(records 'select(.stalled)' | wc -l)" -gt 1 ] || fail "a clone that stood still did not start again"
echo "task-agent: ok"
