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

À l’exécution, le modèle procède en trois étapes, ou utilise `detail="full"` pour les regrouper en un appel :

| Outil de contrôle                 | Utilité                                                                                       |
| --------------------------------- | --------------------------------------------------------------------------------------------- |
| `discover_tools`                  | Recherche par mot-clé (`detail="auto"`, `"summary"` ou `"full"` ; `group` facultatif)         |
| `describe_tool`                   | Examiner les paramètres ou le schéma JSON d’un champ                                          |
| `call_tool`                       | Invoque `(group, tool, arguments)` en appliquant la validation et les permissions habituelles |
| `list_tool_groups` / `list_tools` | Parcourt les domaines disponibles et leurs outils par pages (`next_offset`)                   |

Appelez `describe_tool(group="crm", tool="lookup")` avec le nom exact. Par défaut, `detail="auto"` renvoie les petites définitions en entier. Pour les entrées volumineuses, consultez `required` et `fields`, puis passez un chemin de `expand` ou `variants` à `path`. Vous pouvez indiquer directement un chemin connu comme `options.max_usage`. Utilisez `detail="summary"` pour un aperçu ou `detail="full"` pour le schéma complet dans la limite d’octets.

Sur un champ objet Pydantic, `json_schema_extra={"x-a13n-discovery": "expand"}` donne la priorité aux sous-champs et `"collapse"` affiche un chemin. Sans réglage, la sélection est automatique. Seul l’aperçu est concerné.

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
