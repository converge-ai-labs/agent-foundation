---
title: Ferramentas MCP
description: Conecte servidores Model Context Protocol (MCP) a agentes Harness, reutilize clientes FastMCP gerenciados pelo Host e injete cabeçalhos de identidade por execução com ContextualMCP.
---

Conecte um Agente a ferramentas externas por meio de uma Capacidade MCP:

| Necessidade                                                                           | Capacidade ou recurso auxiliar                            |
| ------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| URL fixa, comando via stdio, servidor no mesmo processo ou `MCPToolset`               | `pydantic_ai.capabilities.MCP`                            |
| Servidor HTTP(S) que exige cabeçalhos de identidade ou de metadados por Execução      | `a13n_harness.mcp.ContextualMCP`                          |
| Servidores opcionais (`on_error="skip"`) ou com limite de tentativas de inicialização | `a13n_harness.mcp.MCPServer`                              |
| Configuração em YAML pronta para uso na bancada interativa                            | [Servidores MCP no Harness UI](../a13n-harness-ui/mcp.md) |

## Reutilize um cliente FastMCP gerenciado pelo Host

Mantenha um único contexto de `Client` aberto entre Execuções. A cada Execução, passe uma nova projeção de `MCPToolset` via `RunBindings`:

```python title="mcp_demo.py"
import asyncio
from fastmcp import Client, FastMCP
from pydantic_ai.capabilities import MCP
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings

server = FastMCP("calculator")


@server.tool
def add(a: int, b: int) -> int:
    return a + b


async def respond(messages, info: AgentInfo):
    if isinstance(messages[-1], ModelRequest):
        for part in messages[-1].parts:
            if isinstance(part, ToolReturnPart):
                yield f"Result: {part.content}"
                return
    yield {0: DeltaToolCall(name=info.function_tools[0].name, json_args='{"a": 3, "b": 5}')}


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond)
    )
    async with Client(server, mode="auto") as client:
        for prompt in ("Add 3 and 5", "Add them again"):
            projection = MCPToolset(client, id="calculator")
            bindings = RunBindings.embedded(capabilities=(MCP(id="calculator", local=projection),))
            result = await executable.run(prompt, bindings=bindings)
            print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Restrinja cada cliente compartilhado a uma única identidade e a um único conjunto de cabeçalhos. Os checkpoints guardam apenas o histórico da conversa. Forneça conexões MCP ativas a cada Execução.

## `MCP` declarativo e modos de execução

Declare um servidor de URL fixa em `AgentSpec` ou passe `MCP(...)` para `HarnessBuilder().build(..., capabilities=...)`:

```python
from a13n_harness import AgentSpec

agent_spec = AgentSpec.from_dict({
    "capabilities": [{
        "MCP": {
            "url": "https://mcp.example.com/mcp",
            "id": "knowledge",
            "local": True,
            "native": False,
            "allowed_tools": ["search"],
        }
    }]
})
```

| Modo           | Opções                     | Comportamento                                                                  |
| -------------- | -------------------------- | ------------------------------------------------------------------------------ |
| Local padrão   | `native=False, local=None` | Harness executa as chamadas MCP localmente via HTTP ou stdio                   |
| Somente local  | `native=False, local=True` | Exige execução local, necessária para as verificações de `allowed_hosts`       |
| Automático     | `native=True, local=None`  | Prioriza o MCP nativo do provedor e recorre à execução local quando necessário |
| Somente nativo | `native=True, local=False` | Exige que o provedor do Modelo execute as chamadas ao servidor MCP remoto      |

## Injete cabeçalhos por Execução com `ContextualMCP`

Use `ContextualMCP` quando um servidor HTTP(S) precisar de cabeçalhos derivados de `AgentContext` ou `AgentIdentityRef` da Execução ativa:

```python
from a13n_harness.mcp import (
    ContextualMCP,
    MCPContextHeaderBinding,
    MCPContextHeaders,
    MCPContextHeadersConfig,
)

mcp = ContextualMCP(
    "https://mcp.example.com/mcp",
    id="knowledge",
    native=False,
    local=True,
    headers={"X-Application": "support"},
    headers_factory=MCPContextHeaders(
        MCPContextHeadersConfig(
            headers={
                "X-Run-ID": MCPContextHeaderBinding("context.run_id"),
                "X-Thread-ID": MCPContextHeaderBinding("context.thread_id"),
                "X-User-ID": MCPContextHeaderBinding("identity.user_id"),
                "X-Request-Context": MCPContextHeaderBinding(
                    "context.metadata.request_context", required=False
                ),
            }
        )
    ),
)
```

Seletores declarativos compatíveis: `identity.issuer`, `identity.subject`, `identity.<claim>`, `instance.agent_instance_id`, `instance.parent_agent_instance_id`, `instance.delegation_id`, `instance.actor`, `context.run_id`, `context.thread_id` e `context.metadata.<top-level-key>`. Valores que não são strings são serializados em JSON compacto, com as chaves ordenadas.

Para lógica personalizada, como consultas assíncronas de tenants ou de tokens de curta duração, passe uma função síncrona ou assíncrona com assinatura `(context: AgentContext) -> Mapping[str, str]` para `headers_factory=`.

Para anunciar diretórios do processo do Harness, passe a `roots=` uma lista de URIs `file://` ou um handler de Roots do FastMCP. O valor padrão (`None`) mantém Roots desabilitado. Essa opção é exclusiva do cliente MCP local; o MCP nativo do provedor não recebe esses caminhos.

## Isolamento na inicialização e catálogos grandes

- **Servidores opcionais e novas tentativas:** encapsule a inicialização em `MCPServer(id=..., prepare=..., on_error="skip")` com `InitializationRetryClient`. Em caso de erros transitórios, o cliente faz até 3 tentativas de inicialização no total, com intervalos de 1 e 2 segundos. `skip` omite o servidor que falhou naquela Execução e mantém as demais ferramentas ativas. Defina `defer_loading=True` em `MCPServer` para que o Modelo carregue as ferramentas do servidor sob demanda via `load_capability`.
- **Busca de ferramentas:** para servidores com muitas ferramentas, passe a instância local de `MCP` ou `ContextualMCP` diretamente como [fonte de `ToolSearchGroup`](tool-search.md#group-a-run-bound-mcp-capability) (`native=False, local=True`). Os esquemas são carregados sob demanda, mantendo os cabeçalhos de cada Execução.

## Autoridade das instruções do servidor

Chame `.with_authority("operator")`, `.with_authority("user")` ou `.with_authority("none")` em uma capacidade `MCP`, `ContextualMCP` ou `MCPServer` antes de adicioná-la ao Agente. Por exemplo, use `MCP(...).with_authority("none")` para passar o texto de inicialização do servidor como dado de referência.

| Autoridade          | Como o modelo recebe as instruções do servidor                                                                                            |
| ------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `operator` (padrão) | Instruções de sistema para conexões diretas. Nos grupos de busca de ferramentas carregados sob demanda, dados do resultado da descoberta. |
| `user`              | Contexto no nível de usuário, com prioridade abaixo das instruções de sistema.                                                            |
| `none`              | Dados de referência sem autoridade de instrução.                                                                                          |

Com `user` ou `none`, o modelo lê o catálogo de ferramentas como dados e chama as ferramentas por um gateway local de definições (Definition Gate). A ferramenta de destino mantém sua identidade e suas permissões. O MCP nativo do provedor, os grupos explícitos de Proxy Tool Search e as sessões Live exigem `operator`. Cada chamada bem-sucedida pelo gateway consome duas unidades de `tool_calls_limit`. A aprovação não permite alterar os argumentos originais.
