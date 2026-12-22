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

Durante a execução, o modelo segue três passos ou usa `detail="full"` para obter os detalhes em uma só chamada:

| Ferramenta de controle            | Finalidade                                                                           |
| --------------------------------- | ------------------------------------------------------------------------------------ |
| `discover_tools`                  | Busca por palavra-chave (`detail="auto"`, `"summary"` ou `"full"`; `group` opcional) |
| `describe_tool`                   | Consultar as entradas ou o JSON Schema de um campo                                   |
| `call_tool`                       | Invoca `(group, tool, arguments)` com a validação e as permissões normais            |
| `list_tool_groups` / `list_tools` | Navega pelos domínios disponíveis e pagina as ferramentas do grupo (`next_offset`)   |

Chame `describe_tool(group="crm", tool="lookup")` com o nome exato. Por padrão, `detail="auto"` retorna definições pequenas na íntegra. Para entradas grandes, consulte `required` e `fields` e passe um caminho de `expand` ou `variants` como `path`. Você pode especificar diretamente um caminho conhecido como `options.max_usage`. Use `detail="summary"` para ver o resumo ou `detail="full"` para obter o esquema completo dentro do limite de bytes.

Em um campo de objeto do Pydantic, `json_schema_extra={"x-a13n-discovery": "expand"}` prioriza os subcampos e `"collapse"` mostra um caminho. Omita essa opção para usar a seleção automática. Ela afeta apenas o resumo.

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
