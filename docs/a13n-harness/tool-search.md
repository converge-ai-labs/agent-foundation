---
title: Grouped ToolSearch
description: Scale Python agents to hundreds of tools with on-demand grouped ToolSearch discovery, reducing prompt token overhead while keeping schemas intact.
---

When an Agent connects to dozens or hundreds of tools, group related sources by domain behind five fixed proxy controls (`discover_tools`, `describe_tool`, `call_tool`, `list_tool_groups`, `list_tools`) so the Model loads only the schemas needed for the current turn.

See the [grouped tool search benchmark](https://a13n.dev/blog/grouped-tool-search/) for prompt size and discovery round trips measured with 2,000 tools.

## Group a Toolset

Pass a mapping of domain names to `ToolSearchGroup(source=..., description=...)` into `ToolSearchCapability`:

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

The Model can search, inspect a definition, then call the tool. `discover_tools(detail="full", query="customer_name")` combines the first two steps when the definition fits:

| Control tool                      | Purpose                                                                      |
| --------------------------------- | ---------------------------------------------------------------------------- |
| `discover_tools`                  | Keyword search (`detail="auto"`, `"summary"`, or `"full"`; optional `group`) |
| `describe_tool`                   | Inspect the definition or select a JSON value by pointer                     |
| `call_tool`                       | Invoke `(group, tool, arguments)` through normal validation and permissions  |
| `list_tool_groups` / `list_tools` | Browse available domains and paginate member tools (`next_offset`)           |

Call `describe_tool(group="crm", tool="customer_name")` to read the complete definition (`full`). If it exceeds `max_search_bytes` or 20,000 characters, `index` lists each child’s `pointer` and includes its `value` when it fits. Copy a pointer into the same call, for example `pointer="/parameters_json_schema/properties/customer_id"`, to read the selected value (`fragment`).

RFC 6901 pointers start at the tool entry. Read `/instructions` or `/return_schema` directly. For a local input reference like `#/$defs/Options`, request `/parameters_json_schema/$defs/Options`. For an `index` or a long string (`text`), pass `next_offset` as `offset` with the same pointer until `next_offset` is null.

Grouping changes schema discovery only—calls still pass through normal validation, [managed tool permissions](managed-tools.md#select-tool-permissions), approvals, and [client-tool feedback](client-tools.md). To make grouped tools callable inside `CodeAct`, wrap the underlying source in `CodeActPolicyToolset` (see [CodeAct](delegation-and-codeact.md#codeact)).

## Group a Run-bound MCP Capability

Pass a local `MCP` or `ContextualMCP` (`native=False, local=True`, without `defer_loading=True`) directly as `ToolSearchGroup(source=...)` so per-Run headers resolve before tool preparation:

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## Host integration

When Capabilities or plugins are already attached to the Agent definition, pass a `ToolSearchPlan` to `HarnessBuilder().build(..., tool_search=...)` (or `AgentDefinition.tool_search`) so Harness groups them declaratively:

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

For Harness UI's declarative YAML equivalent, see [Tool search groups](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups).
