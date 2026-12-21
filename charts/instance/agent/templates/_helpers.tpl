{{- /* The scheme, host name and port of an address. The port comes from the address, or from the scheme. */ -}}
{{- define "agent.endpoint" -}}
{{- $url := urlParse . -}}
{{- $port := (regexFind ":[0-9]+$" $url.host) | trimPrefix ":" -}}
{{- if not $port }}{{ $port = ternary "443" "80" (eq $url.scheme "https") }}{{ end -}}
{{- toJson (dict "protocol" $url.scheme "host" $url.hostname "port" ($port | atoi)) -}}
{{- end -}}

{{- /* An address, checked: http or https, and a DNS name, because the egress policy matches host names. It takes the address and the name of its value. */ -}}
{{- define "agent.checkedAddress" -}}
{{- $address := .address -}}
{{- $endpoint := include "agent.endpoint" $address | fromJson -}}
{{- if not (has $endpoint.protocol (list "http" "https")) }}{{ fail (printf "%s must start with http:// or https://, got %q" .name $address) }}{{ end -}}
{{- if or (regexMatch `^[0-9]{1,3}(\.[0-9]{1,3}){3}$` $endpoint.host) (contains ":" $endpoint.host) }}{{ fail (printf "%s must use a DNS name, not an IP address, because the egress policy matches host names. Got %q" .name $address) }}{{ end -}}
{{- toJson $endpoint -}}
{{- end -}}

{{- /* The models that the model gateway serves, as a JSON list. With the mock, an opencode agent also gets the scripted mocks of its profiles (charts/services/model-gateway/files/scripts/opencode.yaml). */ -}}
{{- define "agent.gatewayServed" -}}
{{- $g := .Values.agent.modelGateway | default dict -}}
{{- $served := list -}}
{{- range $g.routes | default list }}{{ $served = append $served .name }}{{ end -}}
{{- if dig "mock" "enabled" true $g }}
{{- $served = append $served "mock" -}}
{{- if eq .Values.agent.type "opencode" }}{{ $served = concat $served (list "mock-plan" "mock-build") }}{{ end -}}
{{- end -}}
{{- toJson $served -}}
{{- end -}}

{{- /* With the model gateway on: the modelEndpoint and modelApiKeySecret of the gateway, as YAML. Otherwise nothing. */ -}}
{{- define "agent.gatewayModel" -}}
{{- $p := .Values.agent -}}
{{- $g := $p.modelGateway | default dict -}}
{{- if $g.enabled }}
{{- if or $p.modelEndpoint $p.modelApiKeySecret }}{{ fail "agent.modelGateway.enabled sets the model server: leave agent.modelEndpoint and agent.modelApiKeySecret empty" }}{{ end -}}
{{- $served := include "agent.gatewayServed" . | fromJsonArray -}}
{{- range concat (list $p.model) ($p.fallbackModels | default list) }}
{{- if not (hasPrefix "openai/" .) }}{{ fail (printf "With agent.modelGateway, agent.model and agent.fallbackModels start with openai/. Got %q" .) }}{{ end -}}
{{- if not (has (trimPrefix "openai/" .) $served) }}{{ fail (printf "agent.modelGateway serves no model %q. It serves: %s" (trimPrefix "openai/" .) (join ", " $served)) }}{{ end -}}
{{- end -}}
{{- toYaml (dict
  "modelEndpoint" (printf "http://model-gateway.%s.svc.cluster.local:4000/v1" (required "agent.namespace is required" $p.namespace))
  "modelApiKeySecret" (dict "name" "model-gateway" "key" "key")) -}}
{{- end -}}
{{- end -}}

{{- /* The actor list that the actor chart and the registration chart share, as JSON. */ -}}
{{- define "agent.actors" -}}
{{- if eq .Values.agent.type "opencode" }}{{ include "agent.opencodeActors" . }}{{ else }}{{ include "agent.prAgentActors" . }}{{ end -}}
{{- end -}}

{{/* The metadata and the project that every Application of an agent has. Deleting the Application deletes what it made. Without the finalizer, removing an agent leaves its children behind. */}}
{{- define "agent.application" -}}
metadata:
  name: {{ .root.Values.agent.name }}-{{ .suffix }}
  namespace: argocd
  finalizers:
    - resources-finalizer.argocd.argoproj.io
  annotations:
    argocd.argoproj.io/sync-wave: {{ .wave | quote }}
spec:
  project: {{ required "project is required: the parent chart passes the project of the agent" .root.Values.project }}
{{- end }}

{{- define "agent.destination" -}}
server: https://kubernetes.default.svc
namespace: {{ .namespace }}
{{- end }}
