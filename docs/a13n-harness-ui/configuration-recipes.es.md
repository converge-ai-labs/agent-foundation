---
title: Recetas de configuración habituales
sidebarTitle: Recetas habituales
description: Usa ejemplos YAML de Harness UI para configurar Agentes predeterminados, presupuestos de razonamiento y contexto, gateways propios, subagentes, revisión del shell, MCP y habilidades.
---

Ejecuta `a13n-harness-ui config path` para ubicar el archivo raíz de configuración (por defecto `~/.a13n-harness-ui/a13n-harness-ui.yaml`). Aplica las recetas según el directorio donde se encuentra ese archivo y verifica el resultado con `a13n-harness-ui config validate`.

## Cambiar el Agente o el Modelo predeterminado, o el presupuesto de contexto

Fija el Agente predeterminado para conversaciones nuevas en `a13n-harness-ui.yaml` (`defaults: {agent: agent-coder}`). Guarda una clave de API (`a13n-harness-ui auth key set key-primary`) y un archivo de Modelo en `models/`:

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  credential_ref: key-primary # or env: OPENAI_API_KEY
settings:
  thinking: high
model_characteristics:
  context_window_tokens: 128000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

Asigna `model: model-primary` en el YAML del Agente (`agents/coder.yaml`). Si el Proyecto recuerda otro Modelo, ejecuta `/model default` en la TUI para volver al del Agente.

## Conectar un gateway compatible con OpenAI

Usa `openai-chat:` (o `openai-responses:` si el gateway lo admite) y define la URL del endpoint en `model_configuration.base_url`:

```yaml title="models/compatible.yaml"
schema_version: "1"
kind: model
id: model-compatible
name: Compatible API
route: openai-chat:your-model-id
authentication:
  kind: api_key
  credential_ref: key-compatible
model_configuration:
  base_url: https://api.example.com/v1
settings: {}
```

## Configurar la revisión de comandos del shell

Configura un Modelo revisor (o TypeSafe Jev) para que evalúe las llamadas a `environment.shell_exec` antes de que se ejecuten, tanto en la Ejecución raíz como en las secundarias. Consulta el [atajo para revisar comandos del shell](configuration.md#shell-review-shortcut):

```yaml title="a13n-harness-ui.yaml — merge into security"
security:
  shell_review:
    enable: true
    risk_threshold: extra_high
    model: model-review
    on_flagged: approval_required
    on_error: allow
```

Para usar TypeSafe Jev como `model-review`, guarda un Modelo con `route: typesafe:jev-latest` y `authentication: {kind: api_key, env: TYPESAFE_API_KEY}`.

## Usar las anotaciones de herramientas MCP para pedir aprobación

Agrega al Agente la capacidad de permisos para pedir aprobación antes de ejecutar herramientas que el servidor MCP marque como destructivas. Si el Agente ya tiene `ToolPermissionsCapability`, incorpora el ajuste allí:

```yaml
capabilities:
  - capability: ToolPermissionsCapability
    configuration:
      respect_mcp_annotations: true
```

De forma predeterminada el ajuste es `false`. Al activarlo, los permisos heredados permiten las herramientas con `readOnlyHint: true` y piden aprobación para las que llevan `destructiveHint: true`, salvo que también estén marcadas como de solo lectura. Las demás mantienen los permisos predeterminados de su origen. Usa reglas explícitas para aplicar tu política: las anotaciones del servidor son orientativas.

## Activar subagentes incluidos, servidores MCP y habilidades

- **Subagentes incluidos (`explorer`, `code-reviewer`, `executor`):** Incorpora `subagents: {include: [explorer, code-reviewer]}` en `a13n-harness-ui.yaml`. Usa `[]` para desactivar la inclusión automática y `a13n-harness-ui config subagents --format json` para revisar la configuración.
- **Servidor MCP y habilidades de un Agente:** Registra `mcp/docs.yaml` (consulta la [guía de MCP](mcp.md)) e incorpora `mcp_servers` y `skills` en el YAML del Agente. Guarda los archivos `SKILL.md` en `.agents/skills/<name>/`; consulta [Habilidades](skills-and-content-plugins.md):

```yaml title="agents/coder.yaml — merge into existing Agent"
mcp_servers: [mcp-docs]
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: true}
  - capability: skills
    configuration: {}
```

## Ajustar la vista, los tiempos de espera de herramientas y los Proyectos con varias raíces

```yaml title="a13n-harness-ui.yaml — merge into display and tools"
display:
  theme: dark
  mode: detailed
  show_status: true
  max_tool_result_lines: 15
  max_tool_argument_chars: 8192
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 300
  enable_codeact: true
```

Si trabajas con varios repositorios, define las raíces en orden en `projects/*.yaml` (consulta [Proyectos](environments-and-projects.md#project-file-reference)). Si un cambio no se aplica, comprueba `config path` y ejecuta `config validate`: si una edición no es válida, sigue activa la última configuración aceptada, así que conserva el directorio de datos. Consulta `/status` para detectar ajustes que tengan prioridad e inicia una nueva Ejecución.
