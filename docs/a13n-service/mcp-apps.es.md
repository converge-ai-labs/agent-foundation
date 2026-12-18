---
title: Integra MCP Apps
description: Integra componentes interactivos de MCP Apps de las conversaciones de Service en tu propia aplicación web, con orígenes aislados y autorización de alcance limitado.
---

Usa esta guía si estás desarrollando una aplicación que muestra resultados interactivos de una conexión MCP remota. Necesitas un cliente autenticado de Service, un servidor MCP compatible y un puente aislado para el iframe. Primero [configura y prueba la conexión](tools.md#connections) y luego abre la aplicación guardada sin repetir la llamada original a la herramienta.

## MCP Apps en aplicaciones que las integran

Tu aplicación puede mostrar una MCP App a partir del resultado de una herramienta. Service guarda los argumentos originales, la declaración y el resultado completo, incluido `_meta`. Obtiene el HTML cuando tu aplicación abre la MCP App. Console no muestra MCP Apps.

Para mostrar resultados en directo:

1. Suscríbete a `GET /api/v1/sessions/{session_id}/stream`.
2. Si una actualización parcial contiene `a13n.mcp_apps`, trata la referencia como pendiente de carga. En ese momento, incluso `unavailable: false` es provisional.
3. Espera a `app_ready`, que confirma que los datos originales y la referencia ya se guardaron de forma persistente. Identifica cada MCP App mediante `(run_id, app_id)`: los eventos que indican que está lista pueden repetirse tras una reconexión.
4. Abre la MCP App con `run_id` y `apps[].app_id` del evento.

El evento llega después de los `items` que se guardan al crear un punto de control que incluye la MCP App; la ejecución no tiene que haber terminado. Si falla la publicación, se produce una referencia no disponible y no se emite el evento. Puedes abrir directamente las referencias guardadas y disponibles que devuelve `GET /api/v1/runs/{run_id}/items`, incluso si la ejecución terminó tras una desconexión. El flujo del hilo no emite `app_ready`.

| Solicitud                                                 | Cuerpo                                | Resultado                                                  |
| --------------------------------------------------------- | ------------------------------------- | ---------------------------------------------------------- |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/open`           | Ninguno                               | Datos originales guardados y HTML actual                   |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/tools/call`     | `{"name":"increment","arguments":{}}` | Resultado MCP sin procesar en `result`                     |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/resources/read` | `{"uri":"ui://counter/app.html"}`     | HTML y metadatos actuales de la URI guardada de la MCP App |

Cada solicitud usa un cliente MCP nuevo y verifica los permisos vigentes. Al abrir la MCP App no se repite la llamada original a la herramienta; no se admiten servidores que requieran la sesión MCP original del worker. Las llamadas iniciadas con botones deben ajustarse a la selección de herramientas y a los permisos del agente original, a la selección de la conexión actual y a la visibilidad de la MCP App. Se rechazan las operaciones que requieren aprobación o revisión por parte del modelo. Los despliegues con una política de admisión también necesitan que esa política admita explícitamente las MCP Apps.

Crea el iframe, aplica la CSP del recurso y su aislamiento, y pasa los argumentos originales y el resultado por el puente de MCP Apps. Tu aplicación gestiona el estado de la vista y envía contexto o mensajes mediante la API de ejecución existente. Los resultados de las llamadas posteriores quedan en manos de quien las solicita: no sustituyen el resultado original ni se incorporan al historial del modelo. Las llamadas no se reintentan automáticamente; si recibes `outcome_unknown`, comprueba el estado externo antes de reintentar. El HTML se vuelve a obtener y puede diferir de la versión que produjo un resultado anterior. Al actualizar al formato 4 de los puntos de control, actualiza los procesos de control y los lectores antes de iniciar nuevos workers.
