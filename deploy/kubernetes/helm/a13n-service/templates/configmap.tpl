{{- include "a13n.validate" . -}}
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "a13n.name" . }}-config
data:
  service.toml: |
    [server]
    host = "0.0.0.0"
    port = 8000
    public_url = {{ .Values.publicUrl | toJson }}
    control_url = {{ default (printf "http://%s-control:8000" (include "a13n.name" .)) .Values.controlUrl | toJson }}
    {{- with .Values.trustedProxies }}
    trusted_proxies = {{ toJson . }}
    {{- end }}
    [database]
    # The migration Job owns schema changes.
    auto_migrate = false
    {{- if .Values.redis.enabled }}
    [redis]
    url = {{ printf "redis://%s-redis:6379/0" (include "a13n.name" .) | toJson }}
    {{- end }}
    [objects]
    backend = {{ .Values.objects.backend | toJson }}
    {{- if eq .Values.objects.backend "local" }}
    root = "/app/var/objects"
    {{- else }}
    max_pool_connections = {{ .Values.objects.maxPoolConnections }}
    cleanup_max_pool_connections = {{ .Values.objects.cleanupMaxPoolConnections }}
    bucket = {{ .Values.objects.bucket | toJson }}
    {{- with .Values.objects.prefix }}
    prefix = {{ toJson . }}
    {{- end }}
    {{- with .Values.objects.region }}
    region = {{ toJson . }}
    {{- end }}
    {{- with .Values.objects.endpointUrl }}
    endpoint_url = {{ toJson . }}
    {{- end }}
    {{- with .Values.objects.addressingStyle }}
    addressing_style = {{ toJson . }}
    {{- end }}
    {{- end }}
    {{- if .Values.kubernetesEnvironments.enabled }}
    [environments.kubernetes_clusters.in-cluster]
    authentication = "in_cluster"
    namespaces = [{{ default .Release.Namespace .Values.kubernetesEnvironments.namespace | toJson }}]
    ownership_id = {{ default (include "a13n.name" .) .Values.kubernetesEnvironments.ownershipId | toJson }}
    sandbox_service_account = {{ printf "%s-sandbox" (include "a13n.name" .) | toJson }}
    allow_plaintext_envd = {{ .Values.kubernetesEnvironments.allowPlaintextEnvd }}
    {{- end }}
    {{- if .Values.kubernetesBrowsers.enabled }}
    {{- $browser := .Values.kubernetesBrowsers }}
    [browsers.kubernetes_clusters.in-cluster]
    namespaces = [{{ default .Release.Namespace $browser.namespace | toJson }}]
    ownership_id = {{ include "a13n.browserOwner" . | toJson }}
    service_name = {{ include "a13n.browserService" . | toJson }}
    {{- if $browser.image.digest }}
    image = {{ printf "%s@%s" $browser.image.repository $browser.image.digest | toJson }}
    {{- else }}
    image = {{ printf "%s:%s" $browser.image.repository (default .Chart.AppVersion $browser.image.tag) | toJson }}
    {{- end }}
    image_pull_policy = {{ $browser.image.pullPolicy | toJson }}
    {{- if kindIs "string" $browser.storage.className }}
    storage_class = {{ $browser.storage.className | toJson }}
    {{- end }}
    storage_size = {{ $browser.storage.size | toJson }}
    access_mode = {{ $browser.storage.accessMode | toJson }}
    [browsers.kubernetes_clusters.in-cluster.requests]
    {{- range $key, $value := $browser.requests }}
    {{ $key | toJson }} = {{ $value | toJson }}
    {{- end }}
    [browsers.kubernetes_clusters.in-cluster.limits]
    {{- range $key, $value := $browser.limits }}
    {{ $key | toJson }} = {{ $value | toJson }}
    {{- end }}
    {{- end }}
    {{- with .Values.extraConfig }}
    {{- . | nindent 4 }}
    {{- end }}
