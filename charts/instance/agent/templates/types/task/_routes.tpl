{{- /*
The routes that a task instance may have, as JSON, for the admission policies of the agent: the entry points, the
Middlewares in order for each match of a route (userRoutes), the ForwardAuth of the gate, and its Service with the
port for the browser. charts/services/task-gate
makes the same strings, and tests/render.sh compares them.
*/ -}}
{{- define "agent.taskRoutes" -}}
{{- $namespace := .Values.agent.namespace -}}
{{- $access := .Values.agent.task.access -}}
{{- $auth := printf "%s-auth" (include "agent.taskNames" . | fromJson).gate -}}
{{- $consumer := list -}}
{{- range $access.middlewares }}{{ $consumer = append $consumer (printf "%s/%s" (.namespace | default $namespace) .name) }}{{ end -}}
{{- $signIn := list -}}
{{- range $access.signInMiddlewares }}{{ $signIn = append $signIn (printf "%s/%s" (.namespace | default $namespace) .name) }}{{ end -}}
{{- $own := list (printf "%s/%s" $namespace $auth) -}}
{{- $match := printf "HostRegexp(`^t[0-9a-f]{12}\\.%s$`)" (.Values.agent.task.baseHost | replace "." "\\.") -}}
{{- $userRoutes := dict $match (concat $consumer $own) -}}
{{- if $signIn }}{{ $_ := set $userRoutes (printf "%s && HeaderRegexp(`Accept`, `text/html`)" $match) (concat $consumer $signIn $own) }}{{ end -}}
{{- toJson (dict "entryPoints" $access.entryPoints "userRoutes" $userRoutes "auth" (dict "name" $auth "address" $access.forwardAuthUrl "headers" (list $access.userHeader)) "service" (dict "name" (include "agent.taskNames" . | fromJson).gate "port" 8080)) -}}
{{- end -}}
