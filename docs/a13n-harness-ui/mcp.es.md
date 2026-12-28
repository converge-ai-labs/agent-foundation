---
title: Servidores MCP
description: Conecta servidores MCP por stdio o Streamable HTTP en Harness UI, configura el registro dinámico de clientes OAuth y los filtros de herramientas, y administra las conexiones del Host y las solicitudes al usuario.
---

Conecta servidores del Model Context Protocol (MCP) en tres pasos: registra un archivo en `mcp/*.yaml` junto a tu `a13n-harness-ui.yaml` principal (o registra el servidor en **Settings → Connections → MCP**), selecciona el servidor en un Agente o Proyecto y valida la configuración con `a13n-harness-ui config validate`.

## Agrega un servidor MCP

Guarda en `mcp/` la configuración de un transporte remoto **Streamable HTTP** o de un **comando local por stdio**:

Encontrarás ejemplos de YAML listos para copiar en el [directorio de integraciones](https://a13n.dev/integrations/). La [guía de GitHub MCP](https://a13n.dev/integrations/github/) incluye un ejemplo de token bearer y una comprobación de solo lectura (ambos en inglés).

```yaml title="mcp/docs.yaml — Servidor Streamable HTTP"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — Servidor que se ejecuta por stdio"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

Habilita el servidor agregando `mcp_servers: [mcp-docs]` a un Agente (`agents/*.yaml`) o seleccionándolo en `defaults.mcp_servers` de un Proyecto o en la configuración de la conversación (`null` hereda los valores predeterminados; `[]` no selecciona ningún servidor). También puedes pegar el JSON estándar de cliente `{"mcpServers": {...}}` en **Settings → Connections**.

## Referencia de campos MCP

| Campo                    | Función                                                                                                                                                                                                                                                       |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | `"2"` y `mcp_server`                                                                                                                                                                                                                                          |
| `id`, `name`             | ID único con prefijo `mcp-` y nombre visible                                                                                                                                                                                                                  |
| `transport`              | `{url, init_timeout_seconds, headers, oauth}` (HTTPS o HTTP de bucle local sin encabezados) o `{command, arguments, environment}` (se inicia en el Host)                                                                                                      |
| `tools`                  | `null` u omitido (todas las herramientas), `[]` (ninguna) o `[exact_name, ...]` (lista de nombres exactos permitidos)                                                                                                                                         |
| `tool_prefix`            | `true` genera el prefijo a partir del ID del servidor, una cadena lo define explícitamente y `false` conserva los nombres originales.                                                                                                                         |
| `object_ref_tools`       | Lista opcional de herramientas o patrones que habilitan el [transporte de referencias a objetos](../a13n-harness/capabilities.md#object-reference-transport)                                                                                                  |
| `expose_roots`           | Comparte las raíces locales guardadas del Hilo. El valor predeterminado es `true` para stdio y `false` para HTTP.                                                                                                                                             |
| `on_error`               | Si falla el inicio de una conexión MCP, `skip` (valor predeterminado) omite el servidor y `raise` propaga el error de inicio.                                                                                                                                 |
| `authority`              | Cómo aplicar las instrucciones del servidor: `operator` (opción predeterminada, instrucciones de sistema para conexiones directas), `user` (contexto del usuario) o `none` (datos de referencia). Al serializar el recurso, el valor predeterminado se omite. |

Configura `authority` en el recurso o dentro de una entrada con nombre de `mcpServers`. Para editar un servidor en la WebUI, abre **Settings → Connections**, selecciona el servidor y cambia **Advanced → Server instructions**. El editor mantiene ocultas las credenciales guardadas y no altera los permisos de las herramientas.

Con `user` o `none`, el modelo lee el catálogo de herramientas como datos y las invoca mediante una pasarela local de definiciones (Definition Gate). La herramienta de destino conserva su identidad y sus permisos. El MCP nativo del proveedor, los grupos explícitos de Proxy Tool Search y las sesiones Live requieren `operator`. Cada llamada exitosa a través de la pasarela consume dos unidades de `tool_calls_limit`. Al aprobarla no se pueden cambiar los argumentos originales.

La función Roots de MCP permite que el servidor descubra los directorios locales guardados del Hilo por nombre y URI `file://`. Incluye los directorios locales de Hilos sin Proyecto y excluye las vinculaciones con dispositivos. Los cambios en un Proyecto solo afectan a los valores predeterminados de los Hilos nuevos. Para actualizar un Hilo existente, usa **Apply Project environments**.

Tras actualizar Harness UI, los servidores stdio existentes sin este campo empiezan a recibir las raíces. Configura `expose_roots: false` para no compartir las rutas con un servidor que se ejecuta como comando. Activa `expose_roots: true` solo en servidores HTTP a los que confiarías rutas locales absolutas. Este campo se configura en el recurso o en una entrada con nombre de `mcpServers`.

### Valores literales y referencias a secretos

Selecciona el servidor en **Settings → Connections → MCP servers**. Para `transport.headers` o `transport.environment`, elige **Environment variable** (`{env: VAR_NAME}`) para mantener las credenciales fuera del archivo. **Saved value** guarda el texto en el archivo. Conserva la fila sin cambios, usa **Replace** para cambiar el valor o elimina la fila para borrarlo. Guarda la conexión y la selección de herramientas por separado.

## Nombres y prefijos de herramientas

En la WebUI, abre **Advanced → Tool prefix** para el servidor. También puedes definir `tool_prefix` en el recurso YAML del servidor o en la entrada de `mcpServers`. Por ejemplo, el servidor `mcp-openviking` expone su herramienta `write` como `openviking_write` de forma predeterminada. Elige un prefijo propio para distinguir servidores con nombres similares, o elige **None (raw names)** para conservar `write`.

| Dónde se indica el nombre de la herramienta | Nombre que debes usar                                               |
| ------------------------------------------- | ------------------------------------------------------------------- |
| `tools` y `object_ref_tools` del servidor   | Nombre original en el servidor, como `write`.                       |
| Regla de permisos de herramientas           | ID del servidor y nombre original, como `mcp/mcp-openviking/write`. |
| `tools` del Agente                          | Nombre canónico que se muestra al modelo, como `openviking_write`.  |

Un grupo de Tool Search sustituye al prefijo automático. En el grupo `openviking`, el modelo llama a `write` por el grupo y el nombre local; en la lista de permitidos de `tools` de un Agente se usa `openviking__write`. Si eliges un prefijo personalizado distinto del grupo, se conserva como parte del nombre local; si coincide con el nombre del grupo, se omite para evitar repetirlo.

## Autorización OAuth

En los servidores HTTPS compatibles con el registro dinámico de clientes de OAuth (DCR), omite `headers` y configura `transport.oauth`:

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

En la WebUI, abre **Settings → Connections**, selecciona el servidor y haz clic en **Connect** para autorizar el acceso en el navegador. Si la WebUI está desplegada de forma remota, configura el origen HTTPS público exacto en `webui.allowed_origins` y enruta `/oauth/mcp/callback`. Los tokens se renuevan automáticamente entre ejecuciones de la WebUI y la TUI que comparten el mismo directorio de datos.

## Duración de las conexiones y protocolo

- **Por Ejecución o mantenidas por el Host:** de forma predeterminada, los clientes MCP abren una conexión por Ejecución. Agrega los IDs de los servidores a `mcp.host_owned_servers` en `a13n-harness-ui.yaml` para mantener las conexiones abiertas entre Ejecuciones. Puedes consultarlas o cerrarlas con `mcp_status` o en **Connections** de la WebUI.
- **Selección de la versión del protocolo:** si un servidor necesita una revisión específica del protocolo MCP, configura `mcp.protocol_overrides` para su ID (`auto`, `legacy` o `2026-07-28`).

## Solicitudes al usuario desde servidores MCP

Cuando un servidor MCP activo pide al usuario que complete un formulario o confirme una URL, Harness UI muestra una tarjeta interactiva en la WebUI o la TUI, fuera de los iframes de las herramientas. El usuario puede aceptar (`accept`, con el contenido del formulario), rechazar (`decline`) o cancelar (`cancel`).
