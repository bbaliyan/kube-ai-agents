#!/usr/bin/env bash
# Runs a task of each stack in Docker: the image clones a sample project, restores its packages, builds and tests it.
# Every request goes through the access proxy of the chart to a real Artifact Keeper with hosted repositories.
#
#   actor  ->  egress gateway (stand-in)  ->  access proxy  ->  Artifact Keeper and a Git server
#
# The actor has no other way out. The stand-in replaces an Authorization header with the token of the actor and never
# adds one, as the egress gateway of Agent Substrate does. A script, because it needs servers, a fill and a check in order.
# It does not test Agent Substrate, its token or the NetworkPolicy. Needs docker, helm, curl, openssl, jq and python3,
# and the public registries: the hosted repositories get the packages of the sample projects from there.
# Run: tests/task-stacks/run.sh [dotnet] [node] [java]
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
charts="$here/../../charts/services"
work="$(mktemp -d)"
run="task-stacks-$$"
stacks=("$@")
[ $# -gt 0 ] || stacks=(dotnet node java)
fail() { echo "FAIL: $*" >&2; exit 1; }
# shellcheck source=tests/access-proxy/lib.sh
. "$here/../access-proxy/lib.sh"

# renovate: datasource=docker depName=ghcr.io/artifact-keeper/artifact-keeper-backend
keeper_image="ghcr.io/artifact-keeper/artifact-keeper-backend:1.13.4@sha256:d79b8ba2776fab7c919180401e1adf1d79e4fa83420d14c27a53e45e542726a9"
postgres_image="docker.io/library/postgres:16.16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93"
password=Test-only-password-1

cleanup() {
  local status=$?
  if [ "$status" != 0 ]; then
    docker logs --tail 15 "$run-keeper" >&2 2>&1 || true
    [ -z "${KEEP:-}" ] || { echo "kept: $run" >&2; return; }
  fi
  docker ps -aq --filter "label=run=$run" | xargs docker rm -f -v >/dev/null 2>&1 || true
  docker network rm "$run" "$run-actors" >/dev/null 2>&1 || true
  docker rmi "$run-servers" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

# Copies files into a new container and starts it, because the Docker host can be another machine than this one.
start() { # name, "source:target" pairs, --, docker arguments
  local name="$run-$1" files=()
  shift
  while [ "$1" != -- ]; do files+=("$1"); shift; done
  shift
  docker create --name "$name" --label "run=$run" "$@" >/dev/null
  local file
  for file in "${files[@]}"; do docker cp -q "${file%%:*}" "$name:${file#*:}"; done
  docker start "$name" >/dev/null
}
wait_for() { # seconds, what, command
  local deadline=$((SECONDS + $1)) what="$2"
  shift 2
  until "$@" >/dev/null 2>&1; do [ "$SECONDS" -lt "$deadline" ] || fail "timed out: $what"; sleep 0.5; done
}

make_keys "$work"
docker network create "$run" >/dev/null
docker network create --internal "$run-actors" >/dev/null
chmod -R a+rX "$work"
start postgres -- --network "$run" --network-alias postgres -e POSTGRES_PASSWORD=pg -e POSTGRES_DB=ak "$postgres_image"
docker build -q --tag "$run-servers" "$here/../access-proxy" >/dev/null
start servers "$work/data/.:/data" "$here/.:/projects" -- --network "$run" --network-alias idp.test --network-alias gitlab.test --network-alias model.test "$run-servers"
wait_for 60 "PostgreSQL starts" docker exec "$run-postgres" pg_isready -h 127.0.0.1 -U postgres
start keeper -- --network "$run" --network-alias keeper.test -p 127.0.0.1::8080 -e HOST=0.0.0.0 -e PORT=8080 -e ENVIRONMENT=production \
  -e DATABASE_URL=postgresql://postgres:pg@postgres:5432/ak -e JWT_SECRET=test-only-secret-of-32-characters-or-more \
  -e ADMIN_PASSWORD="$password" -e STORAGE_PATH=/data/storage -e BACKUP_PATH=/data/backups -e PLUGINS_DIR=/data/plugins "$keeper_image"
keeper="http://$(docker port "$run-keeper" 8080/tcp | head -1)"
wait_for 120 "Artifact Keeper starts" curl -fsS "$keeper/health"
login="$(curl -fsS -H 'Content-Type: application/json' -d "{\"username\":\"admin\",\"password\":\"$password\"}" "$keeper/api/v1/auth/login" | jq -er .access_token)"
# Private, so a read without the credential of the proxy fails.
for format in nuget npm maven; do
  curl -fsS -o /dev/null -H "Authorization: Bearer $login" -H 'Content-Type: application/json' \
    -d "{\"key\":\"task-$format\",\"name\":\"task-$format\",\"format\":\"$format\",\"repo_type\":\"local\",\"visibility\":\"private\"}" "$keeper/api/v1/repositories"
done

# Each project is a repo of the Git server. The base commit is the same for a clone and for the name of the actor.
for stack in "${stacks[@]}"; do
  # shellcheck disable=SC2016 # The shell in the container expands it.
  docker exec "$run-servers" sh -euc 'git config --global init.defaultBranch main; git config --global user.name t; git config --global user.email t@example.test
    git init -q --bare "/srv/git/group/$1.git"; cp -r "/projects/$1" "/tmp/$1"; cd "/tmp/$1"; git init -q; git add -A; git commit -qm one; git push -q "/srv/git/group/$1.git" main
    printf "t0123456789ab-%s" "$(git rev-parse HEAD)"' sh "$stack" >"$work/$stack.name"
done

run_stack() (
  stack="$1" format="" packages=0 login_after_401="" refused_requests=""
  # shellcheck source=/dev/null
  . "$here/$stack.sh"
  # What the sample project needs goes from the public registry into the hosted repository.
  start "$stack-fill" "$here/$stack:/project" "$here/$stack.sh:/stack.sh" -- --network "$run" -e "LOGIN=admin:$password" -e "STORE=http://keeper.test:8080/$format/task-$format" \
    --entrypoint sh "task-agent-$stack:local" -euc 'cp -r /project /tmp/project; cd /tmp/project; . /stack.sh; fill'
  [ "$(docker wait "$run-$stack-fill")" = 0 ] || { docker logs --tail 40 "$run-$stack-fill"; fail "$stack: the fill of the hosted repository"; }

  host="access-proxy-$stack.test"
  url="http://$host"
  token="$(sign_token issuer actor/shop/task-1 "$url" 3600)"
  helm template proxy "$charts/access-proxy" --show-only templates/access-proxy.yaml \
    --set atespace=shop --set "identity.audience=$url" --set identity.issuer=https://idp.test --set identity.keyServer=idp.test \
    --set git.url=https://gitlab.test --set "git.project=group/$stack" --set git.secret.name=x --set git.secret.key=x --set model.url=http://model.test \
    --set packages.url=http://keeper.test:8080 --set "packages.paths={/$format/task-$format/}" --set "packages.format=$format" --set packages.secret.name=x --set packages.secret.key=x \
    --set-file "trustedCaPem=$work/keys-ca/ca.pem" | config_files "$work/$stack/envoy"
  for name in git model packages; do
    mkdir -p "$work/$stack/secrets/$name"
    printf 'admin:%s' "$password" | base64 | tr -d '\n' >"$work/$stack/secrets/$name/credential"
  done
  cat >"$work/$stack/gateway.yaml" <<GATEWAY
static_resources:
  listeners:
    - address: {socket_address: {address: 0.0.0.0, port_value: 80}}
      filter_chains:
        - filters:
            - name: envoy.filters.network.http_connection_manager
              typed_config:
                "@type": type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager
                stat_prefix: actors
                normalize_path: false
                http_filters: [{name: envoy.filters.http.router, typed_config: {"@type": type.googleapis.com/envoy.extensions.filters.http.router.v3.Router}}]
                route_config:
                  request_headers_to_add: [{header: {key: Authorization, value: "Bearer $token"}, append_action: OVERWRITE_IF_EXISTS}]
                  virtual_hosts: [{name: proxy, domains: ["$host"], routes: [{match: {prefix: /}, route: {cluster: proxy, timeout: 0s}}]}]
  clusters:
    - name: proxy
      type: STRICT_DNS
      load_assignment: {cluster_name: proxy, endpoints: [{lb_endpoints: [{endpoint: {address: {socket_address: {address: $run-$stack-proxy, port_value: 8080}}}}]}]}
GATEWAY
  chmod -R a+rX "$work/$stack"
  envoy="$(image_of access-proxy)"
  start "$stack-proxy" "$work/$stack/envoy/.:/etc/envoy" "$work/$stack/secrets:/secrets" "$work/keys-ca:/run/keys-ca" -- \
    --network "$run" "$envoy" -c /etc/envoy/envoy.yaml --disable-hot-restart --file-flush-interval-msec 100
  start "$stack-gateway" "$work/$stack/gateway.yaml:/gateway.yaml" -- --network "$run" --user root "$envoy" -c /gateway.yaml --disable-hot-restart
  docker network connect --alias "$host" "$run-actors" "$run-$stack-gateway"

  start "$stack" "$work/$stack.name:/tmp/name" "$here/$stack.sh:/tmp/stack-test.sh" -- --network "$run-actors" -e TASK_NAME_FILE=/tmp/name \
    -e "TASK_REPOSITORY_URL=$url/group/$stack.git" -e "TASK_PACKAGE_URLS=$url/$format/task-$format/" \
    -e "OPENCODE_GATEWAY_URL=$url/v1" -e OPENCODE_MODEL=mock -e OPENCODE_CONTEXT_LENGTH=32000 -e OPENCODE_OUTPUT_LENGTH=4000 \
    -e OPENCODE_SERVER_PASSWORD=test "task-agent-$stack:local"
  wait_for 120 "$stack: the workspace starts" docker exec "$run-$stack" test -e /etc/opencode/opencode.json
  in_actor() { docker exec -w /workspace/repo "$run-$stack" sh -euc '. /usr/local/share/task-agent/stack.sh; . /tmp/stack-test.sh; '"$1"; }
  ! docker exec "$run-$stack" curl -s -o /dev/null -m 5 "http://keeper.test:8080/health" || fail "$stack: the actor reaches the registry without the proxy"

  in_actor build || { records "$stack" '"\(.status) \(.path)"' | sort | uniq -c | tail -40; fail "$stack: the project does not build"; }
  echo "ok: $stack: the sample project restores its packages, builds and tests"

  # The package manager itself needs no request that the proxy refuses.
  refused="$(records "$stack" 'select(.status == 403).path')"
  [ -z "$refused" ] || fail "$stack: the proxy refused what the client asked for: $refused"
  [ "$(records "$stack" 'select(.route == "packages" and .status == 200).path' | wc -l)" -ge "$packages" ] || fail "$stack: the packages did not come through the proxy"
  # A request without a login gets a 401 and comes again. Only the clients that cannot do better may need it.
  without="$(records "$stack" 'select(.status == 401).path' | sort -u)"
  if [ -z "$login_after_401" ]; then
    [ -z "$without" ] || fail "$stack: a request had no Authorization header: $without"
  else
    [ -n "$without" ] || fail "$stack: every request has a login now, so remove the exception for it"
    ! grep -vE "$login_after_401" <<<"$without" || fail "$stack: these requests had no Authorization header"
  fi
  echo "ok: $stack: the proxy refused none of its requests, and the login came as expected"

  header="Authorization: placeholder"
  while read -r method path; do
    [ -n "$method" ] || continue
    answer="$(docker exec "$run-$stack" curl -s --path-as-is -w ' %{http_code}' -H "$header" -X "$method" "$url/$format/task-$format/$path")"
    [ "$answer" = "$(printf 'The access proxy does not list this request.\n 403')" ] || fail "$stack: $method $path was not refused: $answer"
  done <<<"$refused_requests"
  echo "ok: $stack: a request that the client does not need is refused"
)
records() { docker logs "$run-$1-proxy" 2>/dev/null | jq -Rr "fromjson? | $2"; }

# The stacks share the registry and nothing else, so they run at the same time.
pids=()
for stack in "${stacks[@]}"; do run_stack "$stack" >"$work/$stack.log" 2>&1 & pids+=($!); done
status=0
for i in "${!stacks[@]}"; do
  wait "${pids[$i]}" || { status=1; echo "== ${stacks[$i]} failed"; }
  cat "$work/${stacks[$i]}.log"
done
[ "$status" = 0 ]
