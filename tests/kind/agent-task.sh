#!/usr/bin/env bash
# What the API server refuses in an AgentTask. Run by tests/kind/run.sh.
set -euo pipefail

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

helm template agent-task charts/runtime/agent-task | kubectl apply -f - >/dev/null
kubectl wait --for=condition=Established crd/agenttasks.bbaliyan.github.io --timeout=60s >/dev/null

cat >"$work/good.json" <<'JSON'
{
  "apiVersion": "bbaliyan.github.io/v1alpha1", "kind": "AgentTask", "metadata": {"name": "t0123456789ab"},
  "spec": {
    "webUser": "ann@example.test", "requesterId": "42", "requesterLogin": "ann",
    "actorUID": "0b0e6c1a-8f3e-4a57-9d0c-3b6a1f2e4d5c", "baseCommit": "0123456789abcdef0123456789abcdef01234567",
    "expiresAt": "2099-01-01T00:00:00Z", "ticket": 7,
    "ticketHash": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "model": "mock", "image": "registry.example.test/task-agent@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }
}
JSON

refused() { # name, jq change of the good record, text of the refusal
  local out
  jq "$2" "$work/good.json" >"$work/bad.json"
  if out="$(kubectl create -f "$work/bad.json" 2>&1)"; then fail "$1: the API server took it"; fi
  grep -qF "$3" <<<"$out" || fail "$1: refused for another reason: $out"
  echo "ok: $1"
}

for field in $(jq -r '.spec | keys[]' "$work/good.json"); do
  refused "a record without $field is refused" "del(.spec.$field)" "spec.$field: Required value"
done
refused "a record without a spec is refused" 'del(.spec)' 'spec: Required value'
refused "a name that is no task ID is refused" '.metadata.name = "t0123456789AB" | .metadata.name |= ascii_downcase + "c"' 'must be a task ID'
refused "a user with a line break is refused" '.spec.webUser = "ann\nbob"' 'spec.webUser'
refused "a user with a trailing space is refused" '.spec.webUser = "ann "' 'spec.webUser'
refused "an empty user is refused" '.spec.webUser = ""' 'spec.webUser'
refused "a requester ID that is not a number is refused" '.spec.requesterId = "1x"' 'spec.requesterId'
refused "a requester login with a space is refused" '.spec.requesterLogin = "a b"' 'spec.requesterLogin'
refused "an actor UID that is no UUID is refused" '.spec.actorUID = "x"' 'spec.actorUID'
refused "a short base commit is refused" '.spec.baseCommit = "0123456"' 'spec.baseCommit'
refused "a base commit with a path is refused" '.spec.baseCommit = "0123456789abcdef0123456789abcdef0123456/"' 'spec.baseCommit'
refused "an expiry without a time zone is refused" '.spec.expiresAt = "2099-01-01T00:00:00"' 'spec.expiresAt'
refused "an expiry that is no date is refused" '.spec.expiresAt = "2099-13-41T00:00:00Z"' 'spec.expiresAt'
# These are valid RFC 3339 for the API server, so only the pattern refuses them.
form="spec.expiresAt in body should match '^[0-9]{4}"
refused "an expiry with another offset is refused" '.spec.expiresAt = "2099-01-01T01:00:00+01:00"' "$form"
refused "an expiry with an offset that no reader knows is refused" '.spec.expiresAt = "2099-01-01T00:00:00+99:99"' "$form"
refused "an expiry with a fraction is refused" '.spec.expiresAt = "2099-01-01T00:00:00.5Z"' "$form"
refused "a ticket that is not a number is refused" '.spec.ticket = "7"' 'spec.ticket'
refused "ticket 0 is refused" '.spec.ticket = 0' 'spec.ticket'
refused "a ticket hash of another kind is refused" '.spec.ticketHash = "md5:0"' 'spec.ticketHash'
refused "a model with a line break is refused" '.spec.model = "a\nb"' 'spec.model'
refused "an image without a digest is refused" '.spec.image = "registry.example.test/task-agent:latest"' 'spec.image'

accepted() { # name, jq change of the good record
  jq "$2" "$work/good.json" | kubectl create --dry-run=server -f - >/dev/null || fail "$1: the API server refused it"
  echo "ok: $1"
}
accepted "a model name of 300 characters, which the stack takes, is accepted" '.spec.model = "openai/" + "m" * 293'
accepted "an image with a path of 300 characters, which the stack takes, is accepted" \
  '.spec.image = "registry.example.test:5000/" + "p" * 273 + ":v1@sha256:" + "0" * 64'

kubectl create -f "$work/good.json" >/dev/null || fail "the API server refused a good record"
echo "ok: a good record is accepted"
for change in '.spec.webUser = "bob@example.test"' '.spec.expiresAt = "2100-01-01T00:00:00Z"' '.spec.actorUID = "1b0e6c1a-8f3e-4a57-9d0c-3b6a1f2e4d5c"'; do
  jq "$change" "$work/good.json" >"$work/changed.json"
  if out="$(kubectl replace -f "$work/changed.json" 2>&1)"; then fail "an update of a record passed: $change"; fi
  grep -qF 'the spec of a task record is immutable' <<<"$out" || fail "an update was refused for another reason: $out"
done
echo "ok: an update of a record is refused"
jq '.spec.expiresAt = "2099-01-01T01:00:00+01:00"' "$work/good.json" >"$work/changed.json"
if kubectl replace -f "$work/changed.json" >/dev/null 2>&1; then fail "the same moment with another offset replaced the expiry"; fi
echo "ok: the same moment with another offset is refused as an update"
echo "agent-task: ok"
