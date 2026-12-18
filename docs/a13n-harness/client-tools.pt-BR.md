---
title: Ferramentas do cliente
description: Declare ferramentas externas do cliente no Harness, suspenda a execução durante as chamadas e retome a thread com os resultados enviados pelo frontend ou worker do cliente.
---

Use ferramentas do cliente para ações que cabem a outra aplicação, como abrir um documento no editor, operar uma interface local ou acionar uma integração com credenciais do cliente. Declare o nome e o JSON Schema da ferramenta no Harness. Quando o modelo fizer a chamada, a execução é suspensa para que o Host encaminhe a solicitação ao cliente e retome a execução com o resultado.

Para funções Python no mesmo processo, veja [Ferramentas e dependências](tools-and-dependencies.md). Para perguntas estruturadas integradas, veja [Ferramentas de participação humana](human-in-the-loop.md).

## Declare, suspenda e retome offline

Salve o exemplo offline como `client_demo.py` no ambiente do [início rápido](getting-started.md):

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

Execute `uv run --no-sync python client_demo.py` para imprimir `The client action finished.`:

1. `ClientToolsCapability` registra declarações visíveis para o modelo, sem callbacks de execução local.
2. `first.deferred.calls` lista as chamadas pendentes do cliente, ao lado de `first.state`. No Host, valide os argumentos com seu esquema antes de executar a ação no cliente. Persista o checkpoint e o lote pendente (veja [Estado e retomada](state-and-resume.md)).
3. `requests.build_results(...)` correlaciona os resultados por `tool_call_id`, e `DeferredToolResume` inicia a execução de continuação. Para informar uma falha no cliente, passe `ToolFailed`:

```python
from pydantic_ai import ToolFailed

results = requests.build_results(
    calls={call.tool_call_id: ToolFailed("The client could not open the document.")}
)
```

## Definição, seleção por execução e limites

Configure declarações estáticas na construção ou permita que o Host as substitua a cada execução:

| Campo ou limite                  | Valor ou comportamento                                                                                                                            |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `default_toolsets`               | Declarações padrão (`()`) usadas na ausência de substituição na execução                                                                          |
| `allow_run_override`             | `False` por padrão. Com `True`, `RunBindings.embedded(client_toolsets=(...,))` substitui a lista (`()` esvazia a lista; `None` mantém os padrões) |
| `permission`                     | `inherit` (assume `allow`), `allow` ou `deny`. `ask` e `review` não são aceitos; solicite confirmação no fluxo do Host                            |
| Conjuntos e total de ferramentas | Até `32` conjuntos e `128` ferramentas no total, com IDs únicos e nomes no formato `[A-Za-z_][A-Za-z0-9_.:-]*` (`<= 256` caracteres)              |
| Descrição, instrução e JSON      | `16,384` caracteres cada; objeto `parameters_json_schema` de `<= 64 KiB`; `metadata` portável de `<= 16 KiB`                                      |

Forneça novamente as mesmas declarações efetivas ao retomar um lote pendente. Mantenha credenciais, conexões ativas, confirmações, idempotência e timeouts no Host e só inicie a ação no cliente após receber o resultado terminal `suspended`. Subagentes não herdam automaticamente as declarações de ferramentas do agente pai. Hosts que não coletam respostas devem definir `RunBindings.deferred_tools_supported=False`.

## Descoberta por proxy

Agrupe conjuntos grandes de ferramentas do cliente com [ToolSearch](tool-search.md), preservando o roteamento das chamadas:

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

Quando o modelo invoca `call_tool` (`{"group": "workspace", "tool": "open_document", "arguments": {"document_id": "guide"}}`), o nome de destino salvo passa a ser `workspace__open_document`, enquanto `client_tool_name(call, requests.metadata.get(call.tool_call_id, {}))` continua retornando `"open_document"`. Preserve o destino salvo e use `call.tool_call_id` como chave tanto para valores de sucesso quanto para resultados `ToolFailed`.
