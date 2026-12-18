---
title: Capacidades
description: Compón funciones modulares de los agentes de Harness, como herramientas de archivos, búsqueda web, revisión de shell, estado de trabajo, detección de bucles y capacidades personalizadas.
---

Una **capacidad** añade una función a un agente: herramientas, instrucciones, contexto, memoria o puntos de extensión del ciclo de vida. Compón las capacidades al construir el ejecutable y proporciona los clientes de cada solicitud en `RunBindings`.

## Añadir una capacidad personalizada

Guarda el ejemplo como `capability_demo.py` y ejecuta `uv run python capability_demo.py`:

```python title="capability_demo.py"
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from a13n_harness import AgentContext, AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


@dataclass(kw_only=True)
class PolicyInstructionsCapability(AbstractCapability[AgentContext]):
    instructions: str
    id: str | None = "policy-instructions"

    @classmethod
    def get_serialization_name(cls) -> str:
        return "policy_instructions"

    def get_instructions(self) -> str:
        return self.instructions


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del messages, info
    yield "Capability instructions received."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(PolicyInstructionsCapability(instructions="Explain assumptions."),),
)


async def main() -> None:
    result = await executable.run("Check the setup.", bindings=RunBindings.embedded())
    print(result.output_or_raise())


asyncio.run(main())
```

## Orígenes de composición

| Origen                       | Cómo incorporarlo                                                                  |
| ---------------------------- | ---------------------------------------------------------------------------------- |
| Aplicación Python            | `HarnessBuilder.build(..., capabilities=...)`                                      |
| `AgentSpec` portable         | `AgentSpec.capabilities` (especificaciones serializadas de capacidades integradas) |
| Plugin de Harness habilitado | Devuelve las instancias desde `plugin.get_capabilities()`                          |
| MCP por ejecución            | `RunBindings.capabilities` (composición de MCP)                                    |

Pasa los clientes de cada función (como `web`, `document_converter`, `skill_selection` y `task_state`) en sus campos tipados de `RunBindings`.

## Capacidades integradas

| Categoría                    | Capacidades                                                                     | Guía                                                      |
| ---------------------------- | ------------------------------------------------------------------------------- | --------------------------------------------------------- |
| Entornos y archivos          | `DynamicEnvironmentCapability`, `FileContextCapability`                         | [Entornos](environments.md)                               |
| Contexto y estado de trabajo | `RuntimeContextCapability`, `WorkingStateCapability`, `CompactionCapability`    | [Contexto y estado de trabajo](context.md)                |
| Delegación y CodeAct         | `SubagentCapability`, `CodeActCapability`                                       | [Delegación y CodeAct](delegation-and-codeact.md)         |
| Habilidades y memoria        | `SkillsCapability`, `FileMemoryCapability`, `RecordMemoryCapability`            | [Habilidades](skills.md), [Memoria](memory.md)            |
| Web y MCP                    | `WebCapability`, `ToolSearchCapability`                                         | [MCP](mcp.md), [Búsqueda de herramientas](tool-search.md) |
| Seguridad y control          | `LoopDetectionCapability`, `ShellReviewCapability`, `UserInteractionCapability` | [Intervención humana](human-in-the-loop.md)               |

## Detectar bucles de acciones repetidas

Añade `LoopDetectionCapability` para detectar llamadas reiteradas a herramientas, resultados idénticos, patrones alternantes o texto repetido:

- `action="nudge"` (predeterminado): pide al modelo que cambie de enfoque.
- `action="error"`: marca de inmediato la ejecución como fallida al detectar un bucle.
- Para bucles de sondeo legítimos, eleva los umbrales o establece `repeated_call_threshold=None` o `repeated_result_threshold=None`.

## Reutilizar el contenido multimedia original con Object Store

Conecta un Object Store para guardar una sola vez las salidas voluminosas de herramientas y el contenido multimedia binario. Pasa referencias compactas entre turnos y evita repetir cargas en base64 en el historial de conversación.

### Transporte de referencias a objetos

Habilita el transporte de referencias para herramientas concretas con las reglas de `object_ref_tools`, que admiten nombres exactos y comodines `*`. Harness vuelve a convertir las referencias en cadenas base64 al ejecutar la herramienta, después de verificar permisos y aprobaciones. Así mantiene ligeros el historial y las tarjetas de aprobación.

Para configurar el host, consulta [Harness UI](../a13n-harness-ui/configuration.md#object-store) y [Service](../a13n-service/agent-configuration.md#reuse-media-between-tools).
