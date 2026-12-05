#!/usr/bin/env bash
# Smoke test of the opencode-agent image ($IMAGE). Needs docker and curl.
# The tools run, the user is not root, the entrypoint rejects bad input, and
# the server starts with the config that the entrypoint writes: it answers with
# the password, and OpenCode lists the gateway model and the MCP server.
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
expect_refusal 'OPENCODE_SERVER_PASSWORD must be set'

container=$(docker run -d -p 127.0.0.1::4096 \
  -e OPENCODE_GATEWAY_URL=http://127.0.0.1:9/v1 -e OPENCODE_MODEL=mock-opencode \
  -e OPENCODE_SERVER_PASSWORD="$password" -e OPENCODE_MCP_SERVERS="$mcp" "$IMAGE")
cleanup() {
  local status=$?
  [ "$status" = 0 ] || docker logs "$container" >&2
  docker rm -f "$container" >/dev/null
}
trap cleanup EXIT
port=$(docker port "$container" 4096/tcp | head -1 | cut -d: -f2)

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

# Ask the running server, so the test reads the config that it loaded.
server=(opencode --server http://127.0.0.1:4096)
docker exec "$container" "${server[@]}" models | grep -qx 'gateway/mock-opencode' \
  || fail "OpenCode does not list the gateway model"
mode=$(docker exec "$container" stat -c %a /home/opencode/.config/opencode/opencode.json)
[ "$mode" = 600 ] || fail "the config has mode $mode, not 600"
docker exec "$container" "${server[@]}" mcp list 2>&1 | grep -q mock || fail "OpenCode does not list the MCP server"
echo "opencode-agent: ok"
