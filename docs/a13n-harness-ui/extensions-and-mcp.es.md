---
title: Herramientas y tipos de extensiones
description: Compara habilidades, Content Plugins, servidores MCP, Conectores y plugins de Harness en Python para elegir cómo extender tu entorno de trabajo.
---

Para darle una herramienta a un Agente, identifica primero quién la proporciona. La mayoría de las funciones integradas son **capacidades** que seleccionas en el YAML del Agente. Los servidores externos usan **MCP**. El Entorno determina dónde se ejecutan las operaciones de archivos y shell.

| Si necesitas…                                         | Configura…                           | Consulta…                                                      |
| ----------------------------------------------------- | ------------------------------------ | -------------------------------------------------------------- |
| Leer archivos o ejecutar comandos                     | `dynamic_environment` en el Agente   | [Archivos y shell](#files-and-shell)                           |
| Buscar o generar imágenes con el proveedor del Modelo | Capacidades de herramientas nativas  | [Herramientas nativas](native-and-web-tools.md)                |
| Conectar un servidor de herramientas externo          | Un recurso MCP y su selección        | [Configuración de MCP](mcp.md)                                 |
| Agregar instrucciones escritas reutilizables          | Habilidades o subagentes en Markdown | [Habilidades y Content Plugins](skills-and-content-plugins.md) |
| Cambiar el equipo de ejecución o el aislamiento       | Un perfil de Entorno                 | [Entornos](environments-and-projects.md)                       |
| Agregar middleware de Python instalado                | Un recurso de plugin de Harness      | [Archivos de plugins](#harness-plugin-and-run-extension-files) |

Para cuentas que se comparten en la instancia de la WebUI, usa [Conectores](connectors.md). Las integraciones con servicios específicos como GitHub tienen una configuración de cuenta privada y se incorporan automáticamente a las nuevas Ejecuciones raíz de la WebUI. El soporte de MCP remoto en el SDK de Conectores es una biblioteca para desarrolladores. Registra otros servidores MCP en la configuración de MCP. Los servidores MCP definidos en archivos siguen siendo recursos que se seleccionan explícitamente en el Agente, incluso en la terminal.

## Capacidades de un Agente

Usa un [Agente](agents-and-subagents.md#create-an-agent-from-files) existente. Ejecuta `a13n-harness-ui config path` para localizar su árbol de configuración. Edita el archivo correspondiente en `agents/`, junto al YAML raíz indicado en `configuration_path`.

1. Agrega la entrada necesaria a `capabilities` del Agente. Conserva las demás entradas y, si la misma capacidad ya existe, edítala en su lugar.
2. Coloca los ajustes de esa capacidad en su propio bloque `configuration`.
3. Ejecuta `a13n-harness-ui config validate`. Revisa `capability_warnings` además de `valid`. Una capacidad ordinaria que falte o no sea válida puede quedar excluida mientras el resto de la configuración sigue funcionando.
4. Inicia una conversación nueva con el Agente y pídele que use la función. Inspecciona el resultado de la herramienta para verificar tanto la conectividad como la compatibilidad del Modelo.

La capacidad instalada define el esquema de sus ajustes. YAML selecciona la implementación por su clave del catálogo. La instalación de código Python y la importación de módulos se gestionan por separado. El selector habitual omite las capacidades de permisos y revisión; usa el atajo de la configuración raíz para la revisión de comandos. Las políticas de permisos explícitas existentes siguen siendo válidas.

### Archivos y shell

Incorpora este fragmento en el archivo del Agente:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

Selecciona un [Entorno](environments-and-projects.md) que admita las operaciones de archivos o shell necesarias. Pídele al Agente que enumere el directorio de trabajo antes de solicitar cambios. Cada herramienta necesita tanto la capacidad como un Entorno que admita la operación. Los ajustes globales del archivo raíz pueden desactivarlas en toda la instancia.

La lista `tools` del Agente filtra aún más las herramientas visibles por nombre exacto. Usa el [ejemplo de subagente de solo lectura](agents-and-subagents.md#write-a-markdown-subagent) para exponer únicamente `glob`, `grep`, `ls` y `view`.

### Revisión del shell

Para revisar solicitudes al shell, incorpora este fragmento al archivo **raíz** `a13n-harness-ui.yaml`. `model-review` debe identificar un Modelo existente:

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

Valida y prueba la política en una nueva Ejecución. Los campos de revisión del archivo raíz sustituyen los ajustes de revisión correspondientes y conservan las demás reglas del Agente. `enable: false` no altera las políticas explícitas de los Agentes. La revisión evalúa las solicitudes y el Entorno se encarga del aislamiento. Sigue la [receta de revisión del shell](configuration-recipes.md#configure-shell-review) para configurar aprobaciones, tratamiento de errores y vinculación con Guardian.

### Gestión del contexto

Agrega estas entradas al Agente para que monitoree el contexto, genere un resumen para retomar el trabajo y compacte historiales largos:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

Define una sola vez el presupuesto de contexto en `model_characteristics` del Modelo. Consulta [Presupuestos de Modelos](models-and-authentication.md). Para cambiar el presupuesto que se comunica al Agente, usa `runtime_context.configuration.context_window_tokens`. Para ajustar en qué momento se compacta el historial, usa `compaction.configuration.trigger_tokens`.

La función de traspaso tiene dos ajustes de avisos en `handoff.configuration`. `summary_reminder_tokens` fija el número de tokens para mostrar avisos después de resultados de herramientas (`0` para cada lote y `null` para desactivarlos). `new_task_summary_reminder_threshold` sustituye el [umbral de tareas nuevas de la instancia](webui.md#organize-projects-and-work-in-a-conversation) por una fracción como `0.75`; `null` desactiva esos avisos para ese Agente. Usa `include_summary_reminder: false` para desactivar ambos avisos y mantener disponible la herramienta `summarize`.

### Bucles de acciones repetidas

Para activar la detección de bucles, agrega la capacidad nativa al archivo del Agente:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge` pide al Modelo que cambie de enfoque cuando repite llamadas, obtiene resultados idénticos, alterna llamadas o repite texto. Con `action: error`, la Ejecución falla al detectar el bucle. Si las consultas periódicas son intencionales, sube los umbrales o amplía la ventana, o usa `repeated_call_threshold: null` y `repeated_result_threshold: null`. La detección observa las llamadas del Modelo; las llamadas internas de CodeAct a herramientas del anfitrión quedan fuera. El conteo empieza de nuevo en cada intento con un Modelo nativo, incluidas las continuaciones y recuperaciones. Conserva límites de uso si necesitas un presupuesto estricto. Consulta [Detección de bucles de Harness](../a13n-harness/capabilities.md#detect-repeated-action-loops) para ver los valores predeterminados y la composición en Python.

### Tareas, preguntas y CodeAct

Harness UI agrega por defecto `file_context` y `working_state`. Los ajustes raíz también agregan `user_interaction` y `codeact` cuando están activados. Las demás funciones, como habilidades, acceso web, traspaso y compactación proactiva, deben seleccionarse en el Agente. La [recuperación de contexto](configuration.md#context-recovery) está activada por defecto y funciona por separado de la compactación proactiva.

| Función                 | Configuración                                                                            | Comprobación                                                                 |
| ----------------------- | ---------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Tareas y notas          | `working_state` por defecto; `configuration: {notes_enabled: false}` desactiva las notas | Pide una lista de tareas; F2 muestra los datos de tareas guardados           |
| Preguntas estructuradas | `tools.enable_ask_user_question` en la raíz                                              | Una pregunta puede pausar la Ejecución hasta que respondas                   |
| CodeAct                 | `tools.enable_codeact` en la raíz                                                        | El Agente puede componer llamadas compatibles con `run_code` o `run_program` |

Las opciones globales de preguntas y CodeAct también controlan la selección explícita del Agente. CodeAct ejecuta Python restringido y realiza operaciones con efectos mediante herramientas, bajo los permisos de cada una. `store`, `load` y `forget` gestionan el estado JSON explícito. Los nombres de las claves guardadas se muestran en el contexto. Configura `max_state_bytes` y `max_state_entries` en la capacidad `codeact` para cambiar los límites del estado. Consulta [Ajustes raíz de herramientas](configuration.md#built-in-tools-and-subagents) y [Gestión de preguntas](everyday-use.md#approvals-and-questions).

## Búsqueda nativa y generación de imágenes

Usa la [receta de búsqueda nativa y generación de imágenes](native-and-web-tools.md#native-search-and-image-generation) cuando la herramienta la proporciona el proveedor del Modelo. Estas selecciones del Agente se configuran por separado de la búsqueda y la extracción web desde el anfitrión.

## Servidores MCP

Sigue la [configuración de MCP](mcp.md) para crear un recurso de servidor, seleccionar su ID y probar una llamada. Primero crea el archivo y luego selecciona el servidor.

### Referencia de campos MCP

Consulta la [referencia de campos MCP](mcp.md#mcp-field-reference) para ver los ajustes de comandos, HTTP, autenticación y duración de la conexión.

## Habilidades

Usa [Habilidades y Content Plugins](skills-and-content-plugins.md) para agregar procedimientos reutilizables o material de referencia. Selecciona la capacidad `skills` y haz que su fuente esté disponible en el Entorno. El Agente puede descubrir y leer el material, y ejecuta las acciones con las herramientas y permisos que tiene configurados.

## Content Plugins

Los Content Plugins agrupan habilidades editables y subagentes en Markdown. [Instala un paquete](skills-and-content-plugins.md#install-a-content-plugin), selecciona el contenido necesario y pruébalo en una Ejecución nueva. [Al desinstalarlo](skills-and-content-plugins.md#remove-a-content-plugin), se elimina el directorio instalado, incluidas las modificaciones locales. Para distribuir tu paquete, usa el [formato de repositorio](skills-and-content-plugins.md#author-a-content-plugin-repository).

## Archivos de plugins de Harness y extensiones de Ejecución

Estos recursos seleccionan integraciones Python instaladas. Antes de escribir un archivo, instala la integración en el mismo entorno Python que Harness UI y consulta la documentación de la integración para obtener la clave de la fábrica y el esquema de configuración.

1. Crea un archivo de recurso en `extensions/`, junto al YAML raíz seleccionado.
2. Selecciona su ID en el Agente, el Proyecto o los valores predeterminados de la raíz, según corresponda.
3. Ejecuta `a13n-harness-ui config validate` y corrige los errores de fábrica ausente o configuración inválida.
4. Inicia un Hilo nuevo con esa selección y prueba el comportamiento que documenta la integración.

Usa esta plantilla y sustituye `vendor.memory` y `configuration` por la clave de fábrica y los ajustes de la integración instalada:

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

Para este recurso, incorpora `harness_plugins: [plugin-memory]` en el Agente y conserva los demás IDs seleccionados. Los Hilos existentes conservan su selección de plugins al cambiar los valores predeterminados para Hilos nuevos.

| `kind` del recurso          | Prefijo del ID | Claves de implementación obligatorias | Ajustes                                                                   | Selección                                                                              |
| --------------------------- | -------------- | ------------------------------------- | ------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`      | `plugin_key`                          | `configuration`, por defecto `{}`                                         | En el Agente o en `defaults.harness_plugins` de la raíz                                |
| `environment_run_extension` | `extension-`   | `extension_key`                       | `configuration`, por defecto `{}`                                         | En el Proyecto o en `defaults.environment_run_extensions` de la raíz para Hilos nuevos |
| `environment_profile`       | `environment-` | `provider_key`, `adapter_key`         | `provider_configuration`, `adapter_configuration`, ambos por defecto `{}` | En el selector de Entorno                                                              |

Los tres requieren `schema_version: "1"`, `kind`, `id` y `name`. Usa los campos de referencia de credenciales de la integración para mantener las claves en texto plano fuera del YAML. Consulta [Perfiles de Entorno personalizados](environments-and-projects.md#custom-environment-profiles) para configurar un proveedor.
