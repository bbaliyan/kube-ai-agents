#!/usr/bin/env bash
# Smoke test of the mock-mcp image ($IMAGE). Needs docker and curl.
# The server answers an MCP initialize over Streamable HTTP.
set -euo pipefail

: "${IMAGE:?set IMAGE}"
container=$(docker run -d -p 127.0.0.1::3001 "$IMAGE")
cleanup() {
  local status=$?
  [ "$status" = 0 ] || docker logs "$container" >&2
  docker rm -f "$container" >/dev/null
}
trap cleanup EXIT
port=$(docker port "$container" 3001/tcp | head -1 | cut -d: -f2)

initialize() {
  curl -fsS "http://127.0.0.1:$port/mcp" \
    -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke-test","version":"1"}}}'
}
for _ in $(seq 30); do
  initialize >/dev/null 2>&1 && break
  sleep 1
done
answer=$(initialize) || true
grep -q '"serverInfo"' <<<"$answer" || { echo "FAIL: no answer to initialize" >&2; exit 1; }
echo "mock-mcp: ok"
