{{- define "[[ key ]].name" -}}{{ default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}{{- end -}}

{{- /* `helm install [[ key ]]` is [[ key ]], not [[ key ]]-[[ key ]]. */ -}}
{{- define "[[ key ]].fullname" -}}
{{- $name := include "[[ key ]].name" . -}}
{{- if .Values.fullnameOverride -}}{{ .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else if contains $name .Release.Name -}}{{ .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else -}}{{ printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}{{- end -}}
{{- end -}}

{{- define "[[ key ]].labels" -}}
app.kubernetes.io/name: {{ include "[[ key ]].name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ include "[[ key ]].imageTag" . | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "[[ key ]].selectorLabels" -}}
app.kubernetes.io/name: {{ include "[[ key ]].name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- /*
The image tag: one set by hand, else the release this chart was packaged for. This
folder is what the release packages and names no release itself, so installed from a
clone it stops here rather than run an image nobody chose.
*/ -}}
{{- define "[[ key ]].imageTag" -}}
{{- $tag := .Values.image.tag | default .Chart.AppVersion -}}
{{- if not $tag -}}
{{- fail "This copy of the chart names no release. Install the published one: helm install [[ key ]] [[ charts ]]/[[ key ]]. Or set image.tag to the release you want." -}}
{{- end -}}
{{- $tag -}}
{{- end -}}
