{{- /*
The names that the Applications of a task instance share, as JSON: gate is the name of the task gate and of its
ServiceAccount, proxy the address of the access proxy. The proxy needs its full name: the egress gateway matches it.
*/ -}}
{{- define "agent.taskNames" -}}
{{- $a := .Values.agent -}}
{{- toJson (dict "gate" (printf "%s-task-gate" $a.name) "proxy" (printf "access-proxy.%s.svc.cluster.local" $a.namespace)) -}}
{{- end -}}

{{- /*
The one template of a task instance, as JSON. The chart makes no actor: the start job makes one for each task, from the
ConfigMap <name>-task. An actor reaches the access proxy and nothing else, and it holds no credential.
There is no golden snapshot: each actor clones the base commit that its own name gives, and no two tasks share memory.
The wakeup probe sends no login and needs a 200, but OpenCode tells its state only on /api/health, behind the login. So it
probes / and a client must retry an answer 503 with Retry-After, which OpenCode can give just after the first start.
*/ -}}
{{- define "agent.taskActors" -}}
{{- $p := .Values.agent -}}
{{- $t := $p.task -}}
{{- $host := (include "agent.taskNames" . | fromJson).proxy -}}
{{- $url := printf "http://%s" $host -}}
{{- $model := trimPrefix "openai/" $p.model -}}
{{- $_ := include "agent.gatewayModel" . -}}
{{- $served := include "agent.gatewayServed" . | fromJsonArray -}}
{{- if ne (len $served) 1 }}{{ fail (printf "agents.%s.modelGateway must serve one model, because a task can ask for each model that it serves. It serves: %s" $p.name (join ", " $served)) }}{{ end -}}
{{- $packages := list -}}
{{- range ($t.packages.paths | default list) }}{{ $packages = append $packages (printf "%s%s" $url .) }}{{ end -}}
{{- $env := dict
  "TASK_REPOSITORY_URL" (printf "%s/%s.git" $url $t.git.project)
  "TASK_PACKAGE_URLS" (join " " $packages)
  "OPENCODE_PORT" "80"
  "OPENCODE_GATEWAY_URL" (printf "%s/v1" $url)
  "OPENCODE_MODEL" $model
  "OPENCODE_CONTEXT_LENGTH" ($t.contextLength | int64 | toString)
  "OPENCODE_OUTPUT_LENGTH" ($t.outputLength | int64 | toString)
  "OPENCODE_SERVER_PASSWORD" (include "agent.serverPassword" .) -}}
{{- $credential := dict "header" "Authorization" "prefix" "Bearer " "actorJwt" (dict "audiences" (list $url) "expirationSeconds" 300) -}}
{{- $clientData := dict "model" $model -}}
{{- with $t.handoff -}}
{{- if not $p.modelGateway.routes }}{{ fail (printf "agents.%s.task.handoff requires a real route in modelGateway.routes; a mock-only gateway is not allowed" $p.name) }}{{ end -}}
{{- $route := index $p.modelGateway.routes 0 -}}
{{- if and (eq .location "cloud") (not (hasPrefix "https://" $route.url)) }}{{ fail (printf "agents.%s.task.handoff.location is cloud but modelGateway.routes[0].url is not https" $p.name) }}{{ end -}}
{{- if contains "@" $route.url }}{{ fail (printf "agents.%s.modelGateway.routes[0].url must not contain credentials" $p.name) }}{{ end -}}
{{- if or (contains "?" $route.url) (contains "#" $route.url) }}{{ fail (printf "agents.%s.modelGateway.routes[0].url must not contain a query string or fragment" $p.name) }}{{ end -}}
{{- $routeModel := $route.model | default $route.name -}}
{{- $handoffData := dict
    "projectId" .projectId
    "auditAuthorId" .auditAuthorId
    "policyProject" .policyProject
    "policyRevision" .policyRevision
    "policyFile" (.policyFile | default "handoff-policy.json")
    "alias" $model
    "route" (dict "model" $routeModel "url" $route.url "location" .location) -}}
{{- $clientData = set $clientData "handoff" (toJson $handoffData) -}}
{{- end -}}
{{- $actors := list (dict
  "name" "task"
  "atespace" $p.atespace
  "templateOnly" true
  "goldenSnapshot" false
  "actorNameFile" true
  "image" $.Values.images.taskAgent
  "env" $env
  "resources" (dict "cpuMillicores" $p.cpuMillicores "memoryBytes" $p.memoryBytes)
  "wakeupProbe" (dict "path" "/" "port" 80 "timeoutSeconds" 120)
  "egress" (list (dict "protocol" "http" "hostnames" (list $host) "ports" (list 80) "credential" $credential))
  "client" (dict "configMap" (printf "%s-task" $p.name) "data" $clientData)) -}}
{{- with $t.review -}}
{{- $jwt := dict "audiences" (list (printf "%s/review" $url)) "expirationSeconds" 300 -}}
{{- $headers := dict "header" "Authorization" "prefix" "Bearer " "actorJwt" $jwt -}}
{{- $actors = append $actors (dict
  "name" "review"
  "atespace" $p.atespace
  "templateOnly" true
  "goldenSnapshot" false
  "image" $.Values.images.reviewAgent
  "env" (dict "ACCESS_PROXY" $url)
  "resources" (dict "cpuMillicores" $p.cpuMillicores "memoryBytes" $p.memoryBytes)
  "wakeupProbe" (dict "path" "/" "port" 80 "timeoutSeconds" 30)
  "egress" (list (dict "protocol" "http" "hostnames" (list $host) "ports" (list 80) "credential" $headers))
  "client" (dict "configMap" (printf "%s-review" $p.name) "data" (dict "policy" (toJson .)))) -}}
{{- end -}}
{{- toJson $actors -}}
{{- end -}}
