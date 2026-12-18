---
title: Herramientas de cliente
description: Declara herramientas de cliente externas en Harness, suspende la ejecución cuando se invoquen y reanuda el hilo tras recibir el resultado de la interfaz o del worker del cliente.
---

Usa herramientas de cliente para acciones que corresponden a otra aplicación, como abrir un documento en un editor, manejar una interfaz local o invocar una integración cuyas credenciales administra el cliente. Declara el nombre y el esquema JSON de la herramienta en Harness. Cuando el modelo la llama, la ejecución se suspende para que el host entregue la solicitud al cliente y después reanude con el resultado devuelto.

Para funciones Python en el propio proceso, usa [Herramientas y dependencias](tools-and-dependencies.md). Para preguntas estructuradas integradas, usa [Herramientas de intervención humana](human-in-the-loop.md).

## Declarar, suspender y reanudar sin conexión

Guarda el siguiente ejemplo como `client_demo.py` en tu entorno del [inicio rápido](getting-started.md):

```python
import asyncio

from a13n_harness import DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.tools import (
    ClientToolDefinition,
    ClientToolsCapability,
    ClientToolsetDefinition,
    ClientToolsSpec,
)
from a13n_harness.tools.client import client_tool_name
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


async def model_stream(messages, info):
    returns = [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    if returns:
        assert returns[-1].content == {"opened": True}
        yield "The client action finished."
    else:
        yield {
            0: DeltaToolCall(
                name="open_document",
                json_args='{"document_id":"guide"}',
                tool_call_id="external-1",
            )
        }


async def main():
    declaration = ClientToolsetDefinition(
        toolset_id="document-client",
        tools=(
            ClientToolDefinition(
                name="open_document",
                description="Open a document in the client application.",
                parameters_json_schema={
                    "type": "object",
                    "properties": {"document_id": {"type": "string"}},
                    "required": ["document_id"],
                    "additionalProperties": False,
                },
            ),
        ),
    )
    client_tools = ClientToolsCapability(
        spec=ClientToolsSpec(default_toolsets=(declaration,))
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=(client_tools,),
    )
    first = await executable.run("Open the guide", bindings=RunBindings.embedded())
    assert first.status == "suspended"
    assert first.state is not None and first.deferred is not None

    requests = first.deferred
    call = requests.calls[0].target_call
    assert client_tool_name(call, requests.metadata.get(call.tool_call_id, {})) == "open_document"
    assert call.args_as_dict() == {"document_id": "guide"}

    results = requests.build_results(calls={call.tool_call_id: {"opened": True}})
    resumed = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(requests, results),
    )
    assert resumed.thread_id == first.thread_id and resumed.run_id != first.run_id
    print(resumed.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Ejecuta `uv run --no-sync python client_demo.py` para mostrar `The client action finished.`:

1. `ClientToolsCapability` registra las declaraciones visibles para el modelo sin funciones de ejecución locales.
2. `first.deferred.calls` expone las llamadas pendientes del cliente junto con `first.state`. En el host, valida los argumentos con tu esquema antes de ejecutar el trabajo del cliente y guarda el punto de control junto con el lote pendiente ([Estado y reanudación](state-and-resume.md)).
3. `requests.build_results(...)` correlaciona los resultados por `tool_call_id` y `DeferredToolResume` inicia la ejecución de continuación. Para informar de un fallo del cliente, pasa `ToolFailed`:

```python
from pydantic_ai import ToolFailed

results = requests.build_results(
    calls={call.tool_call_id: ToolFailed("The client could not open the document.")}
)
```

## Definición, selección por ejecución y límites

Configura declaraciones estáticas al construir o deja que el host las sustituya por ejecución:

| Campo o límite                    | Valor o comportamiento                                                                                                                                           |
| --------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `default_toolsets`                | Declaraciones predeterminadas `()` que se usan si la ejecución no las sustituye                                                                                  |
| `allow_run_override`              | `False` por defecto. Con `True`, `RunBindings.embedded(client_toolsets=(...,))` sustituye la lista (`()` la vacía y `None` conserva los valores predeterminados) |
| `permission`                      | `inherit` (usa `allow` por defecto), `allow` o `deny`. `ask` y `review` no se admiten; confirma en el flujo del host                                             |
| Conjuntos y total de herramientas | Hasta `32` conjuntos y `128` herramientas en total. ID únicos y nombres `[A-Za-z_][A-Za-z0-9_.:-]*` (`<= 256` caracteres)                                        |
| Descripción, instrucciones y JSON | `16,384` caracteres por campo; objeto `parameters_json_schema` `<= 64 KiB`; `metadata` portable `<= 16 KiB`                                                      |

Al reanudar un lote pendiente, vuelve a proporcionar exactamente las mismas declaraciones efectivas. Mantén las credenciales, conexiones activas, confirmaciones, idempotencia y tiempos de espera en el host. Inicia el trabajo del cliente solo a partir del resultado terminal `suspended`. Los subagentes no heredan automáticamente las declaraciones del agente principal. Si el host no puede recopilar respuestas, establece `RunBindings.deferred_tools_supported=False`.

## Descubrimiento mediante herramientas intermediarias

Agrupa conjuntos grandes de herramientas de cliente con [ToolSearch](tool-search.md) y conserva el enrutamiento de entrega:

```python
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection

search = ToolSearchPlan(
    groups={
        "workspace": ToolSearchSelection(
            "Document actions", capabilities=(client_tools,)
        )
    }
)
executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=model_stream),
    capabilities=(client_tools,),
    tool_search=search,
)
```

Cuando el modelo invoca `call_tool` (`{"group": "workspace", "tool": "open_document", "arguments": {"document_id": "guide"}}`), la llamada se guarda con el nombre de destino `workspace__open_document`, mientras que `client_tool_name(call, requests.metadata.get(call.tool_call_id, {}))` sigue devolviendo `"open_document"`. Conserva el destino guardado y usa `call.tool_call_id` como clave tanto para los resultados satisfactorios como para `ToolFailed`.
