{{- /*
The actors of an opencode agent, one for each user, as JSON. Each actor reaches the model gateway, the mock MCP server
and the object store, and the connectors of its user. The egress proxy adds every credential, so no actor holds one.
*/ -}}
{{- define "agent.opencodeActors" -}}
{{- $p := .Values.agent -}}
{{- $o := $p.opencode -}}
{{- $ns := required "agent.namespace is required" $p.namespace -}}
{{- $_ := required "agent.atespace is required" $p.atespace -}}
{{- if not $p.modelGateway.enabled }}{{ fail "agent.type opencode needs agent.modelGateway.enabled: OpenCode calls its models through the gateway" }}{{ end -}}
{{- if not $o.users }}{{ fail "agent.opencode.users is empty: an opencode agent needs at least one user" }}{{ end -}}
{{- $gateway := include "agent.gatewayModel" . | fromYaml -}}
{{- $address := include "agent.endpoint" $gateway.modelEndpoint | fromJson -}}
{{- $key := $gateway.modelApiKeySecret -}}
{{- $base := list (dict "protocol" "http" "hostnames" (list $address.host) "ports" (list $address.port)
  "credential" (dict "header" "Authorization" "prefix" "Bearer " "credentialUri" (printf "ate-secret://k8s.io/default/%s/%s/%s" $ns $key.name $key.key))) -}}
{{- $baseHosts := list $address.host -}}
{{- $baseMcp := list -}}
{{- if $o.mockMcp.enabled }}
{{- $mock := printf "mock-mcp.%s.svc.cluster.local" $ns -}}
{{- $base = append $base (dict "protocol" "http" "hostnames" (list $mock) "ports" (list 3001)) -}}
{{- $baseHosts = append $baseHosts $mock -}}
{{- $baseMcp = append $baseMcp (dict "name" "mock" "url" (printf "http://%s:3001/mcp" $mock)) -}}
{{- end -}}
{{- if $o.objectStoreUrl }}
{{- $store := include "agent.checkedAddress" (dict "address" $o.objectStoreUrl "name" "agent.opencode.objectStoreUrl") | fromJson -}}
{{- $base = append $base (dict "protocol" $store.protocol "hostnames" (list $store.host) "ports" (list $store.port)) -}}
{{- $baseHosts = append $baseHosts $store.host -}}
{{- end -}}
{{- $model := trimPrefix "openai/" $p.model -}}
{{- $bundle := "/run/ate/egress-trust-bundle/trust-bundle.pem" -}}
{{- /* The router sends to port 80 of an actor. Node reads NODE_EXTRA_CA_CERTS; git, glab, kubectl and curl read the other two. */ -}}
{{- $env := dict
  "OPENCODE_PORT" "80"
  "OPENCODE_GATEWAY_URL" $gateway.modelEndpoint
  "OPENCODE_GATEWAY_API_KEY" "replaced-by-the-egress-proxy"
  "OPENCODE_MODEL" $model
  "OPENCODE_MODELS" (without (include "agent.gatewayServed" . | fromJsonArray) $model | toJson)
  "OPENCODE_SERVER_PASSWORD" $o.serverPassword
  "NODE_EXTRA_CA_CERTS" $bundle
  "SSL_CERT_FILE" $bundle
  "GIT_SSL_CAINFO" $bundle -}}
{{- /* Names that could turn off TLS checks, send traffic elsewhere or replace the OpenCode config or password. The
GIT_CONFIG_ prefix and the proxy names in any case are denied too. */ -}}
{{- $denied := list "GIT_SSL_NO_VERIFY" "NODE_TLS_REJECT_UNAUTHORIZED" "CURL_CA_BUNDLE" "XDG_CONFIG_HOME"
  "OPENCODE_PASSWORD" "OPENCODE_CONFIG" "OPENCODE_CONFIG_CONTENT" "OPENCODE_CONFIG_DIR" -}}
{{- $deniedProxies := list "HTTP_PROXY" "HTTPS_PROXY" "NO_PROXY" "ALL_PROXY" -}}
{{- $actors := list -}}
{{- range $o.users }}
{{- $user := . -}}
{{- $rules := $base -}}
{{- $mcp := $baseMcp -}}
{{- $owner := dict -}}
{{- $gitScopes := list -}}
{{- range $user.connectors | default list }}
{{- $name := . -}}
{{- $c := get $o.connectors $name -}}
{{- if not $c }}{{ fail (printf "agent.opencode.users[%s] names the connector %q, which is not in agent.opencode.connectors" $user.name $name) }}{{ end -}}
{{- $urls := $c.urls | default list -}}
{{- if $c.mcp }}{{ $urls = append $urls $c.mcp }}{{ $mcp = append $mcp (dict "name" $name "url" $c.mcp) }}{{ end -}}
{{- range $urls }}
{{- $url := . -}}
{{- $endpoint := include "agent.checkedAddress" (dict "address" . "name" (printf "agent.opencode.connectors.%s" $name)) | fromJson -}}
{{- $hostPort := printf "%s:%d" $endpoint.host (int $endpoint.port) -}}
{{- if has $endpoint.host $baseHosts }}{{ fail (printf "agent.opencode.connectors.%s uses the host %q of the model gateway, the mock MCP server or the object store" $name $endpoint.host) }}{{ end -}}
{{- $other := get $owner $hostPort -}}
{{- if and $other (ne $other $name) }}{{ fail (printf "the connectors %s and %s of agent.opencode.users[%s] share %s. One host cannot send two credentials" $other $name $user.name $hostPort) }}{{ end -}}
{{- if not $other }}
{{- $_ := set $owner $hostPort $name -}}
{{- $rule := dict "protocol" "https" "hostnames" (list $endpoint.host) "ports" (list $endpoint.port) -}}
{{- $entries := $c.credentials | default (ternary (list $c.credential) list (not (empty $c.credential))) -}}
{{- $headers := list -}}
{{- $credentials := list -}}
{{- range $entries }}
{{- $header := .header | default "Authorization" -}}
{{- if has (lower $header) $headers }}{{ fail (printf "agent.opencode.connectors.%s sends the header %q twice" $name $header) }}{{ end -}}
{{- $headers = append $headers (lower $header) -}}
{{- $secret := replace "{user}" $user.name (required (printf "agent.opencode.connectors.%s credential needs a secretName" $name) .secretName) -}}
{{- $credentials = append $credentials (dict
  "header" $header
  "prefix" (ternary .prefix (ternary "Basic " "Bearer " (and (default false $c.git) (eq (lower $header) "authorization"))) (hasKey . "prefix"))
  "credentialUri" (printf "ate-secret://k8s.io/default/%s/%s/%s" $ns $secret (required (printf "agent.opencode.connectors.%s credential needs a key" $name) .key))) -}}
{{- end -}}
{{- if $c.credentials }}{{ $_ := set $rule "credentials" $credentials }}{{ else if $credentials }}{{ $_ := set $rule "credential" (first $credentials) }}{{ end -}}
{{- $rules = append $rules $rule -}}
{{- /* A git URL is matched by scheme, host and port, so the config takes them from the URL as the egress rule does. */ -}}
{{- if and $c.git (not (has "authorization" $headers)) }}{{ fail (printf "agent.opencode.connectors.%s has git: true and no credential on the Authorization header, so git would send the placeholder header to the server" $name) }}{{ end -}}
{{- if and $c.git (has $url ($c.urls | default list)) }}
{{- $scope := printf "%s://%s" $endpoint.protocol $endpoint.host -}}
{{- if ne (int $endpoint.port) 443 }}{{ $scope = printf "%s:%d" $scope (int $endpoint.port) }}{{ end -}}
{{- $gitScopes = append $gitScopes $scope -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- end -}}
{{- /* The egress proxy replaces a header only when the request carries it, and git sends no Authorization header on its own. */ -}}
{{- $gitEnv := dict -}}
{{- if $gitScopes }}{{ $_ := set $gitEnv "GIT_CONFIG_COUNT" (len $gitScopes | toString) }}{{ end -}}
{{- range $i, $scope := $gitScopes }}
{{- $_ := set $gitEnv (printf "GIT_CONFIG_KEY_%d" $i) (printf "http.%s/.extraHeader" $scope) -}}
{{- $_ := set $gitEnv (printf "GIT_CONFIG_VALUE_%d" $i) "Authorization: placeholder" -}}
{{- end -}}
{{- $actorEnv := merge (dict "OPENCODE_MCP_SERVERS" (toJson $mcp)) $gitEnv $env -}}
{{- $setBy := dict -}}
{{- range keys $actorEnv }}{{ $_ := set $setBy . "the chart" }}{{ end -}}
{{- $sources := list -}}
{{- range uniq ($user.connectors | default list) }}
{{- $sources = append $sources (dict "name" (printf "agent.opencode.connectors.%s.env" .) "env" (get $o.connectors .).env) -}}
{{- end -}}
{{- $sources = append $sources (dict "name" (printf "agent.opencode.users[%s].env" $user.name) "env" $user.env) -}}
{{- range $source := $sources }}
{{- range $key, $value := $source.env }}
{{- if or (hasPrefix "GIT_CONFIG_" $key) (has $key $denied) (has (upper $key) $deniedProxies) }}{{ fail (printf "%s sets %s, which no actor may set" $source.name $key) }}{{ end -}}
{{- if hasKey $setBy $key }}{{ fail (printf "%s sets %s, which %s sets too" $source.name $key (get $setBy $key)) }}{{ end -}}
{{- $_ := set $setBy $key $source.name -}}
{{- $_ := set $actorEnv $key $value -}}
{{- end -}}
{{- end -}}
{{- $actors = append $actors (dict
  "name" $user.name
  "atespace" $p.atespace
  "image" $o.image
  "env" $actorEnv
  "resources" (dict "cpuMillicores" $p.cpuMillicores "memoryBytes" $p.memoryBytes)
  "wakeupProbe" (dict "path" "/" "port" 80)
  "warm" false
  "egressTrustBundle" true
  "egress" $rules) -}}
{{- end -}}
{{- toJson $actors -}}
{{- end -}}
