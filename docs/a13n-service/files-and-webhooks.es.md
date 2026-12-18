---
title: Sube y recupera archivos
description: Sube archivos adjuntos a los hilos de Service, descarga recursos del espacio de trabajo que publican los agentes y suscríbete a webhooks firmados del ciclo de vida.
---

Usa los recursos de archivo para adjuntar archivos a una conversación o recuperar los que produce un agente. Para recibir notificaciones del ciclo de vida, consulta la [guía de webhooks](webhooks.md).

## Subidas

Para adjuntar un archivo local, primero sube sus bytes y luego crea un recurso con el ID de subida que devuelve la API. Necesitas una clave de API del espacio de trabajo con permiso `write`. Asigna a `A13N_SERVICE_URL` el origen de Service y a `A13N_API_KEY` esa clave.

1. Elige un archivo local, como `report.pdf`. El límite predeterminado por archivo es de 8 MiB (`objects.upload_bytes`).
2. Elige una clave de idempotencia para esta subida. Reutilízala si reintentas la misma solicitud.
3. Envía los datos como un formulario multiparte con una parte llamada `file`:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

Guarda el `upload_id` de la respuesta para el paso siguiente. La respuesta también indica el nombre del archivo, el tipo de contenido, el tamaño y el valor `digest` de SHA-256. Al subir un archivo, sus bytes quedan preparados en el espacio de trabajo para crear un recurso o un [paquete de Skill](skills.md#add-a-skill).

Una subida nueva devuelve `201`. Un reintento devuelve `200` con la misma subida si coinciden el solicitante, el espacio de trabajo, la clave, los bytes, el nombre del archivo y el tipo de contenido. Cambiar el archivo o sus metadatos conservando esa clave devuelve `409 conflict` con el motivo `idempotency_key_reused`. Las subidas también cuentan para el límite por identidad de `objects.upload_limit` solicitudes cada `objects.upload_window_seconds` segundos.

## Recursos de archivo

Crea un recurso inmutable con nombre a partir del ID de subida. Asigna a `UPLOAD` el `upload_id` que recibiste antes:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

La primera solicitud de creación devuelve `201` y el `id` del recurso. Repetir la solicitud con la misma subida y el mismo nombre devuelve ese recurso con `200`. Cada subida permite crear como máximo un recurso. Si cambias el nombre al repetir la solicitud, se produce un conflicto.

Agrega el ID del recurso al [contenido de un mensaje](agents-and-runs.md#submit-a-message), junto con tu pregunta:

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

Envía el mensaje con una identidad autorizada para ejecutar el agente. La ejecución lee el adjunto con los permisos de quien envió el mensaje y lo proporciona como contenido multimedia, texto o archivo del entorno, según el [tipo de adjunto](agents-and-runs.md#attached-files).

Para recuperar o retirar recursos:

| Tarea                                    | Solicitud                                                 |
| ---------------------------------------- | --------------------------------------------------------- |
| Listar recursos                          | `GET /api/v1/assets`                                      |
| Leer los metadatos y el ETag             | `GET /api/v1/assets/{asset_id}`                           |
| Descargar los bytes como archivo adjunto | `GET /api/v1/assets/{asset_id}/content`                   |
| Retirar un recurso                       | `POST /api/v1/assets/{asset_id}/retire` con su `If-Match` |

Al retirar un recurso, la API devuelve `200` con el recurso retirado y su nuevo `ETag`. El contenido sigue disponible para lectura en el historial, pero el recurso ya no se puede adjuntar a mensajes nuevos.

Para que un agente publique archivos, habilita el conjunto de herramientas `assets` y dale un entorno que contenga el archivo. El agente llama a `publish_asset`. El recurso devuelto registra en `source` la ejecución, el intento y la llamada a la herramienta que lo produjeron. El tamaño de los archivos publicados está sujeto a `objects.max_bytes`.

En Chat de Console, puedes descargar un archivo publicado por un agente desde el adjunto en la conversación, incluso después de volver a abrir la ejecución. Chat marca los archivos retirados y deshabilita su descarga.

## Webhooks

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

Usa `GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}` para consultar una entrega. Agrega `/redeliver` y envía un `POST` para reintentar una entrega fallida que admita reintentos. El código `202` indica que el reintento está en cola. Consulta [Recibe webhooks del ciclo de vida](webhooks.md#delivery-and-retries) para conocer la configuración y el comportamiento de los reintentos.
