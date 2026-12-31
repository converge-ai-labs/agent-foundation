---
title: API HTTP
description: Integra scripts y aplicaciones con la API HTTP de la WebUI y el endpoint MCP de administración para crear Hilos, orientar Ejecuciones y gestionar la bandeja de entrada.
---

El servidor de la WebUI expone una API HTTP con JSON, canales WebSocket y un endpoint MCP de administración para automatizar operaciones. Autentícate con la clave de la instancia (`Authorization: Bearer $HUI_API_KEY`) y consulta el esquema completo en `/api/openapi.json` o `/reference/harness-ui-openapi.json`.

## Administrar Proyectos, Hilos y bandeja de entrada mediante MCP

Conecta un cliente MCP Streamable HTTP a `$HUI_URL/api/automation/mcp` con `Authorization: Bearer <instance-key>`:

- **Proyectos e Hilos:** Usa `list_projects`, `get_project` y `create_project` para gestionar Proyectos; `list_threads` y `get_thread(thread_id)` para consultar conversaciones; `create_thread(prompt, project_id?)` para iniciar una y `send_thread_message(thread_id, message)` para iniciar una Ejecución si el Hilo está en espera, u orientar la Ejecución activa. Filtra `list_threads` por Proyecto (`project_id` o `projectless`), Coordinador responsable (`coordinator_thread_id`) o actividad (`active_only`: `true` para activos y `false` para inactivos). Crea un Coordinador con un ID de Proyecto y `coordinator: true`. Para detener una Ejecución, consulta su `receipt_id` activo con `get_thread`, llama a `stop_thread(thread_id, expected_receipt_id)` y confirma el resultado con `get_thread`.
- **Publicar en la bandeja de entrada:** Llama a `post_to_inbox(thread_id, kind, title, message)` con el `thread_id` de un Hilo existente (ordinario, del Coordinador o del Bot), un `kind` (`result`, `needs_human` o `milestone`) y un `message` independiente en Markdown. Obtienes un `item_id` en la [bandeja de entrada](webui.md#read-your-inbox), sin agregar un turno ni iniciar una Ejecución. Requiere `inbox.enabled`; consulta los [endpoints HTTP de la bandeja de entrada](#inbox).

## Crear un Hilo y enviar un mensaje

Guarda este ejemplo como `conversation.sh` (requiere `HUI_URL` y `HUI_API_KEY`):

```bash title="conversation.sh"
#!/usr/bin/env bash
set -euo pipefail
: "${HUI_URL:?Set the listener origin}"
: "${HUI_API_KEY:?Set the instance key}"

api() {
  local path=$1
  shift
  curl --silent --show-error --fail-with-body \
    -H "Authorization: Bearer $HUI_API_KEY" \
    "$HUI_URL$path" "$@"
}

api /api/setup | jq .
api /api/selectors | jq .
thread=$(api /api/threads -H 'Content-Type: application/json' \
  --data '{"title":"API conversation"}')
thread_id=$(jq -er '.thread_id' <<<"$thread")
printf 'Thread: %s\n' "$thread_id"

receipt=$(api "/api/threads/$thread_id/submit" \
  -H 'Content-Type: application/json' \
  --data '{"parts":["Reply with one short greeting. Do not use tools."]}')
receipt_id=$(jq -er '.receipt_id' <<<"$receipt")
printf 'Receipt: %s\n' "$receipt_id"

while true; do
  operation=$(api "/api/operations/$receipt_id")
  status=$(jq -er '.status' <<<"$operation")
  case "$status" in
    preparing|running) sleep 1 ;;
    completed|suspended|failed|cancelled) break ;;
    *) printf 'Unexpected status: %s\n' "$status" >&2; exit 1 ;;
  esac
done

jq '{status, outcome, failure}' <<<"$operation"
api "/api/threads/$thread_id/transcript" | jq .
if [[ "$status" == suspended ]]; then
  api "/api/threads/$thread_id/decisions" | jq .
fi
```

### Asignar un Proyecto a la conversación

Elige un `project_id` de `GET /api/selectors` y pásalo al crear el Hilo:

```json
{"title":"Repository conversation","defaults":{"project_id":"project-main"}}
```

Consulta `GET /api/threads/{thread_id}/configuration` para verificar los directorios de trabajo seleccionados antes de enviar una tarea.

### Cambiar una operación en curso

- **Orientar:** `POST /api/operations/{receipt_id}/steer` con `{"parts":["Focus on the configuration files."]}`.
- **Cancelar:** `POST /api/operations/{receipt_id}/cancel`.
- **Ejecuciones de herramientas:** Consulta la lista con `GET /api/threads/{thread_id}/tool-executions` y cancela con `POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel`.

### Responder a ejecuciones de herramientas externas

Usa la API del propietario para enumerar las ejecuciones externas abiertas: `GET /api/threads/{thread_id}/tool-executions?kind=external&active=true`. Cada entrada externa incluye `external.kind`, `external.awaiting_response` y `external.arguments`.

Envía `POST /api/threads/{thread_id}/tool-executions/{execution_id}/respond` con `{"status":"succeeded","value":{"answers":{"Which option?":"Option label"}}}` para responder a una pregunta, o con `{"status":"failed","error":"Reason"}` para notificar un error. Una respuesta aceptada pone en cola la entrada de la Ejecución activa, espera detrás de una decisión bloqueante o inicia una nueva Ejecución en un Hilo en espera. Repetir la misma respuesta normalizada devuelve `200`. Una respuesta distinta para una ejecución resuelta o descartada devuelve `409`. Los Hilos archivados rechazan las respuestas.

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` descarta de inmediato una ejecución externa abierta sin despertar al Agente. Los invitados por acceso compartido no pueden consultar ni resolver ejecuciones externas.

## Entorno solo para una Ejecución

Cambia el entorno, el modelo o los ajustes de razonamiento para una llamada a `/submit` sin modificar la configuración guardada del Hilo:

```json
{
  "parts": ["Review this project"],
  "environment": {
    "environment_profile_id": "environment-sandbox",
    "local_roots": ["/absolute/path/to/code"],
    "environment_bindings": [],
    "default_environment": "code"
  }
}
```

Usa el alias del directorio en `default_environment`. La ruta `/absolute/path/to/code` genera `code`. Las selecciones guardadas `workspace` y `workspace-N` siguen identificando las carpetas locales por posición.

`/submit` también acepta `model_id`, `thinking`, `fast` y `reasoning_mode` como campos opcionales.

### Cuerpos con entradas ordenadas

`/submit` y `/steer` del Hilo raíz aceptan cadenas e IDs de adjuntos subidos, en el orden de `parts`:

```json
{
  "parts": [
    "Compare ",
    {"attachment_id": "attachment-first"},
    " with ",
    {"attachment_id": "attachment-second"}
  ]
}
```

Sube primero los adjuntos mediante `POST /api/threads/{thread_id}/attachments`.

## Endpoints habituales

### Decisiones, historial y ciclo de vida

| Ruta                                            | Finalidad                                                                            |
| ----------------------------------------------- | ------------------------------------------------------------------------------------ |
| `GET /api/threads/{id}/decisions`               | Enumera preguntas, aprobaciones o herramientas externas pendientes                   |
| `POST /api/threads/{id}/decisions`              | Envía respuestas a decisiones                                                        |
| `GET /api/threads/{id}/inputs` / `/transcript`  | Consulta, con paginación, los turnos del usuario y el historial completo de mensajes |
| `DELETE /api/threads/{id}?expected_version=<v>` | Elimina permanentemente un Hilo raíz en espera                                       |

### Editar recursos reutilizables

Lee y actualiza archivos YAML con `GET/PUT /api/configuration/sources/{path}` (por ejemplo, `devices/build.yaml` o `web_providers/research.yaml`). Gestiona secretos mediante `/api/auth/keys`.

### Cambiar las selecciones guardadas de un Hilo

Usa `PATCH /api/threads/{id}/configuration` o previsualiza y aplica los valores predeterminados de un Proyecto.

### Bot

Gestiona la conversación persistente y el estado del Bot en `/api/bot/*`. Consulta [Bot](bot.md).

### Bandeja de entrada

Lee y resuelve elementos publicados por los agentes mediante `/api/inbox/*`. Consulta [la bandeja de entrada](webui.md#read-your-inbox). `GET /api/inbox` devuelve `unread_count` y `unread_by_group` para todos los elementos abiertos, sin depender de la paginación. Envía `{"group":"needs_you"}` para las preguntas o `{"group":"updates"}` para los resultados e hitos. `POST /api/inbox/mark-read` marca como leído el grupo seleccionado; `POST /api/inbox/mark-done` mueve también todos sus elementos abiertos a completados. Ambos devuelven `204 No Content`, abarcan todas las páginas y dejan los demás grupos intactos.

### Coordinadores, MCP y herramientas del anfitrión

- **MCP y Conectores:** Usa `/api/mcp/*` y `/api/connectors/*` para inspeccionar y cerrar clientes MCP que siguen conectados, responder a [solicitudes de intervención humana de MCP](mcp.md#human-input-from-mcp-servers) y administrar Conectores OAuth.
- **Archivos, Git y terminal del anfitrión:** Cuando está habilitado el acceso al equipo, explora archivos (`GET /api/host/files`), inspecciona diffs de Git (`GET /api/host/git/diff`) y abre terminales (`POST /api/host/terminals`).

## Observación de la memoria

Consulta los archivos de memoria global y de Proyecto, y las ejecuciones de organización automática, en `/api/memory/*`.
