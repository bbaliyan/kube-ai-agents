#!/usr/bin/env bash
# Smoke test of the image of one stack of the task agents ($IMAGE): dotnet, node or java. Needs docker.
# The tools run, and a sample project of tests/task-stacks builds and passes its test without a network. The packages
# come from a directory that this test fills from the public registry first.
#
# Not covered here: the entrypoint, which is the same in each stack. tests/images/task-agent.sh covers it.
# Run: IMAGE=task-agent-node:local tests/images/task-agent-stack.sh node
#
# The scripts in single quotes expand in the container.
# shellcheck disable=SC2016
set -euo pipefail

: "${IMAGE:?set IMAGE}"
stack="${1:?name the stack}"
project="$(cd "$(dirname "$0")/../task-stacks/$stack" && pwd)"
run="task-agent-$stack-$$"
trap 'docker rm -f "$run-fill" "$run" >/dev/null 2>&1; docker volume rm "$run" >/dev/null 2>&1' EXIT

case "$stack" in
  dotnet)
    tools='dotnet --version'
    fill='dotnet restore --packages /tmp/packages; cp /tmp/packages/*/*/*.nupkg /files/'
    build='dotnet test -p:RestoreSources=/files' ;;
  node)
    tools='node --version; npm --version; test -s /usr/local/share/doc/node/LICENSE'
    fill='npm ci --cache /files'
    build='cp -r /files /tmp/cache; npm ci --offline --cache /tmp/cache; npm run build; npm test' ;;
  java)
    tools='java -version; mvn --version; test -x "$JAVA_HOME/bin/javac"'
    fill='mvn -B -ntp -Dmaven.repo.local=/files verify'
    build='cp -r /files /tmp/repository; mvn -B -ntp --offline -Dmaven.repo.local=/tmp/repository verify' ;;
  *) echo "unknown stack $stack" >&2; exit 2 ;;
esac

in_image() { # container name, script, docker arguments
  local name="$1" script="$2"
  shift 2
  docker create --name "$name" -v "$run:/files" "$@" --entrypoint sh "$IMAGE" -euc \
    '. /usr/local/share/task-agent/stack.sh; cp -r /project /tmp/project; cd /tmp/project; '"$script" >/dev/null
  # A copy, because the Docker host can be another machine than this one.
  docker cp -q "$project" "$name:/project"
  docker start -a "$name"
}

echo "== $stack: the packages of the sample project"
in_image "$run-fill" "$fill" --user root
echo "== $stack: the tools run, and the project builds and passes its test without a network"
in_image "$run" 'opencode --version; git --version; test "$(id -u)" = 10001; '"$tools; $build" --network none
echo "task-agent-$stack: ok"
