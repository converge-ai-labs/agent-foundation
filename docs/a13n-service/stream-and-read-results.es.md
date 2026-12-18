---
title: Sigue el progreso y lee los resultados
sidebarTitle: Streaming y resultados
description: Suscríbete a los flujos SSE de Service para seguir sesiones e hilos en directo, relaciona las entradas con sus ejecuciones y reconstruye el estado de la conversación al reconectarte.
---

Después de [enviar trabajo desde tu aplicación](connect-application.md), guarda los ID de la sesión, del hilo y de la entrada en la bandeja que devuelve Service. Lee la salida guardada de la ejecución para obtener el resultado final. Si tu interfaz necesita mostrar el progreso, suscríbete al flujo de la sesión. La ejecución sigue en marcha aunque el cliente que la observa se desconecte.

## Resultados

Consulta `GET /runs/{run_id}` y decide qué hacer según el valor de `status`:

| Estado                | Qué hacer                                                                            |
| --------------------- | ------------------------------------------------------------------------------------ |
| `accepted`, `running` | Sigue observando esta ejecución.                                                     |
| `completed`           | Lee `output`, que contiene texto o datos JSON según `output_spec`.                   |
| `waiting`             | Lee `pending` y envía la respuesta completa para reanudar la ejecución.              |
| `failed`              | Revisa `failure.code` y `failure.message`.                                           |
| `cancelled`           | Revisa el historial guardado antes de decidir si quieres continuar o crear una rama. |

Para los mensajes enviados, comprueba qué ejecución consumió la entrada de la bandeja (`assigned_run_id` y estado `consumed`). Una entrada asignada puede volver a `pending` si no se incorporó a la ejecución, y el mismo hilo puede tener ejecuciones posteriores.

Usa `/runs/{run_id}/items` para recuperar en orden el historial que se muestra al usuario. La respuesta incluye los elementos recientes y el indicador `complete`. Para consultar páginas anteriores, pasa el ordinal del primer elemento en `before`; para avanzar, usa `after`. Los campos de más de 32 KiB usan `content_refs`: recupera el contenido guardado en `/runs/{run_id}/contents/{content_id}`. Cada campo conserva hasta 16 MiB; `truncated` indica que solo se guardó el comienzo. Las opciones de Console para ver el contenido completo o guardado consultan estas referencias.

Para diagnosticar problemas, `/runs/{run_id}/agent` devuelve la configuración utilizada, `/lineage` devuelve las ejecuciones antecesoras y `/attempts` detalla el intento inicial, la recuperación o el traspaso a otro worker. `/threads/{thread_id}/runs` lista las ejecuciones de más reciente a más antigua. `current_run_id` identifica la ejecución activa y `last_run_id` señala la ejecución terminada a partir de cuyo historial se puede continuar.

## Sigue el flujo de una sesión

Usa `GET /sessions/{session_id}/stream` para mostrar en directo lo que ocurre en toda la sesión. En cada conexión, el flujo SSE parte del estado actual y no usa un cursor de reconexión.

| Evento      | Acción del cliente                                                                                                                                                                    |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread`    | Reemplaza los datos del hilo y de las ejecuciones actual y anterior indicadas.                                                                                                        |
| `items`     | Reemplaza los elementos de la ejecución a partir del ordinal `first` y conserva los elementos definitivos anteriores. Sigue mostrando las actualizaciones a partir de `continuation`. |
| `delta`     | Aplica la salida provisional a la vista de la ejecución.                                                                                                                              |
| `gap`       | Señala que falta parte de la salida y espera el siguiente mensaje `items` para recuperarla.                                                                                           |
| `app_ready` | Habilita las [MCP Apps](mcp-apps.md#mcp-apps-for-embedding-applications) indicadas.                                                                                                   |

Un mensaje `items` con `complete: true` contiene la vista definitiva de la ejecución. Consulta el estado de la ejecución para conocer el resultado. Al reconectarte, descarta las vistas incompletas y reconstruye las ejecuciones activas a partir de la nueva instantánea. Consulta `/runs/{run_id}/items` para recuperar las ejecuciones que terminaron durante la desconexión. Ignora los nombres de eventos desconocidos.

Para volver a conectar, usa una espera progresiva con un componente aleatorio y un máximo de 30 segundos. Respeta `Retry-After` si recibes un `429` o `503`. Ante otros rechazos `4xx` o mensajes inválidos, revisa y corrige la solicitud o los datos antes de reintentar. El flujo entrega actualizaciones provisionales; los elementos guardados conservan el registro duradero de lo que se mostró. Los esquemas de los mensajes se exportan en `proto/a13n-service/session-stream.schema.json`.
