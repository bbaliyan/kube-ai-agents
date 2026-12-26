#!/usr/bin/env bash
# Only a running image can prove that the single-use listener starts without a writable filesystem.
set -euo pipefail
container="$(docker run -d --read-only --memory 64m --cap-drop ALL -p 127.0.0.1::80 "${IMAGE:?}")"
trap 'docker rm -f "$container" >/dev/null' EXIT
url="http://$(docker port "$container" 80/tcp | head -1)"
curl --retry 5 --retry-connrefused -fsS "$url/"
[ "$(curl -s -o /dev/null -w '%{http_code}' -d '{}' "$url/review")" = 400 ]
[ "$(curl -s -o /dev/null -w '%{http_code}' -d '{}' "$url/review")" = 403 ]
