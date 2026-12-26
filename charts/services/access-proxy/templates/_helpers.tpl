{{- /* The servers behind the proxy, as JSON: the URL, the Secret and the scheme of the credential. */ -}}
{{- define "access-proxy.upstreams" -}}
{{- $v := .Values -}}
{{- $upstreams := dict
      "git" (dict "url" $v.git.url "secret" $v.git.secret "scheme" "Basic ")
      "model" (dict "url" $v.model.url "secret" $v.model.secret "scheme" "Bearer ") -}}
{{- if $v.packages.url -}}
{{- $_ := set $upstreams "packages" (dict "url" $v.packages.url "secret" $v.packages.secret "scheme" "Basic ") -}}
{{- end -}}
{{- toJson $upstreams -}}
{{- end -}}

{{- /* One listed request. The match reads the raw :path header, because the path match of Envoy ignores the query. */ -}}
{{- define "access-proxy.match" -}}
prefix: /
headers:
  - {name: ":method", string_match: {{ .method }}}
  - {name: ":path", string_match: {{ .path }}}
{{- end -}}

{{- define "access-proxy.exact" -}}
{{- toJson (dict "exact" .) -}}
{{- end -}}

{{- /* The path of a package file. No query and no segment that starts with a dot. The only escape is the slash in the name of a scoped npm package: @scope%2fname. */ -}}
{{- define "access-proxy.packagePath" -}}
{{- $name := "[A-Za-z0-9_~-][A-Za-z0-9._~-]*" -}}
{{- toJson (dict "safe_regex" (dict "regex" (printf "(?:/(?:[A-Za-z0-9_@+~-][A-Za-z0-9._@+~-]*|@%s%%2[fF]%s))+/?" $name $name))) -}}
{{- end -}}

{{- /*
The paths that the client of a format reads, after the path of the repository. No part starts with a dot.
  npm    the document of a package, and its tarball. Not the names under /-/, such as whoami and search.
  nuget  the index of the server, of a package and of its versions, and a .nupkg file.
  maven  a file of a version, with the artifact in its name, and maven-metadata.xml.
*/ -}}
{{- define "access-proxy.formatPath" -}}
{{- $part := "[A-Za-z0-9_][A-Za-z0-9._+-]*" -}}
{{- $scope := "@[A-Za-z0-9_~-][A-Za-z0-9._~-]*" -}}
{{- $package := "[A-Za-z0-9~][A-Za-z0-9._~-]*" -}}
{{- $paths := dict
      "npm" (printf "(?:%s%%2[fF])?%s|(?:%s/)?%s/-/%s\\.tgz" $scope $package $scope $package $part)
      "nuget" (printf "(?:%s/)*(?:index\\.json|%s\\.nupkg)" $part $part)
      "maven" (printf "(?:%s/)+(?:%s/%s/%s-%s\\.[a-z][a-z0-9]*|maven-metadata\\.xml(?:\\.[a-z0-9]+)?)" $part $part $part $part $part) -}}
{{- toJson (dict "safe_regex" (dict "regex" (printf "%s(?:%s)" (regexQuoteMeta .root) (get $paths .format)))) -}}
{{- end -}}

{{- /* timeout 0: a clone and an answer of a model can take minutes. A stream that sends nothing for 5 minutes ends. */ -}}
{{- define "access-proxy.route" -}}
{{- $url := urlParse .url -}}
cluster: {{ .name }}
host_rewrite_literal: {{ $url.host | quote }}
timeout: 0s
{{- end -}}

{{- define "access-proxy.envoy" -}}
{{- $v := .Values -}}
{{- $upstreams := include "access-proxy.upstreams" . | fromJson -}}
{{- $repo := printf "%s/%s.git" (urlParse $v.git.url).path $v.git.project -}}
{{- $model := (urlParse $v.model.url).path -}}
node: {id: access-proxy, cluster: access-proxy}
static_resources:
  listeners:
    - name: actors
      address:
        socket_address: {address: 0.0.0.0, port_value: 8080}
      filter_chains:
        - filters:
            - name: envoy.filters.network.http_connection_manager
              typed_config:
                "@type": type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager
                stat_prefix: actors
                codec_type: HTTP1
                # The routes compare the path as it arrives, so nothing may change it first.
                normalize_path: false
                merge_slashes: false
                # The format names each field, so no header and no query reaches the log.
                access_log:
                  - name: envoy.access_loggers.stdout
                    filter:
                      header_filter:
                        header: {name: ":path", string_match: {exact: /healthz}, invert_match: true}
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.access_loggers.stream.v3.StdoutAccessLog
                      log_format:
                        json_format:
                          time: "%START_TIME%"
                          actor: "%DYNAMIC_METADATA(envoy.filters.http.jwt_authn:actor:sub)%"
                          route: "%ROUTE_NAME%"
                          method: "%REQ(:METHOD)%"
                          path: "%PATH(NQ:PATH):256%"
                          status: "%RESPONSE_CODE%"
                          details: "%RESPONSE_CODE_DETAILS%"
                          bytes_received: "%BYTES_RECEIVED%"
                          bytes_sent: "%BYTES_SENT%"
                          duration_ms: "%DURATION%"
                # NuGet and the Maven wrapper send a login only when a 401 asks for the scheme Basic. The filter that checks the token
                # asks for Bearer.
                local_reply_config:
                  mappers:
                    - filter:
                        status_code_filter:
                          comparison: {op: EQ, value: {default_value: 401, runtime_key: access_proxy.login_status}}
                      headers_to_add:
                        - header: {key: WWW-Authenticate, value: 'Basic realm="access-proxy"'}
                          append_action: OVERWRITE_IF_EXISTS_OR_ADD
                route_config:
                  virtual_hosts:
                    - name: actors
                      domains: ["*"]
                      routes:
                        - name: healthz
                          match: {path: /healthz}
                          direct_response: {status: 200}
                        - name: git
                          match:
                            {{- include "access-proxy.match" (dict "method" (include "access-proxy.exact" "GET") "path" (include "access-proxy.exact" (printf "%s/info/refs?service=git-upload-pack" $repo))) | nindent 28 }}
                          route:
                            {{- include "access-proxy.route" (dict "name" "git" "url" $v.git.url) | nindent 28 }}
                        - name: git
                          match:
                            {{- include "access-proxy.match" (dict "method" (include "access-proxy.exact" "POST") "path" (include "access-proxy.exact" (printf "%s/git-upload-pack" $repo))) | nindent 28 }}
                          route:
                            {{- include "access-proxy.route" (dict "name" "git" "url" $v.git.url) | nindent 28 }}
                        {{- range $path, $method := dict "/v1/chat/completions" "POST" "/v1/models" "GET" }}
                        - name: model
                          match:
                            {{- include "access-proxy.match" (dict "method" (include "access-proxy.exact" $method) "path" (include "access-proxy.exact" (printf "%s%s" $model $path))) | nindent 28 }}
                          route:
                            {{- include "access-proxy.route" (dict "name" "model" "url" $v.model.url) | nindent 28 }}
                          # The gateway takes the user of the usage log from this header, before the body.
                          request_headers_to_add:
                            - header: {key: x-litellm-end-user-id, value: "%DYNAMIC_METADATA(envoy.filters.http.jwt_authn:actor:sub)%"}
                              append_action: OVERWRITE_IF_EXISTS_OR_ADD
                        {{- end }}
                        {{- range $v.packages.paths }}
                        {{- $root := printf "%s%s" (urlParse $v.packages.url).path . }}
                        {{- $path := include "access-proxy.packagePath" $ }}
                        {{- with $v.packages.format }}{{ $path = include "access-proxy.formatPath" (dict "root" $root "format" .) }}{{ end }}
                        - name: packages
                          match:
                            {{- include "access-proxy.match" (dict "method" (toJson (dict "safe_regex" (dict "regex" "GET|HEAD"))) "path" $path) | nindent 28 }}
                              - {name: ":path", string_match: {prefix: {{ $root | quote }}}}
                          route:
                            {{- include "access-proxy.route" (dict "name" "packages" "url" $v.packages.url) | nindent 28 }}
                          {{- if $v.packages.format }}
                          # The answers of npm and NuGet hold absolute URLs. The server makes them from these headers, so they lead back here.
                          {{- $self := urlParse $v.identity.audience }}
                          request_headers_to_add:
                            - header: {key: x-forwarded-host, value: {{ $self.host | quote }}}
                              append_action: OVERWRITE_IF_EXISTS_OR_ADD
                            - header: {key: x-forwarded-proto, value: {{ $self.scheme | quote }}}
                              append_action: OVERWRITE_IF_EXISTS_OR_ADD
                          {{- end }}
                        {{- end }}
                        - name: refused
                          match: {prefix: /}
                          direct_response: {status: 403, body: {inline_string: "The access proxy does not list this request.\n"}}
                http_filters:
                  - name: envoy.filters.http.jwt_authn
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.filters.http.jwt_authn.v3.JwtAuthentication
                      providers:
                        actor:
                          issuer: {{ $v.identity.issuer | quote }}
                          audiences: [{{ $v.identity.audience | quote }}]
                          subjects: {prefix: {{ printf "actor/%s/" $v.atespace | quote }}}
                          require_expiration: true
                          from_headers: [{name: Authorization, value_prefix: "Bearer "}]
                          forward: false
                          payload_in_metadata: actor
                          remote_jwks:
                            http_uri: {uri: {{ printf "https://%s/openid/v1/jwks" $v.identity.keyServer | quote }}, cluster: keys, timeout: 5s}
                            cache_duration: 60s
                            async_fetch: {failed_refetch_duration: 10s}
                      rules:
                        - match: {path: /healthz}
                        - match: {prefix: /}
                          requires: {provider_name: actor}
                  # A credential of a third party can be in any header, so only the headers that the clients need stay. Envoy has
                  # no filter that keeps a list of headers.
                  - name: envoy.filters.http.lua
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.filters.http.lua.v3.Lua
                      # The route of the request as it arrived stays.
                      clear_route_cache: false
                      default_source_code:
                        inline_string: |
                          local keep = {}
                          for name in ([[
                            :authority :method :path :scheme accept accept-encoding content-encoding content-length content-type
                            git-protocol if-modified-since if-none-match range transfer-encoding user-agent
                          ]]):gmatch("%S+") do keep[name] = true end
                          function envoy_on_request(h)
                            local drop = {}
                            for name in pairs(h:headers()) do
                              if not keep[name] then drop[#drop + 1] = name end
                            end
                            for _, name in ipairs(drop) do h:headers():remove(name) end
                          end
                  - name: envoy.filters.http.router
                    typed_config:
                      "@type": type.googleapis.com/envoy.extensions.filters.http.router.v3.Router
                      # Without this, the server gets the Host header of the actor in x-envoy-original-host.
                      suppress_envoy_headers: true
  clusters:
    {{- range $name, $upstream := $upstreams }}
    {{- $url := urlParse $upstream.url }}
    {{- $tls := eq $url.scheme "https" }}
    {{- $host := first (splitList ":" $url.host) }}
    - name: {{ $name }}
      type: STRICT_DNS
      connect_timeout: 5s
      load_assignment:
        cluster_name: {{ $name }}
        endpoints:
          - lb_endpoints:
              - endpoint:
                  address:
                    socket_address: {address: {{ $host | quote }}, port_value: {{ (splitList ":" (printf "%s:%s" $url.host (ternary "443" "80" $tls))) | rest | first }}}
      typed_extension_protocol_options:
        envoy.extensions.upstreams.http.v3.HttpProtocolOptions:
          "@type": type.googleapis.com/envoy.extensions.upstreams.http.v3.HttpProtocolOptions
          explicit_http_config: {http_protocol_options: {}}
          http_filters:
            # The last step before the server, so no other filter and no log sees the credential.
            - name: envoy.filters.http.credential_injector
              typed_config:
                "@type": type.googleapis.com/envoy.extensions.filters.http.credential_injector.v3.CredentialInjector
                overwrite: true
                credential:
                  name: envoy.http.injected_credentials.generic
                  typed_config:
                    "@type": type.googleapis.com/envoy.extensions.http.injected_credentials.generic.v3.Generic
                    header_value_prefix: {{ $upstream.scheme | quote }}
                    credential:
                      name: {{ $name }}
                      sds_config: {path_config_source: {path: /etc/envoy/credential-{{ $name }}.yaml}}
            - name: envoy.filters.http.upstream_codec
              typed_config:
                "@type": type.googleapis.com/envoy.extensions.filters.http.upstream_codec.v3.UpstreamCodec
      {{- if $tls }}
      transport_socket:
        name: envoy.transport_sockets.tls
        typed_config:
          "@type": type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.UpstreamTlsContext
          sni: {{ $host | quote }}
          common_tls_context:
            validation_context:
              trusted_ca: {filename: {{ ternary "/etc/envoy/trusted-ca.pem" "/etc/ssl/certs/ca-certificates.crt" (not (empty $v.trustedCaPem)) }}}
              match_typed_subject_alt_names:
                - {san_type: DNS, matcher: {exact: {{ $host | quote }}}}
      {{- end }}
    {{- end }}
    - name: keys
      type: STRICT_DNS
      connect_timeout: 5s
      load_assignment:
        cluster_name: keys
        endpoints:
          - lb_endpoints:
              - endpoint:
                  address:
                    socket_address: {address: {{ $v.identity.keyServer | quote }}, port_value: 443}
      transport_socket:
        name: envoy.transport_sockets.tls
        typed_config:
          "@type": type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.UpstreamTlsContext
          sni: {{ $v.identity.keyServer | quote }}
          common_tls_context:
            validation_context_sds_secret_config:
              name: keys-ca
              sds_config: {path_config_source: {path: /etc/envoy/keys-ca.yaml}}
{{- end -}}

{{- /* The CA of the key server. Envoy loads it again when the kubelet rotates the file. */ -}}
{{- define "access-proxy.keysCa" -}}
resources:
  - "@type": type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.Secret
    name: keys-ca
    validation_context:
      trusted_ca: {filename: /run/keys-ca/ca.pem}
      watched_directory: {path: /run/keys-ca}
      match_typed_subject_alt_names:
        - {san_type: DNS, matcher: {exact: {{ .Values.identity.keyServer | quote }}}}
{{- end -}}

{{- /* Envoy watches the directory of the file, so a rotated Secret needs no restart. */ -}}
{{- define "access-proxy.credential" -}}
resources:
  - "@type": type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.Secret
    name: {{ . }}
    generic_secret:
      secret: {filename: /secrets/{{ . }}/credential}
{{- end -}}

{{- define "access-proxy.config" -}}
{{- $files := dict "envoy.yaml" (include "access-proxy.envoy" .) "keys-ca.yaml" (include "access-proxy.keysCa" .) -}}
{{- range $name, $_ := include "access-proxy.upstreams" . | fromJson -}}
{{- $_ := set $files (printf "credential-%s.yaml" $name) (include "access-proxy.credential" $name) -}}
{{- end -}}
{{- with .Values.trustedCaPem -}}{{- $_ := set $files "trusted-ca.pem" . -}}{{- end -}}
{{- toJson $files -}}
{{- end -}}
