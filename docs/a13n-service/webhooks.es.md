---
title: Recibe webhooks del ciclo de vida
description: Configura endpoints de webhook en un espacio de trabajo de Service, verifica las firmas HMAC-SHA256 del contenido y procesa de forma idempotente los eventos del ciclo de vida de ejecuciones y programaciones.
---

Usa webhooks si tu servidor necesita recibir notificaciones del ciclo de vida sin mantener un flujo abierto. Prepara un receptor accesible que verifique las firmas y registre de forma persistente los eventos para evitar duplicados. Luego, un administrador del espacio de trabajo puede crear una suscripción y comprobar que se entregue una notificación.

## Webhooks

Una suscripción envía los eventos seleccionados del ciclo de vida del espacio de trabajo al endpoint HTTPS de tu aplicación receptora. Necesitas el permiso `admin` en el espacio de trabajo para gestionar suscripciones y examinar entregas. El endpoint debe ajustarse a la [política de solicitudes salientes](configuration.md#outbound-requests) del despliegue tanto al guardarlo como en cada entrega.

Para comprobar que funciona, crea una suscripción, verifica una notificación en tu receptor y busca en Console el registro correspondiente a la entrega. Antes de generar el evento, prepara el receptor para verificar los bytes originales de la solicitud, como se indica más adelante.

### Gestiona las suscripciones en Console

1. Abre **Settings → Webhooks** en el espacio de trabajo y selecciona **Add Webhook**.
2. Ingresa un nombre y la URL del endpoint receptor. Selecciona **Common outcomes** para incluir `run.waiting`, `run.completed`, `run.failed` y `run.cancelled`.
3. Si quieres, limita los eventos a un agente, una sesión o un hilo. Deben cumplirse todas las condiciones que indiques.
4. Selecciona **Create Webhook**. Guarda el secreto de firma en tu receptor antes de cerrar el cuadro de diálogo; se muestra una sola vez.
5. Envía un mensaje a un agente que cumpla las condiciones y espera a que la ejecución llegue a uno de los estados seleccionados.
6. Abre **Deliveries** en el webhook, actualiza la lista y examina el estado y el contenido de la entrega. Comprueba en tu receptor que se verificó y aceptó el mismo `webhook-id`.

Usa **Configuration → Edit** para cambiar el endpoint, los eventos, las condiciones o el secreto de firma. Deja vacío el campo del secreto para conservar su valor actual. También puedes habilitar, deshabilitar o eliminar la suscripción. Los cambios afectan a las notificaciones futuras. Las entregas en cola conservan la URL, el contenido y el secreto que tenían al guardarse. Al eliminar una suscripción se descartan sus entregas pendientes. Las solicitudes ya enviadas aún pueden llegar al receptor. Si otro administrador edita primero la suscripción, carga la versión actual y revisa tus cambios, que se conservan, antes de guardarlos.

### Crea una suscripción con la API

Asigna a `AGENT` el ID de un agente existente y a `WEBHOOK_URL` la URL HTTPS de tu receptor. Usa una clave de administrador para esta solicitud:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/subscriptions" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Run outcomes\", \"url\": \"$WEBHOOK_URL\", \
       \"kinds\": [\"run.completed\", \"run.failed\", \"run.waiting\"], \
       \"filter\": {\"agent_id\": \"$AGENT\"}}"
```

Guarda el ID de la suscripción y el secreto de firma devueltos. Si omites `signing_secret`, Service genera el secreto a partir de 32 bytes aleatorios. Si proporcionas el secreto, usa `whsec_` seguido de entre 24 y 64 bytes codificados en base64 estándar. Cualquier otro formato devuelve `invalid_argument`. El secreto solo se devuelve al crear la suscripción.

Elige en `kinds` los tipos de eventos que necesita tu aplicación:

| Familia de eventos | Tipos                                                                                                                                                          |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Ejecución          | `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`                                                                   |
| Intento            | `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed`, `run_attempt.cancelled`                     |
| Programación       | `schedule.enabled`, `schedule.paused`, `schedule.completed`, `schedule.archived`                                                                               |
| Ocurrencia         | `schedule_occurrence.submitted`, `schedule_occurrence.skipped`, `schedule_occurrence.failed`, `schedule_occurrence.cancelled`, `schedule_occurrence.completed` |

`filter` admite `agent_id`, `session_id`, `thread_id` y `schedule_id`. Cada identificador indicado debe estar presente en el evento y coincidir. Un filtro de programación también incluye las ejecuciones y los intentos originados por esa programación. Un evento exclusivo de una programación no puede coincidir con un filtro de hilo.

En las programaciones, distingue [la programación de la finalización de una ejecución](schedules.md#read-the-result). Crear una programación en pausa no emite ningún evento. Si la creas habilitada, se emite `schedule.enabled`. Reintentar un comando de programación sin cambios no duplica la notificación de transición. Los eventos históricos no se vuelven a enviar ni se entregan de forma retroactiva.

`PATCH /api/v1/subscriptions/{id}` cambia el nombre, la URL, los tipos de evento, el filtro, `enabled` o `signing_secret`. `DELETE` elimina la suscripción. Ambos requieren el valor vigente de `If-Match`. Cada espacio de trabajo admite hasta `control.subscriptions` suscripciones (32 por defecto).

### Alertas de presupuesto

En **Settings → Webhooks**, agrega **Budget warning** (`budget.warning`), **Budget exceeded** (`budget.exceeded`) o ambos a los eventos seleccionados. Si una sola actualización de la contabilización del uso supera ambos umbrales de una vez, Service solo envía el evento que indica que se superó el presupuesto. El contenido del evento identifica el presupuesto y el intervalo de reinicio, e incluye el importe contabilizado y el número de solicitudes sin precio. Deja vacío el filtro de agente para incluir alertas del espacio de trabajo y de las cuentas de servicio. Consulta [Presupuestos recurrentes](monitoring.md#set-a-recurring-budget) para configurarlos.

### Contenido y firma

Cada notificación se envía como un `POST` con JSON. Un evento de ejecución tiene esta estructura; los ID siguientes son de ejemplo:

```json
{
  "id": "obx_...",
  "type": "run.completed",
  "occurred_at": "2026-09-24T08:00:00+00:00",
  "workspace_id": "ws_...",
  "run": {"id": "run_...", "session_id": "sess_...", "thread_id": "thread_...", "agent_id": "ap_...",
          "agent_revision_id": "apr_...", "status": "completed", "trigger": "input", "wait_reason": null,
          "failure": null, "schedule_origin": null},
  "attempt": null
}
```

Usa el evento para identificar la transición. Para obtener el estado, las opciones con las que se aceptó la ejecución o su resultado, consulta la ejecución mediante la API con permiso de lectura en el espacio de trabajo. Los eventos de intento incluyen `id`, `number`, `status`, `start_reason`, `yield_reason` y `failure` en `attempt`. Al reintentar un intento fallido, la misma ejecución vuelve a `accepted` y genera una nueva entrega `run.accepted` que incluye su propio ID y el intento fallido. No trates estas transiciones distintas como duplicados solo porque comparten el ID de ejecución y el tipo de evento.

Una ejecución que pasa a estar en espera queda sellada y conserva ese estado en el historial. Al reanudarla, se crea una ejecución sucesora con un ID nuevo. Consulta el hilo actual y su ejecución más reciente antes de actuar sobre una notificación de espera.

Los eventos de programación usan `schedule` en lugar de `run` y `attempt`, e incluyen `id`, `session_id`, `agent_id`, `name`, `state`, `pause_reason` y `version`. Los eventos de ocurrencia usan `occurrence`, un registro compacto del historial que incluye identificadores, el estado y su motivo y campos de finalización, sin la instantánea de entrada. La información de finalización incluye `execution_outcome`, `completion_run_id` y `completed_at`. Todas las familias comparten `id`, `type`, `occurred_at` y `workspace_id`. Las ejecuciones programadas incluyen `run.schedule_origin: {schedule_id, occurrence_id}`.

Verifica las notificaciones con una biblioteca de [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks). Pasa al verificador el cuerpo original exacto y estos encabezados de la solicitud:

| Encabezado          | Significado                                                                                                                                        |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `webhook-id`        | ID de la entrega, que coincide con `id` en el contenido. Úsalo para evitar procesar duplicados.                                                    |
| `webhook-timestamp` | Hora de la firma en segundos Unix.                                                                                                                 |
| `webhook-signature` | `v1,` seguido del HMAC-SHA256 de `{webhook-id}.{webhook-timestamp}.{body}` en base64. El cálculo usa como clave el secreto decodificado de base64. |

Si tu receptor usa Python y tiene instalado el paquete `standardwebhooks`, puedes verificar las notificaciones con esta función:

```python
from standardwebhooks import Webhook


def verify_event(secret: str, headers: dict[str, str], body: bytes) -> dict:
    return Webhook(secret).verify(body, headers)
```

Llama a la función antes de procesar el evento. En tu framework HTTP, convierte `WebhookVerificationError` en una respuesta `4xx`. Tras verificar la firma, usa `webhook-id` para descartar duplicados, guarda de forma persistente el evento aceptado para procesarlo y devuelve `2xx`. Usa el cuerpo original sin volver a serializarlo antes de verificar la firma. Mantén sincronizado el reloj del receptor: el verificador rechaza marcas de tiempo que difieran en más de cinco minutos.

### Entrega y reintentos

Service guarda de forma persistente las entregas que coinciden con la suscripción junto con la transición y reintenta los fallos hasta un límite de intentos. Las entregas pueden llegar fuera de orden o repetirse. Una entrega puede pasar a `dead` sin llegar al receptor. Cualquier `2xx` dentro del plazo `control.webhook_timeout` (10 segundos por defecto) confirma que la entrega se completó. Service no sigue redirecciones. El plazo puede vencer después de que el receptor haya aceptado el evento, así que aplica a los reintentos el mismo mecanismo para evitar duplicados.

Las solicitudes fallidas se reintentan con esperas exponenciales de hasta 2, 4, 8, … segundos, con una variación aleatoria del 20 % y un máximo de una hora. El límite de intentos lo fija `outbox.by_kind.webhook.max_attempts` o, si no está configurado, `outbox.defaults.max_attempts` (12 por defecto). Cuando se agotan los intentos, la entrega pasa a `dead`.

Consulta `GET /api/v1/subscriptions/{subscription_id}/deliveries` o **Deliveries** en Console. Los registros se muestran del más reciente al más antiguo e incluyen el estado (`pending`, `delivered`, `dead`), los intentos, el último error y el contenido. Agrega `/{delivery_id}` a la ruta de listado para consultar una entrega concreta.

Corrige el problema en el receptor y selecciona **Retry delivery** o llama a `POST /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}/redeliver` para reintentar una entrega en estado `dead` que lo admita. La respuesta `202` confirma que el reintento está en cola, con un nuevo límite de intentos y el ID, la URL, el contenido y el secreto originales. Vuelve a consultar la entrega para ver el resultado.

De forma predeterminada, los registros de entrega se conservan un día después de completarse correctamente o catorce días desde que pasan a `dead`. La política de la cola de salida de webhooks controla estos plazos.

Si vas a actualizar un despliegue existente, consulta [Firmas de webhook](upgrade-notes.md#webhook-signatures).
