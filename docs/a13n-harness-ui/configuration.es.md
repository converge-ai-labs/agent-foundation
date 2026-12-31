---
title: Referencia de configuración
description: Consulta a13n-harness-ui.yaml, los directorios de recursos, la prioridad de los ajustes y las opciones de herramientas integradas, memoria y WebUI.
---

Harness UI lee un archivo raíz (`a13n-harness-ui.yaml`) y los directorios de recursos a su lado (`models/`, `agents/`, `projects/`, `devices/`, `mcp_servers/`, `subagents/`, `web_providers/`).

## Localizar y validar los archivos

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

La ruta raíz predeterminada es `~/.a13n-harness-ui/a13n-harness-ui.yaml`. Pasa `--config /path/to/a13n-harness-ui.yaml` antes de un subcomando para usar otro árbol de configuración.

`config path` resuelve las rutas sin leer el YAML. `config validate` comprueba los archivos seleccionados y las extensiones instaladas. Ninguno de los dos comandos inicia la App, importa credenciales ni modifica el directorio de datos. `config show` y `config subagents` inician la App y leen la configuración aceptada.

| Directorio o archivo de recursos | Qué contiene                                                                                                                |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `models/*.yaml`                  | [Conexiones con proveedores, credenciales y ajustes de las solicitudes](models-and-authentication.md#model-file-reference)  |
| `agents/*.yaml`                  | [Instrucciones, selección de Modelo, capacidades y subagentes](agents-and-subagents.md#agent-file-reference)                |
| `web_providers/*.yaml`           | [Cuentas reutilizables de búsqueda y extracción web desde el anfitrión](native-and-web-tools.md#web-provider-accounts)      |
| `subscription_groups/*.yaml`     | [Grupos ordenados de cuentas de suscripción](models-and-authentication.md#account-store-locations)                          |
| `projects/*.yaml`                | [Raíces de trabajo, Dispositivos vinculados y valores predeterminados](environments-and-projects.md#project-file-reference) |
| `devices/*.yaml`                 | [Conexiones a Dispositivos Envd remotos](environments-and-projects.md#add-device-bindings)                                  |
| `mcp/*.yaml`                     | [Definiciones de servidores MCP](mcp.md#mcp-field-reference)                                                                |
| `subagents/*.md`                 | [Subagentes ligeros en Markdown](agents-and-subagents.md#write-a-markdown-subagent)                                         |
| `AGENTS.md`                      | [Instrucciones globales para agentes](agents-and-subagents.md#instructions-and-guidance)                                    |

## Prioridad y aplicación de los ajustes

Las conversaciones nuevas resuelven los valores predeterminados en este orden: **selección explícita en la CLI o la interfaz → valores del Proyecto → valores del Agente → `defaults` del archivo raíz**. Las Ejecuciones activas conservan la configuración con la que iniciaron. Los cambios se aplican en las siguientes.

Harness UI usa `run_configuration.private_network_access: allow_local` de forma predeterminada para que los chats nativos puedan acceder a modelos y herramientas locales. Usa `deny` en la configuración raíz para limitar las conexiones directas a direcciones públicas. Un recurso YAML de Agent puede definir `private_network_access` en el nivel superior. El mismo campo en la configuración del Thread tiene prioridad; usa `null` para heredar el valor. Los cambios se aplican a Runs posteriores.

## Archivo raíz mínimo

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## Herramientas y subagentes integrados

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` y `enable_codeact`: Interruptores globales que rigen tanto las selecciones automáticas como las explícitas de los Agentes.
- `tools.ask_user_question_mode`: `async` (predeterminado) permite que los Agentes interactivos sigan trabajando mientras respondes en la [WebUI](webui.md#pending-questions-approvals-and-external-results) o [la terminal](everyday-use.md#approvals-and-questions). Usa `sync` si las preguntas deben pausar la Ejecución. En la WebUI puedes cambiar el modo en **Settings → Chats**.
- `tools.execution`: Con `mode: auto` (predeterminado), las herramientas del host que lo admitan, como CodeAct y las llamadas MCP posteriores, pasan a segundo plano tras cinco segundos. Se aplica a los agentes nativos y a los agentes ACP. Con `mode: inline`, el agente sigue esperando; las llamadas de Shell basadas en procesos se transfieren igualmente tras `foreground_wait_seconds`.
- `input.steering_mode`: `immediate` (predeterminado) interrumpe la generación del modelo o libera las esperas de herramientas compatibles. `queued` entrega la indicación en el siguiente punto seguro.
- `agent_creation`: Define los Agentes y Modelos permitidos y predeterminados cuando un Agente inicia la creación. Las claves anteriores `subagents.dynamic.{allowed_models, default_model}` se incorporan a `agent_creation` al cargar la configuración, con comprobación de conflictos, y se migran automáticamente al guardar en la WebUI.

Los YAML de Modelos, Agentes nativos y Agentes ACP aceptan un `description` opcional de hasta 2048 caracteres. Indica para qué tareas resulta útil el recurso y guarda las instrucciones de ejecución en `instructions` del Agente.

## Atajo para revisar comandos del shell

Activa la revisión automática por un modelo de lenguaje de llamadas a `environment.shell_exec` en Ejecuciones raíz y secundarias:

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

Consulta [Configurar la revisión del shell](configuration-recipes.md#configure-shell-review) para ver los umbrales de aprobación y la vinculación con Codex Guardian.

## Recuperación de contexto

La recuperación automática de contexto está activada por defecto. Actúa cuando se supera la ventana de contexto del proveedor y funciona por separado de la compactación proactiva.

## Ajustes de visualización

Configura la apariencia y los sonidos de notificación de la instancia en `a13n-harness-ui.yaml` o **Settings → General**.

Para configurar la bandeja de entrada de toda la instancia (`inbox.enabled` e `inbox.auto_mark_read`, ambos en `true` por defecto), usa `a13n-harness-ui.yaml` o **Settings → Chats → Inbox**. Consulta [la bandeja de entrada](webui.md#read-your-inbox) para saber qué controla cada opción.

## Sugerencias de seguimiento

Abre **Settings → Chats → Context & follow-ups** y activa **Suggest follow-ups**. Después de una respuesta, puede aparecer una sugerencia en el cuadro de redacción vacío. Pulsa Tab para insertarla o Escape para descartarla. Tú decides si la envías.

Los chats nativos usan el modelo y el contexto de la última respuesta. Para los chats ACP, elige un **ACP follow-up model**. Harness UI envía al modelo un fragmento breve de la conversación, un resumen del hilo y sus tareas, y extractos seleccionados de la memoria habilitada. Si no hay texto escrito por el usuario, también envía un fragmento breve de las instrucciones globales para orientar la elección del idioma. Activa **Suggest follow-ups in Coordinator workers** si también quieres sugerencias en los chats de los Agentes supervisados. Los ajustes corresponden a `input_prediction.enabled`, `input_prediction.model` e `input_prediction.include_workers` en `a13n-harness-ui.yaml`.

## Títulos de chats

Abre **Settings → Chats → Chat titles** para elegir el modelo que genera los títulos o darle instrucciones como «Escribe en español y usa menos de cinco palabras». Las mismas instrucciones (`chat_title_instructions` en `a13n-harness-ui.yaml`) se aplican a los chats nuevos y a **Rename chat → Generate title**. Si desactivas los títulos automáticos, **Generate title** sigue disponible.

Cada solicitud de título envía al modelo hasta 4000 caracteres de tu `AGENTS.md` global como referencia. Sin instrucciones específicas, el título sigue el idioma de tus mensajes. Solo recurre a la preferencia de comunicación global cuando el idioma no está claro, por ejemplo, si envías únicamente una imagen.

Las pistas de URL para títulos de chat solo usan destinos públicos y respetan las reglas de hosts del Run, incluso si este permite el acceso a redes privadas.

## Retención de chats

Harness UI archiva los chats elegibles tras 30 días de inactividad y elimina de forma permanente los chats archivados elegibles después de 7 días. Puedes cambiar estos plazos en **Settings → Chats → Chat retention** o mediante `thread_retention.archive_after_days` y `thread_retention.delete_after_archive_days` en el YAML raíz. Cada opción admite un número entero positivo de días o `never`. La política guardada se aplica en el próximo ciclo de mantenimiento.

Se protegen los chats fijados o destacados, los elementos abiertos en **Needs you**, los chats con enlaces directos activos, los borradores sin enviar, los chats programados y el trabajo en curso. Consulta el plazo restante en **Archived chats**. Al restaurar un chat, se reinicia su plazo de inactividad.

## Memoria en archivos

Activa la memoria persistente global y de Proyecto mediante archivos Markdown en `memory/`:

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

Consulta los archivos de memoria y el historial de organización en el panel **Memory** de la WebUI.

## Comprensión multimedia y entrada de voz

- `media_understanding` (`image`, `audio`, `video`): IDs de Modelos alternativos guardados para cuando el Modelo activo no pueda leer el tipo de contenido de forma nativa. Consulta [Valores predeterminados para comprensión multimedia](models-and-authentication.md#media-understanding-defaults).
- `dictation`: Configura el dictado con una suscripción de Codex o un Modelo con entrada de audio en **Settings → Chats → Dictation**. Consulta [Entrada de voz](webui.md#voice-input).

## Entorno de ejecución de Envd local

Configura el ejecutable `a13n-envd` gestionado o personalizado, Computer Use local (`computer_use: true`) y el intervalo de monitoreo de recursos (`monitoring_interval_seconds: 60`, rango de 10 a 60) en `envd:` de `a13n-harness-ui.yaml`. Consulta [Administrar Envd local](environments-and-projects.md#manage-local-envd).

## Navegador del anfitrión

Para cambiar la ruta del ejecutable de Chromium o las opciones del sandbox, usa `browser:` en `a13n-harness-ui.yaml`. Consulta [Navegador del anfitrión](host-browser.md).

## Orígenes permitidos en la WebUI

Restringe las direcciones `Host` y `Origin` aceptadas cuando ejecutas la WebUI detrás de un proxy inverso:

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

El valor predeterminado `[]` permite solo la dirección en la que escucha el servidor. `["*"]` permite cualquier origen. Consulta [Proxies inversos](running-webui.md#reverse-proxies-and-public-addresses).

## Bot de la WebUI

Configura el Bot opcional de funcionamiento continuo en `webui.bot:` de `a13n-harness-ui.yaml`. Consulta [Bot](bot.md).

## Servidores MCP gestionados por el anfitrión

- `mcp.host_owned_servers`: IDs de servidores MCP cuyos clientes permanecen activos entre Ejecuciones.
- `mcp.protocol_overrides`: Asocia IDs de servidores con `auto`, `legacy` o `2026-07-28`.

## Almacén de objetos

Harness UI mantiene automáticamente un almacén de objetos local por Hilo (`ObjectStoreSettings` en `HarnessUiSettings` si integras la aplicación). `object_ref_tools` permite reutilizar contenido multimedia y resultados grandes entre llamadas sin repetir los datos en base64 en el historial del modelo.

## Retención de detalles de subagentes

Harness UI conserva durante siete días, por defecto, el historial detallado y el punto de control que permite reanudar un subagente que ya ha terminado. Después, puedes seguir consultando su estado, cualquier error y la respuesta final guardada. Para continuar el trabajo, delega en un nuevo subagente y dale la respuesta guardada como contexto.

En el archivo YAML raíz, indica un número entero positivo de días o usa `"never"` para desactivar la caducidad. Reinicia Harness UI para que se aplique el cambio.

```yaml
process:
  subagent_detail_retention_days: "never"
```
