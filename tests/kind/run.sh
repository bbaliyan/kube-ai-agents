#!/usr/bin/env bash
# Runs one test script against a kind cluster of its own, then deletes the cluster.
# Why a script: a cluster, a test and a clean-up in order need a sequence, and no declarative tool gives one.
# Needs docker, kubectl, helm, jq and curl. Set KIND to use a kind binary that you have, KEEP_CLUSTER=1 to keep the
# cluster, and KIND_CLUSTER_NAME for another name. The run stops when the name is in use, so it deletes only its own.
# Run: tests/kind/run.sh tests/kind/agent-task.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
test_script="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
cluster="${KIND_CLUSTER_NAME:-kaa-$(basename "$1" .sh)}"
work="$(mktemp -d)"
created=0
pinned() { sed -n "s/^$1: *//p" "$here/versions.yaml"; }
kind_bin="${KIND:-$work/kind}"

cleanup() {
  local status=$?
  if [ "$created" = 1 ] && [ "${KEEP_CLUSTER:-0}" != 1 ]; then "$kind_bin" delete cluster --name "$cluster" >/dev/null 2>&1 || true; fi
  [ "${KEEP_CLUSTER:-0}" = 1 ] || rm -rf "$work"
  exit "$status"
}
trap cleanup EXIT

if [ -z "${KIND:-}" ]; then
  case "$(uname -m)" in
    x86_64) arch=amd64 sum="$(pinned kindSha256Amd64)" ;;
    *) arch=arm64 sum="$(pinned kindSha256Arm64)" ;;
  esac
  os="$(uname -s | tr '[:upper:]' '[:lower:]')"
  [ "$os" = linux ] || { echo "Set KIND to a kind binary on this system" >&2; exit 2; }
  curl -sSfL -o "$kind_bin" "https://github.com/kubernetes-sigs/kind/releases/download/$(pinned kindVersion)/kind-linux-$arch"
  echo "$sum  $kind_bin" | sha256sum -c - >/dev/null
  chmod +x "$kind_bin"
fi

# Its own kubeconfig, so no kubectl call can reach another cluster.
export KUBECONFIG="$work/kubeconfig"
found="$(docker ps -a -q --filter "label=io.x-k8s.kind.cluster=$cluster")"
[ -z "$found" ] || { echo "a kind cluster named $cluster exists. Set KIND_CLUSTER_NAME." >&2; exit 1; }
config=()
[ ! -f "${test_script%.sh}.kind.yaml" ] || config=(--config "${test_script%.sh}.kind.yaml")
"$kind_bin" create cluster --name "$cluster" --image "$(pinned kindNodeImage)" ${config[@]+"${config[@]}"} --wait 180s >"$work/kind.log" 2>&1 ||
  { tail -n 20 "$work/kind.log" >&2; exit 1; }
created=1
cd "$root"
CLUSTER="$cluster" KIND="$kind_bin" bash "$test_script"
