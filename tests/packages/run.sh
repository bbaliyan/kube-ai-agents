#!/usr/bin/env bash
# The packages of a sample project for each stack, with the real package managers: list, approve, resolve, fill, `task-deps`
# of the image, and a build with no network. Needs docker, the images task-tools:local and task-agent-<stack>:local, and
# access to the public registries.
# Why a script: the steps run in two images one after the other, and no declarative tool gives this sequence.
# Run: make test-packages, or tests/packages/run.sh <stack>...
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
stacks=("$@")
[ $# -gt 0 ] || stacks=(dotnet node java)
run="packages-$$-$RANDOM"
logs="$(mktemp -d)"
cleanup() {
  status=$?
  docker ps --all --quiet --filter "label=$run" | xargs -r docker rm --force >/dev/null 2>&1 || true
  docker volume ls --quiet --filter "label=$run" | xargs -r docker volume rm >/dev/null 2>&1 || true
  docker network rm "$run" >/dev/null 2>&1 || true
  rm -rf "$logs"
  exit "$status"
}
trap cleanup EXIT

docker network create "$run" >/dev/null
docker volume create --label "$run" "$run" >/dev/null
in_docker() { docker run --rm --label "$run" --volume "$run:/run/packages" "$@"; }
# The files go in as a copy, because the Docker host can be another machine than this one.
tar -C "$here/.." -cf - packages pipelines | in_docker --interactive --user 0 task-tools:local tar -xf - -C /run/packages --no-same-owner
docker run --detach --label "$run" --volume "$run:/run/packages" --network "$run" --network-alias packages.demo.svc \
  task-tools:local python3 /run/packages/packages/registry.py >/dev/null

stack_run() {
  local stack="$1" digest index="" own=http://packages.demo.svc:8080
  [ "$stack" != dotnet ] || index=/v3/index.json
  step() { in_docker --user 0 --network "$run" --workdir "/run/packages/$stack/job" "$@"; }

  in_docker --user 0 --env STACK="$stack" --env PYTHONPATH=/run/packages/pipelines --workdir /run/packages/packages \
    task-tools:local python3 -B -m unittest approved
  digest="$(in_docker task-tools:local sha256sum "/run/packages/$stack/job/list/request.json" | cut -d' ' -f1)"
  settings=(--env TASK_APPROVE="$digest" --env TASK_REGISTRY_URL="$own/$stack$index")

  step "${settings[@]}" --env TASK_RESOLVE_SANDBOX="${TASK_RESOLVE_SANDBOX:-bash /run/packages/packages/sandbox.sh}" \
    --entrypoint python3 "task-agent-$stack:local" -I -B approve/task-tools.pyz resolve
  step "${settings[@]}" --env TASK_STORE_READ_URL="$own/store/$stack/" --env TASK_STORE_UPLOAD_URL="$own/upload/$stack/" \
    --env TASK_STORE_TOKEN_FILE=/tmp/token task-tools:local sh -c 'echo upload-token >/tmp/token; task-tools fill && task-tools fill'

  # The workspace of an agent: it gets the lock files for its commit, and then it builds without a network.
  docker volume create --label "$run" "$run-$stack-deps" >/dev/null
  docker volume create --label "$run" "$run-$stack-work" >/dev/null
  workspace=(--volume "$run-$stack-deps:/opt/deps" --volume "$run-$stack-work:/workspace" --entrypoint sh "task-agent-$stack:local" -euc)
  # shellcheck disable=SC2016
  in_docker --network "$run" --env TASK_DEPS_URL="$own/store/$stack/" "${workspace[@]}" '
    git config --global user.name test
    git config --global user.email test@example.test
    git init --quiet . && git commit --quiet --allow-empty --message base && git config task.base "$(git rev-parse HEAD)"
    cp -r "/run/packages/packages/$TASK_STACK/." . && git add . && git commit --quiet --message packages
    task-deps pull && git commit --quiet --message locks && task-deps use'
  # shellcheck disable=SC2016
  in_docker --network none "${workspace[@]}" '
    . /usr/local/share/task-agent/stack.sh
    case "$TASK_STACK" in
      dotnet) dotnet build src/Shop.Api && dotnet test tests/Shop.Tests ;;
      node) npm ci --ignore-scripts && npm test ;;
      java) mvn -B -ntp verify ;;
    esac
    [ -z "$(git status --porcelain --untracked-files=no)" ] || { git status; exit 1; }'
}

pids=()
for stack in "${stacks[@]}"; do
  (stack_run "$stack") >"$logs/$stack" 2>&1 &
  pids+=("$!")
done
failed=0
for index in "${!pids[@]}"; do
  if wait "${pids[$index]}"; then result=ok; else result=FAIL failed=1; fi
  tail -n "${LINES_OF_LOG:-40}" "$logs/${stacks[$index]}"
  echo "packages of ${stacks[$index]}: $result"
done
exit "$failed"
