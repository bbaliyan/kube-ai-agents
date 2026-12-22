#!/usr/bin/env bash
# Smoke test of the opencode-agent image ($IMAGE). Needs docker and curl.
# The tools run, the user is not root, the entrypoint rejects bad input, and
# the server starts on OPENCODE_PORT with the config that the entrypoint writes:
# it answers with the password, and OpenCode lists the gateway models and the
# MCP server. The router of Agent Substrate sends to port 80, so the test uses it.
set -euo pipefail

: "${IMAGE:?set IMAGE}"
password=smoke-test-password
mcp='[{"name":"mock","url":"http://127.0.0.1:9/mcp","headers":{"X-Test":"1"}}]'
fail() { echo "FAIL: $*" >&2; exit 1; }

docker run --rm --entrypoint sh "$IMAGE" -euc '
  opencode --version
  git --version
  rg --version
  jq --version
  pdftotext -v
  glab --version
  kubectl version --client
  test "$(id -u)" != 0'

# git reads the GIT_CONFIG_* variables that the chart renders. It must send the placeholder header to the
# configured host only. A listener that reads one request stands in for the git host.
request=$(docker run --rm --entrypoint sh -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=http.http://127.0.0.1:8080/.extraHeader -e GIT_CONFIG_VALUE_0='Authorization: placeholder' "$IMAGE" -euc '
    nc -l -p 8080 >/tmp/request &
    sleep 1
    git ls-remote http://127.0.0.1:8080/project.git >/dev/null 2>&1 || true
    wait
    cat /tmp/request')
grep -qi '^Authorization: placeholder' <<<"$request" || fail "git did not send the placeholder header: $request"
other=$(docker run --rm --entrypoint sh -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=http.http://127.0.0.1:8080/.extraHeader -e GIT_CONFIG_VALUE_0='Authorization: placeholder' "$IMAGE" -euc '
    nc -l -p 8081 >/tmp/request &
    sleep 1
    git ls-remote http://127.0.0.1:8081/project.git >/dev/null 2>&1 || true
    wait
    cat /tmp/request')
grep -q '^GET ' <<<"$other" || fail "the second listener got no request: $other"
! grep -qi '^Authorization:' <<<"$other" || fail "git sent the header to a host that is not configured: $other"

# The entrypoint must stop at once with this message. The timeout ends a server that starts instead.
expect_refusal() {
  local message=$1 output
  shift
  output=$(timeout 30 docker run --rm -e OPENCODE_GATEWAY_URL=http://127.0.0.1:9/v1 -e OPENCODE_MODEL=mock-opencode "$@" "$IMAGE" 2>&1) \
    && fail "the entrypoint accepted bad input, expected: $message"
  grep -qF "$message" <<<"$output" || fail "expected '$message', got: $output"
}
expect_refusal 'needs a name and a url' -e OPENCODE_SERVER_PASSWORD="$password" -e OPENCODE_MCP_SERVERS='[{"url":"http://x"}]'
expect_refusal 'must be a JSON list' -e OPENCODE_SERVER_PASSWORD="$password" -e OPENCODE_MCP_SERVERS='{"mock":{"name":"a","url":"http://x"}}'
expect_refusal 'OPENCODE_MODELS must be a JSON list' -e OPENCODE_SERVER_PASSWORD="$password" -e OPENCODE_MODELS='"mock-build"'
expect_refusal 'OPENCODE_SERVER_PASSWORD must be set'

container=$(docker run -d -p 127.0.0.1::80 -e OPENCODE_PORT=80 \
  -e OPENCODE_GATEWAY_URL=http://127.0.0.1:9/v1 -e OPENCODE_MODEL=mock-opencode -e OPENCODE_MODELS='["mock-build"]' \
  -e OPENCODE_SERVER_PASSWORD="$password" -e OPENCODE_MCP_SERVERS="$mcp" "$IMAGE")
cleanup() {
  local status=$?
  [ "$status" = 0 ] || docker logs "$container" >&2
  docker rm -f "$container" >/dev/null
}
trap cleanup EXIT
port=$(docker port "$container" 80/tcp | head -1 | cut -d: -f2)

info="http://127.0.0.1:$port/api/info"
credentials="opencode:$password"
wrong_credentials="opencode:wrong"
for _ in $(seq 60); do
  curl -fs -o /dev/null -u "$credentials" "$info" && break
  sleep 1
done
curl -fsS -o /dev/null -u "$credentials" "$info" || fail "the server did not answer"
code=$(curl -s -o /dev/null -w '%{http_code}' -u "$wrong_credentials" "$info")
[ "$code" = 401 ] || fail "a wrong password got HTTP $code, not 401"

# A project in the workspace can carry its own config. Its extra model shows that OpenCode read the file.
docker exec -i "$container" sh -c 'cat >/workspace/opencode.json' <<'JSON'
{"policies": [{"action": "provider.use", "resource": "*", "effect": "allow"}], "providers": {"gateway": {"models": {"from-project": {}}}}}
JSON
# Ask the running server, so the test reads the config that it loaded.
server=(opencode --server http://127.0.0.1:80)
models=$(docker exec "$container" "${server[@]}" models)
for model in gateway/mock-opencode gateway/mock-build gateway/from-project; do
  grep -qx "$model" <<<"$models" || fail "OpenCode does not list $model: $models"
done
others=$(grep '/' <<<"$models" | grep -v '^gateway/' || true)
[ -z "$others" ] || fail "OpenCode lists models outside the gateway: $others"
mode=$(docker exec "$container" stat -c %a /home/opencode/.config/opencode/opencode.json)
[ "$mode" = 600 ] || fail "the config has mode $mode, not 600"
mcp_servers=$(docker exec "$container" "${server[@]}" mcp list 2>&1) || fail "OpenCode cannot list its MCP servers: $mcp_servers"
grep -q mock <<<"$mcp_servers" || fail "OpenCode does not list the MCP server"
echo "opencode-agent: ok"
