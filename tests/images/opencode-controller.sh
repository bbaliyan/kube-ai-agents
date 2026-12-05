#!/usr/bin/env bash
# Smoke test of the opencode-controller image ($IMAGE). Needs docker.
# The unit tests run in the image build. Here the binary starts, the user is
# not root, and a missing config stops it with a clear error.
set -euo pipefail

: "${IMAGE:?set IMAGE}"
fail() { echo "FAIL: $*" >&2; exit 1; }

[ "$(docker inspect -f '{{.Config.User}}' "$IMAGE")" = "65532:65532" ] || fail "the user is root"
docker run --rm "$IMAGE" -help 2>&1 | grep -q -- '-config' || fail "-help does not list the flags"
if out=$(docker run --rm "$IMAGE" 2>&1); then
  fail "started with no config"
fi
grep -q 'config.json' <<<"$out" || fail "no clear error for a missing config: $out"
echo "opencode-controller: ok"
