---
title: Configura un agente
description: Gestiona revisiones inmutables de agentes, configura permisos de herramientas y la revisión de riesgos mediante un LLM, vincula subagentes, activa la compactación de contexto y configura plugins en Service.
---

Configura las capacidades en un borrador del agente desde Console (o [Agent Composer](agent-composer.md)). Valida y publica una revisión numerada (`POST /api/v1/agents/{agent_id}/revisions`) y pruébala antes de establecerla como predeterminada.

## Configuración del agente

<span id="configuration-fields"></span>

| Capacidad                                                 | Campos de `config` del agente                                                        | Guía                                                                |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------- |
| Modelo e instrucciones                                    | `model`, `instructions`, `model_settings`, `model_characteristics`                   | [Modelos](models.md)                                                |
| Herramientas y conexiones                                 | `toolsets`, `connection_tools`, `tool_search`                                        | [Herramientas y conexiones](tools.md)                               |
| Skills                                                    | `skills: [{skill_id, revision_id}]`                                                  | [Skills](skills.md)                                                 |
| Herramientas del cliente y preguntas                      | `client_tools`, `user_questions`                                                     | [Herramientas del cliente y preguntas](#client-tools-and-questions) |
| Delegación                                                | `subagents`                                                                          | [Subagentes](#subagents)                                            |
| Revisión y modelos alternativos para contenido multimedia | `reviewer`, `media_understanding`                                                    | [Análisis de contenido multimedia](models.md#media-understanding)   |
| Contrato de salida y reintentos                           | `output_spec` (JSON Schema, `variants` o `alternatives`), `retries: {tools, output}` | [Opciones de ejecución](execution-options.md)                       |
| Entorno predeterminado                                    | `default_environment_template_id` o `default_environment_id`, `lazy_environment`     | [Entornos](environments.md)                                         |
| Memoria y compactación                                    | `memory`, `memory_mounts`, `background_compaction`                                   | [Memoria](memory.md), [Compactación](#context-compaction)           |
| Plugins de ejecución                                      | `plugins`                                                                            | [Configurar plugins](#configure-plugins-in-console)                 |

Usa un [modelo en tiempo real](realtime.md) como modelo principal de un agente de voz. Elige modelos que no sean en tiempo real para los subagentes, `reviewer` y `media_understanding`. Para tareas que puedan avanzar en segundo plano durante una llamada, usa subagentes `async` con modelos de texto. Si habilitas la creación dinámica de subagentes, asigna a `subagents.dynamic.default_model` una clave de `allowed_models` que corresponda a un modelo que no sea en tiempo real.

## Permisos de herramientas

<span id="set-approvals-and-automatic-review"></span>

Asigna `allow`, `ask`, `review`, `deny` o `inherit` a `toolsets.<toolset>.tools.<tool>.permission` y a `connection_tools[].permission` (usa `permissions` para definir excepciones por herramienta):

- **`ask`:** Pausa la ejecución con el estado `waiting` (`pending.approvals`).
- **`review`:** Evalúa el riesgo (`low`..`extra_high`) con el modelo `reviewer` configurado y aplica tu política de umbrales: denegar o solicitar aprobación humana. Por defecto, deniega `extra_high` y solicita aprobación si falla la revisión.

En el JSON de configuración del agente, establece `respect_mcp_annotations: true` para tener en cuenta las anotaciones del servidor MCP en las herramientas con permiso `inherit`. Las herramientas con `readOnlyHint: true` se ejecutan sin aprobación. Entre las demás, las que tienen `destructiveHint: true` solicitan aprobación. Las herramientas sin ninguna de estas anotaciones conservan los valores predeterminados de su origen. El valor predeterminado de la opción es `false`. Los permisos explícitos siempre tienen prioridad.

## Herramientas del cliente y preguntas

Declara en `client_tools` las herramientas que ejecuta la aplicación y activa `user_questions: true` para habilitar `ask_user_question`:

```json
{
  "user_questions": true,
  "client_tools": [{
    "name": "open_ticket",
    "description": "Open a support ticket in the customer's CRM.",
    "parameters_json_schema": {
      "type": "object",
      "properties": {"title": {"type": "string"}},
      "required": ["title"]
    }
  }]
}
```

En ambos casos, la llamada queda en `pending.calls` y la ejecución se pausa. Ejecuta la herramienta o responde a la pregunta en tu aplicación y [reanuda la ejecución en espera](agents-and-runs.md#resume-a-waiting-run).

Activa `async_user_questions: true` para habilitar `ask_user_question_async`. Console muestra las preguntas abiertas encima del campo de mensaje mientras continúa la ejecución. Para las herramientas de la aplicación, establece `"mode": "async"` en el elemento correspondiente de `client_tools`. Envía los resultados mediante el [endpoint de respuesta a ejecuciones de herramientas](execution-options.md#retained-tool-executions). Ambas funciones requieren activación explícita. El modo predeterminado de las herramientas del cliente y la salida terminal `output.kind: "client_tool"` son bloqueantes.

## Subagentes

Vincula agentes del espacio de trabajo como subagentes `async` (la opción predeterminada, que crea hilos secundarios en la misma sesión mediante [herramientas de delegación asíncrona](../a13n-harness/delegation-and-codeact.md#asynchronous-children)) o `inline`. Si lo necesitas, habilita `spawn_subagent` para crear subagentes bajo demanda:

```json
{
  "subagents": {
    "mode": "async",
    "named": {
      "researcher": {
        "agent_id": "ap_...",
        "description": "Finds and summarizes sources.",
        "usage_limits": {"request_limit": 20},
        "environment": {"mode": "shared"}
      }
    },
    "dynamic": {"enabled": true}
  }
}
```

Para la delegación asíncrona, establece `environment.mode` en `"shared"`, `"dedicated"` (con `template_id`) o `"none"`.

## Compactación de contexto

La compactación síncrona y la recuperación automática tras exceder el límite de contexto están activadas de forma predeterminada. Activa el resumen no bloqueante en segundo plano en **Advanced → Context compaction**:

```json
{"background_compaction": {"enabled": true, "blocking_threshold": 0.95}}
```

## Configura plugins en Console

En **Capabilities → Plugins → Add plugin**, selecciona una fábrica de plugins que el operador haya habilitado en `plugins.keys` (`GET /api/v1/plugins`), asigna un nombre único a la instancia, ajusta su configuración y guarda la revisión.

## Reutiliza contenido multimedia entre herramientas

Habilita la biblioteca de objetos privada del hilo (`{"toolsets": {"object_store": {"enabled": true}}}`) para que las capturas de pantalla y los resultados binarios de las herramientas reciban referencias `a13n-object://obj_...` (`asset_ref`, `asset_store`, `asset_list`, `asset_info`, `asset_delete`). Con [Object Reference Transport](../a13n-harness/capabilities.md#object-reference-transport), puedes pasar estos objetos directamente a las herramientas MCP que admiten base64 y que hayas habilitado en `config.object_ref_tools`, sin enviar los datos en base64 de ida y vuelta como tokens del modelo.
