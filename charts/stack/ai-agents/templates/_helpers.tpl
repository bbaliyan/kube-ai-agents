{{- /* The defaults of the shared control plane. */ -}}
{{- define "ai-agent.runtimeDefaults" -}}
namespace: ate-system
storage:
  bucket: substrate-snapshots
nodeSelector: {}
# Any fixed level works. It is the same on every node.
selinuxLevel: "s0:c100,c200"
# A worker must be larger than the actor it runs.
workers:
  replicas: 2
  cpu: "2"
  memory: 4Gi
monitoring:
  # A cluster without the GKE operator needs the stub of its PodMonitoring CRD.
  crdStub: true
  # The label that Prometheus selects PodMonitors by.
  podMonitorLabels:
    release: prometheus
{{- end -}}

{{- /* The image pins of the release. registration is the digest of the registration image, which the idle suspend uses too. */ -}}
{{- define "ai-agent.imageDefaults" -}}
prAgent: pragent/pr-agent:0.51.0-gitlab_webhook@sha256:b86902d057a6729cb45fe6f1a04370e3d000439d801aac7a7c9bcae5acd9ee1e
opencodeAgent: ghcr.io/bbaliyan/kube-ai-agents/opencode-agent:main-c12f74e@sha256:a9766222eb7d06640732ff9dcb2060be64823ad8b23070e0d926591b3def856f
sessionGate: ghcr.io/bbaliyan/kube-ai-agents/session-gate:main-e9b3be8@sha256:a9767386a75b0600bb2e989f91150c32a83a9fdfdadb3894a5446c6e6587764b
taskAgent: ghcr.io/bbaliyan/kube-ai-agents/task-agent:main-c7826e9@sha256:7214c61a78f9f50c17289abc7e41ba76aad60587d2954576fea1377bce916d8f
taskAgentDotnet: ghcr.io/bbaliyan/kube-ai-agents/task-agent-dotnet:main-f6a1d0c@sha256:1b19326429b678f929a20bf3aa48f2de50490ed54d9b180232e327da6f9fe769
taskAgentNode: ghcr.io/bbaliyan/kube-ai-agents/task-agent-node:main-f6a1d0c@sha256:fa046e524786676e96c0d5ba4b04a5d967f5005becc91995d09bf9b25758f068
taskAgentJava: ghcr.io/bbaliyan/kube-ai-agents/task-agent-java:main-f6a1d0c@sha256:57af0ca8507c418297e2297804d52cbdaa4b3336f7aa383ea85a79d4744941ad
registration: sha256:1dd73ddaaacc8fd8f6e88cd6efb64b31dae8e907759522a2885396f884abeee9
{{- end -}}

{{- /* The defaults of an instance of each type. */ -}}
{{- define "ai-agent.instanceDefaults" -}}
cpuMillicores: 1000
memoryBytes: 2147483648
modelTimeoutSeconds: 300
modelGateway:
  enabled: false
  routes: []
  mock:
    enabled: true
  trustedCaPem: ""
idleSuspend:
  enabled: false
  idleMinutes: 10
  schedule: "*/1 * * * *"
registration:
  unregister: false
{{- end -}}

{{- define "ai-agent.prAgentDefaults" -}}
modelEndpoint: ""
modelApiKeySecret: {}
fallbackModels: []
idleSuspend:
  prometheusUrl: ""
  busySignal: false
metricsEndpoint: ""
metricsApiKeySecret: {}
metricsCollector:
  enabled: false
dashboard:
  enabled: false
metricsEnvironment: production
contextLength: 16000
modelContextLengths: {}
runDetails: true
largeReviews: true
maxReviewCalls: 20
modelStreaming: false
gitlabExtraUrls: []
globalSettingsRepo: ""
useGroupSettingsFile: false
egressTrustBundle: false
{{- end -}}

{{- define "ai-agent.webhookDefaults" -}}
port: 8080
retries: 5
perTryTimeoutSeconds: 60
timeoutSeconds: 385
accessLog:
  enabled: true
{{- end -}}

{{- define "ai-agent.opencodeDefaults" -}}
opencode:
  objectStoreUrl: ""
  connectors: {}
  mockMcp:
    enabled: false
  access:
    middlewares: []
    signInMiddlewares: []
    entryPoints: [websecure]
    tlsSecretName: ""
    ingressFrom:
      - namespaceSelector:
          matchLabels:
            kubernetes.io/metadata.name: traefik
        podSelector:
          matchLabels:
            app.kubernetes.io/name: traefik
{{- end -}}

{{- /* The hard limits of a task are part of its idle suspend, so it is always on. */ -}}
{{- define "ai-agent.taskDefaults" -}}
modelGateway:
  mock:
    enabled: false
idleSuspend:
  enabled: true
# The pipelines make the actors at run time, so no sync removes them.
registration:
  unregister: true
task:
  packages: {}
  trustedCaPem: ""
  maxActiveMinutes: 120
  publishFrom: []
  modelTo: []
  access:
    userHeader: X-Auth-Request-User
{{ (include "ai-agent.opencodeDefaults" . | fromYaml).opencode.access | toYaml | indent 4 }}
{{- end -}}

{{- /* Sets in the first map every key of the second that it does not have. A false or a 0 that is set stays. */ -}}
{{- define "ai-agent.default" -}}
{{- $into := index . 0 -}}
{{- range $key, $value := index . 1 -}}
{{- if not (hasKey $into $key) }}{{ $_ := set $into $key $value -}}
{{- else if and (kindIs "map" $value) (kindIs "map" (get $into $key)) }}{{ include "ai-agent.default" (list (get $into $key) $value) -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* A CPU quantity in millicores. */ -}}
{{- define "ai-agent.millicores" -}}
{{- $q := toString . -}}
{{- if regexMatch `^[0-9]+m$` $q }}{{ trimSuffix "m" $q | int64 -}}
{{- else if regexMatch `^[0-9]+(\.[0-9]+)?$` $q }}{{ mulf (float64 $q) 1000 | int64 -}}
{{- else }}{{ fail (printf "runtime.workers.cpu %q is not a CPU quantity" $q) -}}
{{- end -}}
{{- end -}}

{{- /* A memory quantity in bytes. */ -}}
{{- define "ai-agent.bytes" -}}
{{- $units := dict "" 1 "k" 1000 "M" 1000000 "G" 1000000000 "T" 1000000000000 "Ki" 1024 "Mi" 1048576 "Gi" 1073741824 "Ti" 1099511627776 -}}
{{- mul (regexFind `^[0-9]+` . | int64) (get $units (regexFind `[A-Za-z]*$` .)) -}}
{{- end -}}

{{- /*
The stack with its defaults, as JSON: runtime, images, taskImages (the image of each task instance) and agents, a list in the order of the keys. Every derived list
comes from it, so the order of a values file changes nothing. It fails on every rule that compares instances or that
reads a resolved value. The chart of an instance checks the rules that read two fields of one instance.
*/ -}}
{{- define "ai-agent.stack" -}}
{{- $runtime := deepCopy (.Values.runtime | default dict) -}}
{{- include "ai-agent.default" (list $runtime (include "ai-agent.runtimeDefaults" . | fromYaml)) -}}
{{- $images := deepCopy (.Values.images | default dict) -}}
{{- include "ai-agent.default" (list $images (include "ai-agent.imageDefaults" . | fromYaml)) -}}
{{- $given := .Values.agents | default dict -}}
{{- $workerCPU := include "ai-agent.millicores" $runtime.workers.cpu | int64 -}}
{{- $workerMemory := include "ai-agent.bytes" $runtime.workers.memory | int64 -}}
{{- $stackApplications := list "substrate" "substrate-credential-policy" "substrate-install" "substrate-atespaces" "substrate-workers" -}}
{{- /* The stack makes it only for a task instance. */ -}}
{{- range $given }}{{ if eq .type "task" }}{{ $stackApplications = append $stackApplications "substrate-agent-task" | uniq }}{{ end }}{{ end -}}
{{- $applications := dict -}}
{{- $namespaces := dict -}}
{{- $agents := list -}}
{{- $taskImages := dict -}}
{{- range $key := keys $given | sortAlpha -}}
{{- $raw := get $given $key -}}
{{- $a := deepCopy $raw -}}
{{- $_ := set $a "name" $key -}}
{{- $_ := set $a "atespace" $key -}}
{{- if not (hasKey $a "namespace") }}{{ $_ := set $a "namespace" $key }}{{ end -}}
{{- $typeDefaults := get (dict "pr-agent" "ai-agent.prAgentDefaults" "opencode" "ai-agent.opencodeDefaults" "task" "ai-agent.taskDefaults") $a.type -}}
{{- include "ai-agent.default" (list $a (include $typeDefaults $ | fromYaml)) -}}
{{- include "ai-agent.default" (list $a (include "ai-agent.instanceDefaults" $ | fromYaml)) -}}
{{- if hasKey $a "webhook" }}{{ include "ai-agent.default" (list $a.webhook (include "ai-agent.webhookDefaults" $ | fromYaml)) }}{{ end -}}
{{- /* The Applications that the instance makes, or that the bootstrap makes for it. */ -}}
{{- $suffixes := list "" "-actor" "-registration" "-idle-suspend" "-webhook" "-metrics" "-model-gateway" "-session-gate" "-mock-mcp" -}}
{{- if eq $a.type "opencode" }}{{ $suffixes = append $suffixes "-oauth2-proxy" }}{{ end -}}
{{- if eq $a.type "task" }}{{ $suffixes = concat $suffixes (list "-oauth2-proxy" "-access-proxy" "-task-gate") }}{{ end -}}
{{- range $suffix := $suffixes -}}
{{- $application := printf "%s%s" $key $suffix -}}
{{- if has $application $stackApplications }}{{ fail (printf "agents.%s makes the Application %q, which the stack makes" $key $application) }}{{ end -}}
{{- if hasKey $applications $application }}{{ fail (printf "agents.%s makes the Application %q, which agents.%s already makes" $key $application (get $applications $application)) }}{{ end -}}
{{- $_ := set $applications $application $key -}}
{{- end -}}
{{- /* The deployment account of an instance has broad rights in its namespace. */ -}}
{{- if or (has $a.namespace (list "argocd" "default" $runtime.namespace)) (hasPrefix "kube-" $a.namespace) }}{{ fail (printf "agents.%s.namespace %q is reserved" $key $a.namespace) }}{{ end -}}
{{- if hasKey $namespaces $a.namespace }}{{ fail (printf "agents.%s.namespace %q is also the namespace of agents.%s" $key $a.namespace (get $namespaces $a.namespace)) }}{{ end -}}
{{- $_ := set $namespaces $a.namespace $key -}}
{{- if ge (int64 $a.cpuMillicores) $workerCPU }}{{ fail (printf "runtime.workers.cpu %q is not larger than the CPU of agents.%s (%dm)" (toString $runtime.workers.cpu) $key (int64 $a.cpuMillicores)) }}{{ end -}}
{{- if ge (int64 $a.memoryBytes) $workerMemory }}{{ fail (printf "runtime.workers.memory %q is not larger than the memory of agents.%s (%d bytes)" (toString $runtime.workers.memory) $key (int64 $a.memoryBytes)) }}{{ end -}}
{{- /* The gateway ends its call before the caller gives up and retries. */ -}}
{{- $explicit := hasKey ($raw.modelGateway | default dict) "timeoutSeconds" -}}
{{- if not $explicit }}{{ $_ := set $a.modelGateway "timeoutSeconds" (sub (int $a.modelTimeoutSeconds) 10) }}{{ end -}}
{{- if $a.modelGateway.enabled -}}
{{- if lt (int $a.modelGateway.timeoutSeconds) 1 -}}
{{- if $explicit }}{{ fail (printf "agents.%s.modelGateway.timeoutSeconds must be at least 1" $key) }}{{ end -}}
{{- fail (printf "agents.%s.modelTimeoutSeconds (%d) is too short: the default modelGateway.timeoutSeconds is below 1" $key (int $a.modelTimeoutSeconds)) -}}
{{- end -}}
{{- if ge (int $a.modelGateway.timeoutSeconds) (int $a.modelTimeoutSeconds) }}{{ fail (printf "agents.%s.modelGateway.timeoutSeconds (%d) must be below modelTimeoutSeconds (%d)" $key (int $a.modelGateway.timeoutSeconds) (int $a.modelTimeoutSeconds)) }}{{ end -}}
{{- end -}}
{{- with $a.webhook -}}
{{- /* Envoy waits at most 5 seconds before a retry, so the tries and the waits must fit in the total. */ -}}
{{- $needed := add (mul (add1 (int .retries)) (int .perTryTimeoutSeconds)) (mul (int .retries) 5) -}}
{{- if lt (int .timeoutSeconds) (int $needed) }}{{ fail (printf "agents.%s.webhook.timeoutSeconds (%d) is too short for the tries and the back-off, which need %d" $key (int .timeoutSeconds) (int $needed)) }}{{ end -}}
{{- end -}}
{{- if eq $a.type "opencode" -}}
{{- $users := dict -}}
{{- range $i, $user := $a.opencode.users -}}
{{- if hasKey $users $user.name }}{{ fail (printf "agents.%s.opencode.users[%d].name %q is also the name of users[%d]" $key $i $user.name (int (get $users $user.name))) }}{{ end -}}
{{- $_ := set $users $user.name $i -}}
{{- end -}}
{{- end -}}
{{- if eq $a.type "task" -}}
{{- if ne (hasKey $a.task "review") (hasKey $a.task.accounts "review") }}{{ fail "task.review and task.accounts.review must be set together" }}{{ end -}}
{{- if $a.task.review -}}
{{- if not (and $images.reviewAgent (hasKey $.Values.images "sessionGate") $a.task.modelTo) }}{{ fail "reviews need images.reviewAgent, images.sessionGate and task.modelTo" }}{{ end -}}
{{- end -}}
{{- /* The pin of the stack that the instance selects. python has the pin taskAgent. */ -}}
{{- $language := $a.task.stack | default "python" -}}
{{- $pin := printf "taskAgent%s" (ternary "" (title $language) (eq $language "python")) -}}
{{- $_ := set $taskImages $key (get $images $pin) -}}
{{- end -}}
{{- $agents = append $agents $a -}}
{{- end -}}
{{- include "ai-agent.hosts" $agents -}}
{{- include "ai-agent.taskAccounts" (dict "agents" $agents "controlPlane" $runtime.namespace) -}}
{{- toJson (dict "runtime" $runtime "images" (omit $images "taskAgent" "taskAgentDotnet" "taskAgentNode" "taskAgentJava") "taskImages" $taskImages "agents" $agents) -}}
{{- end -}}

{{- /*
Fails when something else than the runner of one task instance could use an account of its tasks. The deployment account
of an instance makes Pods in its namespace, so it could run one as any account there. An account of two instances could
start, read or delete the tasks of both.
*/ -}}
{{- define "ai-agent.taskAccounts" -}}
{{- $reserved := dict "argocd" "of Argo CD" .controlPlane "of the control plane" -}}
{{- range .agents }}{{ $_ := set $reserved .namespace (printf "of agents.%s" .name) }}{{ end -}}
{{- $owners := dict -}}
{{- $reviewNamespaces := dict -}}
{{- range .agents }}{{ if eq .type "task" }}{{ with .task.accounts.review }}
{{- if hasKey $reviewNamespaces .namespace }}{{ fail "a review runner needs a dedicated namespace" }}{{ end -}}
{{- $_ := set $reviewNamespaces .namespace true -}}
{{- end }}{{ end }}{{ end -}}
{{- range $a := .agents -}}
{{- if eq $a.type "task" -}}
{{- range $use, $account := $a.task.accounts -}}
{{- if and (ne $use "review") (hasKey $reviewNamespaces $account.namespace) }}{{ fail "a review runner needs a dedicated namespace" }}{{ end -}}
{{- if hasKey $reserved $account.namespace }}{{ fail (printf "agents.%s.task.accounts.%s is in the namespace %q %s. Use a namespace of the runner" $a.name $use $account.namespace (get $reserved $account.namespace)) }}{{ end -}}
{{- $id := printf "%s/%s" $account.namespace $account.name -}}
{{- $owner := get $owners $id | default $a.name -}}
{{- if ne $owner $a.name }}{{ fail (printf "agents.%s.task.accounts.%s %q is also an account of agents.%s, so it could reach the tasks of both" $a.name $use $id $owner) }}{{ end -}}
{{- $_ := set $owners $id $a.name -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- /* Fails when two instances would route one host. The login host of an opencode or task instance is auth.<baseHost>. */ -}}
{{- define "ai-agent.hosts" -}}
{{- $baseHosts := dict -}}
{{- $taskHosts := dict -}}
{{- $logins := dict -}}
{{- $hosts := dict -}}
{{- range $a := . -}}
{{- if has $a.type (list "opencode" "task") -}}
{{- $base := lower (get $a $a.type).baseHost -}}
{{- if hasKey $baseHosts $base }}{{ fail (printf "agents.%s.%s.baseHost %q is also the baseHost of agents.%s" $a.name $a.type $base (get $baseHosts $base)) }}{{ end -}}
{{- $_ := set $baseHosts $base $a.name -}}
{{- if eq $a.type "task" }}{{ $_ := set $taskHosts $base $a.name }}{{ end -}}
{{- $_ := set $logins (printf "auth.%s" $base) $a.name -}}
{{- range $i, $user := (get $a $a.type).users -}}
{{- if eq $user.name "auth" }}{{ fail (printf "agents.%s.opencode.users[%d].name \"auth\" is the login host auth.%s" $a.name $i $base) }}{{ end -}}
{{- $_ := set $hosts (lower (printf "%s.%s" $user.name $base)) $a.name -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- range $a := . -}}
{{- if dig "ingressRoute" "enabled" false ($a.webhook | default dict) -}}
{{- $host := dig "ingressRoute" "host" "" $a.webhook | lower -}}
{{- if hasKey $logins $host }}{{ fail (printf "agents.%s.webhook.ingressRoute.host %q is also the login host of agents.%s" $a.name $host (get $logins $host)) }}{{ end -}}
{{- if hasKey $hosts $host }}{{ fail (printf "agents.%s.webhook.ingressRoute.host %q is also used by agents.%s" $a.name $host (get $hosts $host)) }}{{ end -}}
{{- range $base, $name := $taskHosts }}{{ if regexMatch (printf `^t[0-9a-f]{12}\.%s$` (regexQuoteMeta $base)) $host }}{{ fail (printf "agents.%s.webhook.ingressRoute.host %q is also a host of a task of agents.%s" $a.name $host $name) }}{{ end }}{{ end -}}
{{- $_ := set $hosts $host $a.name -}}
{{- end -}}
{{- end -}}
{{- end -}}
