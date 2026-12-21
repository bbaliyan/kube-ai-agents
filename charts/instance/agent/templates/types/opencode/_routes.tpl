{{- /*
The routes that each user of an opencode agent may have, as JSON, for the admission policy of the routes of the agent:
the entry points, and for each match of a route the Middlewares in order (userRoutes), the ForwardAuth address of each
user (auths) and the target actor of each user (targets).
*/ -}}
{{- define "agent.opencodeRoutes" -}}
{{- $namespace := required "agent.namespace is required" .Values.agent.namespace -}}
{{- /*
A user route goes through the Middlewares of the consumer, then the ForwardAuth and the target of that user and no
other, as <namespace>/<name>. The route of a page load also has the sign-in Middlewares of the consumer. The ForwardAuth names that user, and the target names the actor of that user.
*/ -}}
{{- $userRoutes := dict -}}
{{- $auths := dict -}}
{{- $targets := dict -}}
{{- $o := .Values.agent.opencode -}}
{{- $consumer := list -}}
{{- range $o.access.middlewares }}{{ $consumer = append $consumer (printf "%s/%s" (.namespace | default $namespace) .name) }}{{ end -}}
{{- $signIn := list -}}
{{- range $o.access.signInMiddlewares }}{{ $signIn = append $signIn (printf "%s/%s" (.namespace | default $namespace) .name) }}{{ end -}}
{{- range $user := $o.users -}}
{{- $prefix := printf "%s-session-gate-%s" $.Values.agent.name $user.name -}}
{{- $who := ternary (printf "allowed_emails=%s" (urlquery ($user.email | default ""))) (printf "allowed_groups=%s" (urlquery ($user.group | default ""))) (not (empty $user.email)) -}}
{{- $_ := set $auths (printf "%s-auth" $prefix) (printf "%s?%s" $o.access.forwardAuthUrl $who) -}}
{{- $_ := set $targets (printf "%s-target" $prefix) (printf "%s/%s" $.Values.agent.atespace $user.name) -}}
{{- $match := printf "Host(`%s.%s`)" $user.name $o.baseHost -}}
{{- $own := list (printf "%s/%s-auth" $namespace $prefix) (printf "%s/%s-target" $namespace $prefix) -}}
{{- $_ := set $userRoutes $match (concat $consumer $own) -}}
{{- if $signIn }}{{ $_ := set $userRoutes (printf "%s && HeaderRegexp(`Accept`, `text/html`)" $match) (concat $consumer $signIn $own) }}{{ end -}}
{{- end -}}
{{- toJson (dict "entryPoints" $o.access.entryPoints "userRoutes" $userRoutes "auths" $auths "targets" $targets) -}}
{{- end -}}
