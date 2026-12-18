---
title: Programación de tareas
description: Automatiza la ejecución de agentes en segundo plano con expresiones cron, disparos únicos, prevención de solapamientos y un registro de cada activación.
---

Las **programaciones** permiten que Service envíe automáticamente instrucciones o datos estructurados a los agentes en una fecha futura o de forma periódica. Puedes generar resúmenes diarios de ingeniería, auditar registros del sistema durante la noche o enviar informes a clientes. Las tareas programadas se ejecutan de forma independiente, en segundo plano, en tus workers distribuidos.

## Crea y administra una programación

Puedes crear y probar una programación periódica directamente en Console:

1. Abre **Schedules → Create schedule**.
2. Dale un nombre a la programación, por ejemplo, `Daily Morning Standup Report`.
3. Selecciona **Recurring** e ingresa una expresión cron de cinco campos (por ejemplo, `0 9 * * 1-5` para las 09:00 de lunes a viernes) y la zona horaria IANA correspondiente (por ejemplo, `America/New_York` o `Asia/Shanghai`).
4. Selecciona **Preview next times** para comprobar las cinco próximas fechas y horas de ejecución, tanto en la zona horaria local como en UTC.
5. Selecciona el agente de destino, elige si quieres fijar una revisión concreta o usar la que esté definida como predeterminada en cada momento y escribe las instrucciones. Por ejemplo, *«Resume para el equipo los puntos más destacados de los commits de Git y los PR abiertos del día anterior»*.
6. En **Delivery target**, elige **New thread each time** para que cada activación cree un hilo (recomendado para informes independientes) o **Reuses one thread** para que todas usen el mismo (útil para mantener un registro continuo a largo plazo).
7. Guarda la programación. Las programaciones nuevas empiezan en estado `paused`.
8. Selecciona **Run once** para lanzar de inmediato una ejecución de prueba manual. Inspecciona el resultado para verificar las llamadas a herramientas y las respuestas.
9. Selecciona **Enable** para activar la ejecución automática según la expresión cron.

Service **evita los solapamientos** entre tareas de una misma programación. Si, al llegar la siguiente hora programada por cron, una activación anterior tiene trabajo pendiente o sin terminar, Service omite la nueva activación con el motivo `overlap`.

## Programaciones de una sola vez

Para tareas que deben ejecutarse una sola vez en una fecha y hora futuras (por ejemplo, desplegar un cambio de esquema aprobado durante una ventana de mantenimiento programada):

1. Elige **One time** en el cuadro de diálogo de creación.
2. Selecciona la fecha y la hora deseadas.
3. Guarda la programación y habilítala.
4. Cuando llega el momento previsto, Service envía la tarea, marca la programación como `completed` y registra el resultado de la ejecución.

Si el envío falla de forma temporal, se puede volver a intentar dentro del margen de retraso máximo (300 segundos de forma predeterminada). El plazo y el límite de intentos acotan los reintentos; no garantizan que la tarea se ejecute.

## Consulta el resultado

Cada vez que se activa una programación, Service crea un **registro de activación** que permite seguir el ciclo de vida de ese evento:

| Estado de la activación | Significado                                                                        |
| :---------------------- | :--------------------------------------------------------------------------------- |
| `pending`               | La intención de enviar el mensaje se guardó, pero el envío aún no ha terminado     |
| `submitted`             | El mensaje se guardó en la bandeja de entrada y puede estar en cola o en ejecución |
| `completed`             | La ejecución de esta activación terminó; comprueba su resultado                    |
| `failed`                | Se rechazó el envío o se agotaron los intentos                                     |
| `skipped`               | El envío se omitió por solapamiento o porque venció el plazo de retraso máximo     |
| `cancelled`             | Se canceló un envío pendiente tras un cambio en la programación                    |

Selecciona cualquier fila de activación en el historial de la programación para inspeccionar el resultado, revisar los argumentos exactos de las herramientas o seguir la traza completa de ejecución en la vista Debug.

## Fallos de envío

Ante fallos temporales de envío, Service reintenta con esperas exponenciales acotadas y respeta `Retry-After`, sin superar el plazo de la activación ni el máximo de intentos. Las activaciones que vencen pasan a `skipped`; si se agotan los reintentos, pasan a `failed`. Si persisten los problemas de permisos o de destino, Service puede pausar la programación automáticamente. Los datos de entrada no válidos y los errores internos inesperados solo hacen fallar la activación actual; las futuras siguen habilitadas. Consulta `reason` y `last_error` en el historial de activaciones.

Una activación enviada indica que el mensaje llegó a la bandeja de entrada, incluso si quedó en cola detrás de una ejecución activa. Si la ejecución falla, el mensaje no se vuelve a enviar.

## Usa la API HTTP

Puedes crear, actualizar y activar programaciones mediante la API de Service.

Envía `POST /api/v1/schedules` con una clave de idempotencia:

```json title="create_schedule.json"
{
  "name": "Daily Morning Standup Report",
  "schedule": {
    "type": "cron",
    "expression": "0 9 * * 1-5",
    "timezone": "America/New_York"
  },
  "target": {
    "mode": "new_thread",
    "session_id": null
  },
  "invocation": {
    "agent_id": "agent_reporter_123",
    "agent_revision_id": null,
    "payload": {
      "content": [
        {
          "type": "text",
          "text": "Generate the morning engineering summary."
        }
      ]
    }
  }
}
```

La respuesta devuelve el ID de la programación y su ETag actual:

```json
{
  "id": "sched_abc123",
  "name": "Daily Morning Standup Report",
  "state": "paused",
  "created_at": "2026-11-20T10:00:00Z"
}
```

Para lanzar de inmediato una prueba manual mediante la API:

```bash
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/schedules/sched_abc123/dispatch" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "If-Match: $SCHEDULE_ETAG" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{}'
```

Endpoints habituales para administrar programaciones:

| Acción                                         | Solicitud HTTP                                              |
| :--------------------------------------------- | :---------------------------------------------------------- |
| **Consultar los detalles de una programación** | `GET /api/v1/schedules/{id}`                                |
| **Actualizar la configuración**                | `PATCH /api/v1/schedules/{id}` (requiere `If-Match`)        |
| **Habilitar una programación**                 | `POST /api/v1/schedules/{id}/enable`                        |
| **Pausar una programación**                    | `POST /api/v1/schedules/{id}/pause`                         |
| **Archivar una programación**                  | `POST /api/v1/schedules/{id}/archive` (requiere `If-Match`) |
| **Listar las activaciones**                    | `GET /api/v1/schedules/{id}/occurrences`                    |

### Reutiliza un entorno y un navegador entre activaciones

Reutiliza los mismos archivos del espacio de trabajo y la sesión iniciada en el navegador, con un historial de conversación independiente para cada activación. Establece `target.mode` en `new_thread` e incorpora estos campos a `invocation` en la solicitud de creación. Sustituye los ID de ejemplo por los de recursos existentes en el mismo espacio de trabajo. Puedes seleccionar cualquiera de los dos recursos por separado.

```json
{
  "environments": [{"name": "workspace", "environment_id": "env_0123456789abcdef01234567"}],
  "browser_binding": {"browser_id": "browser_0123456789abcdef01234567"}
}
```

Lanza la tarea una vez manualmente y abre la primera ejecución de la activación. Comprueba que `environment_mounts` y `browser_binding` contengan los ID de los recursos que seleccionaste. Service comprueba los ID, el estado y el acceso a los recursos al enviar la activación. Si no se encuentra el ID, se liberó el recurso o se revocó el acceso, consulta el motivo del fallo en la activación.

De forma predeterminada, los hilos comparten el perfil del navegador y el estado de inicio de sesión, pero cada hilo administra sus propias pestañas. Con `target.mode: "thread"`, vincula los recursos al hilo de destino y omite estos dos campos iniciales.

## Observa el estado en directo y consulta el historial

Para seguir el avance de la ejecución en tiempo real a medida que se activan las tareas programadas, conéctate al flujo de la sesión:

```text
GET /api/v1/sessions/{session_id}/stream
```

El flujo SSE difunde las actualizaciones del ciclo de vida de `schedule` y `occurrence`, junto con los fragmentos de tokens en directo. Para automatizar las alertas, configura un [webhook](webhooks.md) suscrito al evento `schedule_occurrence.completed` y envía los informes directamente a Slack, al correo electrónico o a sistemas internos de monitoreo.
