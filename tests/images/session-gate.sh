#!/usr/bin/env bash
# Smoke test of the session-gate image ($IMAGE). Needs docker and curl.
# With no router to reach, the gate answers a forwarded request with 502 Bad Gateway.
set -euo pipefail

: "${IMAGE:?set IMAGE}"
container=$(docker run -d -p 127.0.0.1::8080 "$IMAGE" -router=127.0.0.1:1)
cleanup() {
  local status=$?
  [ "$status" = 0 ] || docker logs "$container" >&2
  docker rm -f "$container" >/dev/null
}
trap cleanup EXIT
port=$(docker port "$container" 8080/tcp | head -1 | cut -d: -f2)

status() { curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/"; }
for _ in $(seq 30); do
  [ "$(status)" = 502 ] && break
  sleep 1
done
[ "$(status)" = 502 ] || { echo "FAIL: expected 502 from the proxy, got $(status)" >&2; exit 1; }
echo "session-gate: ok"
