#!/usr/bin/env bash
# Suspends the running actors of an atespace that no open task needs, then gives the rest to idle-suspend.sh.
#
# Why a script: a task record is a Kubernetes object and an actor is a row of Agent Substrate. No declarative resource
# compares the two, and only `kubectl ate` suspends an actor.
#
# An actor of a task may run only while its record is valid. The record has the name of the task, and the actor has the
# name <task id>-<base commit>. This script suspends a running actor at once, busy or not, when:
#   - it has no record, its record is expired or in deletion, or the record names another actor UID or base commit;
#   - its control plane record did not change for MAX_ACTIVE_MINUTES. A resume changes it, so this is the time that the
#     actor is running. Upstream has no field for the last resume (agent-substrate/substrate issue 424).
# Any other running actor gets the busy probe of idle-suspend.sh.
#
# A failed read is not a missing record: if the actors or the records cannot be read, the run fails and suspends nothing.
# The same holds for a list that is only a part. The API server sends all records to a request with no limit, and kubectl-ate
# reads every page of the actors.
# An actor whose own data cannot be read, or whose suspend fails, does not stop the check of the others.
set -euo pipefail

CONFIG_DIR="${CONFIG_DIR:-/config}"
TOKEN_FILE="${TOKEN_FILE:-/var/run/ate/token}"
API_URL="${API_URL:-https://kubernetes.default.svc}"
API_ACCOUNT="${API_ACCOUNT:-/var/run/secrets/kubernetes.io/serviceaccount}"
: "${ATESPACE:?}" "${RECORD_NAMESPACE:?}" "${MAX_ACTIVE_MINUTES:?}" "${SUSPEND_MODE:?}"
export ATE_NAMESPACE="${SUBSTRATE_NAMESPACE:-ate-system}"
WORK="$(mktemp -d)"

# Without the endpoint, kubectl-ate forwards a port to a pod of the control plane. No account of an agent has that right:
# a forward also reaches listeners there that trust each caller.
ate() { kubectl-ate --preview --endpoint "dns:///api.$ATE_NAMESPACE.svc:443" --token-file "$TOKEN_FILE" "$@"; }
stop() { printf 'ERROR: %s. Nothing was suspended.\n' "$1" >&2; exit 1; }

# The actors first: a client makes the actor and then its record, so a record that is new since this read is still seen.
ate get actors -a "$ATESPACE" -o json >"$WORK/actors" || stop "the actors cannot be read"
# The token goes in over stdin, so it is not on the command line.
printf 'header = "Authorization: Bearer %s"\n' "$(cat "$API_ACCOUNT/token")" |
  curl -sS --fail-with-body --max-time 20 --cacert "$API_ACCOUNT/ca.crt" -K - -o "$WORK/records" \
    "$API_URL/apis/bbaliyan.github.io/v1alpha1/namespaces/$RECORD_NAMESPACE/agenttasks" || stop "the task records cannot be read"

# One line for each running actor: its name, and why it must stop, "ok" or "error". With a
# reason comes the UID that the actor had, and for the active limit its update time: a resume starts that time again.
jq -nr --slurpfile actors "$WORK/actors" --slurpfile records "$WORK/records" --argjson limit "$MAX_ACTIVE_MINUTES" '
  # RFC 3339 to seconds, with a fraction and an offset. No output for another text.
  def seconds: strings | capture("^(?<time>\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d:\\d\\d)([.]\\d+)?(Z|(?<sign>[+-])(?<h>\\d\\d):(?<m>\\d\\d))$")
    | (.time + "Z" | try fromdateiso8601 catch empty) - (if .sign then (.sign + "1" | tonumber) * ((.h | tonumber) * 3600 + (.m | tonumber) * 60) else 0 end);
  def one(what; kind): if length == 1 and (.[0] | type) == "object" and (.[0] | kind) then .[0] else error("the answer is not a list of " + what) end;
  ($actors | one("actors"; (.actors // []) | type == "array")) as $actorList
  | ($records | one("records"; .kind == "AgentTaskList" and (.items | type) == "array" and (.metadata.continue // "") == "")) as $recordList
  | ([$recordList.items[] | {key: .metadata.name, value: .}] | from_entries) as $byName
  | now as $now
  | $actorList.actors[]? | .metadata as $actor
  # A killed review job leaves no task record. Its unique name carries the deadline, even while suspended.
  | if ($actor.name | test("^r-[0-9]{10}-(public|internal|restricted)-[a-f0-9]{16}-[0-9a-f]{20}$")) then
      select(($actor.name | split("-")[1] | tonumber) <= $now) | [$actor.name, "expired-review", $actor.uid]
    else
  select(.status.state == "ACTOR_STATE_RUNNING")
  | $byName[$actor.name | split("-")[0]] as $record
  | [$actor.updateTime | seconds] as $updated
  | [$record.spec.expiresAt | seconds] as $expires
  | "\($actor.uid // "") " as $seen
  | [$actor.name] + (
      if $record == null then ["it has no task record", $seen]
      elif $record.metadata.deletionTimestamp then ["its task record is in deletion", $seen]
      elif $actor.name != "\($record.metadata.name)-\($record.spec.baseCommit)" then ["its task record has another base commit", $seen]
      elif ($actor.uid // "") == "" or $actor.uid != $record.spec.actorUID then ["its task record is for another actor", $seen]
      elif ($expires[0] // 0) <= $now then ["its task record is expired", $seen]
      elif $updated == [] then ["error"]
      elif $now - $updated[0] >= $limit * 60 then ["it is running for \($limit) minutes or more", $seen + $actor.updateTime]
      else ["ok"] end) end | @tsv' >"$WORK/plan" || stop "the actors or the task records are not valid"

failed=0
mkdir "$WORK/config"
while IFS=$'\t' read -r -u 3 name reason seen; do
  case "$reason" in
    expired-review)
      ate delete actor "$name" -a "$ATESPACE" || failed=1
      ;;
    ok) printf '%s/%s\n' "$ATESPACE" "$name" >>"$WORK/config/actors" ;;
    error)
      printf 'ERROR: actor %s/%s has no valid metadata.updateTime\n' "$ATESPACE" "$name" >&2
      failed=1
      ;;
    *)
      # The actor can be gone, stopped or replaced under the same name since the list. The API takes a UID with a
      # suspend, but kubectl-ate v1.1.0 has no flag for it. So a replacement between this read and the suspend stays possible.
      if ! ate get actor "$name" -a "$ATESPACE" -o json >"$WORK/actor" 2>"$WORK/error"; then
        if grep -q 'code = NotFound' "$WORK/error"; then printf 'Actor %s/%s is gone.\n' "$ATESPACE" "$name"; continue; fi
        cat "$WORK/error" >&2
        printf 'ERROR: actor %s/%s cannot be read again\n' "$ATESPACE" "$name" >&2; failed=1; continue
      fi
      present="$(jq -er --arg seen "$seen" '.metadata as $actor
        | (.status.state // "") as $state
        | if ($state | test("^ACTOR_STATE_.")) == false or $state == "ACTOR_STATE_UNSPECIFIED" then error("no state")
          elif ($actor.uid // "") == "" and ($seen | startswith(" ") | not) then error("no UID")
          elif $state != "ACTOR_STATE_RUNNING" then "stopped"
          elif $seen == "\($actor.uid // "") " or $seen == "\($actor.uid // "") \($actor.updateTime)" then "same"
          else "changed" end' "$WORK/actor")" ||
        { printf 'ERROR: actor %s/%s cannot be read again\n' "$ATESPACE" "$name" >&2; failed=1; continue; }
      [ "$present" = same ] || { printf 'Actor %s/%s %s during this run. The next run decides.\n' "$ATESPACE" "$name" "$present"; continue; }
      printf 'Suspend actor %s/%s: %s.\n' "$ATESPACE" "$name" "$reason"
      ate suspend actor "$name" -a "$ATESPACE" --mode "$SUSPEND_MODE" || failed=1
      ;;
  esac
done 3<"$WORK/plan"

if [ -e "$WORK/config/actors" ]; then
  for file in "$CONFIG_DIR"/*; do ln -s "$file" "$WORK/config/"; done
  env CONFIG_DIR="$WORK/config" bash "$WORK/config/idle-suspend.sh" || failed=1
else
  echo "No task with a valid record has a running actor."
fi
exit "$failed"
