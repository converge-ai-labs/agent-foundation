---
title: Outils et dépendances
description: Enregistrez des outils sous forme de fonctions Python typées dans les Capabilities, consultez RunContext[AgentContext] et liez les services de votre application à chaque exécution.
---

Exposez au modèle des fonctions Python typées ou des coroutines en les enregistrant dans une `Capability`, puis en transmettant celle-ci à `HarnessBuilder().build(...)`. Pydantic AI produit le schéma JSON et valide les arguments. Harness applique les limites de sortie et gère le cycle de vie de l’exécution.

## Exécuter hors ligne un outil sous forme de fonction

Enregistrez cet exemple autonome dans `tools_example.py`, puis lancez `uv run python tools_example.py` :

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

Les annotations de type définissent les paramètres visibles par le modèle, et la docstring explique quand appeler l’outil. Pour les groupes plus importants, encapsulez les fonctions dans `FunctionToolset([...], id="...")` de `pydantic_ai.toolsets`, dans une `Capability(toolsets=[...])`.

## Accéder à l’exécution en cours

Déclarez `ctx: RunContext[AgentContext]` comme premier paramètre si un outil doit accéder à l’identité de l’exécution, à l’environnement, aux plugins, à l’état ou aux métadonnées JSON bornées. Harness injecte `ctx` automatiquement et le garde hors du schéma exposé au modèle :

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

`ctx` donne accès aux messages, à l’utilisation et aux limites. `ctx.deps` (`AgentContext`) expose `run_id`, `thread_id`, `instance`, `environment`, `plugins`, `state` et `metadata`. Gardez les identifiants et les clients actifs hors de `metadata` et de `HarnessState`.

## Fournir une dépendance applicative active

Harness fixe le type de dépendance Pydantic AI à `AgentContext` : ne passez pas de `deps_type` personnalisé. Choisissez le mode de liaison adapté à la durée de vie de l’exécutable :

| Organisation de l’application                         | Comment fournir la dépendance                                                                                                                                          |
| ----------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Construire un exécutable par requête                  | Capturez le service autorisé dans la fermeture de votre fonction d’outil                                                                                               |
| Réutiliser le même exécutable pour plusieurs requêtes | Résolvez un nouveau service avec `AbstractCapability[AgentContext].for_run(ctx)` ou un [plugin Harness](plugins.md#plugin-lifecycle) (`ctx.deps.plugins.require(...)`) |
| Utiliser une intégration native                       | Renseignez son champ typé dans `RunBindings`, par exemple `environment`, `web` ou `document_converter`                                                                 |

Pour un exécutable limité à une requête, capturez le service préautorisé dans une fermeture et limitez les transactions de base de données à chaque requête de l’outil :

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

## Modes d’exécution, nouvelles tentatives et limites de sortie

| Action                                                                   | Intégration                                                                           |
| ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| Exécuter du code Python applicatif de confiance                          | Fonction Python dans `Capability(tools=[...])`                                        |
| Éditer des fichiers ou lancer des commandes sous la politique du sandbox | [Outils gérés](managed-tools.md) et [Environnements](environments.md)                 |
| Appeler des serveurs d’outils externes                                   | [MCP](mcp.md)                                                                         |
| Suspendre pour une approbation humaine ou une exécution côté interface   | [Intervention humaine](human-in-the-loop.md) ou [Outils côté client](client-tools.md) |
| Orchestrer plusieurs outils en Python                                    | [Délégation et CodeAct](delegation-and-codeact.md)                                    |

En cas d’échec de validation des arguments, Harness adresse des messages structurés de relance au modèle, dans la limite de `AgentSpec.retries`. Vérifiez l’état externe avant de répéter une opération non idempotente. Harness limite automatiquement les sorties d’outils volumineuses avant de les intégrer à l’historique du modèle.
