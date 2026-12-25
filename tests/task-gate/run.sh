#!/usr/bin/env bash
# The gate of the task agents in a real browser: Chromium, the images session-gate and opencode-agent, a hostile actor
# and stand-ins for the cluster (stand-ins.mjs). tests/kind tests the parts of the cluster.
# Why a script: it starts containers in order on a network of their own and removes them. Needs docker only.
# Run: make test-task-gate
set -euo pipefail

: "${GATE_IMAGE:?}" "${OPENCODE_IMAGE:?}" "${TEST_IMAGE:?}"
run="task-gate-$$"
created=()
cleanup() {
  local status=$?
  if [ "$status" != 0 ]; then
    docker logs "$run-gate" 2>&1 | grep -v code=404 | tail -n 40 >&2 || true
    docker exec "$run-opencode" sh -c 'grep -h level=ERROR /home/opencode/.local/share/opencode/log/*' 2>&1 | tail -n 10 | cut -c1-600 >&2 || true
  fi
  if [ "${KEEP:-0}" = 1 ]; then echo "kept: ${created[*]}, the network $run and the volume $run"; return; fi
  [ "${#created[@]}" = 0 ] || docker rm -f "${created[@]}" >/dev/null 2>&1 || true
  docker volume rm "$run" "$run-out" >/dev/null 2>&1 || true
  docker network rm "$run" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker network create "$run" >/dev/null
docker volume create "$run" >/dev/null
# One certificate for each stand-in, and its own CA.
docker run --rm -v "$run:/shared" "$TEST_IMAGE" sh -euc '
  cd /shared
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 2 -subj /CN=task-gate-test -keyout key.pem -out cert.pem \
    -addext "subjectAltName=DNS:cluster.example.test,DNS:*.tasks.example.test,DNS:evil.example.test" 2>/dev/null
  cat cert.pem key.pem >credential-bundle.pem
  cp cert.pem ca.crt
  echo token >token
  chmod 644 *'

start() { # name, docker arguments
  created+=("$run-$1")
  docker run -d --name "$run-$1" --network "$run" "${@:2}" >/dev/null
}
# The upstream image holds a /tmp/opencode that only root can write, and OpenCode stores an attached text file there.
start opencode --network-alias opencode --tmpfs /tmp:exec,mode=1777 --entrypoint sh \
  -e OPENCODE_GATEWAY_URL=http://cluster.example.test:4000/v1 -e OPENCODE_MODEL=mock -e OPENCODE_SERVER_PASSWORD=pw "$OPENCODE_IMAGE" -euc '
  mkdir -p /workspace/repo && cd /workspace/repo
  git init -q -b task-branch .
  git config user.email test@example.test && git config user.name test
  printf "one\n" >file.txt
  printf "%s" "{\"permissions\": [{\"action\": \"shell\", \"resource\": \"*\", \"effect\": \"ask\"}]}" >opencode.json
  git add . && git commit -qm base
  exec opencode-agent'
start gate --network-alias gate -v "$run:/var/run/secrets/kubernetes.io/serviceaccount:ro" \
  -e KUBERNETES_SERVICE_HOST=cluster.example.test -e KUBERNETES_SERVICE_PORT=6443 "$GATE_IMAGE" task \
  -router=cluster.example.test:8443 -router-cert=/var/run/secrets/kubernetes.io/serviceaccount/credential-bundle.pem -router-ca=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt \
  -api=cluster.example.test:7443 -api-token=/var/run/secrets/kubernetes.io/serviceaccount/token -api-ca=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt \
  -namespace=ns -atespace=a -base-host=tasks.example.test -server-password=pw

created+=("$run-test")
docker run --name "$run-test" --network "$run" --network-alias cluster.example.test --shm-size 512m \
  -v "$run:/shared:ro" -v "${OUT:-$run-out}:/out" -e SHARED=/shared -e GATE=gate -e OPENCODE=opencode "$TEST_IMAGE"
