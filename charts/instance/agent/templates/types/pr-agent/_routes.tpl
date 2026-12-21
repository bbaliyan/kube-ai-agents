{{- /*
The route that the webhook shim may have, as JSON: its host and its entry points. Without an enabled route, the host is
empty and so are the entry points. The admission policy of the routes of the agent reads it.
*/ -}}
{{- define "agent.webhookRoute" -}}
{{- $webhook := .Values.agent.webhook | default dict -}}
{{- $host := dig "ingressRoute" "host" "" $webhook -}}
{{- if not (dig "ingressRoute" "enabled" false $webhook) }}{{ $host = "" }}{{ end -}}
{{- if and $host (not (regexMatch `^[A-Za-z0-9.-]+$` $host)) }}{{ fail (printf "agent.webhook.ingressRoute.host must be a host name, got %q" $host) }}{{ end -}}
{{- $entryPoints := dig "ingressRoute" "entryPoints" (list "websecure") $webhook -}}
{{- if not $host }}{{ $entryPoints = list }}{{ end -}}
{{- toJson (dict "host" $host "entryPoints" $entryPoints) -}}
{{- end -}}
