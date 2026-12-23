{{- define "sentinel-llm.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "sentinel-llm.fullname" -}}
{{- printf "%s" .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "sentinel-llm.labels" -}}
app.kubernetes.io/name: {{ include "sentinel-llm.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
sentinel.io/axis: llmops
{{- end -}}

{{- define "sentinel-llm.selectorLabels" -}}
app.kubernetes.io/name: {{ include "sentinel-llm.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
