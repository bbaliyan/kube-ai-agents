#!/usr/bin/env bash
# Runs the access proxy with the config of the chart, against a Git server, a registry and a model server that record
# each request, and against the model gateway of the chart.
# A script, because the point is what Envoy does with the config: helm-unittest sees only the text.
# It does not test a token of the real issuer or the NetworkPolicy. Needs docker, helm, git, curl, openssl, jq and python3.
# Run: tests/access-proxy/run.sh
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
charts="$here/../../charts/services"
work="$(mktemp -d)"
net="access-proxy-test-$$"
containers=("$net-servers" "$net-proxy" "$net-no-keys-proxy" "$net-gateway-proxy" "$net-gateway")
cleanup() {
  local status=$?
  [ "$status" = 0 ] || for name in "${containers[@]}"; do echo "== $name"; docker logs --tail 12 "$name" 2>&1; done >&2 || true
  docker rm -f "${containers[@]}" >/dev/null 2>&1 || true
  docker volume rm "$net-secrets" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  docker rmi "$net-servers" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
image_of() { sed -n 's/^image: //p' "$charts/$1/values.yaml"; }

# Writes each file of the ConfigMap on stdin to a directory. A file is a block of the YAML or one quoted string.
config_files() {
  mkdir -p "$1"
  python3 -c '
import json, re, sys
out = None
for line in sys.stdin:
    start = re.match(r"  ([a-z_-]+\.[a-z]+): (\||\".*\")$", line)
    if start:
        out = open(f"{sys.argv[1]}/{start[1]}", "w")
        if start[2] != "|":
            out.write(json.loads(start[2]))
            out = None
    elif out and (line.startswith("    ") or not line.strip()):
        out.write(line[4:] or "\n")
    else:
        out = None
' "$1"
}

# The keys and the certificate of the servers, and the tokens of the actors.
mkdir -p "$work/data" "$work/keys-ca"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=servers -addext "subjectAltName=DNS:idp.test,DNS:gitlab.test,DNS:nexus.test" \
  -keyout "$work/data/tls.key" -out "$work/data/tls.pem" 2>/dev/null
cp "$work/data/tls.pem" "$work/keys-ca/ca.pem"
for key in issuer other; do openssl genrsa -out "$work/$key.key" 2048 2>/dev/null; done
base64url() { openssl base64 -A | tr '+/' '-_' | tr -d '='; }
modulus="$(openssl rsa -in "$work/issuer.key" -noout -modulus | sed 's/.*=//' | python3 -c 'import sys; sys.stdout.buffer.write(bytes.fromhex(sys.stdin.read()))' | base64url)"
printf '{"keys":[{"kty":"RSA","kid":"k1","use":"sig","alg":"RS256","n":"%s","e":"AQAB"}]}' "$modulus" >"$work/data/jwks.json"
audience=http://proxy.test
# key, subject, audience, seconds until the expiry
sign_token() {
  local signed
  signed="$(printf '{"alg":"RS256","typ":"JWT","kid":"k1"}' | base64url).$(printf '{"iss":"https://idp.test","sub":"%s","aud":["%s"],"exp":%d}' "$2" "$3" "$(($(date +%s) + $4))" | base64url)"
  printf '%s.%s' "$signed" "$(printf '%s' "$signed" | openssl dgst -sha256 -sign "$work/$1.key" | base64url)"
}
actor=actor/shop/task-1
token="$(sign_token issuer "$actor" "$audience" 600)"

# The slow starts run at the same time: the image of the servers, and the model gateway.
docker network create "$net" >/dev/null
docker volume create "$net-secrets" >/dev/null
helm template gateway "$charts/model-gateway" --set untrustedClients=true --set "allowFrom[0].podSelector.matchLabels.x=y" --set "allowTo[0].ipBlock.cidr=192.0.2.10/32" --set mock.agentType=opencode \
  --set "routes[0].name=large,routes[0].provider=openai,routes[0].url=http://model.test/v1,routes[0].apiKeySecret.name=x,routes[0].apiKeySecret.key=x" --show-only templates/configmap.yaml | config_files "$work/gateway"
chmod -R a+rX "$work"
docker run -d --name "$net-gateway" --network "$net" --network-alias gateway.test -v "$work/gateway:/config:ro" -p 127.0.0.1::4000 \
  -e LITELLM_MASTER_KEY=sk-model-key -e ROUTE_KEY_0=server-key -e LITELLM_LOCAL_MODEL_COST_MAP=True "$(image_of model-gateway)" --config /config/config.yaml --port 4000 --num_workers 1 >/dev/null
docker build -q --tag "$net-servers" "$here" >/dev/null
docker run -d --name "$net-servers" --network "$net" --network-alias idp.test --network-alias gitlab.test --network-alias nexus.test --network-alias model.test --network-alias model-gateway \
  -v "$work/data:/data:ro" -v "$net-secrets:/secrets" "$net-servers" >/dev/null
servers() { docker exec -i "$net-servers" sh -euc "$1"; }
# The way of the kubelet: the file is a link into a directory, and one rename of the link changes all files.
set_credentials() {
  servers "for name in git model packages review; do
    mkdir -p /secrets/\$name/$1; cd /secrets/\$name
    printf '%s' \"$2-\$name\" >$1/credential
    ln -s $1 ..new; mv -T ..new ..data; [ -L credential ] || ln -s ..data/credential credential
  done; printf sk-model-key >/secrets/gateway-key"
}
set_credentials ..1 first
# shellcheck disable=SC2016 # The shell in the container expands it.
servers 'git config --global init.defaultBranch main; git config --global user.name t; git config --global user.email t@example.test
  for repo in shop other; do
    git init -q --bare /srv/git/group/$repo.git; git init -q /tmp/$repo; cd /tmp/$repo
    head -c 300000 /dev/urandom >file; git add file; git commit -qm one; git push -q /srv/git/group/$repo.git main
  done'

start_proxy() { # container, model URL, volume options
  local name="$1" model="$2"
  shift 2
  helm template proxy "$charts/access-proxy" --show-only templates/access-proxy.yaml \
    --set reviews=true --set atespace=shop --set "identity.audience=$audience" --set identity.issuer=https://idp.test --set "identity.keyServer=${key_server:-idp.test}" \
    --set git.url=https://gitlab.test --set git.project=group/shop --set git.secret.name=x --set git.secret.key=x --set "model.url=$model" \
    --set packages.url=https://nexus.test --set "packages.paths={/repository/shop-npm/,/moved/}" --set packages.secret.name=x --set packages.secret.key=x \
    --set-file "trustedCaPem=$work/keys-ca/ca.pem" | config_files "$work/$name"
  chmod -R a+rX "$work/$name"
  docker run -d --name "$net-$name" --network "$net" -p 127.0.0.1::8080 --user 101:101 --read-only -v "$work/$name:/etc/envoy:ro" \
    -v "$work/keys-ca:/run/keys-ca:ro" "$@" "$(image_of access-proxy)" -c /etc/envoy/envoy.yaml --disable-hot-restart --file-flush-interval-msec 100 >/dev/null
}
address() { echo "http://127.0.0.1:$(docker port "$net-$1" "$2/tcp" | head -1 | cut -d: -f2)"; }
start_proxy proxy http://model.test -v "$net-secrets:/secrets:ro"
start_proxy gateway-proxy http://gateway.test:4000 -v "$net-secrets:/all:ro" -v "$net-secrets:/secrets:ro"
key_server=down.test start_proxy no-keys-proxy http://model.test -v "$net-secrets:/secrets:ro"
proxy="$(address proxy 8080)"
auth=(-H "Authorization: Bearer $token")
status() { curl -s -o /dev/null -w '%{http_code}' --path-as-is "$@"; }
wait_for() { # seconds, what, command
  local deadline=$((SECONDS + $1)) what="$2"
  shift 2
  until "$@"; do [ "$SECONDS" -lt "$deadline" ] || fail "timed out: $what"; sleep 0.3; done
}
is_status() { [ "$(status "${@:2}")" = "$1" ]; }
requests() { docker logs "$net-servers" 2>/dev/null; }
wait_for 20 "the proxy passes a request" is_status 200 "${auth[@]}" "$proxy/v1/models"

git -c "http.extraHeader=Authorization: Bearer $token" clone -q "$proxy/group/shop.git" "$work/clone" || fail "the actor cannot clone its repo"
[ "$(wc -c <"$work/clone/file" | tr -d ' ')" = 300000 ] || fail "the clone is not complete"
requests | jq -se '[.[] | select(.host == "gitlab.test")] | (map(.method) | unique) == ["GET", "POST"]
  and all(.[]; [.headers[] | select(.[0] | ascii_downcase == "authorization")[1]] == ["Basic first-git"])' >/dev/null || fail "a request of the clone has no credential, or another one"
echo "ok: an actor clones its repo"

refused() { # wanted status, what, curl arguments
  local want="$1" what="$2" before got
  shift 2
  before="$(requests | wc -l)"
  got="$(status "$@")"
  [ "$got" = "$want" ] || fail "$what got $got, not $want"
  [ "$(requests | wc -l)" = "$before" ] || fail "$what reached a server"
}
refs='info/refs?service=git-upload-pack'
while read -r method path; do
  refused 403 "$method $path" "${auth[@]}" -X "$method" "$proxy$path"
done <<EOF
GET /group/other.git/$refs
GET /group/shop.git/info/refs?service=git-receive-pack
POST /group/shop.git/git-receive-pack
GET /group/shop.git/info/refs
GET /group/shop.git/$refs&private_token=planted
GET /group/shop.git/$refs&service=git-upload-pack
GET /group/shop.git/info/refs?private_token=planted&service=git-upload-pack
GET /group/shop.git/info/refs?service=git-upload-pack%00
GET /group%2fshop.git/$refs
GET /group/shop.git%2f$refs
GET //group/shop.git/$refs
GET /x/../group/shop.git/$refs
GET /group/%73hop.git/$refs
GET /Group/shop.git/$refs
POST /group/shop.git/$refs
POST /group/shop.git/git-upload-pack?private_token=planted
GET /group/shop
GET /api/v4/projects
GET /healthz/
POST /v1/chat/completions?api-key=planted
POST /chat/completions
POST /key/generate
GET /v1/models/
GET /config/yaml
GET /repository/other-npm/left-pad
GET /repository/shop-npm
GET /repository/shop-npm/../other-npm/left-pad
GET /repository/shop-npm/%2e%2e/other-npm/left-pad
GET /repository/shop-npm/..%2fother-npm
GET /repository/shop-npm/@scope%2f..
GET /repository/shop-npm/@scope%2f..%2fother
GET /repository/shop-npm/a%2fb
GET /repository/shop-npm//left-pad
GET /repository/shop-npm/left-pad?token=planted
GET /repository/shop-npm/left-pad;v=1
PUT /repository/shop-npm/left-pad
POST /repository/shop-npm/left-pad
DELETE /repository/shop-npm/left-pad
EOF
package="$proxy/repository/shop-npm/left-pad"
for url in "$package" "$proxy/v1/models"; do refused 403 "a GET of $url with a body" "${auth[@]}" -X GET -d data "$url"; done
refused 403 "a GET of a package with a chunked body" "${auth[@]}" -X GET -H "Transfer-Encoding: chunked" -d data "$package"
echo "ok: every request that is not listed gets 403 and reaches no server"

raw() { # the request line and headers; prints the status
  local line
  exec 3<>"/dev/tcp/127.0.0.1/${proxy##*:}"
  printf '%b' "$1" >&3
  IFS= read -r -t 10 line <&3 || line="no answer"
  exec 3>&-
  cut -d' ' -f2 <<<"$line"
}
before="$(requests | wc -l)"
bearer="Host: a\r\nAuthorization: Bearer $token\r\n"
while read -r want request; do
  got="$(raw "$request")"
  [ "$got" = "$want" ] || fail "$request got $got, not $want"
done <<EOT
400 POST /v1/chat/completions HTTP/1.1\r\n${bearer}Content-Length: 4\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n
400 POST /v1/chat/completions HTTP/1.1\r\n${bearer}Content-Length: 4\r\nContent-Length: 5\r\n\r\n12345
501 POST /v1/chat/completions HTTP/1.1\r\n${bearer}Transfer-Encoding: chunked, identity\r\n\r\n0\r\n\r\n
400 GET /v1/models#fragment HTTP/1.1\r\n${bearer}\r\n
400 PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n
404 CONNECT 192.0.2.10:443 HTTP/1.1\r\n${bearer}\r\n
EOT
[ "$(requests | wc -l)" = "$before" ] || fail "a malformed request or a tunnel reached a server"
[ "$(raw "GET http://planted.test/v1/models HTTP/1.1\r\n$bearer\r\n")" = 200 ] || fail "a request with an absolute URL did not pass"
[ "$(requests | tail -1 | jq -r '.host + .path')" = model.test/v1/models ] || fail "an absolute URL chose the server"
echo "ok: a malformed request and a tunnel to an address are refused, and an absolute URL does not choose the server"

models="$proxy/v1/models"
refused 401 "no token" "$models"
refused 401 "text in place of a token" -H "Authorization: Bearer placeholder" "$models"
refused 401 "the scheme Basic" -H "Authorization: Basic $token" "$models"
refused 401 "a token in another header" -H "X-Token: Bearer $token" "$models"
refused 401 "a token in a cookie" -H "Cookie: access_token=$token" "$models"
refused 401 "a token of another key" -H "Authorization: Bearer $(sign_token other "$actor" "$audience" 600)" "$models"
refused 401 "an expired token" -H "Authorization: Bearer $(sign_token issuer "$actor" "$audience" -600)" "$models"
refused 403 "a token for another audience" -H "Authorization: Bearer $(sign_token issuer "$actor" http://other.test 600)" "$models"
for subject in actor/other/task-1 actor/shop-2/task-1 worker-for-actor/shop/task-1 actor/shop; do
  refused 401 "the subject $subject" -H "Authorization: Bearer $(sign_token issuer "$subject" "$audience" 600)" "$models"
done
review_actor=actor/shop/r-2000000000-restricted-aaaaaaaaaaaaaaaa-aaaaaaaaaaaaaaaaaaaa
review_auth=(-H "Authorization: Bearer $(sign_token issuer "$review_actor" "$audience/review" 600)")
refused 403 "a review token on git" "${review_auth[@]}" "$proxy/group/shop.git/$refs"
refused 403 "a review token on packages" "${review_auth[@]}" "$proxy/repository/shop-npm/file"
refused 403 "a review token on the author model" "${review_auth[@]}" -d '{}' "$proxy/v1/chat/completions"
refused 403 "a task token on reviews" "${auth[@]}" -d '{}' "$proxy/v1/review"
refused 403 "a query on reviews" "${review_auth[@]}" -d '{}' "$proxy/v1/review?extra"
is_status 200 "${review_auth[@]}" -H "X-Review-Actor: planted" -d '{}' "$proxy/v1/review" || fail "review route"
requests | tail -1 | jq -e --arg actor "$review_actor" '
  .host == "model-gateway:4001" and .path == "/v1/review" and
  [.headers[] | select((.[0] | ascii_downcase) == "x-review-actor")[1]] == [$actor]' >/dev/null || fail "review subject"
no_keys="$(address no-keys-proxy 8080)"
wait_for 30 "the proxy starts without the key server" is_status 200 "$no_keys/healthz"
refused 401 "a valid token without the key server" "${auth[@]}" "$no_keys/v1/models"
echo "ok: a request without a valid token of this instance is refused, and every request when the keys are missing"

planted=(-H "PRIVATE-TOKEN: planted" -H "JOB-TOKEN: planted" -H "Deploy-Token: planted" -H "Cookie: _session=planted" -H "X-Api-Key: planted" -H "api-key: planted"
  -H "Proxy-Authorization: Basic planted" -H "X-NuGet-ApiKey: planted" -H "x-litellm-api-key: planted" -H "x-litellm-end-user-id: planted" -H "X-Forwarded-User: planted"
  -H "x-envoy-original-path: /planted" -H "Forwarded: for=planted" -H "Host: planted.test" -H "X-Unknown-Header: planted" -H "User-Agent: test" -H "Accept: a/b")
# The header names that a server may get. host and authorization come from the proxy.
allowed='["accept","accept-encoding","authorization","content-length","content-type","host","transfer-encoding","user-agent"]'
arrives() { # host, authorization, extra header names, curl arguments
  local host="$1" want="$2" extra="$3" got
  shift 3
  [ "$(status "${auth[@]}" "${planted[@]}" "$@")" = 200 ] || fail "a listed request to $host did not pass: ${*: -1}"
  got="$(requests | tail -1)"
  jq -e --arg host "$host" --arg want "$want" --argjson allowed "$allowed" --argjson extra "$extra" '
    [.headers[] | [(.[0] | ascii_downcase), .[1]]] as $headers
    | .host == $host and ([$headers[] | select(.[0] == "authorization") | .[1]] == [$want])
      and ([$headers[][0]] - $allowed - ($extra | keys) == []) and all($extra | to_entries[]; [.key, .value] as $e | [$headers[] | select(.[0] == $e[0])] == [$e])
  ' <<<"$got" >/dev/null || fail "another request reached $host: $got"
  ! grep -qF -e planted -e "$token" <<<"$got" || fail "a value of the actor reached $host: $got"
}
npm="$proxy/repository/shop-npm"
arrives gitlab.test "Basic first-git" '{}' "$proxy/group/shop.git/$refs"
arrives gitlab.test "Basic first-git" '{"git-protocol":"version=2"}' -H "Git-Protocol: version=2" "$proxy/group/shop.git/$refs"
arrives model.test "Bearer first-model" "{\"x-litellm-end-user-id\":\"$actor\"}" "$models"
arrives model.test "Bearer first-model" "{\"x-litellm-end-user-id\":\"$actor\"}" -H "Content-Type: application/json" -d '{}' "$proxy/v1/chat/completions"
for path in "" left-pad @scope%2fname @scope/name left-pad/-/left-pad-1.0.0+build.1.tgz simple/requests/; do arrives nexus.test "Basic first-packages" '{}' "$npm/$path"; done
arrives nexus.test "Basic first-packages" '{}' -I "$npm/left-pad"
echo "ok: a server gets the credential of its route once, and no other header of the actor"

got="$(status "${auth[@]}" -H "Authorization: Bearer planted" "$models")"
[ "$got" = 401 ] || ! grep -qF planted <<<"$(requests | tail -1)" || fail "a second Authorization header reached the server"
[ "$(status "${auth[@]}" "$proxy/moved/file")" = 302 ] || fail "a redirect did not go back to the actor"
[ "$(requests | tail -1 | jq -r .path)" = /moved/file ] || fail "the proxy followed a redirect"
echo "ok: a second token does not pass, and a redirect is not followed"

set_credentials ..2 second
rotated() { status "${auth[@]}" "$models" >/dev/null; [ "$(requests | tail -1 | jq -r '.headers[] | select(.[0] | ascii_downcase == "authorization")[1]')" = "Bearer second-model" ]; }
wait_for 20 "the proxy uses the rotated credential" rotated
arrives gitlab.test "Basic second-git" '{}' "$proxy/group/shop.git/$refs"
[ "$(docker inspect -f '{{.RestartCount}}' "$net-proxy")" = 0 ] || fail "the proxy restarted"
echo "ok: a rotated credential is used with no restart"

# A last request, so that the log holds every request before it.
log_is_complete() { proxy_log="$(docker logs "$net-$1" 2>&1)"; grep -qF '"path":"/last"' <<<"$proxy_log"; }
read_log() { status "${auth[@]}" "$(address "$1" 8080)/last" >/dev/null; wait_for 20 "the log of $1 is complete" log_is_complete "$1"; }
no_secret() { # what, log, secrets
  local what="$1" log="$2" secret
  shift 2
  for secret in "$@"; do ! grep -qF -e "$secret" <<<"$log" || fail "the log of $what holds $secret"; done
}
read_log proxy
[ "$(grep -c '"status":403' <<<"$proxy_log")" -gt 30 ] || fail "the log misses the refused requests"
no_secret "the proxy" "$proxy_log" planted "$token" first-git first-model first-packages second-git second-model
grep '"route":"git"' <<<"$proxy_log" | tail -1 | jq -e --arg actor "$actor" '.actor == $actor and .status == 200' >/dev/null || fail "the log does not name the actor"
echo "ok: the log names the actor and holds no token and no credential"

# The model gateway of the chart, behind its own proxy.
gateway="$(address gateway-proxy 8080)/v1/chat/completions"
servers 'mkdir -p /secrets/model/..3; cd /secrets/model; printf sk-model-key >..3/credential; ln -s ..3 ..new; mv -T ..new ..data'
second_actor=actor/shop/task-2
second_token="$(sign_token issuer "$second_actor" "$audience" 600)"
ask() { curl -s -H "Authorization: Bearer ${2:-$token}" -H "Content-Type: application/json" -d "$1" "$gateway"; }
message='"messages":[{"role":"user","content":"hello"}]'
answers() { ask "{\"model\":\"mock\",$message}" | jq -e '.choices[0].message.content' >/dev/null 2>&1; }
wait_for 90 "the model gateway answers" answers
usage_of() { docker logs "$net-gateway" 2>/dev/null | grep '^{"usage"' | jq -e --arg actor "$1" 'select(.user == $actor and .model == "mock" and .prompt_tokens > 0 and .completion_tokens > 0)' >/dev/null; }
wait_for 20 "the usage of the first actor is in the log" usage_of "$actor"
! usage_of "$second_actor" || fail "the second actor has usage before its first request"
stream="$(ask "{\"model\":\"mock\",\"user\":\"planted\",\"stream\":true,\"stream_options\":{\"include_usage\":false},$message}" "$second_token")"
grep -q '^data: \[DONE\]' <<<"$stream" || fail "the stream did not end"
wait_for 20 "the usage of the stream is in the log" usage_of "$second_actor"
echo "ok: the gateway logs the usage of the actor, also for a stream that hides it"
for field in '"api_base":"http://model.test"' '"base_url":"http://model.test"' '"model_list":[]' '"user_config":{}' '"extra_body":{"api_base":"http://model.test"}' '"fallbacks":[{"model":"mock","api_base":"http://model.test"}]' \
  '"api_key":"planted"' '"extra_headers":{"Authorization":"Bearer planted"}' '"extra_query":{"key":"planted"}' '"headers":{"a":"planted"}'; do
  before="$(requests | wc -l)"
  got="$(ask "{\"model\":\"large\",$field,$message}")"
  jq -e '.error' <<<"$got" >/dev/null || fail "the gateway accepts $field: $got"
  [ "$(requests | wc -l)" = "$before" ] || fail "$field reached the model server"
done
refused_by_gateway() { # the text of the refusal, the body
  local before got
  before="$(requests | wc -l)"
  got="$(ask "$2")"
  grep -qF "$1" <<<"$got" || fail "the gateway accepts $2: $got"
  [ "$(requests | wc -l)" = "$before" ] || fail "$2 reached a server"
}
parts() { echo "{\"model\":\"large\",\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"hello\"},{$1}]}]}"; }
for part in '"type":"file","file":{"file_id":"http://model.test/planted.pdf"}' '"type":"image_url","image_url":{"url":"http://model.test/planted.png"}' '"type":"image_url","image_url":"http://model.test/planted.png"'; do
  refused_by_gateway "takes only text" "$(parts "$part")"
done
refused_by_gateway "takes only text" '{"model":"large","messages":[{"role":"user","content":{"type":"image_url","image_url":{"url":"http://model.test/planted.png"}}}]}'
refused_by_gateway "takes only text" "$(parts '"type":"text"')"
refused_by_gateway "takes only text" "$(parts '"type":"image_url","image_url":null')"
refused_by_gateway "takes only text" '{"model":"large","messages":["planted"]}'
refused_by_gateway "takes only tools" "{\"model\":\"large\",\"tools\":{},$message}"
for tool in '"type":"mcp","server_label":"x","server_url":"http://model.test/planted"' '"type":"web_search"'; do refused_by_gateway "takes only tools" "{\"model\":\"large\",\"tools\":[{$tool}],$message}"; done
before="$(requests | wc -l)"
ask "$(parts '"type":"image_url","image_url":{"url":"data:image/png;base64,AAAA"}')" >/dev/null
[ "$(requests | wc -l)" -gt "$before" ] || fail "the gateway refuses an image in the message"
ask "{\"model\":\"openai/other\",$message}" | jq -e '.error' >/dev/null || fail "the gateway serves another model"
before="$(requests | wc -l)"
ask "{\"model\":\"large\",\"messages\":[{\"role\":\"user\",\"content\":\"hello\"},{\"role\":\"assistant\",\"content\":null,\"tool_calls\":[{\"id\":\"1\",\"type\":\"function\",\"function\":{\"name\":\"f\",\"arguments\":\"{}\"}}]},{\"role\":\"tool\",\"tool_call_id\":\"1\",\"content\":\"done\"}],\"stream\":true,\"tools\":[{\"type\":\"function\",\"function\":{\"name\":\"f\"}}],\"tool_choice\":\"auto\",\"max_tokens\":9,\"temperature\":0}" >/dev/null
[ "$(requests | wc -l)" -gt "$before" ] || fail "the gateway refuses a normal request with a tool"
[ "$(requests | tail -1 | jq -r '.headers[] | select(.[0] | ascii_downcase == "authorization")[1]')" = "Bearer server-key" ] || fail "the model server did not get the key of the gateway"
echo "ok: the gateway refuses another provider, key, header, model and remote file, and sends its own key"

read_log gateway-proxy
gateway_proxy_log="$proxy_log"
read_log no-keys-proxy
for log in "$proxy_log" "$gateway_proxy_log" "$(docker logs "$net-gateway" 2>&1)"; do
  no_secret "the model gateway or a proxy" "$log" "$token" "$second_token" sk-model-key server-key
done
echo "ok: the logs of the model gateway and the other proxies hold no token and no key"
