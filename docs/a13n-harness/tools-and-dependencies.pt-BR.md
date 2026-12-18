---
title: Ferramentas e dependências
description: Registre funções Python tipadas como ferramentas em capacidades, consulte RunContext[AgentContext] e vincule serviços da aplicação a cada execução.
---

Para expor funções Python tipadas ou corrotinas assíncronas ao modelo, registre-as em uma `Capability` e passe-a a `HarnessBuilder().build(...)`. O Pydantic AI gera o JSON Schema e valida os argumentos. O Harness aplica limites de saída e gerencia o ciclo de vida da execução.

## Execute uma ferramenta de função offline

Salve o exemplo independente como `tools_example.py` e execute `uv run python tools_example.py`:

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

As anotações de tipo definem os parâmetros visíveis para o modelo. A docstring explica quando chamar a ferramenta. Para grupos maiores, envolva as funções em `FunctionToolset([...], id="...")` de `pydantic_ai.toolsets`, dentro de `Capability(toolsets=[...])`.

## Acesse a execução atual

Declare `ctx: RunContext[AgentContext]` como primeiro parâmetro quando uma ferramenta precisar da identidade da execução, do ambiente, de plugins, do estado ou de metadados JSON com tamanho limitado. O Harness injeta `ctx` automaticamente e o mantém fora do esquema visível para o modelo:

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

`ctx` dá acesso a mensagens, consumo e limites. `ctx.deps` (`AgentContext`) oferece `run_id`, `thread_id`, `instance`, `environment`, `plugins`, `state` e `metadata`. Mantenha credenciais e clientes ativos fora de `metadata` e `HarnessState`.

## Forneça uma dependência ativa da aplicação

O tipo de dependência do Pydantic AI é fixado pelo Harness em `AgentContext`. Deixe `deps_type` com esse tipo. Escolha como vincular o serviço de acordo com o tempo de vida do executável:

| Padrão da aplicação                        | Como fornecer a dependência                                                                                                                                          |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Construir um executável por requisição     | Capture o serviço autorizado no escopo léxico da função da ferramenta                                                                                                |
| Reutilizar um executável entre requisições | Resolva um novo serviço via `AbstractCapability[AgentContext].for_run(ctx)` ou um [plugin do Harness](plugins.md#plugin-lifecycle) (`ctx.deps.plugins.require(...)`) |
| Usar uma integração nativa                 | Passe o campo tipado de `RunBindings` correspondente, como `environment`, `web` ou `document_converter`                                                              |

Para um executável de uma única requisição, capture o serviço previamente autorizado no escopo da função e restrinja cada transação de banco de dados a uma consulta da ferramenta:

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

## Caminhos de execução, novas tentativas e limites de saída

| Ação                                                           | Integração                                                                               |
| -------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| Executar código Python confiável da aplicação                  | Função Python em `Capability(tools=[...])`                                               |
| Editar arquivos ou executar comandos sob a política do sandbox | [Ferramentas gerenciadas](managed-tools.md) e [Ambientes](environments.md)               |
| Chamar servidores de ferramentas externos                      | [MCP](mcp.md)                                                                            |
| Pausar para aprovação humana ou execução pelo frontend         | [Participação humana](human-in-the-loop.md) ou [Ferramentas do cliente](client-tools.md) |
| Orquestrar várias ferramentas em Python                        | [Delegação e CodeAct](delegation-and-codeact.md)                                         |

Falhas de validação de argumentos geram mensagens estruturadas de nova tentativa para o modelo, até o limite de `AgentSpec.retries`. Examine o estado externo antes de repetir alterações não idempotentes. O Harness limita automaticamente saídas muito grandes antes de incluí-las no histórico do modelo.
