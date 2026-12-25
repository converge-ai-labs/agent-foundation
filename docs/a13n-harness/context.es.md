---
title: Contexto y estado de trabajo
description: Inyecta contexto dinámico de ejecución y del espacio de trabajo, administra notas y listas de tareas persistentes y compacta historiales de conversación largos.
---

Las capacidades de contexto enriquecen cada solicitud al modelo, el estado de trabajo conserva tareas y notas estructuradas entre turnos y la compactación mantiene las conversaciones largas dentro de la ventana de contexto del modelo.

## Elegir el mecanismo adecuado

| Necesidad                                                    | Mecanismo                                                               |
| ------------------------------------------------------------ | ----------------------------------------------------------------------- |
| Hora actual, uso o metadatos de ejecución                    | `RuntimeContextCapability`                                              |
| Estructura del espacio de trabajo o `AGENTS.md` del proyecto | `WorkspaceOutlineCapability` y `FileContextCapability`                  |
| Tareas y notas entre turnos                                  | [Estado de trabajo](#working-state) (`WorkingStateCapability`)          |
| Historial más corto para hilos largos                        | `CompactionCapability`, `HandoffCapability` o `executable.compact(...)` |
| Recuperación tras exceder el contexto del proveedor          | Recuperación de contexto (habilitada por defecto)                       |
| Conocimiento duradero compartido entre hilos                 | [Memoria en archivos o registros](memory.md)                            |

## Inyección de contexto integrada y personalizada

Añade capacidades integradas de contexto del espacio de trabajo en `HarnessBuilder` o implementa `AbstractModelContextCapability`. Usa `request.history.matches_latest(block)` para añadir los bloques estáticos solo cuando cambien:

```python
from a13n_harness.capabilities import (
    FileContextCapability,
    RuntimeContextCapability,
    WorkspaceOutlineCapability,
)
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
)


class WorkspaceGuide(AbstractModelContextCapability):
    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        block = ModelContextBlock(
            source_id="example.guide",
            key="workspace",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="Workspace guidance: run focused tests before committing.",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
```

`FileContextCapability` carga el `AGENTS.md` de la raíz del espacio de trabajo una vez por ejecución lógica y detecta los `AGENTS.md` de directorios hijos inmediatos y las referencias a puntos de entrada en `.agents/skills`.

## Estado de trabajo

`WorkingStateCapability` guarda las notas estructuradas y las listas de tareas dentro de `HarnessState`. Así sobreviven a turnos, puntos de control y compactaciones sin engrosar el historial de mensajes en bruto. Usa [Memoria](memory.md) cuando necesites compartir información entre hilos independientes.

## Configuración de la ejecución y reglas de hosts

Pasa `RunConfiguration` en `RunBindings` para compartir ajustes de extensiones y una lista de hosts HTTP(S) autorizados entre herramientas y plugins:

Las ejecuciones del SDK usan `private_network_access="deny"` de forma predeterminada y solo se conectan directamente a direcciones públicas. Para Ollama, un servidor de desarrollo o un endpoint MCP locales, pasa `RunBindings(configuration=RunConfiguration(private_network_access="allow_local"))`. `allowed_hosts` se aplica por separado; las direcciones conocidas de metadatos de nube siguen bloqueadas en conexiones directas.

### Reglas de hosts y expresiones regulares

`allowed_hosts=None` permite todos los hosts y un conjunto vacío los deniega todos. Cada entrada debe coincidir con el nombre de host normalizado completo (`re.fullmatch`), ya sea un nombre exacto o un patrón `regex:`:

```python
from a13n_harness import RunBindings, RunConfiguration

configuration = RunConfiguration(
    allowed_hosts={
        "api.vendor.example",
        r"regex:(api|docs)\.example\.com",
        r"regex:(?:[a-z0-9-]+\.)*assets\.example\.com",
    },
    extensions={"example.reader": {"images": True}},
)
bindings = RunBindings.embedded(configuration=configuration)
```

## Filtros

Los filtros transforman las solicitudes salientes al modelo sin modificar el historial guardado:

- **Filtro de arranque en frío:** Tras un período de inactividad, recorta cadenas demasiado largas en resultados antiguos de herramientas ya consumidos. Excluye los archivos `SKILL.md` leídos.
- **Filtro de preparación de imágenes:** Aplica los límites de `model_characteristics.image_input`: cantidad, proporción de retención, máximo de bytes en base64 y política de GIF.

## Compactar hilos largos

Elige una compactación automática durante la ejecución, un traspaso explícito iniciado por el agente o una compactación iniciada por el host entre ejecuciones:

```python
from a13n_harness.capabilities import (
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
)

# 1. Automatic compaction during a Run (defaults to 90% of context_window_tokens):
compaction = CompactionCapability(CompactionPolicy(trigger_tokens=100_000))

# 2. Agent-called summarize tool:
handoff = HandoffCapability()

# 3. Host-triggered out-of-band compaction on a settled checkpoint between Runs:
# compacted = await executable.compact(previous_state=saved_state)
```

Para sugerir un resumen antes de una tarea nueva, pasa `RunBindings.embedded(task_summary_reminder="initial_input")`. `HandoffConfiguration.new_task_summary_reminder_threshold` usa `0.50` de la ventana de contexto del modelo por defecto. Establécelo en `None` para desactivar el recordatorio inicial de ese agente. `summary_reminder_tokens` controla por separado los recordatorios tras los resultados de herramientas, y `include_summary_reminder=False` desactiva ambos.

Después de resumir el historial, Harness conserva las notas y tareas vigentes en el `HarnessState` compactado y emite `CompactionSummaryEvent`. Los hosts que realizan compactación en segundo plano por separado también pueden pasar `compaction_result` junto con `previous_state` a `run()` o `stream()`.
