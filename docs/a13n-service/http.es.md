---
title: Convenciones de HTTP
description: Encabezados de autenticación, selección del espacio de trabajo, reintentos con Idempotency-Key, actualizaciones condicionales con ETag, paginación por cursor y errores estructurados en la API HTTP de Service.
---

Todas las rutas de la API JSON de Service están bajo `/api/v1`. El esquema OpenAPI está en `/api/v1/openapi.json` y el explorador interactivo en `/api/v1/docs`. La API rechaza los cuerpos con campos desconocidos, usa marcas de tiempo en formato RFC 3339 e identifica el tipo de recurso mediante prefijos en el ID (`ws_`, `ap_`, `sk_`, `sess_`, `thread_`, `run_`). Los modelos se identifican con su `key`.

## Autenticación

Configura `A13N_SERVICE_URL` con la URL base del despliegue (por ejemplo, `https://service.example.com`) y `A13N_API_KEY` con una [clave de API](identity.md#api-keys) del espacio de trabajo. Envía la clave como token Bearer:

```sh
curl -i "${A13N_SERVICE_URL%/}/api/v1/agents" -H "Authorization: Bearer $A13N_API_KEY"
```

Los clientes web que usan las cookies de inicio de sesión (`/api/v1/auth/login`) deben incluir `X-CSRF-Token` en las solicitudes con métodos distintos de `GET`, `HEAD` y `OPTIONS`. El encabezado `Origin` debe coincidir con `server.public_url`. Para administrar cuentas, emitir claves y gestionar invitaciones, inicia sesión.

### Espacio de trabajo

- **Clave de API:** selecciona automáticamente el espacio de trabajo al que está vinculada, sin un encabezado adicional.
- **Sesión iniciada:** envía `X-Workspace-ID: ws_...` en las rutas que operan sobre un espacio de trabajo (`/agents`, `/threads`, `/runs`, etc.).

## Control de concurrencia

Usa `If-Match` en las escrituras condicionales para evitar sobrescribir los cambios de otros clientes:

1. Consulta el recurso con `GET` y copia el encabezado de respuesta `ETag`, incluidas las comillas.
2. Envía `If-Match: "<id>:<version>"` en las solicitudes `PATCH`, `PUT` o `DELETE`. Si falta, Service devuelve `428 precondition_required`; si el valor ya no está vigente, devuelve `412 precondition_failed`. En ese caso, vuelve a consultar el recurso antes de reintentar.

```sh
ETAG='"ap_example:1"'
curl -i -X PATCH "${A13N_SERVICE_URL%/}/api/v1/agents/ap_example" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $ETAG" \
  -d '{"description": "Answers billing questions"}'
```

Para editar la bandeja de entrada de un hilo o cambiar sus montajes de entornos o memorias, usa el ETag **del hilo**. El ETag de un modelo usa su clave en lugar del ID.

Las vistas de memoria, de Memory Space y de la política de organización de una memoria independiente devuelven `Cache-Control: no-store`. Usa su `ETag` para cambiar la configuración. El uso de archivos y el progreso del programador pueden cambiar sin que cambie la etiqueta. Vuelve a consultar la vista cuando necesites esos datos.

## Solicitudes idempotentes

Envía una `Idempotency-Key` única (de 1 a 512 caracteres ASCII visibles) en las solicitudes `POST` a `/threads`, `/threads/{id}/inbox`, `/runs/{id}/fork`, `/runs/{id}/resume`, `/schedules`, `/schedules/{id}/dispatch`, `/finding-analyses` y `/uploads`. Si pierdes la respuesta, vuelve a enviar exactamente la misma clave y el mismo cuerpo. Service devuelve `200` al repetir la solicitud, o `409` con `idempotency_key_reused` si usas la clave con un cuerpo distinto.

## Paginación, streaming y errores

- **Paginación por cursor:** indica `limit` (de `1` a `100`; `50` de forma predeterminada) y usa `next_cursor` para pedir la siguiente página con los mismos filtros hasta que `next_cursor` sea `null`.
- **Streaming por SSE:** suscríbete a `GET /api/v1/sessions/{session_id}/stream` ([sigue el flujo de una sesión](stream-and-read-results.md#follow-a-session-stream)) o [lee resultados grandes de la API](reading-api.md) en fragmentos de tamaño limitado.
- **Errores:** usa `error.code` para decidir cómo actuar (`invalid_argument` 400, `unauthenticated` 401, `forbidden` 403, `not_found` 404, `already_exists` / `conflict` 409, `precondition_failed` 412, `payload_too_large` 413, `disabled` 422, `precondition_required` 428, `rate_limited` 429 con `Retry-After`, `internal` 500, `unavailable` 503). Conserva `X-Request-Id` (`error.request_id`) para diagnosticar problemas.
