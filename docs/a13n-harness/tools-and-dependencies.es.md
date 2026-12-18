---
title: Herramientas y dependencias
description: Registra funciones tipadas de Python como herramientas en capacidades, consulta RunContext[AgentContext] y vincula de forma segura servicios de aplicación por ejecución.
---

Expón funciones tipadas de Python o corrutinas asíncronas al modelo: regístralas en una `Capability` y pásala a `HarnessBuilder().build(...)`. Pydantic AI genera el JSON Schema y valida los argumentos. Harness aplica los límites de salida y administra el ciclo de vida de la ejecución.

## Ejecutar una función como herramienta sin conexión

Guarda este ejemplo autónomo como `tools_example.py` y ejecuta `uv run python tools_example.py`:

```python title="tools_example.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)


def double(value: int) -> int:
    """Return twice the supplied integer."""
    return value * 2


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str | DeltaToolCalls]:
    del info
    results = [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "double"
    ]
    if results:
        yield f"Result: {results[-1]}"
    else:
        yield {
            0: DeltaToolCall(
                name="double", json_args='{"value": 4}', tool_call_id="call-double"
            )
        }


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(Capability(id="math", tools=[double]),),
    )
    result = await executable.run("Double four.")
    print(result.output_or_raise())  # Result: 8


if __name__ == "__main__":
    asyncio.run(main())
```

Las anotaciones de tipo definen los parámetros visibles para el modelo; la cadena de documentación explica cuándo debe llamar a la herramienta. Para grupos más grandes, envuelve las funciones en `FunctionToolset([...], id="...")` de `pydantic_ai.toolsets` dentro de `Capability(toolsets=[...])`.

## Acceder a la ejecución actual

Declara `ctx: RunContext[AgentContext]` como primer parámetro si la herramienta necesita la identidad de ejecución, el entorno, los plugins, el estado o metadatos JSON acotados. Harness inyecta `ctx` automáticamente y lo mantiene fuera del esquema del modelo:

```python
from a13n_harness import AgentContext, RunBindings
from pydantic_ai import RunContext


def request_label(ctx: RunContext[AgentContext]) -> str:
    """Return the application's label for this request."""
    label = ctx.deps.metadata.get("request_label", "unlabeled")
    if not isinstance(label, str):
        raise TypeError("request_label must be a string")
    return label


# Pass per-Run JSON metadata via RunBindings:
# bindings = RunBindings.embedded(metadata={"request_label": "support-triage"})
```

`ctx` expone los mensajes, el uso y los límites; `ctx.deps` (`AgentContext`) expone `run_id`, `thread_id`, `instance`, `environment`, `plugins`, `state` y `metadata`. Mantén las credenciales y los clientes activos fuera de `metadata` y `HarnessState`.

## Proporcionar una dependencia activa de la aplicación

Harness fija el tipo de dependencias de Pydantic AI en `AgentContext`. Omite `deps_type` personalizado. Elige cómo vincular el servicio según el ciclo de vida del ejecutable:

| Patrón de aplicación                       | Cómo proporcionar la dependencia                                                                                                                                       |
| ------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Construir un ejecutable por solicitud      | Captura el servicio autorizado en el ámbito de la función de herramienta                                                                                               |
| Reutilizar un ejecutable entre solicitudes | Resuelve un servicio nuevo con `AbstractCapability[AgentContext].for_run(ctx)` o un [plugin de Harness](plugins.md#plugin-lifecycle) (`ctx.deps.plugins.require(...)`) |
| Usar una integración incorporada           | Pasa su campo tipado de `RunBindings` (como `environment`, `web` o `document_converter`)                                                                               |

Para un ejecutable que atienda una sola solicitud, captura el servicio autorizado de antemano en la función y limita las transacciones de base de datos a cada consulta de la herramienta:

```python
from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability


async def inspect_inventory(inventory, model):
    async def stock_count(sku: str) -> int:
        """Look up stock for one product in the current authorized inventory."""
        return await inventory.stock_count(sku)

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=model,
        capabilities=(Capability(id="inventory", tools=[stock_count]),),
    )
    return await executable.run("Check stock for SKU-123")
```

## Vías de ejecución, reintentos y límites de salida de herramientas

| Acción                                                             | Integración                                                                              |
| ------------------------------------------------------------------ | ---------------------------------------------------------------------------------------- |
| Ejecutar código Python de confianza de la aplicación               | Función Python en `Capability(tools=[...])`                                              |
| Editar archivos o ejecutar comandos bajo la política del sandbox   | [Herramientas gestionadas](managed-tools.md) y [Entornos](environments.md)               |
| Llamar a servidores de herramientas externos                       | [MCP](mcp.md)                                                                            |
| Suspender para recibir aprobación humana o ejecutar en la interfaz | [Intervención humana](human-in-the-loop.md) o [Herramientas de cliente](client-tools.md) |
| Orquestar varias herramientas en Python                            | [Delegación y CodeAct](delegation-and-codeact.md)                                        |

Los fallos de validación de argumentos devuelven al modelo mensajes estructurados de reintento, hasta el límite `AgentSpec.retries`. Antes de repetir una mutación no idempotente, comprueba el estado externo. Las salidas demasiado grandes se acotan automáticamente antes de incorporarlas al historial del modelo.
