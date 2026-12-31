---
title: Agentes y subagentes
description: Define Agentes personalizados en YAML y subagentes ligeros en Markdown, con instrucciones específicas, modelos heredados o propios y permisos de herramientas acotados.
---

Un **Agente** (`agents/*.yaml`) combina un Modelo con instrucciones, capacidades y, opcionalmente, subagentes. Empieza con un Agente raíz y agrega subagentes integrados, dinámicos o personalizados cuando quieras delegar tareas concretas.

## Crea un Agente a partir de archivos

Ejecuta `a13n-harness-ui config path` para localizar tu directorio de configuración (normalmente `~/.a13n-harness-ui/`).

1. **Crea un Modelo** (o reutiliza el ID de uno existente de la [configuración inicial](setup.md)):

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. **Crea el Agente raíz** en `agents/coder.yaml`:

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **Valida la configuración e inicia el Agente:**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

Para usarlo como Agente predeterminado, agrega `defaults: {agent: agent-coder}` a `a13n-harness-ui.yaml`.

## Agrega un Agente ACP externo

En el asistente de configuración de la WebUI, abre **External CLI agents (ACP)** y elige Antigravity, Claude Code, Codex u otra opción preconfigurada. También puedes agregar un Agente ACP desde **Settings → Agents** o ejecutar `a13n-harness-ui setup` en una terminal. Para usar `agy acp`, instala la [CLI de Antigravity](https://antigravity.google/docs/getting-started?tab=cli) en el Host de Harness UI.

Para Claude Code y Codex, un adaptador instalado en el `PATH` del Host tiene prioridad. Cuando aparezca **Can run with npx**, elige **Check connection** para iniciar el adaptador. La primera comprobación puede descargar el paquete y tardar unos minutos. Ambos adaptadores incluyen su propia CLI. El de Claude Code requiere Node.js 22 o posterior.

| Opción preconfigurada                                                  | Instala el adaptador en el Host de Harness UI          | Ejecutable ACP     |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

Si instalaste una versión anterior del adaptador de `@zed-industries`, reemplázala por el paquete de la tabla. Los adaptadores nuevos conservan los nombres de los ejecutables, así que uno antiguo en el `PATH` sigue teniendo prioridad sobre `npx`. Si el recurso define un comando personalizado para el paquete anterior, actualízalo o elimínalo para volver a la detección automática. Sigue las indicaciones de inicio de sesión que muestra la comprobación de conexión. Si la comprobación o el inicio de sesión demora demasiado, elige **Cancel** y luego **Check again** para consultar el estado actual de la CLI. Ejecuta los comandos de inicio de sesión en una terminal del Host de Harness UI; en Windows, usa PowerShell. Si el inicio de sesión por terminal requiere variables de entorno adicionales, sigue las instrucciones del propio adaptador.

El adaptador actual de Claude Code sigue la configuración de instrucciones de proyecto de Claude. Si el proyecto tiene ambos archivos y quieres que Claude use `AGENTS.md` junto con `CLAUDE.md`, agrega `@AGENTS.md` a `CLAUDE.md`.

## Define los valores predeterminados de un Agente ACP externo

En la WebUI, abre **Settings → Agents**, selecciona el Agente ACP guardado y elige **Load options** en **Default options**. El catálogo usa el espacio de trabajo del Proyecto predeterminado, que puede proporcionar sus propias credenciales aunque la comprobación en el Host solicite iniciar sesión. Al cambiar de modelo, se actualizan las opciones que dependen de él, como los niveles de razonamiento. Para quitar un ajuste, selecciona **Agent default** y guarda los cambios.

También puedes editar `default_options` en el recurso de `acp_agents/`. Usa los IDs y valores que indique tu Agente, por ejemplo:

```yaml
default_options:
  mode: plan
```

Estos valores inicializan las sesiones nuevas de la WebUI y la terminal, incluidas las que se inician para workers. Las opciones específicas de cada conversación tienen prioridad, y las conversaciones en las que ya se envió un mensaje conservan sus opciones guardadas. Si el Agente deja de ofrecer un valor predeterminado, las sesiones nuevas usan el valor actual del agente ACP externo para esa opción.

## Subagentes integrados

Harness UI incluye tres subagentes que se configuran en el **YAML principal** (`a13n-harness-ui.yaml`):

| Nombre          | Función                                                     |
| --------------- | ----------------------------------------------------------- |
| `explorer`      | Localizar implementaciones e informar en qué archivos están |
| `code-reviewer` | Revisar cambios y señalar defectos relevantes               |
| `executor`      | Completar una tarea acotada con un resultado claro          |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

Los subagentes integrados heredan el Modelo, las capacidades y las herramientas visibles del Agente padre. Consúltalos con `a13n-harness-ui config subagents`. Para asociar un solo rol integrado a un Agente, agrega `- markdown: subagent-builtin-explorer` a la lista `subagents` de ese Agente.

## Subagentes dinámicos y entrega de resultados

Habilita `spawn_subagent` para que una conversación raíz pueda crear, cuando lo necesite, subagentes específicos para una tarea. Estos subagentes usan el Modelo de la conversación actual y no pueden delegar en otros subagentes:

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- Los subagentes declarados y los dinámicos pueden usar el Modelo efectivo del Agente padre aunque `agent_creation.allowed_models` esté vacío. Agrega IDs de Modelos a `allowed_models` para ofrecer más opciones. Si quieres usar otro Modelo cuando `spawn_subagent` omite `model`, asigna uno de esos IDs a `agent_creation.default_model`.
- Usa **When to use** en un Modelo o Agente para indicar en qué tareas conviene usarlo. El Agente padre ve esa descripción al elegir un Modelo para un subagente dinámico o al delegar en un Agente declarado.
- Los subagentes dinámicos heredan las herramientas y el entorno del Agente padre, empiezan con un historial vacío y devuelven automáticamente su resultado final.
- Los Agentes gestionan los subagentes en ejecución con `subagent_info`, `wait_subagent`, `steer_subagent` y `resume_subagent`.

## Escribe un subagente en Markdown

Crea un archivo Markdown en `subagents/` si necesitas un subagente que comparta el Modelo y las capacidades del Agente padre, pero tenga instrucciones específicas o una lista acotada de herramientas:

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

Incluye la referencia en `agents/coder.yaml`:

```yaml
subagents:
  - markdown: subagent-investigator
```

## Usa un Agente existente como subagente

Si un subagente necesita su propio Modelo, capacidades o servidores MCP, defínelo en un archivo normal de `agents/*.yaml` y referéncialo por ID. Su `name` y sus `instructions` se toman de ese archivo:

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## Instrucciones y directrices

- **`instructions`:** se definen en el YAML del Agente.
- **`AGENTS.md` global:** se guarda en el directorio de configuración de Harness UI y se incorpora a las conversaciones raíz y a las de sus subagentes.
- **`AGENTS.md` del Proyecto:** se detecta automáticamente en la raíz del espacio de trabajo activo.

## Grupos de búsqueda de herramientas

Cuando un Agente tiene muchas herramientas, por ejemplo, porque usa servidores MCP con catálogos amplios, configura grupos `tool_search` en el Agente. Así los esquemas de las herramientas solo se incorporan cuando el Agente las busca, lo que reduce el consumo de tokens del prompt sin cambiar los permisos.

Para agrupar herramientas del host, elige **Navegador** o **Programaciones** en **Herramientas del host**. Cada dominio necesita un grupo propio sin otras fuentes. El grupo aparece solo en ejecuciones raíz que tienen acceso a esas herramientas. Por ejemplo, `tool_search.groups.web: {description: Browser automation, host: browser}` agrupa las herramientas del navegador bajo `web`; en una lista `tools` explícita, usa nombres como `web__browser_observe`.

## Referencia del archivo de Agente

| Campo                            | Valor predeterminado | Función                                                                                              |
| -------------------------------- | -------------------- | ---------------------------------------------------------------------------------------------------- |
| `id`, `name`                     | Obligatorio          | ID único con prefijo `agent-` y nombre visible                                                       |
| `model`                          | Obligatorio          | ID de un Modelo guardado                                                                             |
| `instructions`                   | `""`                 | Instrucciones sobre la función del Agente                                                            |
| `capabilities`                   | `[]`                 | Capacidades habilitadas (`dynamic_environment`, `web`, `skills`, etc.)                               |
| `tools`                          | `null`               | Lista opcional de nombres exactos para limitar las herramientas visibles                             |
| `subagents`                      | `[]`                 | Lista de subagentes en entradas `markdown:` o `agent:`                                               |
| `mcp_servers`, `harness_plugins` | `null`               | IDs de los servidores MCP seleccionados (`null` hereda los valores predeterminados) y de los plugins |
| `tool_search`                    | `null`               | Configuración opcional de la búsqueda por grupos de herramientas                                     |
