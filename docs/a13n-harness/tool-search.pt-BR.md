---
title: ToolSearch por grupos
description: Conecte agentes Python a centenas de ferramentas com descoberta agrupada sob demanda no ToolSearch, reduzindo os tokens do prompt sem alterar os esquemas.
---

Quando um agente se conecta a dezenas ou centenas de ferramentas, agrupe as fontes relacionadas por domínio atrás de cinco controles fixos: `discover_tools`, `describe_tool`, `call_tool`, `list_tool_groups` e `list_tools`. Assim, o modelo carrega apenas os esquemas necessários para o turno atual.

## Agrupe um conjunto de ferramentas

Passe a `ToolSearchCapability` um mapa de nomes de domínio para `ToolSearchGroup(source=..., description=...)`:

```python title="search_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import ProxyToolSearchConfig, ToolSearchCapability, ToolSearchGroup
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import FunctionToolset


def customer_name(customer_id: int) -> str:
    """Look up the display name for a customer ID."""
    return {42: "Ada"}.get(customer_id, "Unknown")


source = FunctionToolset([customer_name], instructions="Use numeric customer IDs.")
proxy = ToolSearchCapability(
    groups={"crm": ToolSearchGroup(source=source, description="Customer records")},
    config=ProxyToolSearchConfig(max_results=10, max_search_bytes=32_768),
)
```

O modelo busca a ferramenta, consulta sua definição e a executa. Quando a definição cabe na resposta, `discover_tools(query="customer_name", detail="full")` combina as duas primeiras etapas:

| Ferramenta de controle            | Finalidade                                                                           |
| --------------------------------- | ------------------------------------------------------------------------------------ |
| `discover_tools`                  | Busca por palavra-chave (`detail="auto"`, `"summary"` ou `"full"`; `group` opcional) |
| `describe_tool`                   | Ler a definição ou selecionar um valor com um ponteiro JSON                          |
| `call_tool`                       | Invoca `(group, tool, arguments)` com a validação e as permissões normais            |
| `list_tool_groups` / `list_tools` | Navega pelos domínios disponíveis e pagina as ferramentas do grupo (`next_offset`)   |

`describe_tool(group="crm", tool="customer_name")` retorna a definição completa (`full`). Se a resposta ultrapassar `max_search_bytes` ou 20.000 caracteres, `index` lista o `pointer` de cada item e inclui seu `value` completo quando há espaço. Copie o ponteiro na chamada seguinte, por exemplo `pointer="/parameters_json_schema/properties/customer_id"`, para ler esse valor (`fragment`).

Os ponteiros RFC 6901 começam na raiz da definição. Acesse `/instructions` ou `/return_schema` diretamente. Para uma referência local como `#/$defs/Options` no esquema de entrada, consulte `/parameters_json_schema/$defs/Options`. Para um índice (`index`) ou texto longo (`text`), passe `next_offset` como `offset` com o mesmo ponteiro até que `next_offset` seja null.

O agrupamento muda apenas a descoberta dos esquemas. Chamadas continuam sujeitas à validação normal, às [permissões de ferramentas gerenciadas](managed-tools.md#select-tool-permissions), às aprovações e ao [retorno das ferramentas do cliente](client-tools.md). Para chamar ferramentas agrupadas no `CodeAct`, envolva a fonte original em `CodeActPolicyToolset` (veja [CodeAct](delegation-and-codeact.md#codeact)).

## Agrupe uma capacidade MCP vinculada à execução

Passe um `MCP` ou `ContextualMCP` local (`native=False, local=True`, sem `defer_loading=True`) diretamente em `ToolSearchGroup(source=...)` para resolver os cabeçalhos da execução antes de preparar as ferramentas:

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## Integração com o Host

Se as capacidades ou os plugins já fizerem parte da definição do agente, passe `ToolSearchPlan` a `HarnessBuilder().build(..., tool_search=...)` ou a `AgentDefinition.tool_search`. Assim, o Harness faz o agrupamento declarativo:

```python
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection
from pydantic_ai.capabilities import Capability

customer_tools = Capability(id="customer-tools", tools=[customer_name])
agent = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(customer_tools,),
    tool_search=ToolSearchPlan(
        groups={
            "crm": ToolSearchSelection(
                "Customer records",
                capabilities=(customer_tools,),  # or plugins=("customer-plugin",)
            )
        }
    ),
)
```

Para configurar o equivalente em YAML no Harness UI, veja [Grupos de busca de ferramentas](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups).
