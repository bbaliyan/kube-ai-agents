#!/usr/bin/env bash
# The tests of the task pipelines, in the image that runs them ($IMAGE). Needs docker.
# Each file runs in a container of its own, all at the same time. Docker blocks some of the calls that our own filter must
# block, so the test of the isolation runs without the filter of Docker, and with a git that attacks the job.
set -euo pipefail

: "${IMAGE:?set IMAGE}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
logs="$(mktemp -d)"
trap 'rm -rf "$logs"' EXIT

pids=() names=()
for file in "$root"/tests/pipelines/test_*.py; do
  name="$(basename "$file" .py)"
  extra=()
  [ "$name" != test_isolation ] ||
    extra=(--security-opt seccomp=unconfined -v "$root/tests/pipelines/git-probe:/usr/local/bin/git:ro")
  docker run --rm --add-host gitlab.demo.svc:127.0.0.1 --cap-drop ALL --security-opt no-new-privileges \
    --tmpfs /full:size=1m,mode=1777 ${extra[@]+"${extra[@]}"} \
    -v "$root/tests/pipelines:/tests:ro" \
    -v "$root/tests/task-stacks/archive-names.json:/archive-names.json:ro" -v "$root/tests/packages:/packages:ro" -w /tmp -e PYTHONPATH=/tests "$IMAGE" python3 -B -m unittest "$name" >"$logs/$name" 2>&1 &
  pids+=("$!") names+=("$name")
done

failed=0
for index in "${!pids[@]}"; do
  wait "${pids[$index]}" || { failed=1; echo "FAIL: ${names[$index]}" >&2; }
  cat "$logs/${names[$index]}"
done
[ "$failed" = 0 ] || exit 1
echo "task-tools: ok"
