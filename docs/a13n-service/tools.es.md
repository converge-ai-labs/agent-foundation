---
title: Herramientas y conexiones
description: Habilita capacidades integradas, conecta servidores remotos de Model Context Protocol (MCP), configura la autorización OAuth y activa la detección dinámica de herramientas.
---

En Service, los agentes interactúan con entornos, la web y sistemas externos mediante **conjuntos de herramientas integrados**, **herramientas de la plataforma** y **conexiones** (servidores MCP remotos y conectores SaaS de Composio).

## Conjuntos de herramientas integrados

Consulta los conjuntos de herramientas disponibles y sus esquemas con `GET /api/v1/toolsets` y habilítalos por revisión del agente:

| Conjunto de herramientas | Capacidad                                                                                         | Requisito                                                                       |
| ------------------------ | ------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `files`                  | Inspeccionar, buscar, leer y editar archivos del espacio de trabajo                               | [Entorno](environments.md) montado (habilitado de forma predeterminada)         |
| `shell`                  | Ejecutar comandos y gestionar procesos                                                            | [Entorno](environments.md) montado (habilitado de forma predeterminada)         |
| `computer`               | Capturar el escritorio, controlar el puntero y el teclado, y acceder a funciones de accesibilidad | Plantilla de sandbox con escritorio habilitado                                  |
| `web`                    | `search`, `scrape`, `fetch` y `download`                                                          | Funciones nativas del modelo o un proveedor web para buscar y extraer contenido |
| `memory`                 | Leer y actualizar los Memory Spaces vinculados                                                    | [Memoria](memory.md) vinculada                                                  |
| `assets`                 | Publicar archivos del entorno en el almacén de recursos del espacio de trabajo                    | Habilitado en la revisión del agente                                            |
| `browser`                | Automatizar un [navegador](browsers.md) Chromium gestionado o vinculado                           | Navegador vinculado al hilo                                                     |

## Herramientas de la plataforma

Habilita grupos específicos en **Tools → Platform tools** (`agents`, `models`, `connections`, `skills`, `environment_templates`, `schedules`, `providers`, `execution`) para que un agente pueda inspeccionar o gestionar recursos del espacio de trabajo según los permisos de quien hace la llamada. Las lecturas usan `allow` de forma predeterminada y los cambios solicitan aprobación.

En **Advanced → Tool availability**, **Platform tools** controla la detección de herramientas para todos los conjuntos de la plataforma que hayas seleccionado. Con **Discover tools on demand → Group by source**, cada conjunto con herramientas habilitadas tiene su propio grupo de detección. Elige **Custom groups** para combinar conjuntos relacionados, como Agents y Models. En la API, asigna a `tool_search.groups.<name>.platform_groups` las claves de los conjuntos, por ejemplo, `["agents", "models"]`.

El Agent Composer integrado usa **Group by source** para cargar las definiciones de las herramientas de la plataforma según se necesiten. En un espacio de trabajo existente, establece la revisión candidata de Composer como predeterminada para adoptar esta configuración.

## Búsqueda y extracción de contenido web

Configura una lista ordenada de `backends` para `search` y `scrape` en el conjunto de herramientas `web` del agente. Coloca `"native"` primero para dar prioridad al proveedor del modelo (el acceso a la web en vivo usa `true` de forma predeterminada; establece `native.external_web_access: false` para limitarlo a los resultados en caché). Agrega los ID de los proveedores web registrados en **Providers → Add provider** (Tavily, Brave Search, Firecrawl, Exa, etc.) para ejecutar las herramientas en el host o usarlos como alternativa:

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## Conexiones

Registra servidores MCP remotos compartidos con Streamable HTTP o conectores SaaS en **Connections → New connection** o mediante `POST /api/v1/connections` (requiere `write`; usar una conexión requiere `run`):

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- Elige **Archive** en el menú de una conexión para ocultarla de la lista predeterminada y de las opciones al configurar agentes nuevos. Los agentes y las suscripciones a eventos existentes pueden seguir usándola. Elige **Status → Archived** para encontrarla y **Unarchive** para volver a mostrarla.
- **Modos de autenticación:** `none`, `bearer`, `headers` u `oauth` (flujo `authorization_code` en el navegador o `client_credentials` para M2M, con renovación automática de tokens). Comprueba el estado de la conexión con `POST /api/v1/connections/{id}/test` y consulta los esquemas con `GET /api/v1/connections/{id}/tools`.
- **Instrucciones del servidor:** Configura `config.authority` en la API o elige **Server instructions** en Console, en **New connection** o **Details**. `operator` (System, la opción predeterminada) aplica las instrucciones como instrucciones del sistema en las conexiones directas. `user` pasa el texto como contexto de usuario y `none` lo pasa como datos de referencia, sin autoridad para dar instrucciones. Los grupos de Tool Search que se cargan bajo demanda reciben el texto `operator` en sus resultados de detección. Al cambiar esta opción se conservan las credenciales y los permisos de herramientas. Con `user` o `none`, el modelo lee el catálogo de herramientas como datos y las invoca mediante una pasarela local de definiciones (Definition Gate). La herramienta de destino conserva su identidad y sus permisos. El MCP nativo del proveedor, los grupos explícitos de Proxy Tool Search y las sesiones Live requieren `operator`. Cada llamada exitosa a través de la pasarela consume dos unidades de `tool_calls_limit`. Al aprobarla no se pueden cambiar los argumentos originales.
- **Vinculación con un agente:** Agrega entradas a `connection_tools` con un valor de `permission` predeterminado (`"ask"`, `"allow"`, `"deny"`). Usa `permissions` para definir excepciones por herramienta. Pasa los encabezados no confidenciales de cada sesión mediante `mcp_headers`. Al deshabilitar una conexión se bloquean de inmediato las llamadas posteriores.
- **Detección de herramientas en catálogos grandes:** Configura `tool_search` en el agente (`{"mode": "native", "sources": {}}` o `groups` por dominio que asignen `connections` y `capabilities`) para cargar los esquemas de las herramientas bajo demanda. Consulta [Insertar MCP Apps](mcp-apps.md) para usar interfaces interactivas de herramientas. Proxy Tool Search en modo automático deja estas conexiones fuera de los grupos y conserva los prefijos habituales de sus herramientas.

### Conexiones de Composio

Agrega un proveedor de conectores `composio` en la configuración del espacio de trabajo. Luego crea una conexión para la aplicación SaaS de destino (Jira, Slack, GitHub, Google Drive, etc.), completa el flujo OAuth alojado desde el navegador y agrega la conexión a `connection_tools`.

### Sugerencias de servidores MCP

Consulta los ejemplos en el [directorio de integraciones](https://a13n.dev/integrations/) o sigue la [guía de GitHub MCP](https://a13n.dev/integrations/github/) para configurar un token bearer y verificar el acceso de lectura a una solicitud de cambios (ambos en inglés).

Los operadores pueden precargar recomendaciones de endpoints MCP en Console mediante `service.toml`:

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## Llama a una herramienta desde un backend

En Console, abre **Workspace settings → Service accounts**, selecciona la cuenta y, en **Connection access**, marca las conexiones que necesita la aplicación. La lista muestra las conexiones establecidas, habilitadas y sin archivar. Para distinguir conexiones con el mismo nombre, usa el ID, la fecha y hora de creación o el enlace **Details**. El cambio se aplica de inmediato y abarca todas las herramientas que ofrece la conexión, incluidas las de escritura. Desmarca una casilla para revocar el acceso directo. Los permisos existentes del despliegue para herramientas individuales aparecen como **Configured tools only**. Conservan su alcance original hasta que cambies la configuración de la conexión.

Usa la clave de API de la cuenta para el espacio de trabajo. La clave necesita el permiso «run» y la conexión debe exponer la herramienta. Llama a `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute` con un cuerpo JSON como `{"arguments":{"project_id":"123"}}`. Control proporciona las credenciales del sistema de destino.

Cada solicitud ejecuta la herramienta una vez y devuelve el ID y el estado de la llamada. Las respuestas correctas de Composio incluyen el resultado del proveedor en `result.data`. En las respuestas de MCP, los resultados estructurados y los bloques de contenido aparecen en `result.data` y `result.content`. Los resultados de más de 8 MiB devuelven `result_too_large`. Usa el ID de la llamada para encontrar el registro de ejecución. Control registra los identificadores, el nombre de la herramienta, el estado y el motivo. Los argumentos y resultados quedan fuera del registro. Volver a enviar la solicitud inicia una nueva llamada. Si no sabes si una escritura se completó, comprueba el sistema externo antes de volver a efectuarla.
