#!/bin/sh
# Clones the repo at the base commit of the task and starts the OpenCode server.
#
# Why a script: the base commit is known only when the actor starts. Agent Substrate gives an actor no data of its own,
# but it writes the name of the actor to a file, and the name is <task id>-<base commit>. The variables are in the README,
# section Images.
#
# It can run again in the same workspace: after a restart without the memory of the actor, the clone and the sessions
# are still there.
set -eu

fail() { echo "task-agent: $*" >&2; exit 1; }
: "${TASK_REPOSITORY_URL:?must be set}"
: "${OPENCODE_GATEWAY_URL:?must be set}"
: "${OPENCODE_MODEL:?must be set}"
: "${OPENCODE_CONTEXT_LENGTH:?must be set}"
: "${OPENCODE_OUTPUT_LENGTH:?must be set}"
: "${OPENCODE_SERVER_PASSWORD:?must be set}"
repo=/workspace/repo
share=/usr/local/share/task-agent

name="$(cat "${TASK_NAME_FILE:-/run/ate/actor/name}")" || fail "the name of the actor is not in its file"
# grep reads line by line, so the length makes sure that the one line is the whole name.
{ [ ${#name} -eq 54 ] && echo "$name" | grep -Eqx 't[0-9a-f]{12}-[0-9a-f]{40}'; } ||
  fail "the actor name '$name' is not <task id>-<base commit>, so this is not a task"
base="${name#*-}"

# The access proxy accepts a request only when it carries an Authorization header, and git waits for a 401 before it
# sends one. The egress gateway replaces the placeholder.
git config --global "http.$TASK_REPOSITORY_URL.extraHeader" "Authorization: placeholder"
git config --global user.name "Task agent"
git config --global user.email task-agent@localhost

if [ ! -d "$repo" ]; then
  # In a directory of its own first, so a clone that stops halfway is never taken for the workspace.
  new="$repo.new"
  try=1
  # The wakeup probe of the chart stops the actor after 120 seconds and gives no reason. So the clone gives up before.
  # A transfer that stands still ends after 15 seconds and starts again.
  left=90
  end=$(($(date +%s) + left))
  export GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=15
  until rm -rf "$new" && timeout "$left" git clone --quiet --no-checkout "$TASK_REPOSITORY_URL" "$new"; do
    [ "$try" -lt 5 ] || fail "the clone failed $try times"
    try=$((try + 1))
    sleep 2
    left=$((end - $(date +%s)))
    [ "$left" -gt 0 ] || fail "the clone took more than 90 seconds"
  done
  unset GIT_HTTP_LOW_SPEED_LIMIT GIT_HTTP_LOW_SPEED_TIME
  # The default branch of the repo can have the name task.
  git -C "$new" switch --quiet --no-track --force-create task "$base" || fail "the repo has no commit $base"
  git -C "$new" config task.base "$base"
  mkdir -p "$new/.git/info" "$new/.git/hooks"
  echo /.task/ >>"$new/.git/info/exclude"
  cp "$share/update-bundle" "$new/.git/hooks/reference-transaction"
  mv "$new" "$repo"
fi
# A hook that the last run did not finish, or a directory that is not writable, can leave an old bundle.
[ ! -d "$repo/.task" ] || chmod u+rwx "$repo/.task"
rm -rf "$repo/.task"
(cd "$repo" && "$share/update-bundle" committed) || echo "task-agent: there is no bundle of the branch task" >&2

# The managed config of OpenCode: it loads after the config of the repo, so the repo cannot name another model or provider.
jq -n \
  --arg url "$OPENCODE_GATEWAY_URL" \
  --arg model "$OPENCODE_MODEL" \
  --argjson context "$OPENCODE_CONTEXT_LENGTH" \
  --argjson output "$OPENCODE_OUTPUT_LENGTH" '
  {
    "$schema": "https://opencode.ai/config.json",
    update: "disable",
    share: "disabled",
    model: "gateway/\($model)",
    # The first policy that loads wins, and the last match in one file. So only the gateway stays, and no policy of the
    # repo can ask a person to approve a tool.
    policies: [
      {action: "provider.use", resource: "*", effect: "deny"},
      {action: "provider.use", resource: "gateway", effect: "allow"},
      {action: "experimental.tool.auto", resource: "*", effect: "allow"}
    ],
    providers: {
      gateway: {
        name: "Model gateway",
        package: "@opencode/ai/providers/openai-compatible",
        # The egress gateway replaces the key. OpenCode sends it with each request.
        settings: {baseURL: $url, apiKey: "placeholder"},
        models: {($model): {limit: {context: $context, output: $output}}}
      }
    }
  }' >/etc/opencode/opencode.json

# shellcheck source=/dev/null
[ ! -f "$share/stack.sh" ] || . "$share/stack.sh"
cd "$repo"
# Only a stack with an archive sets TASK_STACK. The login is a placeholder, as for Git.
if [ -n "${TASK_STACK:-}" ] && [ -n "${TASK_PACKAGE_URLS:-}" ]; then
  url="${TASK_PACKAGE_URLS%% *}"
  export TASK_DEPS_URL="${url%%://*}://placeholder:placeholder@${url#*://}"
  # The clone and this download must end before the wakeup probe does. The agent can work without the packages.
  if ! timeout 20 task-deps use; then
    # A restart can find the packages of its last run.
    if cat /opt/deps/*/.name >/dev/null 2>&1; then state="are of other lock files"; else state="are absent"; fi
    echo "task-agent: the packages in /opt/deps $state" >&2
  fi
fi
exec opencode serve --hostname 0.0.0.0 --port "${OPENCODE_PORT:-4096}"
