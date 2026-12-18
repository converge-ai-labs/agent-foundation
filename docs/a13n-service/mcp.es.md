---
title: Gestionar Service mediante MCP
description: Conecta Claude Code, Cursor o un cliente MCP personalizado al endpoint MCP integrado de Service para consultar, configurar y depurar los recursos del espacio de trabajo.
---

Conecta un cliente compatible con MCP a Service para gestionar los recursos del espacio de trabajo e inspeccionar ejecuciones. Empieza por enumerar los agentes o buscar en la documentación instalada. Después, usa la misma conexión para leer un recurso y actualizarlo con el ETag devuelto.

## Conectarse con una clave del espacio de trabajo

Necesitas un proceso de Service que sirva la API (`control` o `all`), una URL accesible y una [clave API del espacio de trabajo](identity.md#api-keys) con permisos para las operaciones que quieras realizar. Los procesos dedicados únicamente a workers no ofrecen MCP.

1. Agrega a tu cliente una conexión MCP de tipo **Streamable HTTP**.
2. Configura su URL con el origen de Service seguido de `/api/v1/mcp/`.
3. Guarda la clave del espacio de trabajo en el almacén de secretos del cliente y envíala como token Bearer en el encabezado `Authorization`.
4. Conéctate y descubre las herramientas. Llama a `search_documents` o a una herramienta para enumerar agentes y comprueba que la conexión funciona.

La conexión se configura así. Adapta el ejemplo al formato de tu cliente y reemplaza el marcador de la clave:

```json
{
  "url": "https://service.example.com/api/v1/mcp/",
  "headers": {"Authorization": "Bearer REPLACE_WITH_WORKSPACE_KEY"}
}
```

El descubrimiento y las llamadas a herramientas se autentican únicamente con una clave API del espacio de trabajo en los encabezados de conexión. Envía los secretos en esos encabezados; las cookies del navegador se rechazan. La clave conserva su ámbito y sus permisos. Si incluyes `X-Workspace-ID`, debe indicar ese mismo espacio de trabajo.

Para un despliegue detrás de un proxy, configura `server.public_url` con la URL de Service accesible desde el exterior y conserva su encabezado Host público. MCP coteja Host y Origin con la configuración de entrada. Las solicitudes no tienen estado, así que las réplicas no necesitan afinidad de sesión MCP ni un segundo runtime de Service.

## Qué ofrece MCP

Elige el transporte según la tarea:

| Tarea                                                                                                                                              | Transporte                                                                                |
| -------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Gestionar agentes, revisiones, modelos, proveedores, habilidades, conexiones, entornos, memorias, metadatos de recursos y suscripciones a webhooks | MCP                                                                                       |
| Configurar programaciones, previsualizar horarios, activar, pausar o archivar, iniciar manualmente y consultar el historial de activaciones        | MCP; consulta [Programaciones](schedules.md)                                              |
| Leer sesiones, hilos, entradas de la bandeja, ejecuciones, intentos, contenido de visualización, uso, trazas y spans                               | MCP                                                                                       |
| Enviar hallazgos y consultar hallazgos o el historial de análisis                                                                                  | MCP; consulta [Problemas de ejecución](inspect-runs.md#find-and-improve-execution-issues) |
| Buscar en la documentación incluida                                                                                                                | MCP `search_documents`                                                                    |
| Enviar entradas al agente, reanudar o cancelar una ejecución, esperar a que termine o seguir la salida en vivo mediante SSE                        | HTTP directo                                                                              |
| Cargar o descargar archivos y contenido binario sin procesar                                                                                       | HTTP directo                                                                              |
| Administrar organizaciones, miembros o permisos; iniciar sesión en el navegador y usar flujos OAuth                                                | HTTP directo                                                                              |
| Revisar hallazgos, preparar el agente de hallazgos o iniciar un análisis                                                                           | HTTP directo                                                                              |

Descubre los nombres y esquemas exactos de las herramientas de tu despliegue. Las herramientas proceden de operaciones expresamente habilitadas en su OpenAPI ensamblado, incluidas las extensiones de Distribution que se hayan habilitado. Los nombres derivan de los ID de operación; las rutas HTTP nuevas aparecen solo si se habilitan expresamente. MCP conserva los permisos y la autoridad de aprobación existentes: por ejemplo, gestionar suscripciones sigue requiriendo `admin` en el espacio de trabajo.

## Leer y actualizar recursos

Practica con una memoria independiente que puedas editar:

1. Descubre las herramientas para leer y actualizar memorias.
2. Lee la memoria por ID. Guarda `body.id` y el valor exacto de `headers.etag`, incluidas las comillas.
3. Llama a la herramienta de actualización con el ID, ese ETag como `expected_version` y el cambio en `request_body`.
4. Vuelve a leer la memoria y verifica la guía guardada.

Por ejemplo, estos argumentos de actualización restablecen la herencia de la guía predeterminada del despliegue. Reemplaza ambos marcadores por los valores de la respuesta de lectura:

```json
{
  "memory_id": "mem_REPLACE_WITH_RETURNED_ID",
  "expected_version": "mem_REPLACE_WITH_RETURNED_ID:1",
  "request_body": {"guide": null}
}
```

Los argumentos de ruta y consulta conservan sus nombres HTTP. Los argumentos de encabezado usan snake_case en minúsculas: `Idempotency-Key` pasa a `idempotency_key`. La precondición `If-Match` usa `expected_version`, que acepta `{id}:{version}` (`{key}:{version}` en el caso de un modelo) con o sin comillas. Los nombres de los encabezados HTTP ya no se aceptan como argumentos de herramientas; un argumento desconocido genera un error que enumera los nombres admitidos.

Los cuerpos JSON se anidan en `request_body`. Omitirlo, enviar un objeto vacío o proporcionar `null` son acciones distintas. Si una operación solo acepta un objeto vacío, como `enable` de una programación, se puede omitir el cuerpo; en ese caso se envía `{}`.

Los resultados de las herramientas de API incluyen `status`, `headers` y el `body` JSON sin cambios. Los encabezados incluyen `etag`, `x-request-id` y `retry-after` en minúsculas si están presentes. Una respuesta `204` sin contenido tiene `body: null`. La paginación permanece en `body`. Los fallos HTTP se convierten en errores de herramienta con la misma estructura de error de Service.

Si falta `expected_version`, la respuesta es `428`; si quedó obsoleto, es `412`. Lee el recurso actualizado y concilia tu edición antes de reintentar. MCP no reintenta escrituras ni genera claves de idempotencia. Si se pierde la respuesta, consulta el recurso para comprobar si se aplicó la escritura.

## Inspeccionar una ejecución fallida

1. Descubre las herramientas de consulta de ejecuciones y lee la ejecución por ID. Si primero necesitas localizarla, consulta las sesiones o los hilos.
2. Lee los intentos y el contenido de visualización para localizar dónde se detuvo la ejecución. Comprueba también su estado: un intento fallido puede pertenecer a una ejecución que se recuperó.
3. Consulta la traza y los spans de la ejecución para obtener datos de diagnóstico. Conserva el ID de ejecución y el error pertinente si necesitas pedir ayuda a un operador.

Estas consultas mantienen los permisos del espacio de trabajo, el filtrado por inquilino y la ocultación de datos de HTTP. Usa HTTP directo para reanudar o cancelar el trabajo y SSE para seguir la salida en vivo. [Monitoreo](monitoring.md#troubleshoot-a-request-or-run) explica los campos de diagnóstico.

## Buscar en la documentación instalada

Llama a `search_documents` con palabras clave, un `limit` de 1 a 10 y `language` (`en` por defecto, o `zh-CN`):

```json
{"query": "upload skill", "limit": 3, "language": "en"}
```

Consulta la versión instalada, el documento de origen, la jerarquía de encabezados, las líneas de origen y el fragmento de texto del resultado. `truncated` indica que se omitieron coincidencias o parte del fragmento; un arreglo `results` vacío indica que no hubo coincidencias. Si los resultados son demasiado amplios, afina las palabras clave.

La búsqueda funciona sin conexión sobre los títulos, encabezados y el Markdown incluidos en la versión instalada de Service. No necesita un modelo ni una búsqueda web. Los enlaces que salen de `docs/a13n-service/` pueden llevar a otra versión. El paquete incluye la página inicial de la referencia de la API, pero no las páginas de operaciones que genera el sitio web. Consulta `/api/v1/openapi.json` en el despliegue para ver el esquema HTTP completo.

## Cargar y descargar mediante HTTP

Para importar una habilidad, usa HTTP para enviar los bytes del ZIP y MCP para la operación JSON sobre el recurso. El cliente necesita acceso a HTTP o a una terminal, además de una clave con los permisos necesarios.

Configura `A13N_SERVICE_URL` con el origen de Service, `A13N_API_KEY` con la clave del espacio de trabajo y `UPLOAD_KEY` con una clave nueva para esta carga. Guarda esta última para los reintentos. Con un [paquete de habilidad](skills.md#add-a-skill) local válido llamado `release-notes.zip`, ejecuta:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: $UPLOAD_KEY" -F file=@release-notes.zip
```

Toma el `upload_id` de la respuesta y pásalo a la herramienta MCP de creación de habilidades que descubriste:

```json
{"request_body": {"source": {"kind": "upload", "upload_id": "upl_REPLACE_WITH_UPLOAD_ID"}}}
```

Para descargar una revisión, configura `SKILL_ID` y `REVISION_ID` con los identificadores devueltos. Elige un nombre de salida que no sobrescriba el ZIP original:

```sh
curl --fail-with-body \
  "${A13N_SERVICE_URL%/}/api/v1/skills/$SKILL_ID/revisions/$REVISION_ID/content" \
  -H "Authorization: Bearer $A13N_API_KEY" -o downloaded-release-notes.zip
```

Consulta [Cargas y recursos](files-and-webhooks.md#uploads) para ver los límites de carga y cómo adjuntar archivos a mensajes.

## Ejecutar un agente y consultar el resultado mediante HTTP

Usa MCP para seleccionar un agente y HTTP para enviarle la entrada. Configura `AGENT_ID` con el ID del agente y `MESSAGE_KEY` con una clave nueva para este mensaje. La clave del espacio de trabajo debe autorizar la ejecución. Reutiliza `MESSAGE_KEY` solo al reintentar el mismo envío:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$AGENT_ID\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Summarize these notes.\"}]}}"
```

Guarda `thread.id` y `entry.id` como `THREAD_ID` y `ENTRY_ID`. Mientras la entrada siga en cola, el campo `run` de la respuesta puede ser nulo. Consulta la entrada hasta que `assigned_run_id` identifique la ejecución; después, configura `RUN_ID` y lee esa ejecución:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
```

`assigned_run_id` identifica la ejecución que procesa la entrada de la bandeja. Consulta periódicamente esa ejecución hasta que se resuelva y la entrada alcance `consumed`. Si el estado es `completed`, lee `output`. Si es `waiting`, obtén la respuesta, aprobación o resultado de herramienta que se solicitó y reanuda explícitamente la ejecución. Gestiona por separado `failed` y `cancelled`. Los mensajes de seguimiento y las reanudaciones pueden crear ejecuciones sucesoras; haz un seguimiento de cada entrada y de su ejecución asignada a lo largo de la conversación. La ejecución continúa aunque el cliente se desconecte.

Para ver la salida en vivo, sigue el [flujo de sesión](stream-and-read-results.md#follow-a-session-stream). En [Integración de aplicaciones](connect-application.md) encontrarás el flujo HTTP completo y las opciones de SDK.

## Herramientas internas de los agentes

[Consulta la referencia de herramientas internas de plataforma](platform-tools.md#internal-agent-tools).

## Nombres y prefijos de herramientas

Usa **Prefijo de herramientas** en el formulario de conexión de Console (API: `config.tool_prefix`). La opción **Automático** deriva el prefijo del nombre de la conexión al guardar. Usa un prefijo personalizado para distinguir cuentas de un mismo proveedor o elige **Ninguno (nombres originales)** para conservar sus nombres. Las conexiones nuevas vinculadas a un agente heredan la configuración de la conexión por defecto. Al publicar una revisión del agente se fija el prefijo efectivo.

Una herramienta expuesta directamente o por descubrimiento nativo usa un nombre como `openviking_write`. La búsqueda de herramientas con proxy automático usa `openviking` como grupo y `write` como nombre local. En un grupo configurado manualmente, el nombre del grupo reemplaza el prefijo heredado. Si hay un prefijo personalizado, solo se conserva cuando es distinto del nombre del grupo.

Usa el nombre `write` tal como lo declara el servidor en `tools` de la selección de conexión, en `config.object_ref_tools` y en el mapa `permissions` de la selección. Los prefijos no modifican el identificador de permiso subyacente `mcp/<connection-id>/write`.
