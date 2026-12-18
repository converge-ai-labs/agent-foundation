---
title: Herramientas nativas y proveedores web
description: Activa la búsqueda y extracción web desde el anfitrión, usa proveedores web externos, herramientas nativas y generación de imágenes con IA en Harness UI.
---

En **Web options** del Agente, elige por separado los **Backends** de búsqueda y extracción. **Native** usa el proveedor del Modelo si es compatible; los servicios del equipo anfitrión se prueban en el orden configurado como alternativas. La consulta directa y la descarga de URL usan HTTP desde el anfitrión de forma independiente.

| Tarea                                             | Capacidad                                      | Dónde se ejecuta                                                 |
| ------------------------------------------------- | ---------------------------------------------- | ---------------------------------------------------------------- |
| Buscar y leer páginas web públicas                | `web`                                          | Harness UI o el proveedor del Modelo                             |
| Descargar una URL a disco                         | Descarga de `web` en el anfitrión              | Almacenamiento con permiso de escritura del Entorno seleccionado |
| Generar y guardar una imagen                      | `native_image_generation`                      | El proveedor la genera y se guarda en `tmp/` del Hilo            |
| Ejecutar código con archivos del Proyecto         | Shell del Entorno                              | Entorno seleccionado                                             |
| Ejecutar código o buscar archivos en el proveedor | `NativeTool` (`code_execution`, `file_search`) | Entorno del proveedor del Modelo                                 |

Ejecuta `a13n-harness-ui setup` (o **Add Agent** en la WebUI) para usar el asistente de configuración. Si editas el YAML del Agente directamente, verifica con `a13n-harness-ui config validate`.

## Capacidad web del anfitrión: proveedores integrados

Los servicios web integrados en el anfitrión (`DuckDuckGoSearchProvider`, `HtmlScrapeProvider` y `HttpxWebClient`) funcionan sin clave de API. Para sitios interactivos que renderizan con JavaScript, usa el [navegador del anfitrión](host-browser.md#browse-on-the-host):

```yaml title="agents/web-reader.yaml"
schema_version: "1"
kind: agent
id: agent-web-reader
name: Web reader
model: model-primary
instructions: Read the requested sources and cite the URLs used.
capabilities:
  - capability: web
    configuration:
      search: {backends: [default]}
      scrape: {backends: [default]}
```

Pon `native` primero para dar prioridad al proveedor del modelo. `default` selecciona la búsqueda local con DuckDuckGo o la extracción de HTML. `[]` desactiva la operación. Para restringir dominios, ejecuta en el equipo anfitrión.

### Cuentas de proveedores web

Registra cuentas de servicios externos de búsqueda y extracción (`tavily`, `exa`, `firecrawl`, `brave`, `jina`, `perplexity`, `serpapi`, `keenable`, etc.) en **Settings → Connections → Web providers** o en `web_providers/*.yaml`. Después, usa el ID mediante `backends: [web-provider-research, default]`:

```yaml title="web_providers/research.yaml"
schema_version: "1"
kind: web_provider
id: web-provider-research
name: Research search
type: tavily
configuration: {}
credential:
  api_key: {env: TAVILY_API_KEY} # or {credential_ref: key-research}
```

## Búsqueda nativa y generación de imágenes

Configura la búsqueda nativa en `web` y la generación de imágenes en `native_image_generation`. `search.native` acepta `search_context_size`, `external_web_access` (por defecto `true`; usa `false` para buscar solo en caché con OpenAI Responses), `user_location`, `max_uses` y `provider_settings`. `scrape.native` acepta `max_uses` y `provider_settings`.

```yaml title="agents/creative.yaml — capabilities fragment"
capabilities:
  - capability: native_image_generation
    configuration:
      output_format: png
      provider_settings:
        openai:
          quality: auto
  - capability: web
    configuration:
      search:
        backends: [native, default]
        native: {search_context_size: high}
      scrape: {backends: [default]}
```

Las imágenes generadas se guardan automáticamente en el directorio `tmp/` del Hilo. Copia los resultados importantes a un directorio del Proyecto para conservarlos a largo plazo. Agrega una entrada `NativeTool` por cada herramienta adicional que el proveedor pueda ejecutar con el adaptador del Modelo:

| Capacidad o `kind` de `NativeTool`    | Campos clave de `configuration`                                                                                                                              |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `native_image_generation`             | `output_format`, `provider_settings` (Harness UI guarda las imágenes en `tmp/` del Hilo)                                                                     |
| `NativeTool` (`kind: code_execution`) | Cómputo en el sandbox del proveedor, separado de los archivos locales del Proyecto                                                                           |
| `NativeTool` (`kind: x_search`)       | Búsqueda nativa de xAI en X (por ejemplo, `allowed_x_handles`)                                                                                               |
| `NativeTool` (`kind: file_search`)    | `file_store_ids: [vs_your_store_id]` (IDs de almacenes vectoriales o de archivos del proveedor)                                                              |
| `NativeTool` (`kind: mcp_server`)     | `id`, `url` pública, `allowed_tools` (el proveedor establece la conexión; para servidores locales o con autenticación, usa [MCP desde el anfitrión](mcp.md)) |
| `NativeTool` (`kind: advisor`)        | `model` (ID del modelo asesor del proveedor) y `max_tokens`                                                                                                  |
