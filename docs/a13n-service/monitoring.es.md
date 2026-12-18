---
title: Monitorea y diagnostica problemas en Service
description: Exporta métricas de Prometheus y trazas de OpenTelemetry, relaciona las solicitudes HTTP con las ejecuciones de los workers y consulta el uso y el gasto de un espacio de trabajo.
---

| Pregunta                                           | Dónde buscar                                                                |
| -------------------------------------------------- | --------------------------------------------------------------------------- |
| ¿Por qué falló una solicitud HTTP o una ejecución? | [Diagnostica una solicitud o una ejecución](#troubleshoot-a-request-or-run) |
| ¿Se acumula trabajo en los workers o las colas?    | [Métricas de Prometheus](#metrics)                                          |
| ¿Qué pasó durante un intento de ejecución?         | [Trazas](inspect-runs.md#traces) del intento                                |
| ¿Cuántos tokens o dólares se gastaron?             | [Uso del espacio de trabajo](#usage)                                        |
| ¿Le falta CPU, RAM o disco a un sandbox?           | [Monitoreo de entornos](environment-monitoring.md)                          |

## Diagnostica una solicitud o una ejecución

1. Copia `X-Request-Id` (`error.request_id`) de la respuesta y busca `request_id` en los registros de `control` (`Request finished`, `Run accepted`).
2. Sigue `run_id` en los registros de `control` y `worker` (`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`) y consulta `GET /api/v1/runs/{run_id}`.
3. Si configuraste la [exportación de trazas](configuration.md#logs-metrics-and-traces), consulta `GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace`.
4. Si un webhook o correo se retrasa, busca `Outbox` (`outbox_id`, `kind`) en los registros y comprueba la [capacidad de la bandeja de salida](operations.md#outbox-retention-and-capacity).

En `service.toml`, configura registros JSON en la salida estándar (opción predeterminada) o la rotación de archivos de registro (`telemetry.log_file`, `log_file_max_mb`, `log_file_backups`).

En el backend de trazas, `a13n.observation.metadata.agent_id` identifica al agente de la ejecución de Service, y `a13n.observation.metadata.agent_revision_id` identifica la revisión publicada con la que se admitió la ejecución. Los spans hijos que forman parte de la misma ejecución conservan el ID de su agente. Las ejecuciones hijas admitidas por separado llevan el de su propio agente. Las ejecuciones que usan una instantánea dinámica conservan el ID del agente de origen y omiten el campo de revisión publicada. Las trazas ya guardadas pueden no incluir estos atributos; sus rutas de consulta siguen disponibles.

## Métricas

Habilita un endpoint privado de Prometheus en un puerto distinto de `server.port` y recopila métricas de **todas las réplicas `control` y `worker`**. En [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring) encontrarás tableros de Grafana y alertas:

```toml
[telemetry]
metrics_port = 9464
```

| Señal                                                      | Métricas clave de Prometheus                                                                                         |
| ---------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| Latencia y errores HTTP                                    | `http_server_request_duration_seconds` (`a13n_request_kind="api"`)                                                   |
| Volumen de ejecuciones                                     | `a13n_runs_accepted_total`, `a13n_runs_sealed_total`                                                                 |
| Saturación de workers                                      | `a13n_worker_slots` (`free`/`busy`), `a13n_attempt_queue_wait_seconds`, `a13n_attempt_duration_seconds`              |
| Trabajo pendiente en cola                                  | `a13n_backlog_size`, `a13n_backlog_oldest_age_seconds` (antigüedad de la medición en `a13n_backlog_updated_seconds`) |
| Bandeja de salida y revisiones periódicas en segundo plano | `a13n_outbox_deliveries_total`, `a13n_outbox_backlog_alert`, `a13n_outbox_dead`, `a13n_sweep_passes_total`           |

Los plugins de aplicación instalados también pueden [publicar métricas personalizadas de OpenTelemetry](app-plugins.md#report-custom-metrics) en ese mismo endpoint.

### Capacidad y estado de las llamadas en tiempo real

Configura `worker.realtime_slots` para cada réplica `worker` (8 de forma predeterminada). Este grupo de cupos es independiente del reservado a las ejecuciones por lotes. Deja suficientes cupos libres para iniciar las llamadas previstas durante las actualizaciones graduales. La sección `[worker]` también define los límites de admisión por espacio de trabajo:

| Límite                    | Valor predeterminado | Qué cuenta                                                                                 |
| ------------------------- | -------------------: | ------------------------------------------------------------------------------------------ |
| `realtime_call_limit`     |                   32 | Llamadas en tiempo real admitidas o activas por WebSocket o WebRTC                         |
| `realtime_pcm_limit`      |                    8 | Llamadas WebSocket admitidas o activas que pueden transmitir audio PCM a través de Service |
| `realtime_accepted_limit` |                   16 | Ejecuciones en tiempo real admitidas que esperan un worker                                 |
| `realtime_ticket_limit`   |                  128 | Tickets de conexión pendientes y vigentes                                                  |

Reserva en Redis un grupo independiente para los clientes de tiempo real, con hasta 128 conexiones por proceso de Service. Incluye dos suscripciones compartidas de Pub/Sub una vez iniciada la función de tiempo real. Si se agotan las conexiones, las operaciones esperan hasta `redis.timeout` para obtener una. Incluye en el cálculo los clientes habituales de Redis y todas las réplicas. Cada llamada usa hasta dos Redis Streams de control con 512 entradas por flujo. Calcula la memoria con el máximo de llamadas simultáneas, el tamaño habitual y máximo de los mensajes de control y las llamadas cerradas en los últimos 40 segundos cuyos Streams todavía no han caducado. El audio PCM pasa por Pub/Sub y usa búferes de tamaño limitado en cada proceso; el audio WebRTC va directamente al proveedor. Haz una prueba de carga con la concurrencia esperada para comprobar tanto el número de conexiones como la memoria de Redis.

| Métrica de Prometheus                       | Uso                                                                                                                                                                |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `a13n_worker_realtime_slots`                | Cupos de tiempo real libres y ocupados (`state`); suma los valores de todos los workers                                                                            |
| `a13n_realtime_connections_active`          | Conexiones WebSocket de señalización abiertas por `transport`, incluidas las de WebRTC                                                                             |
| `a13n_realtime_handshakes_duration_seconds` | Latencia desde la admisión hasta `ready` y resultados de la negociación (`transport`, `result`); usa `_count` para calcular la frecuencia de fallos y vencimientos |
| `a13n_realtime_calls_ended_total`           | Cierres de conexiones de señalización por `transport` y `reason`                                                                                                   |
| `a13n_realtime_pcm_discontinuities_total`   | Interrupciones del audio PCM detectadas por `direction` (`ingress` o `egress`)                                                                                     |
| `a13n_realtime_control_overflows_total`     | Saltos en la secuencia de mensajes de control y desbordamientos de cola por `side` (`control` o `worker`)                                                          |
| `a13n_realtime_orphan_hangups_total`        | Intentos de cerrar llamadas WebRTC huérfanas por `result`                                                                                                          |

Empieza con el tablero de operaciones y las alertas opcionales de tiempo real en los ajustes predefinidos de capacidad y ejecución. Si aumentan los fallos de negociación, compara los cupos libres, los tiempos de espera agotados y los desbordamientos de control antes de ampliar la capacidad. Monitorea `abandoned` por separado: incluye los clientes que cierran la conexión al agotar su propio plazo de inicio. Si los intentos de cerrar llamadas huérfanas fallan de forma persistente, comprueba la conexión con el proveedor y las credenciales de limpieza.

## Uso

En Console, abre **Insights → Usage** para consultar los totales de tokens, las tasas de uso de la caché y el gasto en USD. Los administradores del espacio de trabajo pueden filtrar por miembro. También puedes consultar la API con un intervalo semiabierto `[start, end)` en formato RFC 3339 (hasta 366 días):

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

Consulta los desgloses paginados en `/api/v1/usage/agents`, `/api/v1/usage/models` y `/api/v1/usage/members` (este último requiere `admin`). Para los resúmenes por ejecución, hilo o sesión, usa `GET /api/v1/usage` ([Inspecciona las ejecuciones](inspect-runs.md#usage)).

### Configura un presupuesto recurrente

En **Insights → Usage → Budgets**, un administrador del espacio de trabajo puede seleccionar **New budget**, elegir un espacio de trabajo, un agente o una cuenta de servicio y fijar un límite en USD o en tokens. Elige un ciclo diario o mensual, la zona horaria y la hora de reinicio. Para los ciclos mensuales, el reinicio puede programarse del día 1 al 28.

Selecciona **Notify only** para seguir admitiendo trabajo al alcanzar el límite, o **Block and notify** para bloquear nuevas ejecuciones cuando el total registrado alcance ese valor. El umbral de aviso anticipado es opcional. Configura [webhooks de presupuesto](webhooks.md#budget-alerts) para enviar avisos a un endpoint externo. Un presupuesto en USD solo contabiliza los costos conocidos de los modelos. Las solicitudes sin precio siguen siendo admisibles y aparecen por separado en la vista del presupuesto.

El presupuesto muestra cuándo se reiniciará automáticamente en tu zona horaria. Para desbloquear el trabajo de inmediato, aumenta el límite o selecciona **Reset current period**. Un reinicio manual vuelve a poner el contador en cero y conserva el historial de uso y la fecha del próximo reinicio. Si se admite trabajo en paralelo, el contador puede superar el límite. El progreso que se muestra indica el consumo real.

La API HTTP ofrece acceso a los presupuestos en `/api/v1/budgets`. Lee el `ETag` del presupuesto antes de enviar una modificación, una eliminación o un reinicio con `If-Match`. Los administradores del espacio de trabajo pueden consultar los presupuestos de cuentas de servicio y gestionar todos los tipos de presupuesto.

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
