---
title: ToolSearch mit Gruppen
description: Skaliere Python-Agents auf Hunderte von Tools mit gruppierter ToolSearch bei Bedarf. So sparst du Prompt-Token und behältst vollständige Schemata.
---

Bindet ein Agent Dutzende oder Hunderte von Tools an, gruppiere verwandte Quellen nach Domäne hinter fünf festen Proxy-Tools (`discover_tools`, `describe_tool`, `call_tool`, `list_tool_groups`, `list_tools`). Das Model lädt so nur die Schemata, die es im aktuellen Turn benötigt.

## Toolset gruppieren

Übergib `ToolSearchCapability` eine Zuordnung von Domänennamen zu `ToolSearchGroup(source=..., description=...)`:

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

Zur Laufzeit folgt das Model drei Schritten oder nutzt `detail="full"` in einem einzigen Aufruf:

| Steuerungs-Tool                   | Zweck                                                                                   |
| --------------------------------- | --------------------------------------------------------------------------------------- |
| `discover_tools`                  | Stichwortsuche (`detail="auto"`, `"summary"` oder `"full"`; optional `group`)           |
| `describe_tool`                   | Eingaben oder das JSON-Schema eines Felds anzeigen                                      |
| `call_tool`                       | `(group, tool, arguments)` mit regulärer Validierung und Berechtigungsprüfung aufrufen  |
| `list_tool_groups` / `list_tools` | Verfügbare Domänen durchsuchen und Tools der Gruppe seitenweise abrufen (`next_offset`) |

Rufen Sie `describe_tool(group="crm", tool="lookup")` mit dem genauen Namen auf. Der Standard `detail="auto"` liefert kleine Definitionen vollständig. Lesen Sie bei großen Eingaben `required` und `fields`. Übergeben Sie einen Pfad aus `expand` oder `variants` als `path`. Bekannte Pfade wie `options.max_usage` funktionieren direkt. `detail="summary"` liefert die Übersicht und `detail="full"` das vollständige Schema innerhalb des Bytelimits.

Mit `json_schema_extra={"x-a13n-discovery": "expand"}` bevorzugt die Übersicht die Unterfelder eines Pydantic-Objektfelds. `"collapse"` zeigt einen Pfad an. Ohne Angabe erfolgt die Auswahl automatisch. Dies betrifft nur die Übersicht.

Die Gruppierung ändert nur die Suche nach Schemata. Aufrufe durchlaufen die normale Validierung, [verwaltete Tool-Berechtigungen](managed-tools.md#select-tool-permissions), Freigaben und [Rückmeldungen von Client-Tools](client-tools.md). Kapsle die zugrundeliegende Quelle in `CodeActPolicyToolset`, um gruppierte Tools in `CodeAct` aufzurufen (siehe [CodeAct](delegation-and-codeact.md#codeact)).

## Run-gebundene MCP-Capability gruppieren

Übergib ein lokales `MCP` oder `ContextualMCP` (`native=False, local=True`, ohne `defer_loading=True`) direkt als `ToolSearchGroup(source=...)`. So werden Header pro Run aufgelöst, bevor die Tools vorbereitet werden:

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## Host-Integration

Sind Capabilities oder Plugins bereits an die Agent-Definition gebunden, übergib einen `ToolSearchPlan` an `HarnessBuilder().build(..., tool_search=...)` oder setze `AgentDefinition.tool_search`. Harness gruppiert sie dann deklarativ:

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

Die entsprechende deklarative YAML-Konfiguration für Harness UI steht unter [Tool-Suchgruppen](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups).
