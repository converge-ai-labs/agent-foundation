---
title: Agentes, hilos y ejecuciones
description: 'Usa la API de ejecución de Service: fija revisiones de agentes, envía mensajes idempotentes a la bandeja de entrada, resuelve solicitudes de aprobación en bloque y dirige ejecuciones activas.'
---

Todos los endpoints de ejecución están bajo `/api/v1` y usan una [clave de API del espacio de trabajo](http.md#authentication) (`read` para consultar, `run` para ejecutar, dirigir o detener y `write` para editar agentes). Si buscas un script de shell listo para copiar y pegar, empieza por [Conectar una aplicación](connect-application.md#direct-http-integration).

- **Revisión del agente:** Configuración inmutable y versionada (`ap_...` y número de revisión).
- **Sesión e hilo:** Un hilo conserva el historial de una conversación. Una sesión agrupa hilos relacionados (ramas e hilos secundarios asíncronos).
- **Ejecución:** Un avance aceptado en el procesamiento de la bandeja de entrada de un hilo.

## Agentes

Crea un agente en Console (**Agents → Create manually**) o mediante `POST /api/v1/agents` con la clave de un modelo guardado que puedes obtener con `GET /api/v1/models`:

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

Al editar un agente (`POST /api/v1/agents/{agent_id}/revisions` con `{config, note?, make_default?}` e `If-Match`), publicas una nueva revisión numerada. Las ejecuciones sin una revisión fijada usan la revisión predeterminada vigente y las activas conservan la revisión con la que se iniciaron. Valida los borradores con `POST /api/v1/agents/validate`.

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [Configurar un agente](agent-configuration.md)

## Inicia una conversación

Llama a `POST /api/v1/threads` con un encabezado `Idempotency-Key` único para crear un hilo (y una sesión si omites `session_id`) junto con la primera entrada de su bandeja. Guarda `{thread.id, thread.session_id, entry.id}` de la confirmación y usa `entry.assigned_run_id` para seguir la ejecución ([consulta o recibe los resultados en streaming](stream-and-read-results.md#results)).

Busca conversaciones anteriores en `/sessions`, `/threads` y `/runs` con `?text_query=...`.

## Inicia una conversación en tiempo real desde una aplicación

Usa la [API en tiempo real (alfa)](realtime.md) en una réplica `control` o `all`. Selecciona un modelo principal en tiempo real, solicita un ticket de un solo uso desde el backend de tu aplicación y pásalo al cliente para que se conecte. Después de `ready`, el cliente puede enviar texto, audio o imágenes mediante el transporte y los tipos de entrada que admite el modelo seleccionado. Una nueva llamada puede retomar el historial guardado en el mismo hilo inactivo.

## Envía un mensaje

Envía mensajes de seguimiento a `POST /api/v1/threads/{thread_id}/inbox` con `agent_id`, `input`, `delivery` (opcional) y un nuevo `Idempotency-Key`:

- **`delivery: "steer"` (predeterminado):** Incorpora el mensaje a una ejecución activa compatible. Si el agente, la revisión o las opciones no son compatibles, devuelve HTTP 409 con `reason: "steer_incompatible"`. Usa `next_run` para iniciar una ejecución aparte. En un hilo inactivo, un mensaje con `steer` puede iniciar una ejecución.
- **`delivery: "next_run"`:** Deja el mensaje en la bandeja de entrada para iniciar una ejecución aparte una vez que termine la actual.

En una entrada pendiente, `blocked_by_run_id` identifica la ejecución que está en espera o que ha pausado el hilo. Gestiona las entradas en cola con estado `pending` mediante `PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` y `PUT .../inbox/order`, con el encabezado `If-Match` del hilo. Usa `options` para indicar cambios de configuración o límites de solicitudes para una sola ejecución:

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

Consulta [Opciones avanzadas de ejecución](execution-options.md) para importar el historial y configurar los encabezados del solicitante y la política de ejecución.

### Archivos adjuntos

Incluye de 1 a 32 partes (`text`, un [recurso `asset` del espacio de trabajo](files-and-webhooks.md#assets) que hayas subido, una URL HTTP(S) o JSON):

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

Service envía contenido multimedia de forma nativa si el modelo declara que lo admite, incorpora texto de hasta 64 KiB directamente en el mensaje o escribe archivos en `/workspace/.a13n/attachments/` si hay un entorno `workspace` montado.

## Esperas, aprobaciones y preguntas

Cuando una ejecución necesita aprobación humana (`pending.approvals`) o una respuesta a una herramienta del cliente o a `ask_user_question` (`pending.calls`), se sella con el estado `waiting`.

```mermaid
sequenceDiagram
    participant App as Tu aplicación
    participant Service
    App->>Service: POST /threads o /inbox
    Service-->>App: Ejecución 1 en waiting (pending.approvals y pending.calls)
    App->>Service: POST /runs/{run_1}/resume (lote completo)
    Service-->>App: Salida de la ejecución siguiente (2)
```

### Reanuda una ejecución en espera

Envía **tanto** `approvals` como `calls`, con todos los ID pendientes, a `POST /api/v1/runs/{run_id}/resume` con un nuevo `Idempotency-Key` (y, opcionalmente, un `input` adicional). Service crea una ejecución sucesora y deja la ejecución pausada sellada con el estado `waiting`:

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

Las acciones de aprobación son `{"action": "approve"}` o `{"action": "deny", "reason": "..."}`. Los resultados de las llamadas son `{"status": "returned", "value": ...}` o `{"status": "failed", "message": "..."}`.

<span id="interrupt-fork-and-archive"></span>

## Cancela, crea ramas y archiva

| Objetivo                                                 | Endpoint                                                          |
| -------------------------------------------------------- | ----------------------------------------------------------------- |
| Detener una ejecución activa o en cola                   | `POST /api/v1/runs/{run_id}/cancel`                               |
| Crear un hilo nuevo a partir de una ejecución finalizada | `POST /api/v1/runs/{run_id}/fork` (`fresh_environments` opcional) |
| Cerrar un hilo de forma permanente                       | `POST /api/v1/threads/{thread_id}/archive` (requiere `If-Match`)  |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [Recibir resultados en streaming y consultarlos](stream-and-read-results.md)
- [Inspeccionar ejecuciones y mejorar agentes](inspect-runs.md)
