#!/usr/bin/env bash
# Tests for what the charts render: the parent chart, its children and the checks of the agent chart.
# A shell script, because the charts hand values to each other through Argo CD Applications, and
# helm-unittest tests one chart at a time. Needs helm and python3 with PyYAML (both are in the kube-devenv image).
# Run: tests/render.sh
# shellcheck disable=SC2319 # "$?" right after a test command is the point of the is() helper
set -uo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
failures=0
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

command -v helm >/dev/null || { echo "tests/render.sh needs helm (it is in the kube-devenv image)" >&2; exit 2; }
python3 -c 'import yaml' 2>/dev/null || { echo "tests/render.sh needs python3 with PyYAML (it is in the kube-devenv image)" >&2; exit 2; }

report() { # name, ok or the reason
  if [ "$2" = ok ]; then echo "ok: $1"; else echo "FAIL: $1 ($2)"; failures=$((failures + 1)); fi
}
is() { # name, condition result (0 = pass), detail
  if [ "$2" -eq 0 ]; then report "$1" ok; else report "$1" "${3:-failed}"; fi
}

# The valuesObject of one Application in a rendered file, written as a values file.
app_values() { # rendered file, Application name, values file to write
  python3 - "$1" "$2" "$3" <<'PY'
import sys, yaml
rendered, name, out = sys.argv[1:4]
for doc in yaml.safe_load_all(open(rendered)):
    if doc and doc.get("kind") == "Application" and doc["metadata"]["name"] == name:
        yaml.safe_dump(doc["spec"]["source"]["helm"]["valuesObject"], open(out, "w"))
        break
else:
    sys.exit("no Application " + name)
PY
}
# One key of the install values in the rendered stack, by a dotted path.
install_value() { # rendered stack file, dotted path
  python3 - "$1" "$2" <<'PY'
import sys, yaml
for doc in yaml.safe_load_all(open(sys.argv[1])):
    if doc and doc["metadata"]["name"] == "substrate-install":
        value = doc["spec"]["source"]["helm"]["valuesObject"]
        for key in sys.argv[2].split("."):
            value = value.get(key) if isinstance(value, dict) else None
        print("" if value is None else value)
PY
}
app_names() { grep -A3 '^kind: Application' "$1" | grep -E '^  name: ' | sed -e 's/^  name: //' -e 's/"//g'; }
# The sync wave of one document, by kind and name.
wave_of() { python3 - "$@" <<'PY'
import sys, yaml
for d in yaml.safe_load_all(open(sys.argv[1])):
    if d and d["kind"] == sys.argv[2] and d["metadata"]["name"] == sys.argv[3]:
        print(d["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"])
PY
}
# The lines of one Application, from its name to the next document.
application() { awk -v name="$2" '/^kind:/ {kind = $2} {line = $0; gsub(/"/, "", line)} line == "  name: " name && kind == "Application" {on = 1} on && /^---/ {exit} on' "$1"; }

ai_agent() { helm template p "$repo/charts/stack/ai-agents" "$@"; }
# The chain for one fixture: the parent, the substrate stack, the credential policy and each agent.
# rendered collects the files of every chain that can hold an Application or AppProject.
rendered=()
render_chain() { # name, values file
  local dir="$work/$1" agent
  mkdir -p "$dir"
  ai_agent -f "$2" >"$dir/parent.yaml" || return 1
  rendered+=("$dir/parent.yaml")
  app_values "$dir/parent.yaml" substrate "$dir/stack-values.yaml" || return 1
  helm template stack "$repo/charts/runtime/substrate-stack" -f "$dir/stack-values.yaml" >"$dir/stack.yaml" || return 1
  rendered+=("$dir/stack.yaml")
  app_values "$dir/stack.yaml" substrate-credential-policy "$dir/policy-values.yaml" || return 1
  helm template policy "$repo/charts/runtime/credential-policy" -f "$dir/policy-values.yaml" >"$dir/policy.yaml" || return 1
  for agent in $(app_names "$dir/parent.yaml" | grep -vx 'substrate'); do
    app_values "$dir/parent.yaml" "$agent" "$dir/$agent-values.yaml" || return 1
    helm template "$agent" "$repo/charts/instance/agent" -f "$dir/$agent-values.yaml" >"$dir/$agent.yaml" || return 1
    rendered+=("$dir/$agent.yaml")
  done
}

incluster="$repo/examples/in-cluster-gitlab.yaml"
external="$repo/examples/external-gitlab.yaml"

# ---- the in-cluster-gitlab example: one agent with a webhook, metrics and idle suspend, and one opencode agent ----
render_chain incluster "$incluster"
is "the in-cluster-gitlab example renders the whole chain" "$?"
parent="$work/incluster/parent.yaml"
grep -q 'kind: AppProject' "$parent" && grep -q '^  name: ai-agents-stack$' "$parent"
is "the parent renders the shared project ai-agents-stack" "$?"
grep -q 'github.com/bbaliyan/kube-ai-agents' "$parent" && grep -q 'github.com/bbaliyan/kube-agent-substrate' "$parent"
is "the project allows this repository and the Substrate repository" "$?"
[ "$(grep -c '^kind: Application' "$parent")" -eq 3 ] && [ "$(grep -c '^  project: ai-agents-stack$' "$parent")" -eq 3 ]
is "the parent renders the substrate Application and one Application for each of the two agents, all in the shared project" "$?"
! grep -q '^  project: default$' "$work"/incluster/*.yaml
is "no Application of the chain uses the default project" "$?"
python3 - "$parent" <<'PY'
import sys, yaml
p = {d["metadata"]["name"]: d["spec"] for d in yaml.safe_load_all(open(sys.argv[1])) if d and d["kind"] == "AppProject"}
assert sorted(p) == ["ai-agent-coder", "ai-agent-pr-agent", "ai-agents-stack"], sorted(p)
assert [x["namespace"] for x in p["ai-agents-stack"]["destinations"]] == ["argocd", "ate-system", "coder", "pr-agent"], p["ai-agents-stack"]["destinations"]
assert [x["namespace"] for x in p["ai-agent-pr-agent"]["destinations"]] == ["pr-agent", "ate-system"], p["ai-agent-pr-agent"]["destinations"]
for k in ("sourceRepos", "namespaceResourceWhitelist"):
    assert p["ai-agent-pr-agent"][k] == p["ai-agents-stack"][k], k
assert p["ai-agent-pr-agent"]["clusterResourceWhitelist"] == [], "an agent project allows no cluster-scoped kind"
PY
is "the shared project reaches each agent namespace for the deployment account, and each agent has its own project with its namespace and the control plane namespace, the same repositories and no cluster-scoped kind" "$?"
grep -q 'kind: CustomResourceDefinition' <<<"$(grep -A12 '^  clusterResourceWhitelist:' "$parent")" && grep -q 'kind: Namespace' <<<"$(grep -A12 '^  clusterResourceWhitelist:' "$parent")"
is "the project allows the cluster-scoped kinds that the children make" "$?"
[ "$(wave_of "$parent" Application substrate)" = 0 ] && [ "$(wave_of "$parent" Application pr-agent)" = 1 ] && [ "$(wave_of "$parent" AppProject ai-agents-stack)" = -1 ]
is "the project syncs first, then the control plane, then the agents" "$?"
[ "$(wave_of "$parent" AppProject ai-agent-pr-agent) $(wave_of "$parent" Application substrate) $(wave_of "$parent" Application pr-agent)" = '-1 0 1' ]
is "the project of an agent has a lower wave than its Application, so removal prunes the Application first" "$?"

stack="$work/incluster/stack.yaml"
[ "$(install_value "$stack" config.ateapi.authz.bootstrapOwners)" = 'system:serviceaccount:ate-system:substrate-operator' ]
is "the operator is the only bootstrap owner, and no registration account is one" "$?" "$(install_value "$stack" config.ateapi.authz.bootstrapOwners)"
[ "$(install_value "$stack" config.ingressAllowedSPIFFEIDs)" = 'spiffe://cluster.local/ns/coder/sa/coder-session-gate,spiffe://cluster.local/ns/pr-agent/sa/pr-agent-webhook' ]
is "the router allow-list holds the webhook shim of the pr-agent and the session gate of the opencode agent, and no actor" "$?"
grep -q 'credentialProvider: .{"name":"k8s.io"}.' "$stack"
is "the credential provider is on when an agent exists" "$?"
[ "$(wave_of "$stack" Application substrate-credential-policy) $(wave_of "$stack" Application substrate-install) $(wave_of "$stack" Application substrate-atespaces) $(wave_of "$stack" Application substrate-workers)" = '0 1 2 2' ]
is "the stack syncs the credential policy, then the install, then the atespaces and the workers" "$?"
grep -q 'atespace: "pr-agent"$' "$work/incluster/policy.yaml" && grep -q '  - "pr-agent"$' "$work/incluster/policy.yaml"
is "the credential policy allows the namespace of the agent in its atespace" "$?"
[ "$(install_value "$stack" podMonitoringCrdStub)" = True ] && ! grep -q 'kind: CustomResourceDefinition' "$work/incluster/policy.yaml"
is "the install makes the PodMonitoring CRD stub, and the credential policy chart does not" "$?"
# The generated owners and allowed identities are protected: the stack chart takes no override of the install.
for override in substrate.install.helmValues.config.ingressAllowedSPIFFEIDs=spiffe://cluster.local/ns/x/sa/y substrate.install.helmValues.postgres.storage=20Gi \
  substrate.workers.helmValues.workers.replicas=9 runtime.install.config=x; do
  out="$(helm template stack "$repo/charts/runtime/substrate-stack" -f "$work/incluster/stack-values.yaml" --set "$override" 2>&1)"
  [ $? -ne 0 ] && grep -qiE 'additional propert' <<<"$out"
  is "the stack chart refuses the override $override" "$?" "$out"
done
out="$(helm template stack "$repo/charts/runtime/substrate-stack" --set substrate.registrationImageDigest=sha256:0)"
[ "$(install_value <(printf '%s\n' "$out") config.ateapi.authz.bootstrapOwners)" = 'system:serviceaccount:ate-system:substrate-operator' ] && [ "$(install_value <(printf '%s\n' "$out") config.atenet.egress.credentialProvider)" = '{"enabled":false}' ] && [ -z "$(install_value <(printf '%s\n' "$out") config.ingressAllowedSPIFFEIDs)" ]
is "with no agent the install keeps the operator as owner, and has no credential provider and no allow-list" "$?"

helm template stack "$repo/charts/runtime/substrate-stack" -f "$work/incluster/stack-values.yaml" --set runtime.workers.replcas=2 >/dev/null 2>&1
is "a misspelled key of the stack fails the schema" "$((1 - $?))"
helm template metrics "$repo/charts/types/pr-agent/metrics" --set serviceMonitor.sampelLimit=5 >/dev/null 2>&1
is "a misspelled key of the metrics chart fails the schema" "$((1 - $?))"
helm template policy "$repo/charts/runtime/credential-policy" --set 'agents[0].atespace=a' >/dev/null 2>&1
is "an agent entry without a namespace fails the policy schema" "$((1 - $?))"

agent="$work/incluster/pr-agent.yaml"
for suffix in actor registration idle-suspend webhook metrics; do
  grep -q "^  name: pr-agent-$suffix\$" "$agent"
  is "the agent chart renders the Application pr-agent-$suffix" "$?" missing
done
[ "$(app_names "$agent" | wc -l)" -eq 5 ] && [ "$(app_names "$agent" | sort -u | wc -l)" -eq 5 ]
is "the agent chart renders five Applications with unique names" "$?"
[ "$(grep -c '^  project: "ai-agent-pr-agent"$' "$agent")" -eq 5 ]
is "every child Application uses the project of the agent" "$?"
for suffix in actor registration idle-suspend webhook metrics; do
  grep -q "releaseName: pr-agent-$suffix\$" "$agent"
  is "the Application pr-agent-$suffix sets its release name" "$?" missing
done
grep -q 'name: pr-agent-registration$' <<<"$(application "$agent" pr-agent-registration)"
is "the registration service account is <agent>-registration" "$?"
grep -q 'user:system:serviceaccount:pr-agent:pr-agent-idle-suspend' <<<"$(application "$agent" pr-agent-registration)"
is "the registration grants the idle suspend account the editor role" "$?"
grep -q 'name: pr-agent-idle-suspend$' <<<"$(application "$agent" pr-agent-idle-suspend)"
is "idle suspend sets its service account" "$?"
grep -q 'repoURL: "https://github.com/bbaliyan/kube-ai-agents"' <<<"$(application "$agent" pr-agent-idle-suspend)" && grep -q 'path: charts/services/idle-suspend$' <<<"$(application "$agent" pr-agent-idle-suspend)"   && grep -q 'repoURL: "https://github.com/bbaliyan/kube-agent-substrate"' <<<"$(application "$agent" pr-agent-registration)"
is "idle suspend comes from this repository (self) and the registration from Agent Substrate" "$?"
[ "$(for suffix in actor webhook metrics registration idle-suspend; do wave_of "$agent" Application "pr-agent-$suffix"; done | tr '\n' ' ')" = '0 0 0 1 2 ' ]
is "within an agent the actor syncs first, then the registration, then idle suspend" "$?"
grep -q 'name: pr-agent-webhook$' <<<"$(application "$agent" pr-agent-webhook)" && grep -q 'path: charts/types/pr-agent/webhook' <<<"$(application "$agent" pr-agent-webhook)"
is "the webhook shim is named <agent>-webhook" "$?"

# ---- the external-gitlab example: two agents, https and a model key ---------------------------
render_chain external "$external"
is "the external-gitlab example renders the whole chain, with https addresses" "$?"
parent="$work/external/parent.yaml"
[ "$(grep -c '^kind: Application' "$parent")" -eq 4 ]
is "the parent renders one Application for each of the three agents, and the control plane" "$?"
[ -z "$({ app_names "$work/external/reviewer.yaml"; app_names "$work/external/reviewer-docs.yaml"; app_names "$work/external/coder.yaml"; app_names "$parent"; } | sort | uniq -d)" ]
is "no Application name repeats across the agents" "$?"
out="$(python3 - "$work/external/stack.yaml" 2>&1 <<'PY'
import sys, yaml
spec = next(d["spec"] for d in yaml.safe_load_all(open(sys.argv[1])) if d["metadata"]["name"] == "substrate-atespaces")
values = spec["source"]["helm"]["valuesObject"]
want = {"coder": "coder:coder", "reviewer": "reviewer:reviewer", "reviewer-docs": "reviewer-docs-agent:reviewer-docs"}
assert values["accessBindings"] == [{"atespace": k, "role": "owner", "members": [f"user:system:serviceaccount:{v}-registration"]} for k, v in want.items()], values["accessBindings"]
assert values["operator"] is True and values["actors"] == [] and values["serviceAccount"] == {"name": "substrate-operator"}, values
assert spec["destination"]["namespace"] == "ate-system" and spec["project"] == "ai-agents-stack", spec
PY
)"
is "the operator makes the registration account of each agent the only owner of the atespace of that agent only" "$?" "$out"
cat >"$work/editors.yaml" <<'EOT'
substrate: {registrationImageDigest: "sha256:0"}
agents:
  - {name: a, namespace: ns-a, atespace: a, editors: ["user:system:serviceaccount:runners:start", "user:system:serviceaccount:runners:clean-up"]}
  - {name: b, namespace: ns-b, atespace: b}
EOT
out="$(helm template stack "$repo/charts/runtime/substrate-stack" -f "$work/editors.yaml" 2>&1 | python3 -c '
import sys, yaml
values = next(d for d in yaml.safe_load_all(sys.stdin) if d and d["metadata"]["name"] == "substrate-atespaces")["spec"]["source"]["helm"]["valuesObject"]
assert values["accessBindings"] == [
    {"atespace": "a", "role": "owner", "members": ["user:system:serviceaccount:ns-a:a-registration"]},
    {"atespace": "a", "role": "editor", "members": ["user:system:serviceaccount:runners:start", "user:system:serviceaccount:runners:clean-up"]},
    {"atespace": "b", "role": "owner", "members": ["user:system:serviceaccount:ns-b:b-registration"]}], values["accessBindings"]
' 2>&1)"
is "the operator names the clients of an agent that run in another namespace, in the atespace of that agent only" "$?" "$out"
python3 - "$work/external/parent.yaml" >"$work/old-parent.yaml" <<'PY'
import sys, yaml
values = next(d for d in yaml.safe_load_all(open(sys.argv[1])) if d and d["kind"] == "Application" and d["metadata"]["name"] == "substrate")["spec"]["source"]["helm"]["valuesObject"]
del values["substrate"]["registrationImageDigest"]
yaml.safe_dump(values, sys.stdout)
PY
out="$(helm template substrate "$repo/charts/runtime/substrate-stack" -f "$work/old-parent.yaml" 2>&1)"
[ $? -ne 0 ] && grep -q 'set its targetRevision and sources.agents.revision to the same version' <<<"$out"
is "the control plane does not render under an older parent chart, and the error names the revisions" "$?" "$out"
[ "$(install_value "$work/external/stack.yaml" config.ingressAllowedSPIFFEIDs)" = 'spiffe://cluster.local/ns/coder/sa/coder-session-gate,spiffe://cluster.local/ns/reviewer/sa/reviewer-webhook' ]
is "only the agent with a webhook and the session gate of the opencode agent are on the router allow-list" "$?"
grep -q 'atespace: "reviewer-docs"$' "$work/external/policy.yaml" && grep -q '  - "reviewer-docs-agent"$' "$work/external/policy.yaml"
is "the credential policy has one entry for each agent, and the atespace defaults to the name" "$?"
grep -q 'egressTrustBundle: true' "$work/external/reviewer.yaml" && grep -q 'ate-secret://k8s.io/default/reviewer/model-key/api-key' "$work/external/reviewer.yaml"
is "the https agent trusts the egress CA and sends the model key from its Secret" "$?"
! grep -q 'name: reviewer-idle-suspend' "$work/external/reviewer.yaml" && ! grep -q 'name: reviewer-docs-metrics' "$work/external/reviewer-docs.yaml" && ! grep -q 'name: reviewer-docs-webhook' "$work/external/reviewer-docs.yaml"
is "idle suspend, metrics and the shim are off unless an agent sets them" "$?"

two_idle="$work/two-idle.yaml"
{
  sed '/^agents:/,$d' "$incluster"
  cat <<'YAML'
agents:
  first: {type: pr-agent, model: "ollama/example:1b", modelEndpoint: "http://model.example.test:11434", gitlabUrl: "http://gitlab.example.test", idleSuspend: {enabled: true, prometheusUrl: "http://prometheus.example.test:9090"}}
  second: {type: pr-agent, model: "ollama/example:1b", modelEndpoint: "http://model.example.test:11434", gitlabUrl: "http://gitlab.example.test", idleSuspend: {enabled: true, prometheusUrl: "http://prometheus.example.test:9090"}}
YAML
} >"$two_idle"
render_chain two "$two_idle"
is "two agents with idle suspend render" "$?"
app_values "$work/two/stack.yaml" substrate-workers "$work/two/workers-values.yaml" && python3 - "$work/two/workers-values.yaml" <<'PY' && ! grep -qx 'substrate-monitors' <<<"$(app_names "$work/two/stack.yaml")"
import sys, yaml
got = yaml.safe_load(open(sys.argv[1])).get("observability")
sys.exit(0 if got == {"enabled": True, "podMonitorLabels": {"release": "prometheus"}} else 1)
PY
is "with idle suspend the workers chart makes the PodMonitors, once for any number of agents" "$?"
! grep -q 'observability:' <<<"$(application "$work/external/stack.yaml" substrate-workers)"
is "the stack makes no PodMonitors when no agent has idle suspend" "$?"

# What each agent deploys must fit its project: every object in a permitted namespace, and no cluster-scoped kind.
# The Applications of the agent chart are rendered, then each source chart is rendered with the values that the Application gives.
fits_project() { # chain directory
  python3 - "$1" "$repo" <<'PY'
import sys, os, subprocess, yaml
d, repo = sys.argv[1:3]
parent = [x for x in yaml.safe_load_all(open(d + "/parent.yaml")) if x]
projects = {x["metadata"]["name"]: x["spec"] for x in parent if x["kind"] == "AppProject"}
cluster_kinds = {"Namespace", "CustomResourceDefinition", "ClusterRole", "ClusterRoleBinding", "MutatingAdmissionPolicy", "MutatingAdmissionPolicyBinding", "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding", "Bundle", "ClusterIssuer", "PriorityClass", "StorageClass", "RuntimeClass", "APIService", "ValidatingWebhookConfiguration", "MutatingWebhookConfiguration"}
problems = []
for app in parent:
    if app["kind"] != "Application" or app["metadata"]["name"] == "substrate":
        continue
    agent = app["metadata"]["name"]
    project = projects["ai-agent-" + agent]
    allowed = {x["namespace"] for x in project["destinations"]}
    for child in yaml.safe_load_all(open("%s/%s.yaml" % (d, agent))):
        if not child or child["kind"] != "Application":
            continue
        name, spec = child["metadata"]["name"], child["spec"]
        if spec["project"] != "ai-agent-" + agent:
            problems.append("%s uses project %s" % (name, spec["project"]))
        if spec["destination"]["namespace"] not in allowed:
            problems.append("%s deploys to %s" % (name, spec["destination"]["namespace"]))
        local = repo + "/" + spec["source"]["path"]
        if not os.path.isdir(local):
            continue  # a chart of kube-agent-substrate: not in this repository
        values = d + "/child-" + name + ".yaml"
        yaml.safe_dump(spec["source"]["helm"].get("valuesObject", {}), open(values, "w"))
        out = subprocess.run(["helm", "template", spec["source"]["helm"].get("releaseName", name), local, "-f", values, "--namespace", spec["destination"]["namespace"]], capture_output=True, text=True)
        if out.returncode:
            problems.append("%s does not render: %s" % (name, out.stderr[:200]))
            continue
        for obj in yaml.safe_load_all(out.stdout):
            if not obj:
                continue
            if obj["kind"] in cluster_kinds:
                problems.append("%s makes the cluster-scoped %s %s" % (name, obj["kind"], obj["metadata"]["name"]))
            else:
                ns = obj["metadata"].get("namespace") or spec["destination"]["namespace"]
                if ns not in allowed:
                    problems.append("%s makes %s %s in %s" % (name, obj["kind"], obj["metadata"]["name"], ns))
if problems:
    sys.exit(chr(10).join(problems))
PY
}
for fixture in incluster external two; do
  out="$(fits_project "$work/$fixture" 2>&1)"
  is "what each agent of the $fixture fixture makes fits its project" "$?" "$out"
done

[ "$(install_value "$work/external/stack.yaml" config.atenet.egress.upstreamCABundleConfigMap)" = agent-trust-roots/roots.pem ]
is "the external-gitlab example gives the install the ConfigMap with the roots of the private CA" "$?" "$(install_value "$work/external/stack.yaml" config.atenet.egress)"
[ "$(install_value "$work/external/stack.yaml" storage.bucket) $(install_value "$work/external/stack.yaml" storage.s3Compatible.endpoint) $(install_value "$work/external/stack.yaml" image.digest)" \
  = 'agent-snapshots https://s3.example.test sha256:b30132d0a37a197df3a9bb71de348ad7f479b00b00c6e271c5cf02526bd6e757' ] \
  && grep -q 'snapshotStorageLocation: s3://agent-snapshots/actors$' "$work/external/reviewer.yaml" \
  && [ "$(grep -c 'snapshotStorageLocation: s3://agent-snapshots/actors$' "$work/external/coder.yaml")" -eq 2 ]
is "the S3-compatible store of the runtime reaches the install, the actors and the registration, with the pinned install image" "$?"
# Every host in a public example is a reserved example name, a cluster-internal name or a public code host.
hosts="$(grep -ohE '(https?)://[A-Za-z0-9.-]+' "$external" | sed 's|^[a-z]*://||' | sort -u)"
[ -n "$hosts" ] && ! grep -q . <<<"$(grep -vE '(^|\.)(example\.test|github\.com)$|\.svc(\.cluster\.local)?$' <<<"$hosts")"
is "the external-gitlab example names only example hosts" "$?" "$hosts"

# ---- the deployment account of an agent -------------------------------------------------------
# With application sync impersonation on, this account is all that the Applications of an agent have.
helm template d "$repo/charts/instance/agent" -f "$repo/tests/values/agent/minimal.yaml" --show-only templates/access/deployer-rbac.yaml --show-only templates/access/deployer-policies.yaml >"$work/deployer.yaml"
python3 - "$parent" <<'PY'
import sys, yaml
docs = [d for d in yaml.safe_load_all(open(sys.argv[1])) if d]
projects = {d["metadata"]["name"]: d["spec"] for d in docs if d["kind"] == "AppProject"}
agents = [d["metadata"]["name"] for d in docs if d["kind"] == "Application" and d["spec"]["source"]["path"] == "charts/instance/agent"]
stack = projects["ai-agents-stack"]
ok = "destinationServiceAccounts" not in stack and agents
for name in agents:
    p = projects["ai-agent-" + name]
    ok = ok and p["destinationServiceAccounts"] == [{"server": "*", "namespace": "*", "defaultServiceAccount": f"argocd:{name}-deployer"}]
    ok = ok and {d["namespace"] for d in p["destinations"]} <= {d["namespace"] for d in stack["destinations"]}
sys.exit(0 if ok else 1)
PY
is "each agent project names its deployment account for every destination, and the stack project can make that account's rights" "$?"

# Everything that the local child charts of an agent make must be covered by the rights of the account, and the account
# must make nothing in the control plane namespace. Only a task agent grants a right: two Roles read its task records.
python3 - "$incluster" "$work/routed.yaml" "$repo/tests/values/ai-agents/task.yaml" <<'PY'
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
values["agents"]["pr-agent"]["webhook"]["ingressRoute"] = {"enabled": True, "host": "review.example.test"}
# The model gateway too, with a route, a key and a CA, so its objects meet the rights of the account.
agent = values["agents"]["pr-agent"]
agent.pop("modelEndpoint", None)
agent["model"] = "openai/m"
agent["modelGateway"] = {"enabled": True, "trustedCaPem": "x", "routes": [
    {"name": "m", "provider": "openai", "url": "https://llm.example.test/v1", "apiKeySecret": {"name": "llm-key", "key": "token"}}]}
# A sign-in Middleware too, so the route of a page load meets the route policy.
coder = values["agents"]["coder"]
coder["opencode"]["access"]["signInMiddlewares"] = [{"name": "to-sign-in"}]
values["agents"].update(yaml.safe_load(open(sys.argv[3]))["agents"])
yaml.safe_dump(values, open(sys.argv[2], "w"))
PY
render_chain deploy "$work/routed.yaml"
for deployed in pr-agent coder shop; do
python3 - "$work/deploy" "$repo" "$deployed" <<'PY'
import json, pathlib, subprocess, sys, yaml
chain, repo = pathlib.Path(sys.argv[1]), sys.argv[2]
parent = [d for d in yaml.safe_load_all(open(chain / "parent.yaml")) if d]
agent = next(d for d in parent if d["kind"] == "Application" and d["spec"]["source"]["path"] == "charts/instance/agent" and d["metadata"]["name"] == sys.argv[3])
kind = agent["spec"]["source"]["helm"]["valuesObject"]["agent"]["type"]
name = agent["metadata"]["name"]
values = chain / "agent-values.yaml"
values.write_text(yaml.safe_dump(agent["spec"]["source"]["helm"]["valuesObject"]))
render = lambda *a: [d for d in yaml.safe_load_all(subprocess.run(["helm", "template", *a], check=True, capture_output=True, text=True).stdout) if d]
tree = render(name, f"{repo}/charts/instance/agent", "-f", str(values))
roles = {d["metadata"]["namespace"]: d["rules"] for d in tree if d["kind"] == "Role" and d["metadata"]["name"] == name + "-deployer"}
agent_ns = agent["spec"]["source"]["helm"]["valuesObject"]["agent"]["namespace"]
plane = "ate-system"
plural = lambda kind: {"NetworkPolicy": "networkpolicies"}.get(kind, kind.lower() + "s")
def allows(rules, group, resource, verb, obj=None):
    return any(group in r["apiGroups"] and resource in r["resources"] and verb in r["verbs"] and (not r.get("resourceNames") or obj in r["resourceNames"]) for r in rules)
# The account of a task agent writes the two Roles that read the task records, by name. The admission policy limits what they hold.
record_roles = {"shop-task-gate", "shop-idle-suspend-substrate-idle-suspend"} if kind == "task" else set()
problems, checked, routes, network_policies, middlewares = [], 0, [], [], []
for app in (d for d in tree if d["kind"] == "Application"):
    path = app["spec"]["source"]["path"]
    if not pathlib.Path(repo, path).is_dir() or app["spec"]["source"]["repoURL"] != agent["spec"]["source"]["repoURL"]:
        continue  # A chart of kube-agent-substrate. Its tests are there.
    release = app["metadata"]["name"]
    file = chain / (release + ".yaml")
    file.write_text(yaml.safe_dump(app["spec"]["source"]["helm"].get("valuesObject", {})))
    for doc in render(release, f"{repo}/{path}", "-n", app["spec"]["destination"]["namespace"], "-f", str(file)):
        checked += 1
        if doc["kind"] == "Service" and (doc["spec"].get("type", "ClusterIP") != "ClusterIP" or "externalIPs" in doc["spec"]):
            problems.append(f"{release}: the policy refuses the Service {doc['metadata']['name']}")
        if doc["kind"] == "ServiceMonitor":
            extra = {"namespaceSelector", "attachMetadata", "scrapeClass"} & set(doc["spec"])
            extra |= {"bearerTokenFile", "bearerTokenSecret", "authorization", "basicAuth", "oauth2", "tlsConfig", "proxyUrl", "params", "relabelings"} & {k for e in doc["spec"]["endpoints"] for k in e}
            if extra:
                problems.append(f"{release}: the policy refuses the ServiceMonitor fields {sorted(extra)}")
        if doc["kind"] == "IngressRoute":
            routes.extend((r["match"], doc["spec"]["entryPoints"], [m.get("namespace", agent_ns) + "/" + m["name"] for m in r.get("middlewares", [])]) for r in doc["spec"]["routes"])
        if doc["kind"] == "Middleware":
            middlewares.append(doc)
        group = doc["apiVersion"].rpartition("/")[0]
        namespace = doc["metadata"].get("namespace") or app["spec"]["destination"]["namespace"]
        obj = doc["metadata"]["name"]
        if doc["kind"] == "NetworkPolicy":
            network_policies.append(obj)
            peers = [p for r in doc["spec"].get("ingress", []) for p in r.get("from") or [None]]
            limited = kind == "task" and obj == "model-gateway"  # The policy asks for named receivers here, and refuses them elsewhere.
            peers += [p for r in doc["spec"].get("egress", []) for p in r.get("to") or [None]]
            if ("egress" in doc["spec"]) != limited or doc["spec"].get("policyTypes") != ["Ingress"] + ["Egress"] * limited or doc["spec"]["podSelector"] != {"matchLabels": {"app.kubernetes.io/name": obj}} or not all(peers):
                problems.append(f"{release}: the policy refuses the NetworkPolicy {obj}")
        resource = plural(doc["kind"])
        rules = roles.get(namespace, [])
        if namespace == plane:
            problems.append(f"{release}: an agent makes the {doc['kind']} {obj} in {plane}")
        if doc["kind"] in ("Role", "RoleBinding", "ClusterRole", "ClusterRoleBinding") and not (doc["kind"] in ("Role", "RoleBinding") and obj in record_roles):
            problems.append(f"{release}: an agent grants a right with the {doc['kind']} {obj}")
        for verb in ("create", "patch", "delete"):
            if not allows(rules, group, resource, verb, None if verb == "create" else obj):
                problems.append(f"{release}: the account cannot {verb} {doc['kind']} {namespace}/{obj}")
        if doc["kind"] == "Role" and obj in record_roles and [(r["apiGroups"], r["resources"]) for r in doc["rules"]] != [(["bbaliyan.github.io"], ["agenttasks"])]:
            problems.append(f"{release}: the Role {obj} grants more than the task records")
        if doc["kind"] == "Role":
            for rule in doc["rules"]:
                for g in rule["apiGroups"]:
                    for r in rule["resources"]:
                        for v in rule["verbs"]:
                            for n in rule.get("resourceNames", [None]):
                                if not allows(rules, g, r, v, n):
                                    problems.append(f"{release}: Role {obj} grants {v} {r}, which the account does not hold")
held = roles[plane]
old = [f"{name}-registration-substrate-registration"[:40].rstrip("-"), f"{name}-idle-suspend-substrate-idle-suspend"[:40].rstrip("-")]
if held != [{"apiGroups": ["rbac.authorization.k8s.io"], "resources": ["roles", "rolebindings"], "resourceNames": old, "verbs": ["get", "delete"]}]:
    problems.append(f"the account has other rights in {plane} than the removal of the old Roles: {held}")
policies = {d["metadata"]["name"]: d["spec"] for d in tree if d["kind"] == "ValidatingAdmissionPolicy"}
bound = {d["spec"]["policyName"] for d in tree if d["kind"] == "ValidatingAdmissionPolicyBinding" and d["spec"]["validationActions"] == ["Deny"]}
user = f"request.userInfo.username == 'system:serviceaccount:argocd:{name}-deployer'"
for policy, resource in ((f"{name}-deployer-routes", "ingressroutes"), (f"{name}-deployer-middlewares", "middlewares"), (f"{name}-deployer-services", "services"), (f"{name}-deployer-monitors", "servicemonitors"), (f"{name}-deployer-networkpolicies", "networkpolicies"),
                         *(((f"{name}-deployer-roles", "roles"), (f"{name}-deployer-bindings", "rolebindings")) if kind == "task" else ())):
    spec = policies.get(policy)
    if not spec or policy not in bound or spec["failurePolicy"] != "Fail" or spec["matchConditions"][0]["expression"] != user             or spec["matchConstraints"]["resourceRules"][0]["resources"] != [resource]:
        problems.append(f"the policy {policy} is missing, not bound with Deny, or does not match the account and {resource}")
allowed = [v["expression"] for v in policies.get(f"{name}-deployer-routes", {}).get("validations", [])]
if not routes:
    problems.append("the example renders no route, so the route policy is not compared with one")
for match, entry_points, used in routes:
    if not any(f"r.match == '{match}'" in e or json.dumps(match) in e for e in allowed) or not any(all(f'"{p}"' in e for p in entry_points) for e in allowed) \
            or not all(any(json.dumps(m) in e for e in allowed) for m in used):
        problems.append(f"the route policy does not allow the route that a child chart makes: {match} {entry_points} {used}")
shapes = [v["expression"] for v in policies.get(f"{name}-deployer-middlewares", {}).get("validations", [])]
for m in middlewares:
    spec = m["spec"]
    if kind == "task":
        auth = spec.get("forwardAuth", {})
        if set(spec) != {"forwardAuth"} or set(auth) != {"address", "authResponseHeaders"} or not all(json.dumps(v) in shapes[0] for v in (m["metadata"]["name"], auth["address"])) \
                or f"authResponseHeaders == {json.dumps(auth['authResponseHeaders'])}" not in shapes[0]:
            problems.append(f"the middleware policy refuses the Middleware {m['metadata']['name']}")
        continue
    ok = json.dumps(m["metadata"]["name"]) in shapes[0] and len(spec) == 1
    ok = ok and (("forwardAuth" in spec and list(spec["forwardAuth"]) == ["address"] and json.dumps(spec["forwardAuth"]["address"]) in shapes[0])
                 or ("headers" in spec and list(spec["headers"]) == ["customRequestHeaders"] and set(spec["headers"]["customRequestHeaders"]) <= {"ate-target-actor", "Authorization"}
                     and json.dumps(spec["headers"]["customRequestHeaders"].get("ate-target-actor")) in shapes[0]))
    if not ok:
        problems.append(f"the middleware policy refuses the Middleware {m['metadata']['name']}")
if kind == "opencode" and len(middlewares) < 2:
    problems.append("the opencode agent renders no Middleware, so the middleware policy is not compared with one")
names = [v["expression"] for v in policies.get(f"{name}-deployer-networkpolicies", {}).get("validations", [])]
if kind == "pr-agent" and f"{name}-webhook" not in network_policies:
    problems.append("the example renders no network policy of the shim, so its name is not compared")
for made in network_policies:
    if not any(e.startswith("object.metadata.name in ") and f'"{made}"' in e for e in names):
        problems.append(f"the network policy rule does not allow {made}, which a child chart makes")
own = next(d for d in parent if d["kind"] == "AppProject" and d["metadata"]["name"] == "ai-agent-" + name)
if "argocd" in {d["namespace"] for d in own["spec"]["destinations"]}:
    problems.append("the agent project reaches argocd, where its deployment account lives")
if any("secrets" in r["resources"] or "*" in r["resources"] or ("roles" in r["resources"] and not (record_roles and (r["verbs"] == ["create"] or set(r.get("resourceNames", [])) == record_roles))) for r in roles[agent_ns]):
    problems.append("the account can reach Secrets or Roles in the namespace of the agent")
if not checked:
    problems.append("no object of a child chart was checked")
print("\n".join(sorted(set(problems))))
sys.exit(1 if problems else 0)
PY
is "the deployment account of the $deployed agent covers what its child charts make, and in the control plane namespace it can only delete the two Roles of earlier versions" "$?"
done

out="$(helm template d "$repo/charts/instance/agent" -f "$repo/tests/values/agent/minimal.yaml" --set agent.webhook=null --show-only templates/access/deployer-rbac.yaml --show-only templates/access/deployer-policies.yaml)"
grep -q 'expression: "false"' <<<"$out"
is "the account of an agent without a webhook route can make no route" "$?" "$out"

# ---- what the parent refuses ----------------------------------------------------------
refuse() { # name, expected error text, the agents block
  local file="$work/refuse.yaml" out
  { sed '/^agents:/,$d' "$incluster"; printf '%s\n' "$3"; } >"$file"
  out="$(ai_agent -f "$file" 2>&1)"
  [ $? -ne 0 ] && grep -qE -- "$2" <<<"$out" && ! grep -q 'kind: Application' <<<"$out"
  is "$1" "$?" "$out"
}
addresses='model: "ollama/example:1b", modelEndpoint: "http://model.example.test:11434", gitlabUrl: "http://gitlab.example.test"'
refuse "an agent with a webhook and no sender fails in the parent" 'allowFrom' "agents: {a: {type: pr-agent, $addresses, webhook: {port: 8080}}}"
refuse "an agent with a webhook and an empty sender list fails in the parent" 'allowFrom' "agents: {a: {type: pr-agent, $addresses, webhook: {port: 8080, allowFrom: []}}}"
refuse "an agent in the namespace of the control plane" 'namespace "ate-system" is reserved' "agents: {a: {type: pr-agent, namespace: ate-system, $addresses}}"
refuse "an agent in the namespace of Argo CD" 'namespace "argocd" is reserved' "agents: {a: {type: pr-agent, namespace: argocd, $addresses}}"
refuse "an agent in a namespace of the cluster" 'namespace "kube-system" is reserved' "agents: {a: {type: pr-agent, namespace: kube-system, $addresses}}"
for key in argocd substrate ate-system kube-a Bad_Name a-name-of-22-characters; do
  refuse "the instance key '$key' fails" "$key" "agents: {$key: {type: pr-agent, $addresses}}"
done
refuse "a list of agents fails: the key is the name, so two agents cannot have one name" "at '/agents': got array" "agents: [{name: a, type: pr-agent, $addresses}]"
for field in 'name: b' 'atespace: shared' 'actorName: rev' 'hopToken: x' 'helmValues: {}'; do
  refuse "an instance cannot set the generated or removed field ${field%%:*}" "/agents/a/${field%%:*}'|additional properties .*'${field%%:*}'" "agents: {a: {type: pr-agent, $field, $addresses}}"
done
refuse "an unknown agent type fails" "/agents/odd/type" "agents: {odd: {type: other-agent, $addresses}}"
refuse "an agent with no type fails" "missing property 'type'" "agents: {odd: {$addresses}}"
refuse "two agents in one namespace fail" 'namespace "shared" is also the namespace of agents.one' "agents:
  one: {type: pr-agent, namespace: shared, $addresses}
  two: {type: pr-agent, namespace: shared, $addresses}"
refuse "an agent in the namespace that another agent has by its key fails" 'is also the namespace of agents.one' "agents:
  one: {type: pr-agent, $addresses}
  two: {type: pr-agent, namespace: one, $addresses}"
refuse "an agent named like another agent plus a suffix fails" 'makes the Application "rev-actor", which agents.rev already makes' "agents:
  rev: {type: pr-agent, $addresses}
  rev-actor: {type: pr-agent, $addresses}"
refuse "an agent named like another agent plus -model-gateway fails" 'makes the Application "rev-model-gateway", which agents.rev already makes' "agents:
  rev: {type: pr-agent, $addresses}
  rev-model-gateway: {type: pr-agent, $addresses}"
refuse "an agent named like an Application of the stack fails" 'which the stack makes' "agents: {substrate-install: {type: pr-agent, $addresses}}"
access='access: {forwardAuthUrl: "http://oauth2-proxy.auth.svc:4180/oauth2/auth"}'
opencode='type: opencode, model: openai/mock-plan, modelGateway: {enabled: true}'
refuse "two opencode agents with one base host fail" 'baseHost "h.example.test" is also the baseHost of agents.a' "agents:
  a: {$opencode, opencode: {baseHost: h.example.test, users: [{name: ann, email: a@example.test}], $access}}
  b: {$opencode, opencode: {baseHost: h.example.test, users: [{name: ann, email: a@example.test}], $access}}"
refuse "a user with the name of the login host fails" 'is the login host auth.h.example.test' "agents:
  a: {$opencode, opencode: {baseHost: h.example.test, users: [{name: auth, email: a@example.test}], $access}}"
refuse "two users with one name fail" 'is also the name of users' "agents:
  a: {$opencode, opencode: {baseHost: h.example.test, users: [{name: ann, email: a@example.test}, {name: ann, group: g}], $access}}"
refuse "a webhook route on the host of a user fails" 'webhook.ingressRoute.host "ann.h.example.test" is also used by agents.a' "agents:
  a: {$opencode, opencode: {baseHost: h.example.test, users: [{name: ann, email: a@example.test}], $access}}
  b: {type: pr-agent, $addresses, webhook: {allowFrom: [{ipBlock: {cidr: 192.0.2.0/24}}], ingressRoute: {enabled: true, host: ann.h.example.test}}}"
refuse "a worker that is not larger than an actor fails" 'is not larger than the CPU of agents.a' "agents: {a: {type: pr-agent, cpuMillicores: 4000, $addresses}}"
refuse "an actor with as much memory as a worker fails" 'is not larger than the memory of agents.a' "agents: {a: {type: pr-agent, memoryBytes: 4294967296, $addresses}}"

# ---- empty stack, order, overlay, removal and image pins ---------------------------------------
{ sed '/^agents:/,$d' "$incluster"; echo 'agents: {}'; } >"$work/empty.yaml"
render_chain empty "$work/empty.yaml"
is "a stack with no agent renders the whole chain" "$?"
[ "$(app_names "$work/empty/parent.yaml")" = substrate ] && [ "$(grep -c '^kind: AppProject' "$work/empty/parent.yaml")" -eq 1 ]
is "a stack with no agent has the control plane and the shared project only" "$?"
python3 - "$incluster" "$work/reversed.yaml" <<'PY'
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
values["agents"] = dict(reversed(list(values["agents"].items())))
yaml.safe_dump(values, open(sys.argv[2], "w"), sort_keys=False)
PY
[ "$(ai_agent -f "$work/reversed.yaml")" = "$(ai_agent -f "$incluster")" ]
is "the order of the agents in a values file changes nothing" "$?"
cat >"$work/overlay.yaml" <<'YAML'
agents:
  second:
    type: pr-agent
    model: ollama/example:1b
    modelEndpoint: http://model.example.test:11434
    gitlabUrl: http://gitlab.example.test
  pr-agent:
    idleSuspend: {idleMinutes: 3}
YAML
ai_agent -f "$incluster" >"$work/base-parent.yaml"
ai_agent -f "$incluster" -f "$work/overlay.yaml" >"$work/overlay-parent.yaml"
python3 - "$work/base-parent.yaml" "$work/overlay-parent.yaml" <<'PY'
import sys, yaml
base, over = ({(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(open(f)) if d} for f in sys.argv[1:3])
assert set(over) - set(base) == {("Application", "second"), ("AppProject", "ai-agent-second")}, set(over) - set(base)
assert base[("Application", "coder")] == over[("Application", "coder")]
before, after = (d[("Application", "pr-agent")]["spec"]["source"]["helm"]["valuesObject"]["agent"] for d in (base, over))
assert after["idleSuspend"].pop("idleMinutes") == 3 and before["idleSuspend"].pop("idleMinutes") == 10
assert before == after, (before, after)
PY
is "an overlay adds an agent and changes one field of another, and keeps every other value" "$?"
pin() { printf 'registry.example.test/%s@sha256:%064d' "$1" "$2"; }
{ cat "$incluster"; printf 'images:\n  prAgent: %s\n  opencodeAgent: %s\n  sessionGate: %s\n  registration: sha256:%064d\n' "$(pin pr 1)" "$(pin oc 2)" "$(pin gate 3)" 4; } >"$work/pins.yaml"
render_chain pins "$work/pins.yaml"
is "a stack with its own image pins renders the whole chain" "$?"
grep -qF "$(pin pr 1)" "$work/pins/pr-agent.yaml" && grep -qF "$(pin oc 2)" "$work/pins/coder.yaml" && grep -qF "$(pin gate 3)" "$work/pins/coder.yaml" \
  && [ "$(cat "$work/pins/pr-agent.yaml" "$work/pins/coder.yaml" | grep -cE 'digest: .?sha256:0{63}4')" -eq 4 ]
is "the image pins reach the actors, the session gate, the registration and idle suspend" "$?"
out="$(ai_agent -f "$incluster" --set images.prAgent=pragent/pr-agent:latest 2>&1)"
[ $? -ne 0 ] && grep -q 'prAgent' <<<"$out"
is "an image without a digest fails" "$?" "$out"
out="$(ai_agent -f "$incluster" --set "images.prAgent=@sha256:$(printf '%064d' 1)" 2>&1)"
[[ $? -ne 0 && "$out" == *prAgent* ]]
is "an image without a name fails" "$?" "$out"

# ---- the checks of one agent ------------------------------------------------------------
# The parent resolves the instance "a" and checks its fields. The agent chart then renders from that resolved input, so
# each case runs the same two steps as Argo CD. --set and --set-json go to the parent, --show-only to the agent chart.
{ sed '/^agents:/,$d' "$incluster"; printf '%s\n' 'agents:' '  a: {type: pr-agent, model: "ollama/qwen3-coder:30b", modelEndpoint: "http://model.example.test:11434", gitlabUrl: "http://gitlab.example.test"}'; } >"$work/one.yaml"
# The same instance without a model endpoint of its own, for the model gateway.
sed 's/ modelEndpoint: "[^"]*",//' "$work/one.yaml" >"$work/no-endpoint.yaml"
agent_chart() { # [--no-endpoint] then pairs of helm arguments
  local parent=() child=() given="$work/one.yaml"
  if [ "${1:-}" = --no-endpoint ]; then given="$work/no-endpoint.yaml"; shift; fi
  while [ $# -gt 0 ]; do
    if [ "$1" = --show-only ]; then child+=("$1" "$2"); else parent+=("$1" "$2"); fi
    shift 2
  done
  ai_agent -f "$given" ${parent[@]+"${parent[@]}"} >"$work/one-parent.yaml" || return 1
  app_values "$work/one-parent.yaml" a "$work/one-values.yaml" || return 1
  helm template a "$repo/charts/instance/agent" -f "$work/one-values.yaml" ${child[@]+"${child[@]}"}
}
agent_fails() { # name, expected text, helm arguments
  local name="$1" text="$2" out
  shift 2
  out="$(agent_chart "$@" 2>&1)"
  [ $? -ne 0 ] && grep -qE -- "$text" <<<"$out" && ! grep -q 'kind: Application' <<<"$out"
  is "$name" "$?" "$out"
}
out="$(agent_chart --show-only templates/applications/actor.yaml)"
grep -q 'CONFIG__MODEL: ollama/qwen3-coder:30b' <<<"$out" && grep -q 'OLLAMA__API_BASE: http://model.example.test:11434' <<<"$out" && grep -q 'CONFIG__CUSTOM_MODEL_MAX_TOKENS: "16000"' <<<"$out" \
  && grep -q 'name: pr-agent$' <<<"$out" && grep -q 'atespace: a$' <<<"$out"
is "the actor has the model, the model address, the context length, the actor name pr-agent and the atespace of the key" "$?" "$out"
out="$(agent_chart --set agents.a.model=openai/large --set agents.a.modelEndpoint=http://Model.example.test:4000/v1 --set agents.a.modelStreaming=true --show-only templates/applications/actor.yaml)"
grep -q 'LITELLM__CUSTOM_LLM_PROVIDER: openai$' <<<"$out" && grep -q 'LITELLM__FORCE_STREAMING_CUSTOM_LLM_PROVIDER: openai$' <<<"$out" && grep -qF '["http://model.example.test:4000/v1"]' <<<"$(grep -A1 'LITELLM__FORCE_STREAMING_API_BASE_SUBSTRINGS' <<<"$out")"
is "modelStreaming sets the provider and the base URL that pr-agent streams for" "$?" "$out"

# The resolved inputs that the tests of the agent chart use are what the parent passes today.
resolved_matches() { # fixture file, agents block
  { sed '/^agents:/,$d' "$repo/tests/values/ai-agents/pr-agent.yaml"; printf '%s\n' "$2"; } >"$work/resolve.yaml"
  ai_agent -f "$work/resolve.yaml" >"$work/resolve-parent.yaml" || return 1
  python3 - "$work/resolve-parent.yaml" "$1" <<'PY'
import sys, yaml
given = next(d for d in yaml.safe_load_all(open(sys.argv[1])) if d and d["kind"] == "Application" and d["spec"]["source"]["path"] == "charts/instance/agent")
assert given["spec"]["source"]["helm"]["valuesObject"] == yaml.safe_load(open(sys.argv[2]))
PY
}
resolved_matches "$repo/tests/values/agent/minimal.yaml" 'agents: {pr-agent: {type: pr-agent, model: "ollama/qwen3-coder:30b", modelEndpoint: "http://model.example.test:11434", gitlabUrl: "http://gitlab.example.test"}}'
is "tests/values/agent/minimal.yaml is the resolved input of a pr-agent" "$?"
resolved_matches "$repo/tests/values/agent/opencode.yaml" 'agents: {coder: {type: opencode, model: openai/mock-plan, modelGateway: {enabled: true}, opencode: {baseHost: agents.example.test, users: [{name: ann, email: ann@example.test, connectors: [git]}], connectors: {git: {urls: ["https://git.example.test"]}}, access: {forwardAuthUrl: "http://oauth2-proxy.auth.svc:4180/oauth2/auth"}}}}'
is "tests/values/agent/opencode.yaml is the resolved input of an opencode agent" "$?"

# ---- the model gateway --------------------------------------------------------------------------
gw=(--no-endpoint --set agents.a.modelGateway.enabled=true --set agents.a.model=openai/small --set-json 'agents.a.modelGateway.routes=[{"name":"small","provider":"ollama","url":"http://ollama.example.test:11434"}]')
out="$(agent_chart "${gw[@]}" --show-only templates/applications/actor.yaml)"
grep -q 'OPENAI__API_BASE: http://model-gateway.a.svc.cluster.local:4000/v1' <<<"$out" && grep -q 'ate-secret://k8s.io/default/a/model-gateway/key' <<<"$out" \
  && grep -q 'model-gateway.a.svc.cluster.local' <<<"$out"
is "with the model gateway, the actor calls the gateway of its namespace with the key of the gateway" "$?" "$out"
out="$(agent_chart "${gw[@]}" --show-only templates/applications/model-gateway.yaml)"
grep -q 'path: charts/services/model-gateway' <<<"$out" && grep -q 'timeoutSeconds: 290' <<<"$out" && grep -q 'agentType: pr-agent' <<<"$out" \
  && grep -q 'name: a-model-gateway' <<<"$out" && grep -q 'resources-finalizer.argocd.argoproj.io' <<<"$out"
is "the gateway Application ends a call 10 seconds before pr-agent gives up, and answers the mock for the type of the agent" "$?" "$out"
! agent_chart --show-only templates/applications/model-gateway.yaml >/dev/null 2>&1
is "without modelGateway.enabled there is no gateway" "$?"
agent_fails "the gateway and a model endpoint of your own fail" "agents.a.modelEndpoint must be left out" "${gw[@]}" --set agents.a.modelEndpoint=http://model.example.test:11434
agent_fails "a model that the gateway does not serve fails" 'serves no model "large"' "${gw[@]}" --set agents.a.model=openai/large
agent_fails "a fallback model that the gateway does not serve fails" 'serves no model "other"' "${gw[@]}" --set 'agents.a.fallbackModels={openai/other}'
agent_fails "an ollama/ model with the gateway fails" 'start with openai/' "${gw[@]}" --set agents.a.model=ollama/small
agent_fails "a gateway timeout as long as the timeout of pr-agent fails" "must be below modelTimeoutSeconds" "${gw[@]}" --set agents.a.modelGateway.timeoutSeconds=300
agent_fails "a pr-agent timeout of 10 seconds or less leaves the gateway no time and fails" "is too short" "${gw[@]}" --set agents.a.modelTimeoutSeconds=10
agent_fails "a gateway timeout of 0 fails, and is not read as unset" 'timeoutSeconds' "${gw[@]}" --set agents.a.modelGateway.timeoutSeconds=0
agent_fails "the gateway takes no override of its values" 'helmValues' "${gw[@]}" --set agents.a.modelGateway.helmValues.key.name=other
out="$(agent_chart "${gw[@]}" --show-only templates/applications/model-gateway.yaml)"
grep -q 'kubernetes.io/metadata.name: ate-system' <<<"$out" && grep -q 'name: model-gateway$' <<<"$(grep -A2 '^        key:' <<<"$out")"
is "the gateway lets in the egress gateway of the control plane, and keeps the key name that the agent reads" "$?" "$out"
out="$(agent_chart --no-endpoint --set agents.a.modelGateway.enabled=true --set agents.a.model=openai/mock --show-only templates/applications/model-gateway.yaml)"
grep -q 'routes: \[\]' <<<"$out" && grep -q 'enabled: true' <<<"$out"
is "a test agent with only the mock renders, with no route" "$?" "$out"
out="$(agent_chart "${gw[@]}" --set agents.a.model=openai/mock --show-only templates/applications/actor.yaml)"
grep -q 'CONFIG__MODEL: openai/mock' <<<"$out"
is "the mock model is a model of the gateway" "$?" "$out"
agent_fails "the mock model fails when the mock is off" 'serves no model "mock"' "${gw[@]}" --set agents.a.model=openai/mock --set agents.a.modelGateway.mock.enabled=false
out="$(agent_chart "${gw[@]}" --show-only templates/access/deployer-rbac.yaml --show-only templates/access/deployer-policies.yaml)"
grep -q 'model-gateway' <<<"$out"
is "the deployment account of the agent may write the network policy of the gateway" "$?" "$out"

gateway() { helm template g "$repo/charts/services/model-gateway" "$@"; }
out="$(gateway -f "$repo/tests/values/model-gateway/routes.yaml")"
grep -q 'model: "ollama/small"' <<<"$out" && grep -q 'model: "openai/vendor/large"' <<<"$out" && grep -q 'api_key: "os.environ/ROUTE_KEY_1"' <<<"$out" \
  && grep -q 'name: "llm-key"' <<<"$(grep -A4 'name: ROUTE_KEY_1' <<<"$out")" && grep -q 'timeout: 290' <<<"$out" && grep -q 'num_retries: 0' <<<"$out"
is "a route names its provider and model, reads its key from the Secret, ends a call after the timeout and retries nothing" "$?" "$out"
grep -q 'name: ca-bundle' <<<"$out" && grep -q '/etc/ssl/certs/ca-certificates.crt /config/trusted-ca.pem' <<<"$out" && grep -q '/ca/ca-bundle.pem' <<<"$(grep -A1 'name: SSL_CERT_FILE' <<<"$out")"
is "a private CA joins the public roots in the file that the gateway trusts" "$?" "$out"
out="$(gateway)"
grep -q 'mock_response: "review:' <<<"$out" && ! grep -q 'name: ca-bundle' <<<"$out" && ! grep -q 'SSL_CERT_FILE' <<<"$out" \
  && grep -q 'refreshPolicy: CreatedOnce' <<<"$out" && grep -qF '"key": "sk-{{ .password }}"' <<<"$out"
is "by default the gateway serves the pr-agent mock, trusts the public roots only and makes its key once" "$?" "$out"
out="$(gateway --set mock.enabled=false 2>&1)"
[ $? -ne 0 ] && grep -q 'the gateway has no model' <<<"$out"
is "a gateway with no route and no mock fails" "$?" "$out"
out="$(gateway --set-json 'routes=[{"name":"m","provider":"ollama","url":"http://a.example.test"},{"name":"m","provider":"ollama","url":"http://b.example.test"}]' 2>&1)"
[ $? -ne 0 ] && grep -q 'routes repeats the model "m"' <<<"$out"
is "two routes with one name fail" "$?" "$out"
out="$(gateway -f "$repo/tests/values/model-gateway/scripted.yaml")"
grep -q 'model: "scripted-mock/mock-analysis"' <<<"$out" && grep -q 'custom_handler: scripted_mock.handler' <<<"$out"   && grep -q '^  scripted_mock.py: ' <<<"$out" && grep -q '^  scripts.json: ' <<<"$out" && ! grep -q '      mock_response: ' <<<"$out"
is "scripted mocks are models of the custom provider, with the handler and the scripts beside the config" "$?" "$out"
! grep -q 'custom_provider_map' <<<"$(gateway)"
is "without scripted mocks the gateway loads no handler" "$?"
out="$(gateway --set mock.agentType=opencode --set-json 'scriptedMocks={"mock-build":{"steps":[{"say":"mine"}]}}')"
grep -q 'model: "scripted-mock/mock-plan"' <<<"$out" && grep -q 'model: "scripted-mock/mock-build"' <<<"$out" \
  && grep -q 'mock_response: "This is the fixed answer of the mock model' <<<"$out" && grep -q 'tools.mock.echo' <<<"$out" \
  && grep -q 'mine' <<<"$(grep '^  scripts.json: ' <<<"$out")"
is "the opencode mock answers a fixed text and brings the scripts of the two profiles, which the values override" "$?" "$out"
out="$(gateway --set-json 'scriptedMocks={"mock":{"steps":[{"say":"x"}]}}' 2>&1)"
[ $? -ne 0 ] && grep -q 'the scripted mock "mock" has the name of another model' <<<"$out"
is "a scripted mock with the name of the mock fails" "$?" "$out"
out="$(gateway --set-json 'scriptedMocks={"s":{"steps":[{"tool":"echo","say":"x"}]}}' 2>&1)"
[ $? -ne 0 ]
is "a step that is both a tool call and a text fails" "$?" "$out"
! grep -q 'LITELLM__' <<<"$(agent_chart --set agents.a.model=openai/large --show-only templates/applications/actor.yaml)"
is "without agent.modelStreaming the actor has no streaming setting" "$?"
agent_fails "streaming with a model that is not openai/ fails" "agents.a.modelStreaming needs a model" --set agents.a.modelStreaming=true
out="$(agent_chart --set agents.a.globalSettingsRepo=pr-agent-settings --set agents.a.useGroupSettingsFile=true --show-only templates/applications/actor.yaml)"
grep -q 'CONFIG__GLOBAL_SETTINGS_REPO: pr-agent-settings$' <<<"$out" && grep -qE 'CONFIG__USE_GROUP_SETTINGS_FILE: .?true.?$' <<<"$out"
is "agent.globalSettingsRepo and agent.useGroupSettingsFile turn on the shared settings" "$?" "$out"
! grep -qE 'CONFIG__(GLOBAL_SETTINGS_REPO|USE_GROUP_SETTINGS_FILE)' <<<"$(agent_chart --show-only templates/applications/actor.yaml)"
is "by default the actor has no shared settings" "$?"
agent_fails "subgroup settings without a settings project fail" "missing property 'globalSettingsRepo'" --set agents.a.useGroupSettingsFile=true
agent_fails "a settings project with a path fails" 'globalSettingsRepo' --set agents.a.globalSettingsRepo=group/pr-agent-settings
for name in .. -settings settings. settings.git settings.atom; do
  agent_fails "the settings project name '$name' fails" 'globalSettingsRepo' --set-string "agents.a.globalSettingsRepo=$name"
done
grep -q 'CONFIG__OUTPUT_RUN_DETAILS' <<<"$(agent_chart --show-only templates/applications/actor.yaml)" && ! grep -q 'CONFIG__OUTPUT_RUN_DETAILS' <<<"$(agent_chart --set agents.a.runDetails=false --show-only templates/applications/actor.yaml)"
is "agent.runDetails false leaves the run details setting out" "$?"
! grep -q 'OTEL__IS_ENABLED' <<<"$(agent_chart --show-only templates/applications/actor.yaml)"
is "metrics are off when no endpoint is set" "$?"
python3 - "$(agent_chart --set agents.a.metricsCollector.enabled=true --set 'agents.a.fallbackModels={ollama/small:8b,ollama/tiny:3b}' --set 'agents.a.modelContextLengths.ollama/small:8b=64000' --set 'agents.a.modelContextLengths.ollama/tiny:3b=8000' --show-only templates/applications/actor.yaml)" <<'PY'
import sys, yaml
app = yaml.safe_load(sys.argv[1])
command = app["spec"]["source"]["helm"]["valuesObject"]["actors"][0]["command"]
longest = max(len(part) for part in command)
# Agent Substrate refuses an inline command of more than 4096 characters; keep 5 percent in hand.
assert longest <= 3900, f"the inline command is {longest} characters, and the limit of Agent Substrate is 4096"
assert "#" not in "".join(line.lstrip()[:1] for line in command[2].splitlines()), "a comment line is left in the inline command"
PY
is "the inline command of the actor with metrics and model lengths is under the 4096 character limit of Agent Substrate, with no comment lines" "$?"
out="$(agent_chart --set agents.a.metricsCollector.enabled=true --show-only templates/applications/actor.yaml)"
grep -q 'OTEL__OTLP_ENDPOINT: http://pr-agent-metrics.a.svc.cluster.local:4318' <<<"$out" && grep -q 'ate-secret://k8s.io/default/a/pr-agent-metrics/password' <<<"$out" && ! grep -q 'GUNICORN_WORKERS' <<<"$out"
is "the metrics collector is the OTLP endpoint of the actor, with the generated token sent by the egress proxy" "$?" "$out"
out="$(agent_chart --set agents.a.metricsCollector.enabled=true --show-only templates/applications/actor.yaml)"
grep -q 'OTEL_RESOURCE_ATTRIBUTES: ate.actor=a/pr-agent' <<<"$out" && grep -q 'pr_agent.commands_in_flight' <<<"$out" && grep -q 'keep_base_url=True' <<<"$out" && grep -q 'runpy.run_module("gunicorn"' <<<"$out"
is "with metrics the actor command has the in-flight patch, and the env names the actor" "$?" "$out"
out="$(agent_chart --set agents.a.metricsCollector.enabled=true --set agents.a.namespace=other --show-only templates/applications/actor.yaml)"
grep -q 'OTEL_RESOURCE_ATTRIBUTES: ate.actor=a/pr-agent' <<<"$out"
is "the actor label follows the atespace of the key, not the namespace" "$?" "$out"
out="$(agent_chart --show-only templates/applications/actor.yaml)"
! grep -q 'commands_in_flight' <<<"$out" && ! grep -q 'OTEL_RESOURCE_ATTRIBUTES' <<<"$out" && grep -q 'keep_base_url=True' <<<"$out"
is "without metrics the actor command has no in-flight patch and no resource attribute" "$?" "$out"
out="$(helm template m "$repo/charts/types/pr-agent/metrics" --show-only templates/configmap.yaml)"
grep -q 'set(attributes\["ate.actor"\], resource.attributes\["ate.actor"\])' <<<"$out" && grep -q 'set(attributes\["worker"\], resource.attributes\["service.instance.id"\])' <<<"$out" && ! grep -q 'action: delete' <<<"$out" && grep -q 'processors: \[memory_limiter, filter/pr_agent, transform/actor\]' <<<"$out"
is "the collector copies ate.actor and the worker id to labels, after the pr_agent filter" "$?" "$out"
out="$(agent_chart --set agents.a.metricsCollector.enabled=true --set agents.a.metricsApiKeySecret.name=metrics-token --set agents.a.metricsApiKeySecret.key=token --show-only templates/types/pr-agent/metrics.yaml)"
grep -q 'generateToken: false' <<<"$out" && grep -q 'name: metrics-token' <<<"$out" && grep -q 'key: token' <<<"$out"
is "a metrics Secret of your own turns the generated token off" "$?" "$out"
! grep -q 'name: a-metrics' <<<"$(agent_chart)"
is "the metrics Application is off by default" "$?"
out="$(agent_chart --set agents.a.metricsCollector.enabled=true --set agents.a.dashboard.enabled=true --show-only templates/types/pr-agent/metrics.yaml)"
grep -q 'actor: a/pr-agent' <<<"$out" && grep -q 'enabled: true' <<<"$(grep -A4 'dashboard:' <<<"$out")"
is "the dashboard value reaches the metrics chart with the actor" "$?" "$out"
out="$(agent_chart --set agents.a.metricsCollector.enabled=true --show-only templates/types/pr-agent/metrics.yaml)"
grep -q 'enabled: false' <<<"$(grep -A4 'dashboard:' <<<"$out")"
is "the dashboard is off by default" "$?" "$out"
grep -q 'substrateNamespace: ate-system' <<<"$out"
is "the dashboard reads the logs of the workers in the namespace of Substrate" "$?" "$out"
agent_fails "the dashboard without the collector fails" "agents.a.dashboard.enabled needs agents.a.metricsCollector.enabled" --set agents.a.dashboard.enabled=true
out="$(helm template m "$repo/charts/types/pr-agent/metrics")" && ! grep -q 'grafana_dashboard' <<<"$out"
is "the metrics chart makes no dashboard ConfigMap by default" "$?"
helm template reviewer-metrics "$repo/charts/types/pr-agent/metrics" --set dashboard.enabled=true --set dashboard.name=reviewer --set dashboard.actor=ate/rev --show-only templates/dashboard.yaml \
  | python3 -c '
import json, re, sys, yaml
cm = yaml.safe_load(sys.stdin)
d = json.loads(cm["data"]["ai-agent-reviewer.json"])
assert cm["metadata"]["labels"]["grafana_dashboard"] == "1"
assert d["uid"] == "ai-agent-reviewer" and d["title"] == "Agent: reviewer" and len(d["panels"]) == 22
exprs = [t["expr"] for p in d["panels"] for t in p.get("targets", []) if p["datasource"]["type"] == "prometheus"]
logs = [t["expr"] for p in d["panels"] for t in p.get("targets", []) if p["datasource"]["type"] == "loki"]
assert len(logs) == 5 and all(re.search(r"^(sum by \(status\) \(count_over_time\()?[{]namespace=\"\$(substrate_)?namespace\", ", e) for e in logs), logs
assert not re.search(r"__[A-Z_]+__", json.dumps(d)), "a placeholder is left in the dashboard"
assert not any("[24h]" in e for e in exprs), "a panel has a fixed 24 hour window, and must follow the time range"
assert all(e.count("increase(") == e.count(" unless max without") and "min_over_time(" in e and "last_over_time(" in e for e in exprs if "increase(" in e), "a panel counts with a bare increase(), which loses the first value of a new series"
assert all("increase(" not in e for e in exprs if "$__interval" in e), "a chart counts a bucket with increase(), which loses a jump between two buckets"
assert all("[30d:1m] offset $__interval" in e for e in exprs if "$__interval" in e and "_total{" in e), "a bucket count must compare the counter with the last value known before the bucket, or a gap counts the old events again"
import re
merge = "max without (job, endpoint, container, service, pod, instance) ("
unmerged = [e for e in exprs for m in re.finditer(r"pr_agent_[a-z_]+_total[{]", e) if not e[:m.start()].endswith(merge)]
assert not unmerged, "a counter reads a series with its scrape labels, so a restart of the collector counts the old events again: " + unmerged[0]
timeline = [x for x in d["panels"] if x["id"] == 12][0]
assert any(o["matcher"]["options"] == "No command answered yet" and o["properties"][0]["id"] == "custom.hideFrom" and o["properties"][0]["value"]["viz"] for o in timeline["fieldConfig"]["overrides"]), "the placeholder row of the timeline must be hidden from the chart"
assert "No command answered yet" in timeline["targets"][0]["expr"], "the timeline needs the placeholder so that it never has an empty result"
assert any("sum by (pr_agent_command)" in t["expr"] and "outcome=\"failed\"" in t["expr"] for x in d["panels"] if x["id"] == 13 for t in x["targets"]), "the failures chart must split by command"
assert d["time"]["from"] == "now-24h" and "ai-agent" in d["tags"] and d["graphTooltip"] == 1
assert all("ate_actor=\"ate/rev\"" in e for e in exprs), exprs
'
is "the dashboard ConfigMap holds JSON with the uid, the title, 22 panels (18 and 4 section rows), every number on the time range, the actor in every metrics query, and a namespace in every log query" "$?"
! grep -q 'PR_REVIEWER__ENABLE_LARGE_PR_CHUNKING' <<<"$(agent_chart --set agents.a.largeReviews=false --show-only templates/applications/actor.yaml)" && grep -q 'PR_REVIEWER__MAX_NUMBER_OF_CALLS: "5"' <<<"$(agent_chart --set agents.a.maxReviewCalls=5 --show-only templates/applications/actor.yaml)"
is "agent.largeReviews and agent.maxReviewCalls set the chunking" "$?"
grep -q 'CONFIG__AI_TIMEOUT: "300"' <<<"$(agent_chart --set agents.a.modelTimeoutSeconds=300 --show-only templates/applications/actor.yaml)"
is "agent.modelTimeoutSeconds sets the model timeout" "$?"
out="$(agent_chart --set agents.a.model=openai/example-model --set agents.a.modelEndpoint=https://llm.example.test/v1 --set agents.a.egressTrustBundle=true --set agents.a.modelApiKeySecret.name=model-key --set agents.a.modelApiKeySecret.key=api-key --show-only templates/applications/actor.yaml)"
grep -q 'OPENAI__API_BASE: https://llm.example.test/v1' <<<"$out" && grep -q 'OPENAI__KEY: replaced-by-the-egress-proxy' <<<"$out" && grep -q 'SSL_CERT_FILE' <<<"$out" && grep -q 'egressTrustBundle: true' <<<"$out"
is "an https model server with a key trusts the egress CA and gets a placeholder key" "$?" "$out"
agent_fails "a null field fails, and is not read as unset" "gitlabExtraUrls': got null" --set agents.a.gitlabExtraUrls=null
agent_fails "an agent with no model endpoint fails" "missing property 'modelEndpoint'" --no-endpoint
agent_fails "an agent with no GitLab address fails" "/agents/a/gitlabUrl" --set agents.a.gitlabUrl=
agent_fails "an agent with no namespace fails" "/agents/a/namespace" --set agents.a.namespace=
agent_fails "an IP address as the model endpoint fails" 'must use a DNS name' --set agents.a.modelEndpoint=http://192.0.2.10:11434
agent_fails "an address with another scheme fails" "/agents/a/modelEndpoint" --set agents.a.modelEndpoint=ftp://model.example.test
agent_fails "a model with an unknown provider prefix fails" "/agents/a/model'" --set agents.a.model=other/model
agent_fails "an https model without the trust bundle fails" "agents.a.egressTrustBundle must be true" --set agents.a.model=openai/example-model --set agents.a.modelEndpoint=https://llm.example.test
agent_fails "an https GitLab address without the trust bundle fails" "agents.a.egressTrustBundle must be true" --set agents.a.gitlabUrl=https://git.example.test
agent_fails "an extra GitLab address without a scheme fails" "/agents/a/gitlabExtraUrls/0" --set 'agents.a.gitlabExtraUrls={git.example.test}'
agent_fails "an extra GitLab address that is an IP address fails" "gitlabExtraUrls.0. must use a DNS name" --set 'agents.a.gitlabExtraUrls={http://192.0.2.20}'
agent_fails "an extra GitLab address that repeats the first fails" "repeats the GitLab host" --set 'agents.a.gitlabExtraUrls={http://gitlab.example.test}'
agent_fails "an extra GitLab address on the model host fails" "same host as the model server" --set 'agents.a.gitlabExtraUrls={http://model.example.test}'
agent_fails "a metrics endpoint on the model host fails" "agents.a.metricsEndpoint has the same host" --set agents.a.metricsEndpoint=http://model.example.test:9090
agent_fails "a model key Secret with no key fails" "missing property 'key'" --set agents.a.modelApiKeySecret.name=model-key
agent_fails "a model key Secret with no name fails" "missing property 'name'" --set agents.a.modelApiKeySecret.key=api-key
agent_fails "a review call cap that is not a number fails" "/agents/a/maxReviewCalls" --set agents.a.maxReviewCalls=abc
grep -q 'CONFIG__FALLBACK_MODELS: .\["ollama/small:8b","ollama/tiny:3b"\]' <<<"$(agent_chart --set 'agents.a.fallbackModels={ollama/small:8b,ollama/tiny:3b}' --show-only templates/applications/actor.yaml)" && grep -q 'CONFIG__FALLBACK_MODELS: .\[\]' <<<"$(agent_chart --show-only templates/applications/actor.yaml)"
is "agent.fallbackModels sets the fallback list, empty by default" "$?"
out="$(agent_chart --set 'agents.a.fallbackModels={ollama/small:8b}' --show-only templates/applications/actor.yaml)"; plain="$(agent_chart --show-only templates/applications/actor.yaml)"
grep -q 'CONFIG__RETRY_SAME_MODEL_ON_TIMEOUT: "false"' <<<"$out" && grep -q 'CONFIG__NUM_RETRIES: "1"' <<<"$out" && ! grep -q 'RETRY_SAME_MODEL_ON_TIMEOUT' <<<"$plain" && grep -q 'CONFIG__AI_TIMEOUT: "300"' <<<"$plain"
is "with fallbackModels the actor fails over at once, and the timeout defaults to 300 seconds" "$?"
out="$(agent_chart --set 'agents.a.fallbackModels={ollama/small:8b}' --set agents.a.retrySameModelOnTimeout=true --set agents.a.modelRetries=3 --show-only templates/applications/actor.yaml)"; plain="$(agent_chart --set agents.a.modelRetries=0 --show-only templates/applications/actor.yaml)"
grep -q 'CONFIG__RETRY_SAME_MODEL_ON_TIMEOUT: "true"' <<<"$out" && grep -q 'CONFIG__NUM_RETRIES: "3"' <<<"$out" && grep -q 'CONFIG__NUM_RETRIES: "0"' <<<"$plain"
is "agent.retrySameModelOnTimeout and agent.modelRetries override the failover defaults" "$?"
grep -q 'GUNICORN_WORKERS: "4"' <<<"$(agent_chart --set agents.a.workers=4 --show-only templates/applications/actor.yaml)" && ! grep -q 'GUNICORN_' <<<"$(agent_chart --show-only templates/applications/actor.yaml)"
is "agent.workers overrides the worker processes, and none is set by default so pr-agent counts them from the CPUs" "$?"
grep -q 'GUNICORN_MAX_WORKERS: "8"' <<<"$(agent_chart --set agents.a.maxWorkers=8 --show-only templates/applications/actor.yaml)"
is "agent.maxWorkers sets the ceiling of the automatic worker count" "$?"
agent_fails "zero workers fail" "/agents/a/workers" --set agents.a.workers=0
agent_fails "a zero ceiling fails" "/agents/a/maxWorkers" --set agents.a.maxWorkers=0
agent_fails "a model retry count above 10 fails" "/agents/a/modelRetries" --set agents.a.modelRetries=11
out="$(agent_chart --set 'agents.a.fallbackModels={ollama/small:8b}' --set agents.a.contextLength=16000 --set 'agents.a.modelContextLengths.ollama/small:8b=64000' --show-only templates/applications/actor.yaml)"
grep -q 'MAX_TOKENS.update({"ollama/small:8b":64000})' <<<"$out" && grep -q '64000' <<<"$(grep -A1 'CONFIG__MAX_MODEL_TOKENS' <<<"$out")" && grep -q '16000' <<<"$(grep -A1 'CONFIG__CUSTOM_MODEL_MAX_TOKENS' <<<"$out")"
is "modelContextLengths gives a model its own limit and raises the cap to the largest" "$?" "$out"
! grep -q 'MAX_TOKENS.update' <<<"$(agent_chart --show-only templates/applications/actor.yaml)"
is "without modelContextLengths the command does not touch the table of pr-agent" "$?"
agent_fails "a limit for a model that the agent does not use fails" "agents.a.modelContextLengths names" --set 'agents.a.modelContextLengths.ollama/other=1000'
grep -q 'CONFIG__CUSTOM_MODEL_MAX_TOKENS' <<<"$(agent_chart --set agents.a.contextLength=1000000 --show-only templates/applications/actor.yaml)" && out="$(agent_chart --set-json agents.a.contextLength=1000000 --show-only templates/applications/actor.yaml)" && grep -q '"1000000"' <<<"$(grep -A1 'CONFIG__CUSTOM_MODEL_MAX_TOKENS' <<<"$out")"
is "a context length of one million stays a whole number" "$?"
many="$(python3 -c 'import json; print(json.dumps(["ollama/a-model-with-a-long-name-%02d" % i for i in range(100)]))')"
lengths="$(python3 -c 'import json; print(json.dumps({"ollama/a-model-with-a-long-name-%02d" % i: 1000 for i in range(100)}))')"
agent_fails "so many model lengths that the command is too long fail" 'Agent Substrate refuses more than 4096' --set-json "agents.a.fallbackModels=$many" --set-json "agents.a.modelContextLengths=$lengths"
agent_fails "a fallback model with another prefix fails" "fallbackModels.0. must use the same prefix" --set 'agents.a.fallbackModels={openai/other}'
agent_fails "a value that the schema does not know fails, so a typo does not pass silently" 'idleSuspnd' --set agents.a.idleSuspnd.enabled=true
agent_fails "a nested value that the schema does not know fails" 'enable' --set agents.a.idleSuspend.enable=true
agent_fails "a model timeout that is not a number fails" "/agents/a/modelTimeoutSeconds" --set agents.a.modelTimeoutSeconds=abc
agent_fails "a webhook with no sender fails in the agent chart" 'allowFrom' --set agents.a.webhook.port=8080
agent_fails "idle suspend with no Prometheus address fails" "missing property 'prometheusUrl'" --set agents.a.idleSuspend.enabled=true

# ---- the opencode agent of each example ---------------------------------------------------------
coder="$work/incluster/coder.yaml"
for suffix in actor registration idle-suspend model-gateway session-gate mock-mcp; do
  grep -q "^  name: coder-$suffix\$" "$coder"
  is "the opencode agent renders the Application coder-$suffix" "$?" missing
done
! grep -qE '^  name: coder-(webhook|metrics)$' "$coder"
is "the opencode agent renders no webhook shim and no metrics collector" "$?"
out="$(python3 - "$work/incluster/coder.yaml" "$work/external/coder.yaml" <<'PY' 2>&1
import base64, json, sys, yaml
def apps(path):
    return {d["metadata"]["name"]: d["spec"]["source"]["helm"]["valuesObject"] for d in yaml.safe_load_all(open(path)) if d and d["kind"] == "Application"}
bundle = "/run/ate/egress-trust-bundle/trust-bundle.pem"
def hosts(actor):
    return [(r["protocol"], r["hostnames"][0], r["ports"][0], (r.get("credential") or (r.get("credentials") or [{}])[0]).get("credentialUri")) for r in actor["egress"]]
key = "ate-secret://k8s.io/default/coder/model-gateway/key"
gateway = ("http", "model-gateway.coder.svc.cluster.local", 4000, key)
inc, ext = apps(sys.argv[1]), apps(sys.argv[2])
problems = []
def check(ok, what):
    if not ok:
        problems.append(what)
# One actor for each user, from one image, with the egress CA for node, git and the others, on port 80.
actors = inc["coder-actor"]["actors"]
check([a["name"] for a in actors] == ["ann", "bob"], "one actor for each user")
for a in actors:
    env = a["env"]
    check(all(env[v] == bundle for v in ("NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "GIT_SSL_CAINFO")), "the three CA variables")
    check(a["egressTrustBundle"] and not a["warm"] and env["OPENCODE_PORT"] == "80" and a["wakeupProbe"]["port"] == 80, "port 80, cold, the trust bundle")
    check(a["durableDirs"] == {"home": "/home/opencode", "workspace": "/workspace"}, "the home and the workspace stay when the actor moves to a new template")
    check(env["OPENCODE_MODEL"] == "mock-plan" and json.loads(env["OPENCODE_MODELS"]) == ["mock", "mock-build"], "the models of the gateway")
    check(json.loads(env["OPENCODE_MCP_SERVERS"]) == [{"name": "mock", "url": "http://mock-mcp.coder.svc.cluster.local:3001/mcp"}], "the mock MCP server")
    check(hosts(a) == [gateway, ("http", "mock-mcp.coder.svc.cluster.local", 3001, None)], "the base egress: the gateway and the mock MCP server")
check(inc["coder-registration"]["actors"] == actors, "the registration gets the same actors")
bindings = {b["role"]: b["members"] for b in inc["coder-registration"]["accessBindings"]}
check(bindings == {"editor": ["user:system:serviceaccount:coder:coder-idle-suspend"], "viewer": ["user:system:serviceaccount:coder:coder-session-gate"]}, "the gate reads and idle suspend edits the atespace")
password = actors[0]["env"]["OPENCODE_SERVER_PASSWORD"]
idle = inc["coder-idle-suspend"]
check([a["name"] for a in idle["actors"]] == ["ann", "bob"] and idle["busyProbe"] == {"enabled": True, "url": "http://coder-session-gate.coder.svc:8080", "password": password} and "prometheus" not in idle, "idle suspend probes each actor through the gate")
gate = inc["coder-session-gate"]
check(gate["name"] == "coder-session-gate" and {"podSelector": {"matchLabels": {"app.kubernetes.io/instance": "coder-idle-suspend"}}} in gate["allowFrom"], "the idle suspend pods reach the gate")
check(gate["routes"]["headers"] == {"Authorization": "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()}, "the route sends the password of the server")
check(gate["routes"]["users"][0] == {"name": "ann", "host": "ann.agents.example.test", "actor": "coder/ann", "email": "ann@example.test"}, "the route of a user")
check(inc["coder-model-gateway"]["mock"]["agentType"] == "opencode", "the gateway serves the mocks of opencode")
# The connectors of each user, with a token of each user, over https. No mock MCP server.
ann, oncall = ext["coder-actor"]["actors"]
store = ("https", "s3.example.test", 443, None)
check(hosts(ann) == [gateway, store, ("https", "gitlab.example.test", 443, "ate-secret://k8s.io/default/coder/gitlab-git-ann/basic")], "ann reaches GitLab with her own tokens")
check(hosts(oncall) == [gateway, store, ("https", "logs.example.test", 443, "ate-secret://k8s.io/default/coder/logs-read-only/token")], "oncall reaches only the logs")
check(json.loads(ann["env"]["OPENCODE_MCP_SERVERS"]) == [] and "coder-mock-mcp" not in ext, "no mock MCP server unless it is on")
check(ext["coder-session-gate"]["routes"]["users"][1].get("group") == "oncall", "a group may open an agent")
print("\n".join(problems))
sys.exit(1 if problems else 0)
PY
)"
is "each user gets one actor with the egress CA, the base egress and its own connectors, and a route through the gate" "$?" "$out"

# The smallest opencode instance, as a consumer writes it. The cases add to it.
{ sed '/^agents:/,$d' "$incluster"; cat <<'YAML'
agents:
  coder:
    type: opencode
    model: openai/mock-plan
    modelGateway: {enabled: true}
    opencode:
      baseHost: agents.example.test
      users:
        - {name: ann, email: ann@example.test, connectors: [git]}
      connectors:
        git: {urls: ["https://git.example.test"]}
      access: {forwardAuthUrl: "http://oauth2-proxy.auth.svc:4180/oauth2/auth"}
YAML
} >"$work/opencode-one.yaml"
opencode_chart() { # helm arguments of the parent
  ai_agent -f "$work/opencode-one.yaml" "$@" >"$work/oc-parent.yaml" || return 1
  app_values "$work/oc-parent.yaml" coder "$work/oc-values.yaml" || return 1
  helm template coder "$repo/charts/instance/agent" -f "$work/oc-values.yaml"
}
opencode_fails() { # name, expected text, helm arguments
  local name=$1 text=$2 out
  shift 2
  out="$(opencode_chart "$@" 2>&1)"
  [ $? -ne 0 ] && grep -qE -- "$text" <<<"$out" && ! grep -q 'kind: Application' <<<"$out"
  is "$name" "$?" "$out"
}
helm template coder "$repo/charts/instance/agent" -f "$repo/tests/values/agent/opencode.yaml" >/dev/null
is "the smallest opencode values render" "$?"
opencode_fails "an opencode agent without the model gateway fails" "/agents/coder/modelGateway/enabled" --set agents.coder.modelGateway.enabled=false
opencode_fails "an opencode agent without users fails" "/agents/coder/opencode/users" --set-json 'agents.coder.opencode.users=[]'
opencode_fails "an unknown connector fails" "which is not in agents.coder.opencode.connectors|is not in agents.coder.opencode.connectors" --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","connectors":["other"]}]'
opencode_fails "a connector over http fails the schema" "does not match pattern '\\^https://" --set-json 'agents.coder.opencode.connectors.git.urls=["http://git.example.test"]'
opencode_fails "two connectors on one host fail" 'One host cannot send two credentials' --set-json 'agents.coder.opencode.connectors.wiki={"urls":["https://git.example.test"]}' --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","connectors":["git","wiki"]}]'
# The actors of an opencode agent, from the opencode fixture and extra values, as JSON.
opencode_actors() { # helm arguments
  opencode_chart "$@" | python3 -c '
import sys, json, yaml
for d in yaml.safe_load_all(sys.stdin):
    if d and d["kind"] == "Application" and d["metadata"]["name"] == "coder-actor":
        print(json.dumps(d["spec"]["source"]["helm"]["valuesObject"]["actors"]))'
}
git_connectors='{"gitlab":{"git":true,"urls":["https://git.example.test:8443"],"credentials":[{"secretName":"git-{user}","key":"basic"},{"secretName":"api-{user}","key":"token","header":"PRIVATE-TOKEN","prefix":""}]},"api":{"urls":["https://api.example.test"],"credential":{"secretName":"api-{user}","key":"token"}},"plain":{"urls":["https://wiki.example.test"]}}'
out="$(opencode_actors --set-json "agents.coder.opencode.connectors=$git_connectors" --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","connectors":["gitlab","api"]},{"name":"bob","email":"b@example.test","connectors":["api","plain"]}]' | python3 -c '
import sys, json
ann, bob = json.load(sys.stdin)
problems = []
def rule(actor, host):
    return next(r for r in actor["egress"] if r["hostnames"] == [host])
api = rule(ann, "api.example.test")
if api["credential"] != {"header": "Authorization", "prefix": "Bearer ", "credentialUri": "ate-secret://k8s.io/default/coder/api-ann/token"} or "credentials" in api:
    problems.append("the default rule is not Bearer: %s" % api)
git = rule(ann, "git.example.test")
want_list = [{"header": "Authorization", "prefix": "Basic ", "credentialUri": "ate-secret://k8s.io/default/coder/git-ann/basic"}, {"header": "PRIVATE-TOKEN", "prefix": "", "credentialUri": "ate-secret://k8s.io/default/coder/api-ann/token"}]
if git["ports"] != [8443] or git["credentials"] != want_list or "credential" in git:
    problems.append("the git rule is not a two-header list with its port: %s" % git)
safe = {"GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "/workspace"}
want = {"GIT_CONFIG_COUNT": "2", **safe, "GIT_CONFIG_KEY_1": "http.https://git.example.test:8443/.extraHeader", "GIT_CONFIG_VALUE_1": "Authorization: placeholder"}
if {k: v for k, v in ann["env"].items() if k.startswith("GIT_CONFIG")} != want:
    problems.append("the git config of ann is wrong: %s" % ann["env"])
if {k: v for k, v in bob["env"].items() if k.startswith("GIT_CONFIG")} != {"GIT_CONFIG_COUNT": "1", **safe}:
    problems.append("a user with no git connector has more git config than the safe directory: %s" % bob["env"])
print(chr(10).join(problems))
sys.exit(1 if problems else 0)')"
is "a connector with a credentials list renders a two-header rule and the placeholder git config for its own host and port, the single credential keeps Bearer, and other users get no placeholder" "$?" "$out"
opencode_fails "the schema refuses credential and credentials together" 'not' --set-json 'agents.coder.opencode.connectors.git.credential={"secretName":"s","key":"k"}' --set-json 'agents.coder.opencode.connectors.git.credentials=[{"secretName":"s","key":"k"}]'
opencode_fails "a repeated header of a credentials list fails, in any case" 'sends the header' --set-json 'agents.coder.opencode.connectors.git.credentials=[{"secretName":"s","key":"k"},{"secretName":"s","key":"k","header":"authorization"}]'
opencode_fails "an empty credentials list fails the schema" 'minItems' --set-json 'agents.coder.opencode.connectors.git.credentials=[]'
opencode_fails "a credentials list of 17 entries fails the schema" 'maxItems' --set-json "agents.coder.opencode.connectors.git.credentials=$(python3 -c 'import json; print(json.dumps([{"secretName": "s", "key": "k", "header": "H%d" % i} for i in range(17)]))')"
opencode_fails "a git connector with a credential on another header only fails" "no credential on the Authorization header|needs a credential on the Authorization header" --set-json 'agents.coder.opencode.connectors.git.git=true' --set-json 'agents.coder.opencode.connectors.git.credentials=[{"secretName":"s","key":"k","header":"PRIVATE-TOKEN","prefix":""}]'
out="$(opencode_actors --set-json 'agents.coder.opencode.connectors.git.git=true' --set-json 'agents.coder.opencode.connectors.git.credential={"secretName":"s","key":"k","prefix":"Token "}' | python3 -c '
import sys, json
actor = json.load(sys.stdin)[0]
rule = next(r for r in actor["egress"] if r["hostnames"] == ["git.example.test"])
assert rule["credential"]["prefix"] == "Token ", rule
assert actor["env"]["GIT_CONFIG_KEY_1"] == "http.https://git.example.test/.extraHeader", actor["env"]')"
is "a prefix that is set wins over the Basic default of a git connector, and a default port gives a URL without a port" "$?" "$out"
opencode_fails "a git connector with no credential fails" "needs a credential on the Authorization header" --set-json 'agents.coder.opencode.connectors.git.git=true'
opencode_fails "a user with an email and a group fails" 'oneOf' --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","group":"g"}]'
opencode_fails "a connector name that is not an identifier fails" 'git-lab' --set-json 'agents.coder.opencode.connectors.git-lab={"urls":["https://x.example.test"]}'
env_connectors='{"gitlab":{"urls":["https://git.example.test"],"env":{"GITLAB_HOST":"git.example.test","GITLAB_TOKEN":"placeholder"}},"wiki":{"urls":["https://wiki.example.test"],"env":{"WIKI_HOST":"wiki.example.test"}}}'
env_users='[{"name":"ann","email":"a@example.test","connectors":["gitlab","wiki","gitlab"],"env":{"GIT_AUTHOR_NAME":"Ann Example"}},{"name":"bob","email":"b@example.test","connectors":["wiki"]}]'
out="$(opencode_actors --set-json "agents.coder.opencode.connectors=$env_connectors" --set-json "agents.coder.opencode.users=$env_users" | python3 -c '
import sys, json
ann, bob = [a["env"] for a in json.load(sys.stdin)]
names = ["GITLAB_HOST", "GITLAB_TOKEN", "WIKI_HOST", "GIT_AUTHOR_NAME"]
assert [ann.get(n) for n in names] == ["git.example.test", "placeholder", "wiki.example.test", "Ann Example"], ann
assert [bob.get(n) for n in names] == [None, None, "wiki.example.test", None], bob
assert ann["OPENCODE_PORT"] == "80", ann')"
is "an actor gets the env of its connectors and of its user, and no other" "$?" "$out"
opencode_fails "two connectors of a user that set one env name fail" "connectors.wiki.env sets A, which agents.coder.opencode.connectors.git.env sets too" --set-json 'agents.coder.opencode.connectors.git.env={"A":"1"}' --set-json 'agents.coder.opencode.connectors.wiki={"env":{"A":"1"}}' --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","connectors":["git","wiki"]}]'
opencode_fails "a user and a connector that set one env name fail" "users.0..env sets A, which agents.coder.opencode.connectors.git.env sets too" --set-json 'agents.coder.opencode.connectors.git.env={"A":"1"}' --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","connectors":["git"],"env":{"A":"2"}}]'
opencode_fails "a connector that sets an env name of the chart fails" 'sets OPENCODE_MCP_SERVERS, which the chart sets too' --set-json 'agents.coder.opencode.connectors.git.env={"OPENCODE_MCP_SERVERS":"[]"}'
for name in GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 GIT_CONFIG_VALUE_0 GIT_SSL_NO_VERIFY NODE_TLS_REJECT_UNAUTHORIZED CURL_CA_BUNDLE XDG_CONFIG_HOME   OPENCODE_PASSWORD OPENCODE_CONFIG OPENCODE_CONFIG_CONTENT OPENCODE_CONFIG_DIR HTTP_PROXY https_proxy NO_PROXY all_proxy; do
  opencode_fails "a user without a git connector that sets $name fails" "users/0/env/$name': false schema" --set-json "agents.coder.opencode.users=[{\"name\":\"ann\",\"email\":\"a@example.test\",\"env\":{\"$name\":\"0\"}}]"
done
opencode_fails "a connector that sets a denied env name fails" "connectors/git/env/GIT_SSL_NO_VERIFY': false schema" --set-json 'agents.coder.opencode.connectors.git.env={"GIT_SSL_NO_VERIFY":"true"}'
opencode_fails "an env value that is not a string fails the schema" 'want string' --set-json 'agents.coder.opencode.connectors.git.env={"A":1}'
opencode_fails "an env name that is not a variable name fails the schema" 'A-B' --set-json 'agents.coder.opencode.users=[{"name":"ann","email":"a@example.test","env":{"A-B":"1"}}]'
opencode_fails "an opencode agent without a base host fails" "/agents/coder/opencode/baseHost" --set agents.coder.opencode.baseHost=

# ---- the webhook and the registration -------------------------------------------------------
out="$(agent_chart --set agents.a.webhook.port=8080 --set 'agents.a.webhook.allowFrom[0].podSelector.matchLabels.app=sender' --show-only templates/types/pr-agent/webhook.yaml)"
grep -q 'hopToken: internal-hop-from-the-webhook-shim' <<<"$out" && grep -q 'name: a-webhook$' <<<"$out" && grep -q 'name: pr-agent$' <<<"$out"
is "the shim gets its name, the actor and the generated hop token" "$?" "$out"
! grep -q 'metrics:' <<<"$out"
is "the shim has no metrics without the metrics collector" "$?" "$out"
out="$(agent_chart --set agents.a.webhook.port=8080 --set 'agents.a.webhook.allowFrom[0].podSelector.matchLabels.app=sender' --set agents.a.metricsCollector.enabled=true --show-only templates/types/pr-agent/webhook.yaml)"
grep -q 'enabled: true' <<<"$(grep -A1 'metrics:' <<<"$out")"
is "the metrics collector turns on the metrics of the shim" "$?" "$out"
agent_fails "the webhook takes no hop token of its own" 'hopToken' --set 'agents.a.webhook.allowFrom[0].podSelector.matchLabels.app=sender' --set agents.a.webhook.hopToken=other
! grep -q 'name: a-webhook' <<<"$(agent_chart)"
is "an empty agent.webhook renders no shim" "$?"
out="$(agent_chart --set agents.a.webhook.port=8080 --set 'agents.a.webhook.allowFrom[0].podSelector.matchLabels.app=sender' --set agents.a.webhook.pipeline.enabled=true --set agents.a.webhook.pipeline.issuer=https://gitlab.example.test --set agents.a.webhook.pipeline.jwksUri=https://gitlab.example.test/oauth/discovery/keys --set 'agents.a.webhook.pipeline.namespacePaths={team}' --show-only templates/types/pr-agent/webhook.yaml)"
grep -q 'issuer: https://gitlab.example.test' <<<"$out" && grep -q 'jwksUri: https://gitlab.example.test/oauth/discovery/keys' <<<"$out" && grep -q -- '- team' <<<"$out"
is "the pipeline route values pass through in full, with no defaulting" "$?" "$out"
! grep -q 'accessBindings' <<<"$(agent_chart --show-only templates/applications/registration.yaml)"
is "the registration has no access binding when idle suspend is off" "$?"
out="$(agent_chart --show-only templates/applications/registration.yaml)"
! grep -q -e 'unregister' -e 'pre-delete' <<<"$out"
is "the registration has no unregister value by default" "$?"
out="$(agent_chart --set agents.a.registration.unregister=true --show-only templates/applications/registration.yaml)"
unregister="$(grep -A2 'unregister:' <<<"$out")"
grep -q 'enabled: true' <<<"$unregister" && grep -q 'exclusiveAtespaces: true' <<<"$unregister"
is "agent.registration.unregister turns on the hook, which empties the atespace of the agent" "$?" "$out"
[ "$(grep -c '^    - pre-delete-finalizer.argocd.argoproj.io\(/cleanup\)\?$' <<<"$out")" = 2 ]
is "the registration has the finalizers of its hook, or the parent removes them and the hook never runs" "$?" "$out"

# ---- the shim chart takes the name that the parent gives it ----------------------------------
out="$(helm template s "$repo/charts/types/pr-agent/webhook" --set name=a-webhook --set actor.name=pr-agent --set 'allowFrom[0].ipBlock.cidr=192.0.2.0/24')"
grep -q 'kind: ServiceAccount' <<<"$out" && grep -q '^  name: a-webhook$' <<<"$out" && ! grep -q '^  name: pr-agent-webhook$' <<<"$out"
is "the shim chart names its service account from the name value, not from the actor" "$?" "$out"

echo
python3 - "$repo" <<'PY'
import json, sys
agent = json.load(open(f"{sys.argv[1]}/charts/instance/agent/values.schema.json"))["properties"]["agent"]
sys.exit(0 if set(agent) == {"type", "required"} and agent["required"] == ["name", "type"] else 1)
PY
is "the agent chart checks the envelope only: the parent schema is the one definition of an instance" "$?"

# A Python check: its message, if any, is the detail of the failure.
py_check() { out="$(python3 - "$@" 2>&1)"; }

# ---- the stacks: each type alone, and all types --------------------------------
for stack in pr-agent opencode task mixed; do
  render_chain "stack-$stack" "$repo/tests/values/ai-agents/$stack.yaml"
  is "the $stack stack renders the whole chain" "$?"
  out="$(fits_project "$work/stack-$stack" 2>&1)"
  is "what each agent of the $stack stack makes fits its project" "$?" "$out"
done

# One agent must render the same alone and beside an agent of the other type. Adding or removing the other agent may
# change only the shared control plane, and never an object that the first agent owns.
py_check "$work" <<'PY'
import sys, yaml
work = sys.argv[1]
def load(path):
    return [d for d in yaml.safe_load_all(open(path)) if d]
def by_key(docs):
    return {(d["kind"], d["metadata"]["name"]): d for d in docs}
problems = []
mixed = by_key(load(work + "/stack-mixed/parent.yaml"))
agents = {"reviewer": "stack-pr-agent", "coder": "stack-opencode", "shop": "stack-task"}
for agent, alone_dir in agents.items():
    others = sorted(set(agents) - {agent})
    alone = by_key(load(f"{work}/{alone_dir}/parent.yaml"))
    for key in (("Application", agent), ("AppProject", "ai-agent-" + agent)):
        if mixed[key] != alone[key]:
            problems.append(f"{key} of {agent} differs when {others} are added")
    changed = {k for k in alone if k in mixed and alone[k] != mixed[k]}
    if changed != {("Application", "substrate"), ("AppProject", "ai-agents-stack")}:
        problems.append(f"adding {others} to {agent} changes {sorted(changed)}")
    if {k for k in mixed if k not in alone} != {k for other in others for k in (("Application", other), ("AppProject", "ai-agent-" + other))}:
        problems.append(f"adding {others} makes other objects than their Applications and projects")
    if open(f"{work}/stack-mixed/{agent}.yaml").read() != open(f"{work}/{alone_dir}/{agent}.yaml").read():
        problems.append(f"the objects of {agent} differ when {others} are added")
    stack_alone = by_key(load(f"{work}/{alone_dir}/stack.yaml"))
    stack_mixed = by_key(load(work + "/stack-mixed/stack.yaml"))
    # The kind of the task records comes with the first agent that serves tasks.
    if set(stack_mixed) - set(stack_alone) != ({("Application", "substrate-agent-task")} if agent != "shop" else set()) or set(stack_alone) - set(stack_mixed):
        problems.append(f"the shared stack of {agent} has other objects when {others} are added")
sys.exit(chr(10).join(problems) if problems else 0)
PY
is "an agent renders the same alone and beside an agent of the other type, and the other agent changes only the shared control plane" "$?" "$out"

# Identities and privileges of each agent in the mixed stack: its own deployment account, its own namespace, its own
# project, and nothing that names another agent.
py_check "$work" <<'PY'
import sys, yaml
work = sys.argv[1]
def load(path):
    return [d for d in yaml.safe_load_all(open(path)) if d]
parent = load(work + "/stack-mixed/parent.yaml")
projects = {d["metadata"]["name"]: d["spec"] for d in parent if d["kind"] == "AppProject"}
namespaces = {"reviewer": "reviewer", "coder": "coder", "shop": "shop"}
# The runner accounts of the tasks have Roles of their own. The test of the task agent below compares them.
runner_roles = {f"shop-task-{use}" for use in ("start", "publish", "clean-up")}
problems = []
for agent, namespace in namespaces.items():
    docs = load(f"{work}/stack-mixed/{agent}.yaml")
    account = agent + "-deployer"
    owned = {(d["kind"], d["metadata"]["name"]) for d in docs}
    if ("ServiceAccount", account) not in owned:
        problems.append(f"{agent} has no account {account}")
    for d in docs:
        kind, name, ns = d["kind"], d["metadata"]["name"], d["metadata"].get("namespace")
        if kind in ("Role", "RoleBinding") and ns not in (namespace, "ate-system"):
            problems.append(f"{kind} {name} of {agent} is in {ns}")
        if kind in ("Role", "RoleBinding") and agent == "shop" and name in runner_roles:
            continue
        if kind in ("Role", "RoleBinding", "ServiceAccount", "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding") and not name.startswith(account):
            problems.append(f"{kind} {name} of {agent} does not belong to {account}")
        if kind == "ValidatingAdmissionPolicy":
            expression = d["spec"]["matchConditions"][0]["expression"]
            if expression != f"request.userInfo.username == 'system:serviceaccount:argocd:{account}'":
                problems.append(f"{name} matches {expression}")
        if kind == "Application":
            if d["spec"]["project"] != "ai-agent-" + agent:
                problems.append(f"{name} is in the project {d['spec']['project']}")
            if d["spec"]["destination"]["namespace"] != namespace:
                problems.append(f"{name} deploys to {d['spec']['destination']['namespace']}")
        if kind == "RoleBinding" and any(s["name"] != account or s["namespace"] != "argocd" for s in d["subjects"]):
            problems.append(f"{name} binds a subject other than {account}")
    text = yaml.safe_dump(docs)
    for forbidden in [f for other in set(namespaces) - {agent} for f in (other + "-deployer", f"namespace: {namespaces[other]}")]:
        if forbidden in text:
            problems.append(f"the objects of {agent} name {forbidden}")
    project = projects["ai-agent-" + agent]
    if project["destinationServiceAccounts"][0]["defaultServiceAccount"] != "argocd:" + account:
        problems.append(f"the project of {agent} does not deploy as {account}")
    if [x["namespace"] for x in project["destinations"]] != [namespace, "ate-system"]:
        problems.append(f"the project of {agent} reaches {project['destinations']}")
    # Removal order: the project and the account (-1) outlive every Application, and idle suspend goes first.
    waves = {d["metadata"]["name"]: int(d["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"]) for d in docs if d["kind"] == "Application"}
    if not (waves.get(agent + "-idle-suspend", 2) > waves[agent + "-registration"] > waves[agent + "-actor"]):
        problems.append(f"the waves of {agent} are {waves}")
    for d in docs:
        if d["kind"] in ("ServiceAccount", "Role", "RoleBinding", "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding"):
            if d["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"] != "-1":
                problems.append(f"{d['kind']} {d['metadata']['name']} is not at wave -1")
sys.exit(chr(10).join(problems) if problems else 0)
PY
is "each agent of the mixed stack has its own deployment account, project and namespace, and names no other agent" "$?" "$out"

# ---- the task agent ----------------------------------------------------------------------------
# What each account may do is the interface between the pipelines and the cluster, so the test holds the whole list.
py_check "$work" <<'PY'
import sys, yaml
work = sys.argv[1]
docs = [d for d in yaml.safe_load_all(open(work + "/stack-task/shop.yaml")) if d]
apps = {d["metadata"]["name"]: d["spec"]["source"]["helm"]["valuesObject"] for d in docs if d["kind"] == "Application"}
assert set(apps) == {"shop-" + s for s in ("actor", "registration", "idle-suspend", "model-gateway", "access-proxy", "task-gate")}, sorted(apps)
rules = {d["metadata"]["name"]: d["rules"] for d in docs if d["kind"] == "Role"}
# Argo CD reads the namespace before it applies a Role there.
(deployer,) = [d for d in docs if d["kind"] == "Role" and d["metadata"]["name"] == "shop-deployer" and d["metadata"]["namespace"] == "shop"]
assert {"apiGroups": [""], "resources": ["namespaces"], "resourceNames": ["shop"], "verbs": ["get"]} in deployer["rules"], "the deployment account cannot sync the Roles of the instance"
got = {}
for d in docs:
    if d["kind"] == "RoleBinding" and d["metadata"]["name"].startswith("shop-task-"):
        for s in d["subjects"]:
            for r in rules[d["roleRef"]["name"]]:
                got.setdefault(s["namespace"], set()).update((d["metadata"]["namespace"], x, v, *r.get("resourceNames", [])) for x in r["resources"] for v in r["verbs"])
assert got == {
    "runner-start": {("shop", "agenttasks", "create"), ("shop", "agenttasks", "list"), ("shop", "configmaps", "get", "shop-task")},
    "runner-publish": {("shop", "agenttasks", "get")},
    "runner-clean-up": {("shop", "agenttasks", "list"), ("shop", "agenttasks", "delete")},
}, got
member = "user:system:serviceaccount:%s:%s"
bindings = {(b["role"], m) for b in apps["shop-registration"]["accessBindings"] for m in b["members"]}
assert bindings == {("editor", member % ("shop", "shop-idle-suspend")), ("viewer", member % ("shop", "shop-task-gate"))}, bindings
atespaces = next(d for d in yaml.safe_load_all(open(work + "/stack-task/stack.yaml")) if d and d["metadata"]["name"] == "substrate-atespaces")["spec"]["source"]["helm"]["valuesObject"]
operator = {(b["role"], m) for b in atespaces["accessBindings"] if b["atespace"] == "shop" for m in b["members"]}
assert operator == {("owner", member % ("shop", "shop-registration")), ("editor", member % ("runner-start", "runner")), ("editor", member % ("runner-clean-up", "runner"))}, operator
(actor,) = apps["shop-actor"]["actors"]
proxy = "access-proxy.shop.svc.cluster.local"
assert apps["shop-registration"]["actors"] == [actor]
assert apps["shop-registration"]["unregister"] == {"enabled": True, "exclusiveAtespaces": True}, "the actors of the pipelines stay when the instance goes"
assert actor["templateOnly"] and actor["actorNameFile"] and actor["goldenSnapshot"] is False and actor["client"]["configMap"] == "shop-task", actor
(rule,) = actor["egress"]
assert rule["protocol"] == "http" and rule["hostnames"] == [proxy] and rule["ports"] == [80], rule
assert rule["credential"]["actorJwt"]["audiences"] == [apps["shop-access-proxy"]["identity"]["audience"]] == ["http://" + proxy], rule
urls = [v for k, v in actor["env"].items() if "URL" in k for v in v.split()]
assert len(urls) == 4 and all(u.startswith(f"http://{proxy}/") for u in urls), urls
gateway = apps["shop-model-gateway"]
assert gateway["untrustedClients"] is True and gateway["mock"]["enabled"] is False, gateway
assert gateway["allowFrom"] == [{"podSelector": {"matchLabels": {"app.kubernetes.io/name": "access-proxy"}}}] and gateway["allowTo"] == [{"ipBlock": {"cidr": "192.0.2.10/32"}}], gateway
gate = apps["shop-task-gate"]
assert gate["allowFrom"]["probe"] == [{"podSelector": {"matchLabels": {"app.kubernetes.io/instance": "shop-idle-suspend"}}}], gate
assert gate["allowFrom"]["publish"] == [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "runner-publish"}}}], gate
assert gate["serverPassword"] == actor["env"]["OPENCODE_SERVER_PASSWORD"] == apps["shop-idle-suspend"]["busyProbe"]["password"]
assert apps["shop-idle-suspend"]["tasks"] == {"atespace": "shop", "maxActiveMinutes": 120}, apps["shop-idle-suspend"]
PY
is "a task agent gives each account its rights and no more, its actors reach only the access proxy, and its gateway only its model server" "$?" "$out"
[ "$(install_value "$work/stack-task/stack.yaml" config.ingressAllowedSPIFFEIDs)" = 'spiffe://cluster.local/ns/shop/sa/shop-task-gate' ]
is "the router admits the task gate" "$?"
grep -q '^    policies: \[\]$' "$work/stack-task/policy.yaml"
is "the actors of a stack with only a task agent get no Secret" "$?" "$(cat "$work/stack-task/policy.yaml")"
grep -q 'atespace: "coder"$' "$work/deploy/policy.yaml" && ! grep -q 'shop' "$work/deploy/policy.yaml"
is "beside a task agent, only the other agents get their Secrets" "$?" "$(cat "$work/deploy/policy.yaml")"
! grep -qx substrate-agent-task <<<"$(app_names "$work/stack-opencode/stack.yaml")"
is "a stack without a task agent does not install the kind of the task records" "$?"
two="$work/two-tasks.yaml"
python3 - "$repo/tests/values/ai-agents/task.yaml" "$two" <<'PY'
import copy, sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
values["agents"]["docs"] = copy.deepcopy(values["agents"]["shop"])
values["agents"]["docs"]["task"]["baseHost"] = "docs.example.test"
for account in values["agents"]["docs"]["task"]["accounts"].values():
    account["name"] = "docs-runner"
yaml.safe_dump(values, open(sys.argv[2], "w"))
PY
render_chain two-tasks "$two"
[ "$(app_names "$work/two-tasks/stack.yaml" | grep -cx substrate-agent-task)" = 1 ]
is "two task agents share one kind of the task records" "$?"
# The stack of an instance selects its image. An instance without the field, as in the values of before, has Python.
stacks="$work/stacks.yaml"
python3 - "$repo/tests/values/ai-agents/task.yaml" "$stacks" <<'PY'
import copy, sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
agents = values["agents"]
values["images"] = {f"taskAgent{pin}": f"registry.example.test/{pin.lower() or 'python'}@sha256:{'0' * 64}" for pin in ("", "Dotnet", "Node", "Java")}
for stack in ("dotnet", "node", "java"):
    agents[stack] = copy.deepcopy(agents["shop"])
    agents[stack]["task"].update(stack=stack, baseHost=f"{stack}.example.test")
    for account in agents[stack]["task"]["accounts"].values():
        account["name"] = f"{stack}-runner"
yaml.safe_dump(values, open(sys.argv[2], "w"))
PY
render_chain stacks "$stacks"
is "a stack with a task agent of each language renders the whole chain" "$?"
py_check "$work" <<'PY'
import sys, yaml
for name, image in [("shop", "python"), ("dotnet", "dotnet"), ("node", "node"), ("java", "java")]:
    docs = yaml.safe_load_all(open(f"{sys.argv[1]}/stacks/{name}.yaml"))
    apps = {d["metadata"]["name"]: d["spec"]["source"]["helm"]["valuesObject"] for d in docs if d and d["kind"] == "Application"}
    (actor,) = apps[f"{name}-actor"]["actors"]
    assert actor["image"] == f"registry.example.test/{image}@sha256:{'0' * 64}", (name, actor["image"])
PY
is "the stack of a task agent selects its image, and values without a stack get Python" "$?" "$out"
python3 -c '
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
del values["images"]
yaml.safe_dump(values, open(sys.argv[2], "w"))' "$stacks" "$work/pins.yaml"
render_chain pins "$work/pins.yaml"
for stack in dotnet node java; do
  grep -q "image: ghcr.io/bbaliyan/kube-ai-agents/task-agent-$stack:main-" "$work/pins/$stack.yaml"
  is "the release has an image of the stack $stack" "$?"
done
task_fails() { # name, expected text, Python that changes values["agents"]
  local file="$work/task-fails.yaml" out
  python3 -c '
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
agents = values["agents"]
shop = agents["shop"]
exec(sys.argv[3])
yaml.safe_dump(values, open(sys.argv[2], "w"))' "$repo/tests/values/ai-agents/mixed.yaml" "$file" "$3"
  out="$(render_chain task-fails "$file" 2>&1)"
  [ $? -ne 0 ] && grep -qE -- "$2" <<<"$out"
  is "$1" "$?" "$out"
}
task_fails "a gateway with two models fails" 'must serve one model' 'shop["modelGateway"]["mock"] = {"enabled": True}'
task_fails "a gateway with a route and no receiver fails" 'task.modelTo must name the model server' 'del shop["task"]["modelTo"]'
task_fails "one account for two uses fails" 'are one account' 'shop["task"]["accounts"]["publish"] = shop["task"]["accounts"]["start"]'
for namespace in shop coder ate-system argocd; do
  task_fails "an account of a task in the namespace $namespace fails" "accounts.start is in the namespace .?\"$namespace" 'shop["task"]["accounts"]["start"]["namespace"] = "'"$namespace"'"'
done
for use in start publish cleanUp; do
  task_fails "two task agents with one $use account fail" "agents.shop.task.accounts.(start|publish|cleanUp) .* is also an account of agents.docs" '
import copy
docs = agents["docs"] = copy.deepcopy(shop)
docs["task"]["baseHost"] = "docs.example.test"
for use, account in docs["task"]["accounts"].items():
    if use != "'"$use"'":
        account["name"] = "docs-runner"'
done
task_fails "a task agent without its limits fails" '/agents/shop/idleSuspend/enabled' 'shop["idleSuspend"] = {"enabled": False}'
task_fails "a base host of another agent fails" 'is also the baseHost of agents.coder' 'shop["task"]["baseHost"] = "agents.example.test"'
task_fails "a webhook on a host of a task fails" 'is also a host of a task of agents.shop' 'agents["reviewer"]["webhook"]["ingressRoute"]["host"] = "t0123456789ab.tasks.example.test"'
task_fails "a task agent beside an agent with the name of the kind of the records fails" 'which the stack makes' 'agents["substrate-agent-task"] = agents.pop("reviewer")'
# ---- handoff opt-in -------------------------------------------------------------------------
handoff_values="$work/handoff.yaml"
python3 - "$repo/tests/values/ai-agents/task.yaml" "$handoff_values" <<'PY'
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
values["agents"]["shop"]["task"]["handoff"] = {
    "projectId": 42, "auditAuthorId": 7,
    "policyProject": "platform/handoff-policy",
    "policyRevision": "a" * 40,
    "location": "cloud",
}
# cloud location requires https; the fixture route is https already
yaml.safe_dump(values, open(sys.argv[2], "w"))
PY
render_chain handoff "$handoff_values"
py_check "$work" <<'PY'
import sys, json, yaml
work = sys.argv[1]
docs = yaml.safe_load_all(open(work + "/handoff/shop.yaml"))
apps = {d["metadata"]["name"]: d["spec"]["source"]["helm"]["valuesObject"] for d in docs if d and d["kind"] == "Application"}
(actor,) = apps["shop-actor"]["actors"]
assert "handoff" in actor["client"]["data"], actor["client"]["data"]
h = json.loads(actor["client"]["data"]["handoff"])
assert h["projectId"] == 42 and h["auditAuthorId"] == 7, h
assert h["policyProject"] == "platform/handoff-policy", h
assert h["policyRevision"] == "a" * 40, h
assert h["policyFile"] == "handoff-policy.json", h
assert h["alias"] == actor["client"]["data"]["model"] == "large", h
assert h["route"]["model"] == "large" and h["route"]["url"] == "https://llm.example.test/v1" and h["route"]["location"] == "cloud", h
# no handoff key when the field is absent
docs2 = yaml.safe_load_all(open(work + "/stack-task/shop.yaml"))
apps2 = {d["metadata"]["name"]: d["spec"]["source"]["helm"]["valuesObject"] for d in docs2 if d and d["kind"] == "Application"}
(actor2,) = apps2["shop-actor"]["actors"]
assert "handoff" not in actor2["client"]["data"], actor2["client"]["data"]
PY
is "a task agent with handoff opt-in has the handoff key; without it the key is absent" "$?" "$out"
handoff_custom_file="$work/handoff-custom-file.yaml"
python3 - "$repo/tests/values/ai-agents/task.yaml" "$handoff_custom_file" <<'PY'
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
values["agents"]["shop"]["task"]["handoff"] = {
    "projectId": 1, "auditAuthorId": 2,
    "policyProject": "group/policy",
    "policyRevision": "b" * 40,
    "policyFile": "my-policy.json",
    "location": "local",
}
yaml.safe_dump(values, open(sys.argv[2], "w"))
PY
render_chain handoff-custom-file "$handoff_custom_file"
py_check "$work" <<'PY'
import sys, json, yaml
work = sys.argv[1]
docs = yaml.safe_load_all(open(work + "/handoff-custom-file/shop.yaml"))
apps = {d["metadata"]["name"]: d["spec"]["source"]["helm"]["valuesObject"] for d in docs if d and d["kind"] == "Application"}
(actor,) = apps["shop-actor"]["actors"]
h = json.loads(actor["client"]["data"]["handoff"])
assert h["policyFile"] == "my-policy.json" and h["route"]["location"] == "local", h
PY
is "a custom policyFile and local location are reflected in the handoff key" "$?" "$out"
task_fails "a cloud handoff with an http route url fails" 'task.handoff.location is cloud but' '
shop["task"]["handoff"] = {
    "projectId": 1, "auditAuthorId": 2, "policyProject": "group/policy",
    "policyRevision": "a" * 40, "location": "cloud",
}
shop["modelGateway"]["routes"][0]["url"] = "http://insecure.example.test/v1"
'
task_fails "a handoff with an unknown field fails the schema" '/agents/shop/task/handoff' '
shop["task"]["handoff"] = {
    "projectId": 1, "auditAuthorId": 2, "policyProject": "group/policy",
    "policyRevision": "a" * 40, "location": "local", "extra": "bad",
}
'
task_fails "a handoff with a mock-only gateway fails" 'requires a real route' '
shop["task"]["handoff"] = {
    "projectId": 1, "auditAuthorId": 2, "policyProject": "group/policy",
    "policyRevision": "a" * 40, "location": "local",
}
shop["modelGateway"]["routes"] = []
shop["modelGateway"]["mock"] = {"enabled": True}
shop["model"] = "openai/mock"
'
task_fails "a handoff with credentials in the route url fails" 'must not contain credentials' '
shop["task"]["handoff"] = {
    "projectId": 1, "auditAuthorId": 2, "policyProject": "group/policy",
    "policyRevision": "a" * 40, "location": "local",
}
shop["modelGateway"]["routes"][0]["url"] = "https://user:pass@llm.example.test/v1"
'
# What only a task agent takes is free in a stack without one.
free="$work/no-task.yaml"
python3 - "$repo/tests/values/ai-agents/mixed.yaml" "$free" <<'PY'
import sys, yaml
values = yaml.safe_load(open(sys.argv[1]))
agents = values["agents"]
del agents["shop"]
agents["reviewer"]["webhook"]["ingressRoute"]["host"] = "t0123456789ab.agents.example.test"
agents["substrate-agent-task"] = agents.pop("reviewer")
yaml.safe_dump(values, open(sys.argv[2], "w"))
PY
out="$(helm template stack "$repo/charts/stack/ai-agents" -f "$free" 2>&1)"
is "a stack without a task agent refuses no host and no name of a task" "$?" "$(tail -3 <<<"$out")"

# Every chart on disk is reached through the parent with the values that an Application gives it, and no two charts
# share a directory name, because the test values of a chart are in tests/values/<directory name>/.
py_check "$repo" "$work" <<'PY'
import sys, os, glob, collections, yaml
repo, work = sys.argv[1:3]
on_disk = sorted(os.path.dirname(p)[len(repo) + 1:] for p in glob.glob(repo + "/charts/**/Chart.yaml", recursive=True))
reached = {"charts/stack/ai-agents"}
for path in glob.glob(work + "/*/*.yaml"):
    for d in yaml.safe_load_all(open(path)):
        if isinstance(d, dict) and d.get("kind") == "Application":
            reached.add(d["spec"]["source"]["path"])
problems = ["%s is not reached by any rendered Application" % c for c in on_disk if c not in reached]
names = collections.Counter(os.path.basename(c) for c in on_disk)
problems += ["the directory name %s is used by more than one chart" % n for n, count in names.items() if count > 1]
for c in on_disk:
    parts = c.split("/")
    if len(parts) < 3 or parts[1] not in ("stack", "runtime", "instance", "services", "types"):
        problems.append("%s is not in a layout directory: stack, runtime, instance, services or types" % c)
sys.exit(chr(10).join(problems) if problems else 0)
PY
is "every chart on disk is rendered through its parent, has its own directory name and is in a layout directory" "$?" "$out"

# ---- removal: every rendered chain ------------------------------------------------------------
out="$("${CHECKS:-/usr/share/kube-devenv/checks}/argocd-removal.sh" "${rendered[@]}" 2>&1)"
is "every Application and AppProject that the charts render has the resources finalizer" "$?" "$out"
! grep -l 'kube-stack/keep-resources-on-delete' "${rendered[@]}"
is "no object of the agent stack keeps its resources: removal deletes them all" "$?"

if [ "$failures" -gt 0 ]; then echo "$failures failed"; exit 1; fi
echo "all passed"
