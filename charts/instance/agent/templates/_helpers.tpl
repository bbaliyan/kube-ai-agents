{{- /* Values that the chart generates. Neither is a secret: each is shared between an actor and the one service that
reaches it. */ -}}
{{- define "agent.hopToken" -}}internal-hop-from-the-webhook-shim{{- end -}}
{{- define "agent.serverPassword" -}}internal-hop-from-the-session-gate{{- end -}}
{{- /* The actor of a pr-agent instance. An opencode instance has one actor for each user, with the name of the user. */ -}}
{{- define "agent.prAgentActorName" -}}pr-agent{{- end -}}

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
{{- $g := .Values.agent.modelGateway -}}
{{- $served := list -}}
{{- range $g.routes }}{{ $served = append $served .name }}{{ end -}}
{{- if $g.mock.enabled }}
{{- $served = append $served "mock" -}}
{{- if eq .Values.agent.type "opencode" }}{{ $served = concat $served (list "mock-plan" "mock-build") }}{{ end -}}
{{- end -}}
{{- toJson $served -}}
{{- end -}}

{{- /* With the model gateway on: the modelEndpoint and modelApiKeySecret of the gateway, as YAML. Otherwise nothing. */ -}}
{{- define "agent.gatewayModel" -}}
{{- $p := .Values.agent -}}
{{- if $p.modelGateway.enabled }}
{{- if $p.modelEndpoint }}{{ fail (printf "agents.%s.modelEndpoint must be left out: modelGateway.enabled sets the model server" $p.name) }}{{ end -}}
{{- if $p.modelApiKeySecret }}{{ fail (printf "agents.%s.modelApiKeySecret must be left out: modelGateway.enabled sets the model server" $p.name) }}{{ end -}}
{{- $served := include "agent.gatewayServed" . | fromJsonArray -}}
{{- range $i, $model := concat (list $p.model) ($p.fallbackModels | default list) }}
{{- $field := ternary "model" (printf "fallbackModels[%d]" (sub $i 1)) (eq $i 0) -}}
{{- if not (hasPrefix "openai/" $model) }}{{ fail (printf "agents.%s.%s must start with openai/ with modelGateway.enabled, got %q" $p.name $field $model) }}{{ end -}}
{{- if not (has (trimPrefix "openai/" $model) $served) }}{{ fail (printf "agents.%s.%s: the model gateway serves no model %q. It serves: %s" $p.name $field (trimPrefix "openai/" $model) (join ", " $served)) }}{{ end -}}
{{- end -}}
{{- toYaml (dict
  "modelEndpoint" (printf "http://model-gateway.%s.svc.cluster.local:4000/v1" $p.namespace)
  "modelApiKeySecret" (dict "name" "model-gateway" "key" "key")) -}}
{{- end -}}
{{- end -}}

{{- /* The actor list that the actor chart and the registration chart share, as JSON. */ -}}
{{- define "agent.actors" -}}
{{- if eq .Values.agent.type "opencode" }}{{ include "agent.opencodeActors" . }}{{ else if eq .Values.agent.type "task" }}{{ include "agent.taskActors" . }}{{ else }}{{ include "agent.prAgentActors" . }}{{ end -}}
{{- end -}}

{{/* The metadata and the project that every Application of an agent has. Deleting the Application deletes what it made. Without the finalizer, removing an agent leaves its children behind. */}}
{{- define "agent.application" -}}
metadata:
  name: {{ .root.Values.agent.name }}-{{ .suffix }}
  namespace: argocd
  finalizers:
    - resources-finalizer.argocd.argoproj.io
    {{- range .finalizers }}
    - {{ . }}
    {{- end }}
  annotations:
    argocd.argoproj.io/sync-wave: {{ .wave | quote }}
spec:
  project: {{ .root.Values.project | quote }}
{{- end }}

{{- define "agent.destination" -}}
server: https://kubernetes.default.svc
namespace: {{ .namespace | quote }}
{{- end }}

{{- /* The template name includes the snapshot location. Registration must hash exactly the same inputs. */ -}}
{{- define "agent.actorValues" -}}
{{- dict "snapshotStorageLocation" (printf "s3://%s/actors" .Values.substrate.bucket)
         "actors" (include "agent.actors" . | fromJsonArray) | toJson -}}
{{- end -}}
