---
title: Configura Service
description: Configura PostgreSQL, Redis, el almacenamiento de objetos S3, las claves de cifrado, las políticas de tráfico saliente, los sandboxes de Kubernetes y la telemetría en service.toml.
---

Para configurar Service, conecta los servicios de almacenamiento compartido, proporciona claves de cifrado persistentes e inicia los roles `control` y `worker` (o usa `--role all`). La [referencia de configuración](configuration-reference.md) describe todos los campos y sus valores predeterminados.

## Fuentes y orden de prioridad

Guarda la configuración en `service.toml` y pasa `--config service.toml` **antes** del subcomando (o define `A13N_SETTINGS_FILE`). Para sustituir un campo, usa `A13N_<SECTION>__<FIELD>`, por ejemplo `A13N_WORKER__SLOTS=6`. Para mapas, listas y secciones anidadas, pasa el valor JSON completo, como en el caso de `A13N_AUTH__MAIL`.

```toml
[server]
host = "0.0.0.0"
port = 8000
public_url = "https://agents.example.com"
trusted_proxies = ["10.0.0.0/8"]

[database]
url = "postgresql+psycopg://a13n_service@db.internal:5432/a13n_service"

[redis]
url = "redis://redis.internal:6379/0"

[objects]
backend = "s3"
bucket = "a13n-service-objects"
region = "us-east-1"

[providers]
return_urls = ["https://agents.example.com/connections/callback"]

[telemetry]
log_format = "json"
```

Inicia Service y comprueba que esté listo:

```sh
a13n-service --config service.toml run --role all
curl --fail --silent --show-error https://agents.example.com/readyz
```

Los administradores de la organización pueden consultar los avisos de versiones estables y de seguridad en **Settings → Organization → General**. En un despliegue sin conexión, indica `A13N_CONTROL__UPDATE_NOTICES_ENABLED=false` para desactivar las consultas a PyPI y GitHub.

## Infraestructura necesaria

Todos los roles (`control`, `worker`, `all`) deben compartir PostgreSQL, Redis, el almacenamiento de objetos y las claves de cifrado:

- **PostgreSQL (`database.url`):** conserva el estado persistente (`postgresql+psycopg://`). Consulta [Migraciones de esquema](operations.md#schema-migrations).
- **Redis (`redis.url`):** gestiona los flujos de salida en directo, las señales de activación, los límites de frecuencia y la coordinación del monitoreo.
- **Almacenamiento de objetos (`objects.*`):** usa `backend = "local"` con un `root` compartido si el despliegue está en un solo host, o `backend = "s3"` en despliegues con varios hosts. `addressing_style` admite `"auto"`, `"path"` y `"virtual"` para proveedores como Alibaba Cloud OSS. Si un almacén compatible con S3 rechaza las sumas de comprobación que se envían al final de una transferencia en streaming, define `AWS_REQUEST_CHECKSUM_CALCULATION=when_required`.
- **Claves de cifrado (`encryption.*`):** protegen las credenciales, los tokens y los enlaces de correo guardados mediante AES-GCM. Usa un archivo `encryption.key_file` compartido (permisos `0600`) o define explícitamente un conjunto de claves:

```sh
export A13N_ENCRYPTION__ACTIVE_KEY_ID=primary
export A13N_ENCRYPTION__KEYS="{\"primary\": \"$(openssl rand -base64 32)\"}"
```

Para rotar las claves, agrega un nuevo ID en `keys` y actualiza `active_key_id`. Conserva las claves anteriores para descifrar los registros existentes.

## Servidor HTTP, identidad y correo

- **Servidor HTTP (`[server]`):** indica el origen HTTPS externo en `public_url` e incluye las IP o los bloques CIDR de los proxies inversos en `trusted_proxies`. En despliegues con roles separados, usa `control_url` si los workers se conectan a `control` por una dirección interna.
- <span id="identity-and-mail"></span>**Identidad y correo (`[auth.mail]`):** configura SMTP junto con las claves de cifrado para enviar invitaciones y enlaces para restablecer contraseñas o cambiar la dirección de correo:

```toml
[encryption]
key_file = "/var/lib/a13n/encryption.key"

[auth.mail]
smtp_host = "smtp.example.com"
smtp_port = 587
smtp_security = "starttls"
sender = "agents@example.com"
```

## Solicitudes salientes

Para conectar Service directamente a un servidor privado de Ollama, vLLM, Langfuse o MCP, o a un webhook, configura `providers.private_network_access` como `allow_local`. El valor predeterminado es `deny`; la variable de entorno es `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`.

De forma predeterminada, Service requiere HTTPS para las conexiones a proveedores, servidores MCP y webhooks. Si necesitas usar HTTP, autoriza explícitamente los orígenes internos de confianza:

```toml
[providers]
private_network_access = "allow_local"
http_origins = ["http://host.docker.internal:11434"]
```

Las direcciones conocidas de metadatos de nube siguen bloqueadas en conexiones directas. Los proxies, las cargas de Envd y los entornos aislados del navegador aplican sus propias políticas de red. Consulta las [opciones de red por ejecución](execution-options.md#private-network-access).

Puedes pasar una lista de destinos permitidos por ejecución mediante `options.configuration.allowed_hosts`. Consulta las [reglas de hosts](../a13n-harness/context.md#host-rules-and-regular-expressions).

### Proxies de tráfico saliente

Define `http_proxy`, `https_proxy` y `no_proxy` en cada proceso o contenedor de Service para gestionar el tráfico saliente de modelos, servidores MCP, conectores, web y webhooks. La verificación TLS sigue habilitada salvo que definas `A13N_OUTBOUND_TLS_VERIFY=false` de forma explícita para depurar en local. Consulta la [verificación TLS de solicitudes salientes](../a13n-harness/models.md#outbound-tls-verification).

## Ejecución

Cada `worker` ejecuta hasta `worker.slots` intentos en paralelo (`128` de forma predeterminada; entre `1` y `1024`). Ajusta juntos los límites relacionados en `service.toml`:

- **Intentos y asignaciones temporales de un worker:** `worker.max_attempts`, `lease_seconds`, `authority_seconds`.
- **Delegación y bandeja de entrada:** `worker.child_depth`, `child_count`, `control.inbox_count`, `inbox_bytes`.
- **Ejecuciones de herramientas retenidas y apagado ordenado:** `tool_executions.max_active` (valor predeterminado `64`), `shutdown_grace_seconds` (`300`) y `finalization_seconds` (`10`).
- **Llamadas en tiempo real:** configura los cupos dedicados por worker y los límites de admisión por espacio de trabajo en `[worker]` (consulta [Capacidad de llamadas en tiempo real](monitoring.md#realtime-capacity-and-health)). Indica los servidores STUN o TURN que usarán los clientes WebRTC en `control.realtime_ice_servers`. De forma predeterminada, la lista está vacía. Consulta la [referencia de configuración](configuration-reference.md#control).
- **Plugins:** indica las fábricas instaladas de plugins de Harness que quieres permitir en `plugins.keys`.

### Reintentos del modelo

Service reintenta las llamadas al modelo tras determinadas interrupciones, como una sobrecarga temporal del proveedor, dentro del intento de ejecución vigente en el worker. La misma configuración se aplica a agentes principales y subagentes. De forma predeterminada, se permiten ocho intentos consecutivos: el inicial y hasta siete reintentos. La primera espera dura de 1 a 2 segundos. Si se necesitan los siete reintentos, la espera total es de 91 a 182 segundos, sin contar el tiempo de las solicitudes al modelo.

Ajusta el número de intentos y la espera en `service.toml`:

```toml
[worker]
model_recovery_max_attempts = 8
model_recovery_backoff_initial_seconds = 2.0
model_recovery_backoff_max_seconds = 60.0
```

Para sustituir un campo, usa su variable de entorno, por ejemplo `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS=10`. Si quieres reintentar sin esperar, fija en `0` cualquiera de los dos tiempos de espera. Para hacer un solo intento, fija `model_recovery_max_attempts` en `1`. Si ambos tiempos de espera son positivos, el inicial debe ser menor o igual que el máximo. Consulta los intervalos válidos en la [referencia de configuración](configuration-reference.md#worker).

## Registros, métricas y trazas

Configura `telemetry.log_level`, `log_format` (`json`), la rotación opcional de `log_file` y un puerto `telemetry.metrics_port` separado para que Prometheus consulte las métricas. Consulta [Monitoreo](monitoring.md#metrics).

| `telemetry.trace_backend` | Configuración necesaria                                   |
| ------------------------- | --------------------------------------------------------- |
| `none`                    | Valor predeterminado (trazas deshabilitadas)              |
| `langfuse` (Bearer)       | `trace_url`, `langfuse_project_id`, `langfuse_secret_key` |
| `langfuse` (HTTP Basic)   | `trace_url`, `langfuse_public_key`, `langfuse_secret_key` |
| `logfire`                 | `trace_url`, `logfire_write_token`, `logfire_read_token`  |

Elige un solo método de autenticación para Langfuse. Service usa las mismas credenciales para exportar y consultar trazas.

Si quieres identificar el entorno de despliegue (`deployment.environment.name`) y la versión publicada (`langfuse.release`) en las trazas, configura `telemetry.trace_environment` y `telemetry.trace_release`, respectivamente. Cada valor admite hasta 256 caracteres y debe incluir al menos un carácter que no sea un espacio en blanco.

Usa `telemetry.trace_content` (`none`, `standard` o `full`) para controlar la exportación de prompts y datos de herramientas.

La exportación de trazas usa gzip y limita cada solicitud OTLP/HTTP a 16 MiB de datos protobuf sin comprimir. Si tu backend o proxy necesita un límite menor, indica el número de bytes en `A13N_OTLP_TRACES_MAX_REQUEST_BYTES`. Las variables estándar `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` y `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` cambian la compresión y el tiempo de espera por solicitud, respectivamente. Si no están definidas, se usan las variables generales correspondientes `OTEL_EXPORTER_OTLP_*`.

## Monitoreo de entornos

`monitoring.enabled` tiene el valor predeterminado `true`. Configura los recolectores que consultarán las métricas en `monitoring.collectors.vmagent` o `.alloy` (consulta la [configuración inicial de un recolector](environment-collectors.md#bootstrap-an-optional-collector)). Puedes publicar una configuración predefinida en los espacios de trabajo que elijas:

```toml
[monitoring.deployment_preset]
name = "Deployment metrics"
collector = "vmagent"
query_endpoint = "https://metrics.example.com"
workspace_ids = ["ws_example"]
```

## Entornos de Kubernetes

Habilita los Pods de sandbox de Kubernetes mediante Helm (`kubernetesEnvironments.enabled: true`, `namespace: agent-sandboxes`, `allowPlaintextEnvd: true` en una red privada de confianza) o declara perfiles de clúster idénticos en `control` y `worker`:

```toml title="service.toml"
[environments.kubernetes_clusters.in-cluster]
authentication = "in_cluster"
namespaces = ["agent-sandboxes"]
ownership_id = "production-service"
sandbox_service_account = "agent-sandbox"
allow_plaintext_envd = true
```

Para conectarte desde fuera de Kubernetes a clústeres locales de `kind`, usa `authentication = "kubeconfig"` con `kubeconfig`, `context` y `allow_port_forward = true` (requiere `kubectl`). Después, crea el proveedor y la plantilla del espacio de trabajo como se indica en [Sandboxes de Kubernetes](environments.md#kubernetes-sandboxes).

## Navegadores en Kubernetes

Habilita los Pods gestionados de Chromium en Helm (`kubernetesBrowsers.enabled: true`, `namespace: agent-browsers` en Kubernetes 1.32 o posterior, con NetworkPolicy y soporte de PVC). Luego configura el proveedor en Console. Consulta la [guía de navegadores](browsers.md#kubernetes).

## Guías relacionadas

- [Configura el aprovisionamiento del espacio de trabajo](workspace-provisioning.md)
- Despliegues con [Docker Compose](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/docker/compose) o con el [chart de Helm](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/kubernetes)
