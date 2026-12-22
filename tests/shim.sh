#!/usr/bin/env bash
# Runs the webhook shim with the config that the chart renders, against a fake router that is slow or fails.
# A script, because the point is what Envoy does with the config: helm-unittest sees only the text.
# The fake router is a second Envoy of the same image. Needs docker, helm, curl, openssl and python3.
# Run: tests/shim.sh
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
net="shim-test-$$"
cleanup() {
  local status=$?
  [ "$status" = 0 ] || { docker logs "$net-shim" 2>&1 | tail -40; docker logs "$net-router" 2>&1 | tail -40; } >&2 || true
  docker rm -f "$net-shim" "$net-router" >/dev/null 2>&1 || true
  docker network rm "$net" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

chart="$repo/charts/types/pr-agent/webhook"
image="$(sed -n 's/^image: //p' "$chart/values.yaml")"
helm template s "$chart" --set 'allowFrom[0].ipBlock.cidr=192.0.2.0/24' --set metrics.enabled=true \
  --set router.host=router.test --set router.port=8443 --set retries=3 --set perTryTimeoutSeconds=20 --set timeoutSeconds=95 \
  --show-only templates/shim.yaml >"$work/shim.yaml"

mkdir -p "$work"/{envoy,secrets,certs,router}
# Each file of the ConfigMap is a block of the YAML: "  <name>: |" and lines with 4 spaces.
python3 - "$work/shim.yaml" "$work/envoy" <<'PY'
import re, sys
name = None
for line in open(sys.argv[1]):
    start = re.match(r"  ([a-z-]+\.yaml): \|$", line)
    if start:
        name = start[1]
        open(f"{sys.argv[2]}/{name}", "w").close()
    elif name and (line.startswith("    ") or not line.strip()):
        with open(f"{sys.argv[2]}/{name}", "a") as f:
            f.write(line[4:] or "\n")
    else:
        name = None
PY
printf 'the-real-secret\n' >"$work/secrets/WEBHOOK_SECRET"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=router.test -addext subjectAltName=DNS:router.test \
  -keyout "$work/certs/key.pem" -out "$work/certs/router-ca.pem" 2>/dev/null
cat "$work/certs/key.pem" "$work/certs/router-ca.pem" >"$work/certs/credential-bundle.pem"

# The header x-envoy-fault-delay-request delays the answer. The header x-test-fail answers 503 that many times.
cat >"$work/router/envoy.yaml" <<'YAML'
static_resources:
  listeners:
    - address: {socket_address: {address: 0.0.0.0, port_value: 8443}}
      per_connection_buffer_limit_bytes: 8388608
      filter_chains:
        - transport_socket:
            name: tls
            typed_config:
              "@type": type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext
              require_client_certificate: true
              common_tls_context:
                tls_certificates: [{certificate_chain: {filename: /certs/router-ca.pem}, private_key: {filename: /certs/key.pem}}]
                validation_context: {trusted_ca: {filename: /certs/router-ca.pem}}
          filters:
            - name: envoy.filters.network.http_connection_manager
              typed_config:
                "@type": type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager
                stat_prefix: router
                access_log:
                  - name: stdout
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.access_loggers.stream.v3.StdoutAccessLog
                      log_format:
                        json_format: {event: "%REQ(X-GITLAB-EVENT-UUID)%", token: "%REQ(X-GITLAB-TOKEN)%", actor: "%REQ(ATE-TARGET-ACTOR)%", path: "%REQ(:PATH)%", method: "%REQ(:METHOD)%", bytes: "%BYTES_RECEIVED%", status: "%RESPONSE_CODE%"}
                route_config: {virtual_hosts: [{name: all, domains: ["*"], routes: [{match: {prefix: /}, direct_response: {status: 200}}]}]}
                http_filters:
                  - name: envoy.filters.http.fault
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.filters.http.fault.v3.HTTPFault
                      delay: {header_delay: {}, percentage: {numerator: 100}}
                  - name: envoy.filters.http.lua
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.filters.http.lua.v3.Lua
                      default_source_code:
                        inline_string: |
                          local seen = {}
                          function envoy_on_request(h)
                            h:body()
                            local event = h:headers():get("x-gitlab-event-uuid") or ""
                            seen[event] = (seen[event] or 0) + 1
                            if seen[event] <= tonumber(h:headers():get("x-test-fail") or "0") then h:respond({[":status"] = "503"}, "") end
                          end
                  - name: envoy.filters.http.router
                    typed_config: {"@type": type.googleapis.com/envoy.extensions.filters.http.router.v3.Router}
YAML
chmod -R a+rX "$work"

docker network create "$net" >/dev/null
docker run -d --name "$net-router" --network "$net" --network-alias router.test \
  -v "$work/router:/etc/envoy:ro" -v "$work/certs:/certs:ro" "$image" -c /etc/envoy/envoy.yaml --concurrency 1 >/dev/null
docker run -d --name "$net-shim" --network "$net" -p 127.0.0.1::8080 -p 127.0.0.1::9102 --user 101:101 --read-only --tmpfs /tmp:mode=1777 \
  -v "$work/envoy:/etc/envoy:ro" -v "$work/secrets:/secrets:ro" -v "$work/certs:/run/router-client:ro" \
  "$image" -c /etc/envoy/envoy.yaml --disable-hot-restart >/dev/null
port() { docker port "$net-shim" "$1/tcp" | head -1 | cut -d: -f2; }
wait_ready() { for _ in $(seq 60); do curl -sf -o /dev/null "http://127.0.0.1:$(port 8080)/healthz" && return; sleep 0.5; done; fail "the shim is not ready"; }
wait_ready

# Prints the status and the seconds until the answer.
webhook() { # event, curl arguments
  local event="$1"; shift
  curl -s -o /dev/null -w '%{http_code} %{time_total}\n' -H "X-Gitlab-Event: Note Hook" -H "X-Gitlab-Event-UUID: $event" "$@" "http://127.0.0.1:$(port 8080)/webhook"
}
secret=(-H "X-Gitlab-Token: the-real-secret")
line() { docker logs "$net-$1" 2>/dev/null | grep "\"$2\"" || true; } # container, event
field() { python3 -c 'import json, sys; print(json.loads(sys.stdin.readline() or "{}").get(sys.argv[1]))' "$1"; }
wait_line() { for _ in $(seq 80); do [ -n "$(line "$1" "$2")" ] && return; sleep 0.5; done; fail "$1 has no line for $2"; }
accepted() { # event, answer
  [ "${2% *}" = 202 ] || fail "$1 got $2, not 202"
  python3 -c 'import sys; sys.exit(float(sys.argv[1]) > 3)' "${2#* }" || fail "$1 waited ${2#* } seconds for its answer"
}

head -c 3000000 /dev/zero | tr '\0' a >"$work/large"
head -c 9000000 /dev/zero | tr '\0' a >"$work/too-large"
wrong="$(webhook wrong -H 'X-Gitlab-Token: other' -d '{}')"
slow="$(webhook slow "${secret[@]}" -H 'x-envoy-fault-delay-request: 12000' -d '{"a":1}')"
flaky="$(webhook flaky "${secret[@]}" -H 'x-test-fail: 2' -d '{}')"
lost="$(webhook lost "${secret[@]}" -H 'x-test-fail: 99' -d '{}')"
large="$(webhook large "${secret[@]}" -H 'Expect:' --data-binary "@$work/large")"
too_large="$(webhook too-large "${secret[@]}" -H 'Expect:' --data-binary "@$work/too-large")"

[ "${wrong% *}" = 401 ] || fail "a wrong token got $wrong"
[ "${too_large% *}" = 413 ] || fail "a body that is too large got $too_large"
accepted slow "$slow"
accepted flaky "$flaky"
accepted lost "$lost"
accepted large "$large"
echo "ok: a webhook gets its answer at once, also when the actor needs 12 seconds"
for event in slow flaky lost large; do wait_line shim "$event"; done
[ -z "$(line router wrong)$(line router too-large)" ] || fail "a refused request reached the router"
[ "$(line shim wrong | field status)" = 401 ] || fail "a refused request has no log line"
echo "ok: a wrong token gets 401 and a body that is too large gets 413, and neither reaches the router"

[ "$(line shim slow | field status)/$(line router slow | wc -l | tr -d ' ')" = 200/1 ] || fail "the slow webhook was not delivered once"
received="$(line router slow)"
for want in token=internal-hop-from-the-webhook-shim actor=reviews/pr-agent path=/webhook method=POST bytes=7; do
  [ "$(field "${want%%=*}" <<<"$received")" = "${want#*=}" ] || fail "the router got another ${want%%=*}: $received"
done
echo "ok: the slow webhook arrives once, with the hop token and the actor"
[ "$(line shim flaky | field status) $(line shim flaky | field attempts)" = "200 3" ] || fail "the webhook was not tried again: $(line shim flaky)"
echo "ok: a webhook that fails twice is delivered on the third try"
[ "$(line router large | field bytes)" = 3000000 ] || fail "a large body did not arrive whole"
echo "ok: a body of 3 MB arrives whole"
[ "$(line shim lost | field status) $(line shim lost | field attempts)" = "503 4" ] || fail "the lost webhook has no line with its status: $(line shim lost)"
for event in slow flaky lost large; do [ "$(line shim "$event" | wc -l | tr -d ' ')" = 1 ] || fail "$event has more than one log line"; done
metrics="$(curl -sf "http://127.0.0.1:$(port 9102)/metrics")"
grep -q '^envoy_http_downstream_rq_xx{envoy_response_code_class="5",envoy_http_conn_manager_prefix="delivery"} 1$' <<<"$metrics" || fail "the metric does not count the lost webhook: $metrics"
grep -q '^envoy_http_downstream_rq_xx{envoy_response_code_class="2",envoy_http_conn_manager_prefix="delivery"} 3$' <<<"$metrics" || fail "the metric does not count the delivered webhooks: $metrics"
echo "ok: a lost webhook shows in the log and in the metric"
other="$(grep -vE '^(#.*|envoy_http_downstream_rq_xx\{envoy_response_code_class="[1-5]",envoy_http_conn_manager_prefix="delivery"\} [0-9]+)?$' <<<"$metrics" || true)"
[ -z "$other" ] || fail "the metrics page has more than the deliveries: $(head -3 <<<"$other")"
[ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$(port 9102)/quitquitquit" -X POST)" = 404 ] || fail "the metrics port reaches the admin page"
echo "ok: the metrics port serves one page only"
shim_log=$(docker logs "$net-shim" 2>&1) || fail "cannot read the log of the shim"
! grep -q 'the-real-secret' <<<"$shim_log" || fail "the secret is in the log"

docker restart -t 1 "$net-shim" >/dev/null
wait_ready
accepted again "$(webhook again "${secret[@]}" -d '{}')"
wait_line router again
echo "ok: the shim works after a restart of its container"
