{{- /* The name of the deployment account of the agent. Its Roles, bindings and admission policies take the same name. */ -}}
{{- define "agent.deployerName" -}}
{{- printf "%s-deployer" .Values.agent.name -}}
{{- end -}}

{{- /* The Roles that the charts of the registration and of the idle suspend make in the namespace of the control plane, as JSON. They are the only Roles that the account may write there. */ -}}
{{- define "agent.controlPlaneRoles" -}}
{{- /* The names that the charts substrate-registration and substrate-idle-suspend give their Role and RoleBinding. */ -}}
{{- $controlPlaneRoles := list -}}
{{- range list (list "registration" "substrate-registration") (list "idle-suspend" "substrate-idle-suspend") -}}
{{- $release := printf "%s-%s" $.Values.agent.name (index . 0) -}}
{{- $chart := index . 1 -}}
{{- $full := ternary $release (printf "%s-%s" $release $chart) (contains $chart $release) -}}
{{- $controlPlaneRoles = append $controlPlaneRoles ($full | trunc 40 | trimSuffix "-") -}}
{{- end -}}
{{- toJson $controlPlaneRoles -}}
{{- end -}}
