#!/usr/bin/env bash
# The parts of the chart task-gate that the cluster enforces: the user header, the senders of each port and the Role.
# Then what the deployment account of a task instance may write for it.
# Run by tests/kind/run.sh.
set -euo pipefail

traefik_chart="$(sed -n 's/^traefikChart: *//p' tests/kind/versions.yaml)"
work="$(mktemp -d)"
forward=
trap '[ -z "$forward" ] || kill "$forward"; rm -rf "$work"' EXIT
fail() {
  echo "FAIL: $*" >&2
  kubectl -n traefik logs deployment/traefik --tail=5 >&2 || true
  exit 1
}
gate_account=system:serviceaccount:ns-a:a-task-gate

helm template agent-task charts/runtime/agent-task | kubectl apply -f - >/dev/null
helm upgrade --install traefik traefik --repo https://traefik.github.io/charts --version "$traefik_chart" -n traefik --create-namespace \
  --set service.spec.type=ClusterIP --set providers.kubernetesCRD.enabled=true >/dev/null
for ns in ns-a runner-publish stranger; do kubectl create namespace "$ns" >/dev/null; done
helm upgrade --install a-task-gate charts/services/task-gate -n ns-a -f tests/values/task-gate/default.yaml \
  --set access.forwardAuthUrl=http://login.ns-a.svc:8080/ --set access.signInMiddlewares=null >/dev/null
# The real gate cannot start here. Its Deployment goes before the stand-in comes: it would adopt a pod with its label.
kubectl -n ns-a delete deployment a-task-gate --cascade=foreground >/dev/null
kubectl -n ns-a apply -f tests/kind/task-gate.yaml >/dev/null
kubectl -n ns-a wait --for=condition=Ready pod/login pod/gate --timeout=180s >/dev/null
kubectl -n traefik rollout status deployment/traefik --timeout=180s >/dev/null

kubectl -n traefik port-forward deployment/traefik :8443 >"$work/forward" 2>&1 &
forward=$!
for _ in $(seq 50); do grep -q Forwarding "$work/forward" && break; sleep 0.2; done
port="$(sed -n 's/^Forwarding from 127.0.0.1:\([0-9]*\) .*/\1/p' "$work/forward")"
request() { # host, curl arguments
  curl -sk -m 10 -w '%{http_code}' --connect-to "::127.0.0.1:$port" "https://$1/" "${@:2}"
}
host=t00000000000a.tasks.example.test
# Traefik loads the routes and the certificates a moment after they exist.
for _ in $(seq 60); do
  case "$(request "$host" -H 'Cookie: login=ann')" in *200) break ;; esac
  sleep 1
done

is() { # name, want, got
  [ "$2" = "$3" ] || fail "$1: got $3, want $2"
  echo "ok: $1"
}
is "the gate gets the user of the login" '{"port": 8080, "users": ["ann"]}200' "$(request "$host" -H 'Cookie: login=ann')"
is "a client cannot name another user" '{"port": 8080, "users": ["ann"]}200' \
  "$(request "$host" -H 'Cookie: login=ann' -H 'X-Auth-Request-User: bob' -H 'x-auth-request-user: eve')"
is "a client cannot add a user when the login names none" '{"port": 8080, "users": []}200' \
  "$(request "$host" -H 'Cookie: login=nameless' -H 'X-Auth-Request-User: bob')"
is "a client cannot remove the user header as a hop-by-hop header" '{"port": 8080, "users": ["ann"]}200' \
  "$(request "$host" -H 'Cookie: login=ann' -H 'Connection: X-Auth-Request-User')"
is "a request with no login does not reach the gate" 401 "$(request "$host" -H 'X-Auth-Request-User: ann')"
is "a host that is no task has no route" '404 page not found
404' "$(request other.tasks.example.test -H 'Cookie: login=ann')"

# Which ports of the gate a pod reaches.
kubectl -n ns-a get service a-task-gate -o jsonpath='{.spec.clusterIP}' >"$work/ip"
reach() { # name, namespace, labels, want
  kubectl -n "$2" run probe --image=python:3.14.8-alpine3.23 --restart=Never --labels="$3" --command -- python3 -c "
import socket
for port in 8080, 8081, 8082:
    try:
        socket.create_connection(('$(cat "$work/ip")', port), 4)
        print(port, end=' ')
    except OSError: pass" >/dev/null
  kubectl -n "$2" wait --for=jsonpath='{.status.phase}'=Succeeded pod/probe --timeout=120s >/dev/null
  echo "$1|$4|$(kubectl -n "$2" logs probe)" >"$work/reach-$2"
}
reach "the publisher reaches only the bundle port" runner-publish app=x "8081 " &
reach "idle suspend reaches only the probe port" ns-a app.kubernetes.io/name=a-idle-suspend "8082 " &
reach "a stranger reaches no port, so it cannot send a user header" stranger app=x "" &
reach "a pod with only the label of Traefik reaches no port" default app.kubernetes.io/name=traefik "" &
wait %2 %3 %4 %5
for f in "$work"/reach-*; do
  IFS='|' read -r name want got <"$f"
  is "$name" "$want" "$got"
done

for verb in create update patch delete deletecollection; do
  is "the gate cannot $verb a record" no "$(kubectl auth can-i "$verb" agenttasks.bbaliyan.github.io -n ns-a --as "$gate_account" || true)"
done
for verb in get list watch; do
  is "the gate can $verb the records" yes "$(kubectl auth can-i "$verb" agenttasks.bbaliyan.github.io -n ns-a --as "$gate_account")"
done
is "the gate cannot read the records of another instance" no "$(kubectl auth can-i list agenttasks.bbaliyan.github.io -n stranger --as "$gate_account" || true)"
is "the gate cannot read a Secret" no "$(kubectl auth can-i get secrets -n ns-a --as "$gate_account" || true)"
is "the gate cannot list the pods of Agent Substrate" no "$(kubectl auth can-i list pods -n ate-system --as "$gate_account" || true)"
is "the gate cannot forward a port to a pod of Agent Substrate" no "$(kubectl auth can-i create pods/portforward -n ate-system --as "$gate_account" || true)"

# The admission policies of the deployment account, on the objects of the gate that the real charts make.
values_of() { sed -n '/^      valuesObject:/,/^  destination:/{/valuesObject:/d;/^  destination:/d;s/^        //p;}'; }
helm template p charts/stack/ai-agents -f tests/values/ai-agents/task.yaml --show-only templates/agents.yaml | values_of >"$work/instance"
helm template shop charts/instance/agent -f "$work/instance" --show-only templates/types/task/task-gate.yaml | values_of >"$work/gate"
for ns in argocd shop ate-system; do kubectl create namespace "$ns" >/dev/null; done
helm template shop charts/instance/agent -f "$work/instance" --show-only templates/access/deployer-rbac.yaml \
  --show-only templates/access/deployer-policies.yaml >"$work/access"
kubectl apply -f "$work/access" >/dev/null
# As JSON: one object for each kind that the policies limit.
helm template shop-task-gate charts/services/task-gate -n shop -f "$work/gate" >"$work/gate.yaml"
kubectl create --dry-run=client -n shop -o json -f "$work/gate.yaml" | jq -s '[.[] | if .kind == "List" then .items[] else . end]' >"$work/objects"
object() { jq -e --arg kind "$1" 'first(.[] | select(.kind == $kind)) | '"${2:-.}" "$work/objects"; }
deploy() { object "$@" | kubectl create -n shop --dry-run=server --as system:serviceaccount:argocd:shop-deployer -f - 2>&1; }
# The API server needs a moment to load the policies.
for _ in $(seq 60); do
  case "$(deploy IngressRoute '.spec.routes = [{match: "Host(`x`)", kind: "Rule", services: [{name: "x", port: 1}]}]')" in *ValidatingAdmissionPolicy*) break ;; esac
  sleep 1
done
# A binding needs its Role, so this one is made.
object Role | kubectl create -n shop --as system:serviceaccount:argocd:shop-deployer -f - >/dev/null || fail "the deployment account cannot make the Role of the gate"
for kind in IngressRoute Middleware RoleBinding Service NetworkPolicy; do
  out="$(deploy "$kind")" || fail "the deployment account cannot make the $kind of the gate: $out"
  echo "ok: the deployment account makes the $kind of the gate"
done
refused() { # name, message of the policy, kind, jq change
  local out
  if out="$(deploy "$3" "$4")"; then fail "$1 is allowed"; fi
  case "$out" in *"$2"*) echo "ok: $1 is refused" ;; *) fail "$1: $out" ;; esac
}
route='uses only Services of its namespace'
for port in 8081 8082 8083 '"8081"' '"bundle"'; do
  refused "a route to the port $port of the gate" "$route" IngressRoute ".spec.routes[0].services[0].port = $port"
done
refused "a route with no port" "$route" IngressRoute 'del(.spec.routes[0].services[0].port)'
refused "a route to another Service" "$route" IngressRoute '.spec.routes[0].services[0].name = "model-gateway"'
refused "a second Service in a route" "$route" IngressRoute '.spec.routes[0].services += [{name: "shop-task-gate", port: 8081}]'
refused "a binding of another name" 'writes only the bindings of the two Roles' RoleBinding '.metadata.name = "other"'
refused "a binding of another Role" 'binds only the two Roles' RoleBinding '.roleRef.name = "shop-deployer"'
echo "task-gate: ok"
