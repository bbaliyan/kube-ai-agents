#!/usr/bin/env bash
# Suspends running actors that show no activity for the idle time.
#
# Why a script: Agent Substrate v1.0.1 has no idle policy. Suspend is an API call that only
# `kubectl ate` makes, and the decision joins the actor state of the control plane with the
# signals in Prometheus. No declarative resource does either. Delete this chart when upstream
# ships its own policy (agent-substrate/substrate issues 424 and 483).
#
# Fail-safe: the script suspends an actor only when every step succeeded and every signal says
# idle. An error in any step, such as a failed query, a query with no sample or an unknown value,
# ends the run with a non-zero exit code and suspends nothing for that actor.
#
# Prometheus sees a resume, a request or a command only after its next scrape, so every signal
# reads idle for a short time after a resume. The script therefore leaves an actor whose control
# plane record changed less than RESUME_GRACE_MINUTES ago. Upstream v1.0.1 has no field for the time
# of the last resume (agent-substrate/substrate issue 424), so the script uses metadata.updateTime,
# which every update of the actor sets, a resume included.
#
# Input: $CONFIG_DIR/actors holds one line for each actor, atespace/name. config.env holds the
# settings. With BUSY_ENABLED=true the optional busy signal runs, and query.busy.cap holds the stale-value cap. query.<signal> holds the PromQL of each signal, and query.health.<source> the query
# that shows the source of a signal exists. Each query returns one sample.
#
# The busy probe (PROBE_ENABLED=true) replaces the Prometheus signals. It is for an agent whose
# open UI keeps the router busy and whose actors share one template, so neither the router nor the
# template signals can tell one idle actor. The script asks the actor itself: a GET of PROBE_URL
# with the header ate-target-actor, and the jq test in probe.idle, which must print true (idle) or
# false (busy). Any other answer, or a failed request, counts as busy and fails the run. A probe
# cannot look back like a query, so the time an actor was first seen idle is kept in the ConfigMap
# STATE_CONFIGMAP. An actor is suspended once it has been idle on every run for IDLE_MINUTES. A
# resume restarts the clock, because the start is never earlier than metadata.updateTime. The probe
# samples once a run, so a turn that starts and ends between two runs is not seen. A message that
# arrives between the probe and the suspend can still be cut: upstream has no "suspend if idle" call.
set -euo pipefail

CONFIG_DIR="${CONFIG_DIR:-/config}"
NS="${SUBSTRATE_NAMESPACE:-ate-system}"
TOKEN_FILE="${TOKEN_FILE:-/var/run/ate/token}"
WORK="$(mktemp -d)"
export ATE_NAMESPACE="$NS"

KUBE_API="${KUBE_API:-https://kubernetes.default.svc}"
KUBE_SA_DIR="${KUBE_SA_DIR:-/var/run/secrets/kubernetes.io/serviceaccount}"

IDLE_MINUTES="" IDLE_CPU_CORES="" SUSPEND_MODE="" PROMETHEUS_URL="" QUERY_TIMEOUT="" BUSY_ENABLED="" BUSY_MAX_MINUTES="" RESUME_GRACE_MINUTES="" ACTOR=""
PROBE_ENABLED="" PROBE_URL="" PROBE_TIMEOUT="" STATE_NAMESPACE="" STATE_CONFIGMAP=""
VALUE="" NOW=""

log() { printf '%s\n' "$*"; }
err() { printf 'ERROR: %s\n' "$*" >&2; }
ate() { kubectl-ate --preview --token-file "$TOKEN_FILE" "$@"; }

# Reads the settings without running the file as shell code.
load_config() {
  local key value
  while IFS='=' read -r key value; do
    case "$key" in
      IDLE_MINUTES | IDLE_CPU_CORES | SUSPEND_MODE | PROMETHEUS_URL | QUERY_TIMEOUT | BUSY_ENABLED | BUSY_MAX_MINUTES | RESUME_GRACE_MINUTES | \
        PROBE_ENABLED | PROBE_URL | PROBE_TIMEOUT | STATE_NAMESPACE | STATE_CONFIGMAP) printf -v "$key" '%s' "$value" ;;
    esac
  done <"$CONFIG_DIR/config.env"
  local name names=(IDLE_MINUTES IDLE_CPU_CORES SUSPEND_MODE PROMETHEUS_URL QUERY_TIMEOUT BUSY_ENABLED BUSY_MAX_MINUTES RESUME_GRACE_MINUTES PROBE_ENABLED)
  [ "$PROBE_ENABLED" != true ] || names+=(PROBE_URL PROBE_TIMEOUT STATE_NAMESPACE STATE_CONFIGMAP)
  for name in "${names[@]}"; do
    [ -n "${!name}" ] || { err "$name is not set in config.env"; return 1; }
  done
}

# Calls the Kubernetes API as the service account of the pod. $1 is the method, $2 the path, and $3 an optional
# file with the JSON body. The token goes in over stdin, so it is not on the command line.
kube() {
  local args=(-sS --fail-with-body --max-time "$PROBE_TIMEOUT" -X "$1" --cacert "$KUBE_SA_DIR/ca.crt")
  [ -z "${3:-}" ] || args+=(-H 'Content-Type: application/json' --data-binary "@$3")
  printf 'header = "Authorization: Bearer %s"\n' "$(cat "$KUBE_SA_DIR/token")" |
    curl "${args[@]}" -K - "$KUBE_API$2" 2>"$WORK/curl-stderr"
}

STATE_PATH=""
# Reads the idle start times of the last run. A run that cannot read them suspends nothing.
load_state() {
  STATE_PATH="/api/v1/namespaces/$STATE_NAMESPACE/configmaps/$STATE_CONFIGMAP"
  kube GET "$STATE_PATH" >"$WORK/state.json" || { err "reading the ConfigMap $STATE_CONFIGMAP failed: $(cat "$WORK/curl-stderr") $(cat "$WORK/state.json")"; return 1; }
  jq -e '.data // {} | type == "object"' "$WORK/state.json" >/dev/null 2>&1 || { err "the ConfigMap $STATE_CONFIGMAP is not valid"; return 1; }
  echo '{}' >"$WORK/next.json"
}

# Writes the start times of this run. An actor that is not idle now has no entry, so its clock starts again.
save_state() {
  jq --slurpfile next "$WORK/next.json" '.data = $next[0]' "$WORK/state.json" >"$WORK/state-put.json"
  kube PUT "$STATE_PATH" "$WORK/state-put.json" >"$WORK/state-out.json" || { err "writing the ConfigMap $STATE_CONFIGMAP failed: $(cat "$WORK/curl-stderr") $(cat "$WORK/state-out.json")"; return 1; }
}

# Asks the actor whether it is idle and suspends it once it has been idle for IDLE_MINUTES.
# $1 is the atespace, $2 the name and $3 the JSON of the actor, which is running.
probe_actor() {
  local atespace="$1" name="$2" json="$3" key="$1.$2" body answer updated since idle
  # A resume sets metadata.updateTime, so the idle time never starts before the last resume.
  updated="$(jq -r '.metadata.updateTime | sub("[.][0-9]+"; "") | fromdateiso8601' <<<"$json" 2>/dev/null)" &&
    [[ "$updated" =~ ^[0-9]+$ ]] || { err "actor $ACTOR has no valid metadata.updateTime"; return 1; }
  if ! body="$(curl -sS --fail-with-body --max-time "$PROBE_TIMEOUT" -H "ate-target-actor: $ACTOR" "$PROBE_URL" 2>"$WORK/curl-stderr")"; then
    err "the probe of actor $ACTOR failed, so it counts as busy: $(cat "$WORK/curl-stderr") $body"
    return 1
  fi
  answer="$(jq -c -f "$CONFIG_DIR/probe.idle" <<<"$body" 2>/dev/null | tr '\n' ' ')" || answer=""
  case "$answer" in
    "false ")
      log "Actor $ACTOR is busy (probe). Answer: $body"
      return 0 ;;
    "true ") ;;
    *)
      err "the probe of actor $ACTOR gave '$answer' and not true or false, so it counts as busy. Answer: $body"
      return 1 ;;
  esac
  since="$(jq -r --arg k "$key" '.data[$k] // ""' "$WORK/state.json")"
  [[ "$since" =~ ^[0-9]+$ ]] && [ "$since" -le "$NOW" ] || since="$NOW"
  [ "$since" -ge "$updated" ] || since="$updated"
  idle=$((NOW - since))
  # The entry stays when a suspend fails, so the next run tries again.
  { jq --arg k "$key" --arg v "$since" '.[$k] = $v' "$WORK/next.json" >"$WORK/next.tmp" && mv "$WORK/next.tmp" "$WORK/next.json"; } ||
    { err "recording the idle start of actor $ACTOR failed"; return 1; }
  if [ "$idle" -lt $((IDLE_MINUTES * 60)) ]; then
    log "Actor $ACTOR is idle (probe) for ${idle}s of $IDLE_MINUTES minutes. Nothing to do."
    return 0
  fi
  log "Actor $ACTOR is idle (probe) for ${idle}s. Suspend it."
  ate suspend actor "$name" -a "$atespace" --mode "$SUSPEND_MODE" || return 1
  { jq --arg k "$key" 'del(.[$k])' "$WORK/next.json" >"$WORK/next.tmp" && mv "$WORK/next.tmp" "$WORK/next.json"; } ||
    { err "clearing the idle start of actor $ACTOR failed"; return 1; }
}

# Runs one query and puts the single sample value in VALUE. Any other result is an error.
# $1 is the name of the signal, $2 the atespace and $3 the template of the actor.
query() {
  local signal="$1" atespace="$2" template="$3" expr body count
  expr="$(cat "$CONFIG_DIR/query.$signal")" || return 1
  expr="${expr//@ATESPACE@/$atespace}"
  expr="${expr//@TEMPLATE@/$template}"
  expr="${expr//@WINDOW@/${IDLE_MINUTES}m}"
  expr="${expr//@CAP@/${BUSY_MAX_MINUTES}m}"
  expr="${expr//@ACTOR@/$ACTOR}"
  local args=(-sS --fail-with-body --max-time "$QUERY_TIMEOUT" --get --data-urlencode "query=$expr")
  [ -z "${PROMETHEUS_CA_FILE:-}" ] || args+=(--cacert "$PROMETHEUS_CA_FILE")
  if [ -n "${PROMETHEUS_TOKEN_FILE:-}" ]; then
    # The token goes in over stdin, so it is not on the command line.
    body="$(printf 'header = "Authorization: Bearer %s"\n' "$(cat "$PROMETHEUS_TOKEN_FILE")" |
      curl "${args[@]}" -K - "$PROMETHEUS_URL/api/v1/query" 2>"$WORK/curl-stderr")" || { err "the $signal query failed: $(cat "$WORK/curl-stderr") $body"; return 1; }
  else
    body="$(curl "${args[@]}" "$PROMETHEUS_URL/api/v1/query" 2>"$WORK/curl-stderr")" || { err "the $signal query failed: $(cat "$WORK/curl-stderr") $body"; return 1; }
  fi
  count="$(jq -r 'if .status == "success" and .data.resultType == "vector" then (.data.result | length) else -1 end' <<<"$body" 2>/dev/null)" || count=-1
  if [ "$count" != 1 ]; then
    err "the $signal query returned $count samples, expected 1: $expr"
    return 1
  fi
  VALUE="$(jq -r '.data.result[0].value[1]' <<<"$body")"
  if ! [[ "$VALUE" =~ ^-?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$ ]]; then
    err "the $signal query returned '$VALUE', which is not a number"
    return 1
  fi
}

# True when $1 is greater than $2. An awk error (exit code 2) ends the script, so it never reads as idle.
above() {
  local rc=0
  awk -v v="$1" -v t="$2" 'BEGIN { exit !(v > t) }' || rc=$?
  if [ "$rc" -gt 1 ]; then
    err "awk failed to compare $1 with $2"
    exit 2
  fi
  [ "$rc" -eq 0 ]
}

check_actor() {
  local atespace="$1" name="$2" json state template template_atespace busy="" signal threshold source
  ACTOR="$atespace/$name"
  if ! json="$(ate get actor "$name" -a "$atespace" -o json 2>"$WORK/stderr")"; then
    case "$(cat "$WORK/stderr")" in
      *NotFound*) err "actor $atespace/$name does not exist" ;;
      *) cat "$WORK/stderr" >&2 ;;
    esac
    return 1
  fi
  state="$(jq -r '.status.state // ""' <<<"$json")" || { err "the state of actor $atespace/$name is not valid JSON"; return 1; }
  if [ "$state" != ACTOR_STATE_RUNNING ]; then
    log "Actor $atespace/$name is ${state:-without a state}. Nothing to do."
    return 0
  fi
  if [ "$RESUME_GRACE_MINUTES" -gt 0 ]; then
    local age
    # A clock that runs behind gives a negative age, which counts as within the grace.
    age="$(jq -r '(now - (.metadata.updateTime | sub("[.][0-9]+"; "") | fromdateiso8601)) | floor' <<<"$json" 2>/dev/null)" &&
      [[ "$age" =~ ^-?[0-9]+$ ]] || { err "actor $atespace/$name has no valid metadata.updateTime"; return 1; }
    if [ "$age" -lt $((RESUME_GRACE_MINUTES * 60)) ]; then
      log "Actor $atespace/$name changed ${age}s ago, within the grace of $RESUME_GRACE_MINUTES minutes. Nothing to do."
      return 0
    fi
  fi
  if [ "$PROBE_ENABLED" = true ]; then
    probe_actor "$atespace" "$name" "$json"
    return
  fi
  template="$(jq -r '.actorTemplate.name // ""' <<<"$json")" || return 1
  template_atespace="$(jq -r '.actorTemplate.atespace // ""' <<<"$json")" || return 1
  template_atespace="${template_atespace:-$atespace}"
  # The names go into PromQL, so refuse anything but a plain name.
  [[ "$template" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || { err "actor $atespace/$name has the template name '$template'"; return 1; }
  [[ "$template_atespace" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || { err "actor $atespace/$name has the template atespace '$template_atespace'"; return 1; }

  # Every source of a signal must exist, or a missing series would read as silence.
  for source in envoy egress router ateapi atelet; do
    query "health.$source" "$template_atespace" "$template" || return 1
    above "$VALUE" 0 || { err "the $source metrics are missing or not scraped: the health.$source query returned $VALUE"; return 1; }
  done

  local summary=""
  for signal in routed resumed inflight egress busy cpu; do
    [ "$signal" != busy ] || [ "$BUSY_ENABLED" = true ] || continue
    query "$signal" "$template_atespace" "$template" || return 1
    if [ "$signal" = busy ] && above "$VALUE" 0; then
      # A gauge above 0 for the whole cap is a stale value (a crash or a suspend in a command), not work.
      local busy_value="$VALUE"
      query busy.cap "$template_atespace" "$template" || return 1
      if above "$VALUE" 0; then
        log "Actor $ACTOR: the busy gauge stayed above 0 for the whole cap of $BUSY_MAX_MINUTES minutes. Ignore it as stale."
        VALUE=0
      else
        VALUE="$busy_value"
      fi
    fi
    threshold=0
    [ "$signal" != cpu ] || threshold="$IDLE_CPU_CORES"
    summary="$summary $signal=$VALUE"
    # One busy signal decides: the actor stays. The later queries are not run, so an actor that
    # was just resumed (its CPU series may not exist yet) does not fail the run.
    if above "$VALUE" "$threshold"; then
      busy=" $signal"
      break
    fi
  done
  if [ -n "$busy" ]; then
    log "Actor $atespace/$name is busy ($busy ). Signals:$summary"
    return 0
  fi
  log "Actor $atespace/$name is idle. Signals:$summary. Suspend it."
  ate suspend actor "$name" -a "$atespace" --mode "$SUSPEND_MODE"
}

load_config
NOW="$(date +%s)"
[ "$PROBE_ENABLED" != true ] || load_state
failed=()
count=0
while read -r -u 3 line; do
  [ -n "$line" ] || continue
  count=$((count + 1))
  if ! check_actor "${line%%/*}" "${line#*/}"; then
    failed+=("$line")
  fi
done 3<"$CONFIG_DIR/actors"

if [ "$PROBE_ENABLED" = true ]; then
  save_state
fi
if [ "$count" -eq 0 ]; then
  err "no actor is configured"
  exit 1
fi
if [ "${#failed[@]}" -gt 0 ]; then
  log "FAILED: ${failed[*]}. Nothing was suspended for these actors."
  exit 1
fi
log "Done."
