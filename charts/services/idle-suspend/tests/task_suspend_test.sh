#!/usr/bin/env bash
# Runs files/task-suspend.sh with the config that the chart renders, against stubs of kubectl-ate and curl.
# The stubs exist because the script needs a control plane and the Kubernetes API, which the checks do not have.
# Needs helm, jq, bash and python3 with PyYAML (all in the kube-devenv image).
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$here/../../../.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/bin" "$work/config" "$work/account"
echo token >"$work/account/token"
fail() { echo "FAIL: $*" >&2; cat "$work/out" >&2; exit 1; }

cat >"$work/bin/kubectl-ate" <<'STUB'
#!/usr/bin/env bash
# $STATE/actors is the list of the server. A file $STATE/fail.<verb> or $STATE/fail.suspend.<actor> makes a call fail.
set -eu
options=" $*"
while [ "${1#--}" != "$1" ]; do [ "$1" = --preview ] && shift || shift 2; done
case "$1 $2" in
  "get actors")
    [[ "$options" == *' --endpoint dns:///api.ate-system.svc:443 '* ]] || { echo "stub: no endpoint, so this needs a port-forward" >&2; exit 2; }
    [ ! -e "$STATE/fail.list" ] || { echo "rpc error: code = Unavailable" >&2; exit 1; }; cat "$STATE/actors" ;;
  "get actor") [ ! -e "$STATE/fail.get" ] || { echo "rpc error: code = Unavailable" >&2; exit 1; }
    [ ! -e "$STATE/gone" ] || { echo "Error: failed to get actor: rpc error: code = NotFound desc = no such actor" >&2; exit 1; }
    # $STATE/changed is a jq change of the actor since the list.
    jq -e --arg name "$3" '.actors[] | select(.metadata.name == $name)' "$STATE/actors" | jq "$(cat "$STATE/changed" 2>/dev/null || echo .)" ;;
  "delete actor") echo "$3" >>"$STATE/deleted" ;;
  "suspend actor") [ ! -e "$STATE/fail.suspend.$3" ] || { echo "rpc error: code = Internal" >&2; exit 1; }; echo "$3 $4 $5 $6 $7" >>"$STATE/suspended" ;;
  *) echo "stub: unexpected $*" >&2; exit 2 ;;
esac
STUB
cat >"$work/bin/curl" <<'STUB'
#!/usr/bin/env bash
# The task records, or the gate of the tasks: a turn runs in each actor of $STATE/busy, and none has a last activity.
set -eu
out=/dev/stdout actor="" url="" login=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -H) actor="${2##*/}"; shift 2 ;;
    -K) login="$(cat)"; shift 2 ;;
    http*) url="$1"; shift ;;
    *) shift ;;
  esac
done
case "$url" in
  https://kubernetes.default.svc/apis/bbaliyan.github.io/v1alpha1/namespaces/shop/agenttasks)
    [ "$login" = 'header = "Authorization: Bearer token"' ] || { echo "stub: no token" >&2; exit 2; }
    [ ! -e "$STATE/fail.records" ] || { echo "curl: (22) 403" >&2; exit 22; }
    cat "$STATE/records" >"$out" ;;
  http://shop-task-gate.shop.svc:8082/api/session/active)
    [ ! -e "$STATE/fail.probe.$actor" ] || { echo "curl: (22) 503" >&2; exit 22; }
    grep -qx "$actor" "$STATE/busy" && echo '{"data":{"ses_1":{}}}' || echo '{"data":{}}' ;;
  'http://shop-task-gate.shop.svc:8082/api/session?limit=1') echo '{"data":[]}' ;;
  *) echo "stub: unexpected $url" >&2; exit 2 ;;
esac
STUB
chmod +x "$work/bin/"*

helm template shop-idle-suspend "$here/.." --namespace shop -f "$root/tests/values/idle-suspend/tasks.yaml" >"$work/rendered"
python3 - "$work" <<'PY'
import pathlib, shlex, sys, yaml
work = pathlib.Path(sys.argv[1])
docs = [d for d in yaml.safe_load_all(open(work / "rendered")) if d]
for key, value in next(d for d in docs if d["kind"] == "ConfigMap")["data"].items():
    (work / "config" / key).write_text(value)
container = next(d for d in docs if d["kind"] == "CronJob")["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
assert container["command"] == ["bash", "/config/task-suspend.sh"], container["command"]
(work / "env").write_text("".join(f"export {e['name']}={shlex.quote(e['value'])}\n" for e in container["env"]))
PY
# shellcheck source=/dev/null
. "$work/env"
export CONFIG_DIR="$work/config" API_ACCOUNT="$work/account" PROBE_PASSWORD_FILE="$work/config/probe.password" STATE="$work/state"

base=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
actor() { printf 't%012x-%s' "$1" "$base"; }
ago() { jq -nr --argjson s "$1" 'now - $s | floor | todate'; }
# Task <n>: a running actor and its valid record. add <n> [jq change of the actor] [jq change of the record]
reset() { rm -rf "$STATE"; mkdir "$STATE"; echo '{}' >"$STATE/actors"; echo '{"kind":"AgentTaskList","items":[]}' >"$STATE/records"; touch "$STATE/busy" "$STATE/suspended"; }
add() {
  local name uid="uid-$1"
  name="$(actor "$1")"
  jq --arg name "$name" --arg uid "$uid" --arg updated "$(ago 300)" \
    ".actors += [{metadata: {name: \$name, uid: \$uid, updateTime: \$updated}, status: {state: \"ACTOR_STATE_RUNNING\"}} | ${2:-.}]" "$STATE/actors" >"$work/new" && mv "$work/new" "$STATE/actors"
  jq --arg id "${name%%-*}" --arg uid "$uid" --arg base "$base" --arg expires "$(ago -3600)" \
    ".items += [{metadata: {name: \$id}, spec: {actorUID: \$uid, baseCommit: \$base, expiresAt: \$expires}} | ${3:-.}]" "$STATE/records" >"$work/new" && mv "$work/new" "$STATE/records"
}
run() { PATH="$work/bin:$PATH" bash "$CONFIG_DIR/task-suspend.sh" >"$work/out" 2>&1; }
# expect <name> <exit code 0 or 1> <the numbers of the suspended actors>
expect() {
  local code=0 want=""
  run || code=1
  for n in $3; do want="$want$(actor "$n") -a shop --mode async"$'\n'; done
  [ "$(sort "$STATE/suspended")" = "$(printf '%s' "$want" | sort)" ] || fail "$1: suspended: $(cat "$STATE/suspended")"
  [ "$code" = "$2" ] || fail "$1: exit code $code, not $2"
  echo "ok: $1"
}
# Every actor is busy, so only a rule of the tasks can suspend one.
busy() { for n in "$@"; do actor "$n" >>"$STATE/busy"; echo >>"$STATE/busy"; done; }

reset; add 1; busy 1
expect "a busy actor with a valid record stays" 0 ""

reset; add 1 . empty; add 2; busy 1 2
expect "an actor with no record is suspended while it is busy, and another task stays" 0 "1"

reset; add 1 . ".spec.expiresAt = \"$(ago 1)\""; add 2 . ".spec.expiresAt = null"; add 3 . '.spec.expiresAt = "2026-13-45T00:00:00Z"'; busy 1 2 3
expect "an actor with an expired record, or one with no valid time, is suspended while it is busy" 0 "1 2 3"

# The same moment in another zone: 2 hours ahead of UTC, one minute ago and in one minute.
zone() { jq -nr --argjson s "$1" 'now + 7200 - $s | floor | todate | sub("Z$"; ".5+02:00")'; }
reset; add 1 . ".spec.expiresAt = \"$(zone 60)\""; add 2 . ".spec.expiresAt = \"$(zone -60)\""; busy 1 2
expect "the expiry is read with its fraction and its time zone" 0 "1"

reset; add 1 . '.metadata.deletionTimestamp = "2026-01-01T00:00:00Z"'; busy 1
expect "an actor whose record is in deletion is suspended" 0 "1"

reset; add 1 '.metadata.uid = "uid-other"'; add 2 'del(.metadata.uid)' 'del(.spec.actorUID)'; busy 1 2
expect "an actor with another UID than its record is suspended" 0 "1 2"

reset; add 1 . '.spec.baseCommit = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"'; busy 1
expect "an actor with another base commit than its record is suspended" 0 "1"

reset; add 1 ".metadata.updateTime = \"$(ago 7201)\""; add 2 ".metadata.updateTime = \"$(ago 7100)\""; busy 1 2
expect "an actor that is running longer than the limit is suspended while it is busy" 0 "1"

for change in ".metadata.updateTime = \"$(ago 5)\"" '.metadata.uid = "uid-new"' '.status.state = "ACTOR_STATE_SUSPENDED"'; do
  reset; add 1 ".metadata.updateTime = \"$(ago 7201)\""; busy 1; echo "$change" >"$STATE/changed"
  expect "an actor over the limit stays when it changed since the list: ${change%% =*}" 0 ""
done

# The record of each case is a reason to suspend at once. "empty" is no record.
for record in empty ".spec.expiresAt = \"$(ago 1)\"" '.metadata.deletionTimestamp = "2026-01-01T00:00:00Z"' '.spec.baseCommit = "b"' '.spec.actorUID = "uid-new"'; do
  reset; add 1 . "$record"; busy 1; echo '.metadata.uid = "uid-new"' >"$STATE/changed"
  expect "an actor that was replaced since the list stays: ${record%% =*}" 0 ""
  reset; add 1 . "$record"; busy 1; echo ".metadata.updateTime = \"$(ago 5)\"" >"$STATE/changed"
  expect "a change of the same actor does not postpone its suspend: ${record%% =*}" 0 "1"
done
reset; add 1 . empty; echo '.status.state = "ACTOR_STATE_SUSPENDED"' >"$STATE/changed"
expect "an actor that stopped since the list needs no suspend" 0 ""
reset; add 1 . empty; add 2 ".metadata.updateTime = \"$(ago 7201)\""; touch "$STATE/gone"
expect "an actor that is gone since the list needs no suspend" 0 ""
for change in 'del(.status)' '.status.state = ""' '.status.state = "ACTOR_STATE_UNSPECIFIED"' 'del(.metadata.uid)' '.metadata.uid = ""'; do
  reset; add 1 . empty; echo "$change" >"$STATE/changed"
  expect "an answer with no state or no UID fails the run: $change" 1 ""
done
reset; add 1 ".metadata.updateTime = \"$(ago 7201)\""; add 2 . empty; busy 1 2; touch "$STATE/fail.get"
expect "an actor that cannot be read again stays, and fails the run" 1 ""

reset; add 1 ".metadata.updateTime = \"$(ago 1200)\""; add 2 ".metadata.updateTime = \"$(ago 1200)\""; busy 2
expect "an actor with a valid record is suspended when it is idle, and stays when a turn runs" 0 "1"

reset; for n in 1 2 3 4 5 6; do state=(X RESUMING SUSPENDING SUSPENDED CRASHED DELETING REVERTING); add "$n" ".status.state = \"ACTOR_STATE_${state[n]}\"" empty; done
expect "an actor that is not running is left alone" 0 ""

reset
expect "an atespace with no actor is fine" 0 ""

reset; add 1 . empty; add 2 . empty; touch "$STATE/fail.suspend.$(actor 1)"
expect "a suspend that fails does not stop the next one, and fails the run" 1 "2"

reset; add 1 'del(.metadata.updateTime)'; add 2 . empty
expect "an actor with no update time does not stop the check of the others, and fails the run" 1 "2"

reset; add 1 ".metadata.updateTime = \"$(ago 1200)\""; add 2 ".metadata.updateTime = \"$(ago 1200)\""; touch "$STATE/fail.probe.$(actor 1)"
expect "a probe that fails does not stop the check of the others, and fails the run" 1 "2"

reset; add 1 . empty; touch "$STATE/fail.records"
expect "a read error of the records is not a missing record" 1 ""
for answer in '{"kind":"Status","status":"Failure"}' '{"kind":"AgentTaskList"}' '{"kind":"AgentTaskList","metadata":{"continue":"next"},"items":[]}' '{"items":[]}' '' '[]'; do
  reset; add 1 . empty; printf '%s' "$answer" >"$STATE/records"
  expect "the answer '$answer' is not a list of records" 1 ""
done
reset; add 1 . empty; touch "$STATE/fail.list"
expect "a read error of the actors fails the run" 1 ""

reset
expired=r-1000000000-public-0123456789abcdef-0123456789abcdefabcd
live=r-4102444800-public-0123456789abcdef-0123456789abcdefabcd
jq -n --arg expired "$expired" --arg live "$live" '{actors:[
  {metadata:{name:$expired,uid:"one"},status:{state:"ACTOR_STATE_SUSPENDED"}},
  {metadata:{name:$live,uid:"two"},status:{state:"ACTOR_STATE_RUNNING"}}]}' >"$STATE/actors"
expect "an active review stays and a suspended expired review is deleted" 0 ""
[ "$(cat "$STATE/deleted")" = "$expired" ] || fail "wrong review deleted"
