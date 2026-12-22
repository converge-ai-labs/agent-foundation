---
title: Búsqueda de herramientas por grupos con ToolSearch
description: Amplía los agentes de Python a cientos de herramientas con detección por grupos bajo demanda en ToolSearch, reduciendo tokens del prompt y conservando los esquemas.
---

Si un agente se conecta a decenas o cientos de herramientas, agrupa los orígenes relacionados por dominio detrás de cinco controles fijos (`discover_tools`, `describe_tool`, `call_tool`, `list_tool_groups`, `list_tools`). Así, el modelo solo carga los esquemas que necesita para el turno actual.

## Agrupar un conjunto de herramientas

Pasa a `ToolSearchCapability` un mapa de nombres de dominio a `ToolSearchGroup(source=..., description=...)`:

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

El modelo busca la herramienta, consulta su definición y la ejecuta. Si la definición cabe en la respuesta, `discover_tools(query="customer_name", detail="full")` combina los dos primeros pasos:

| Herramienta de control            | Finalidad                                                                             |
| --------------------------------- | ------------------------------------------------------------------------------------- |
| `discover_tools`                  | Buscar por palabras clave (`detail="auto"`, `"summary"` o `"full"`; `group` opcional) |
| `describe_tool`                   | Consultar la definición o un valor mediante un puntero JSON                           |
| `call_tool`                       | Invocar `(group, tool, arguments)` con la validación y los permisos habituales        |
| `list_tool_groups` / `list_tools` | Explorar los dominios y paginar las herramientas de cada grupo (`next_offset`)        |

`describe_tool(group="crm", tool="customer_name")` devuelve la definición completa (`full`). Si supera `max_search_bytes` o 20 000 caracteres, `index` muestra el `pointer` de cada elemento y su `value` completo cuando cabe. Copia el puntero en la siguiente llamada, por ejemplo `pointer="/parameters_json_schema/properties/customer_id"`, para leer ese valor (`fragment`).

Los punteros RFC 6901 parten de la entrada de la herramienta. Puedes leer `/instructions` o `/return_schema` directamente. Para una referencia local de entrada como `#/$defs/Options`, consulta `/parameters_json_schema/$defs/Options`. Si recibes un índice (`index`) o un texto largo (`text`), pasa `next_offset` como `offset` con el mismo puntero hasta que `next_offset` sea null.

Agrupar solo modifica cómo se descubren los esquemas. Las llamadas siguen sujetas a validación, [permisos de herramientas gestionadas](managed-tools.md#select-tool-permissions), aprobaciones y [respuestas de herramientas de cliente](client-tools.md). Para poder invocar las herramientas agrupadas desde `CodeAct`, envuelve el origen en `CodeActPolicyToolset` (consulta [CodeAct](delegation-and-codeact.md#codeact)).

## Agrupar una capacidad MCP vinculada a la ejecución

Pasa un `MCP` o `ContextualMCP` local (`native=False, local=True`, sin `defer_loading=True`) directamente como `ToolSearchGroup(source=...)` para resolver los encabezados de la ejecución antes de preparar las herramientas:

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## Integración con el host

Si las capacidades o los plugins ya forman parte de la definición del agente, pasa un `ToolSearchPlan` a `HarnessBuilder().build(..., tool_search=...)` o usa `AgentDefinition.tool_search` para que Harness los agrupe de forma declarativa:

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

Para el equivalente declarativo en YAML de Harness UI, consulta [Grupos de búsqueda de herramientas](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups).
