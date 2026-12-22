---
title: Recherche d’outils par groupes
description: Donnez à vos agents Python accès à des centaines d’outils avec la découverte à la demande par groupes de ToolSearch, tout en réduisant le nombre de tokens du prompt et en conservant les schémas.
---

Quand un Agent accède à des dizaines ou des centaines d’outils, regroupez les sources apparentées par domaine derrière cinq commandes proxy fixes (`discover_tools`, `describe_tool`, `call_tool`, `list_tool_groups`, `list_tools`). Le modèle ne charge ainsi que les schémas utiles au tour courant.

## Regrouper un jeu d’outils

Passez à `ToolSearchCapability` une table qui associe les noms de domaine à des `ToolSearchGroup(source=..., description=...)` :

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

Le modèle recherche un outil, consulte sa définition puis l’appelle. Si la définition tient dans la réponse, `discover_tools(query="customer_name", detail="full")` regroupe les deux premières étapes :

| Outil de contrôle                 | Utilité                                                                                       |
| --------------------------------- | --------------------------------------------------------------------------------------------- |
| `discover_tools`                  | Recherche par mot-clé (`detail="auto"`, `"summary"` ou `"full"` ; `group` facultatif)         |
| `describe_tool`                   | Lire la définition ou sélectionner une valeur avec un pointeur JSON                           |
| `call_tool`                       | Invoque `(group, tool, arguments)` en appliquant la validation et les permissions habituelles |
| `list_tool_groups` / `list_tools` | Parcourt les domaines disponibles et leurs outils par pages (`next_offset`)                   |

`describe_tool(group="crm", tool="customer_name")` renvoie la définition complète (`full`). Si la réponse dépasse `max_search_bytes` ou 20 000 caractères, `index` fournit le `pointer` de chaque élément et sa `value` complète quand elle tient dans la réponse. Recopiez le pointeur dans l’appel suivant, par exemple `pointer="/parameters_json_schema/properties/customer_id"`, pour lire cette valeur (`fragment`).

Les pointeurs RFC 6901 partent de la racine de la définition. Accédez directement à `/instructions` ou à `/return_schema`. Pour une référence locale comme `#/$defs/Options` dans le schéma d’entrée, consultez `/parameters_json_schema/$defs/Options`. Pour un index (`index`) ou un texte long (`text`), passez `next_offset` comme `offset` avec le même pointeur jusqu’à ce que `next_offset` soit null.

Le regroupement agit sur la découverte du schéma. Les appels restent soumis à la validation, aux [permissions des outils gérés](managed-tools.md#select-tool-permissions), aux approbations et aux [réponses des outils clients](client-tools.md). Pour appeler les outils regroupés dans `CodeAct`, encapsulez la source dans `CodeActPolicyToolset` (voir [CodeAct](delegation-and-codeact.md#codeact)).

## Regrouper une fonctionnalité MCP liée à l’exécution

Passez une source `MCP` ou `ContextualMCP` locale (`native=False, local=True`, sans `defer_loading=True`) directement à `ToolSearchGroup(source=...)`. Les en-têtes propres à l’exécution seront résolus avant la préparation des outils :

```python
from a13n_harness.capabilities import ToolSearchCapability, ToolSearchGroup
from a13n_harness.mcp import ContextualMCP

knowledge = ToolSearchGroup(
    source=ContextualMCP("https://mcp.example.com/mcp", id="knowledge", native=False, local=True),
    description="Search and read the tenant's knowledge base",
)
capabilities = (ToolSearchCapability(groups={"knowledge": knowledge}),)
```

## Intégration côté hôte

Si des fonctionnalités ou plugins sont déjà rattachés à la définition de l’Agent, passez un `ToolSearchPlan` à `HarnessBuilder().build(..., tool_search=...)` ou à `AgentDefinition.tool_search`. Harness les regroupera de façon déclarative :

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

Pour l’équivalent déclaratif en YAML dans Harness UI, consultez [Groupes de recherche d’outils](../a13n-harness-ui/agents-and-subagents.md#tool-search-groups).
