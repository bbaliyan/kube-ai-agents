{{- /* The name of the deployment account of the agent. Its Roles, bindings and admission policies take the same name. */ -}}
{{- define "agent.deployerName" -}}
{{- printf "%s-deployer" .Values.agent.name -}}
{{- end -}}

{{- /* The Roles that the charts of the registration and of the idle suspend made in the namespace of the control plane in earlier versions, as JSON. The account may only delete them. */ -}}
{{- define "agent.controlPlaneRoles" -}}
{{- /* The names that the charts substrate-registration and substrate-idle-suspend gave their Role and RoleBinding. */ -}}
{{- $controlPlaneRoles := list -}}
{{- range list (list "registration" "substrate-registration") (list "idle-suspend" "substrate-idle-suspend") -}}
{{- $release := printf "%s-%s" $.Values.agent.name (index . 0) -}}
{{- $chart := index . 1 -}}
{{- $full := ternary $release (printf "%s-%s" $release $chart) (contains $chart $release) -}}
{{- $controlPlaneRoles = append $controlPlaneRoles ($full | trunc 40 | trimSuffix "-") -}}
{{- end -}}
{{- toJson $controlPlaneRoles -}}
{{- end -}}

{{- /* The Roles that the charts of a task instance make in its own namespace, to read the task records, as JSON. The chart substrate-idle-suspend gives this Role the name of its Role in the control plane. */ -}}
{{- define "agent.recordRoles" -}}
{{- toJson (list (include "agent.taskNames" . | fromJson).gate (last (include "agent.controlPlaneRoles" . | fromJsonArray))) -}}
{{- end -}}
