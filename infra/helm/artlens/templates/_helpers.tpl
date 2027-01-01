{{/* The labels of one part: include "artlens.labels" (list . "api") */}}
{{- define "artlens.labels" -}}
app.kubernetes.io/name: artlens
app.kubernetes.io/instance: {{ (index . 0).Release.Name }}
app.kubernetes.io/component: {{ index . 1 }}
{{- end }}

{{/* A container without admin rights that cannot change its own files. */}}
{{- define "artlens.locked" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: {drop: [ALL]}
{{- end }}

{{/* A pod without admin rights and without a login to the cluster. Without enableServiceLinks: false,
     Kubernetes would set VALKEY_PORT to an address, and the API would not start. */}}
{{- define "artlens.pod" -}}
automountServiceAccountToken: false
enableServiceLinks: false
{{- end }}

{{/* One setting from the Secret: include "artlens.secret" (list . "NAME") */}}
{{- define "artlens.secret" -}}
- name: {{ index . 1 }}
  valueFrom: {secretKeyRef: {name: {{ (index . 0).Values.secretName }}, key: {{ index . 1 }}}}
{{- end }}

{{- define "artlens.image" -}}
{{ .Values.api.image }}:{{ required "api.tag is required: the commit to run" .Values.api.tag }}
{{- end }}

{{/* What both the API and the setup job need to reach the databases. */}}
{{- define "artlens.connections" -}}
- {name: POSTGRES_HOST, value: {{ .Release.Name }}-postgres}
- {name: POSTGRES_PORT, value: "5432"}
- {name: POSTGRES_DB, value: {{ .Values.postgres.database | quote }}}
- {name: VALKEY_HOST, value: {{ .Release.Name }}-valkey}
- {name: VALKEY_PORT, value: "6379"}
- {name: QDRANT_URL, value: "http://{{ .Release.Name }}-qdrant:6333"}
{{ include "artlens.secret" (list . "API_POSTGRES_PASSWORD") }}
{{ include "artlens.secret" (list . "VALKEY_PASSWORD") }}
{{ include "artlens.secret" (list . "VALKEY_API_PASSWORD") }}
{{ include "artlens.secret" (list . "QDRANT_API_KEY") }}
{{- end }}

{{/* Health checks that run a command inside the container. */}}
{{- define "artlens.probes" -}}
startupProbe: {exec: {command: [sh, -c, {{ . | quote }}]}, periodSeconds: 3, timeoutSeconds: 5, failureThreshold: 40}
livenessProbe: {exec: {command: [sh, -c, {{ . | quote }}]}, periodSeconds: 15, timeoutSeconds: 5, failureThreshold: 4}
readinessProbe: {exec: {command: [sh, -c, {{ . | quote }}]}, periodSeconds: 10, timeoutSeconds: 5}
{{- end }}
