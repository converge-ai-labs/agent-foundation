---
title: Outils côté client
description: Déclarez des outils clients externes dans Harness, suspendez l’exécution à leur appel et reprenez le fil quand l’interface ou le worker du client renvoie les résultats.
---

Utilisez les outils côté client quand une action relève d’une autre application : ouvrir un document dans un éditeur, piloter une interface locale ou appeler une intégration avec des identifiants détenus par le client. Déclarez dans Harness le nom de l’outil et son schéma JSON. Quand le modèle l’appelle, l’exécution se met en pause : votre hôte transmet la demande au client, puis reprend l’exécution avec le résultat reçu.

Pour les fonctions Python dans le même processus, consultez [Outils et dépendances](tools-and-dependencies.md). Pour les invites structurées intégrées, consultez [Outils d’intervention humaine](human-in-the-loop.md).

## Déclarer un outil, suspendre et reprendre hors ligne

Enregistrez cet exemple autonome dans `client_demo.py` dans l’environnement du [démarrage rapide](getting-started.md) :

```python
import asyncio

from a13n_harness import DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.tools import (
    ClientToolDefinition,
    ClientToolsCapability,
    ClientToolsetDefinition,
    ClientToolsSpec,
)
from a13n_harness.tools.client import client_tool_name
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


async def model_stream(messages, info):
    returns = [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    if returns:
        assert returns[-1].content == {"opened": True}
        yield "The client action finished."
    else:
        yield {
            0: DeltaToolCall(
                name="open_document",
                json_args='{"document_id":"guide"}',
                tool_call_id="external-1",
            )
        }


async def main():
    declaration = ClientToolsetDefinition(
        toolset_id="document-client",
        tools=(
            ClientToolDefinition(
                name="open_document",
                description="Open a document in the client application.",
                parameters_json_schema={
                    "type": "object",
                    "properties": {"document_id": {"type": "string"}},
                    "required": ["document_id"],
                    "additionalProperties": False,
                },
            ),
        ),
    )
    client_tools = ClientToolsCapability(
        spec=ClientToolsSpec(default_toolsets=(declaration,))
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=(client_tools,),
    )
    first = await executable.run("Open the guide", bindings=RunBindings.embedded())
    assert first.status == "suspended"
    assert first.state is not None and first.deferred is not None

    requests = first.deferred
    call = requests.calls[0].target_call
    assert client_tool_name(call, requests.metadata.get(call.tool_call_id, {})) == "open_document"
    assert call.args_as_dict() == {"document_id": "guide"}

    results = requests.build_results(calls={call.tool_call_id: {"opened": True}})
    resumed = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(requests, results),
    )
    assert resumed.thread_id == first.thread_id and resumed.run_id != first.run_id
    print(resumed.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Exécutez `uv run --no-sync python client_demo.py` pour afficher `The client action finished.` :

1. `ClientToolsCapability` enregistre les déclarations exposées au modèle, sans fonction de rappel locale.
2. `first.deferred.calls` expose les appels clients en attente avec `first.state`. Côté hôte, validez les arguments selon votre schéma avant toute exécution côté client. Sauvegardez le checkpoint et le lot en attente ([État et reprise](state-and-resume.md)).
3. `requests.build_results(...)` associe les résultats par `tool_call_id` et `DeferredToolResume` lance l’exécution de reprise. Pour signaler un échec côté client, transmettez `ToolFailed` :

```python
from pydantic_ai import ToolFailed

results = requests.build_results(
    calls={call.tool_call_id: ToolFailed("The client could not open the document.")}
)
```

## Définition, choix par exécution et limites

Configurez des déclarations statiques à la construction ou laissez l’hôte les remplacer pour une exécution donnée :

| Champ ou limite                 | Valeur ou comportement                                                                                                                                         |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `default_toolsets`              | Déclarations par défaut (`()`) appliquées en l’absence de substitution pour l’exécution                                                                        |
| `allow_run_override`            | `False` par défaut ; avec `True`, `RunBindings.embedded(client_toolsets=(...,))` remplace la liste (`()` la vide, `None` conserve les valeurs par défaut)      |
| `permission`                    | `inherit` (équivaut par défaut à `allow`), `allow` ou `deny` (`ask` et `review` ne sont pas pris en charge ; demandez confirmation dans le workflow de l’hôte) |
| Jeux d’outils et total d’outils | Jusqu’à `32` jeux et `128` outils au total ; identifiants uniques et noms conformes à `[A-Za-z_][A-Za-z0-9_.:-]*` (`<= 256` caractères)                        |
| Description, consignes et JSON  | `16,384` caractères chacun ; objet `parameters_json_schema` `<= 64 KiB` ; `metadata` portables `<= 16 KiB`                                                     |

Lors de la reprise d’un lot en attente, fournissez exactement les mêmes déclarations effectives. L’hôte gère les identifiants, les connexions actives, la confirmation, l’idempotence et les délais d’attente. Déclenchez l’exécution côté client uniquement après le résultat terminal `suspended`. Les sous-agents n’héritent pas automatiquement des déclarations de leur parent. Si l’hôte ne peut pas recueillir les réponses, définissez `RunBindings.deferred_tools_supported=False`.

## Découverte via un proxy

Regroupez les jeux d’outils clients volumineux derrière [ToolSearch](tool-search.md), tout en conservant le routage des appels :

```python
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection

search = ToolSearchPlan(
    groups={
        "workspace": ToolSearchSelection(
            "Document actions", capabilities=(client_tools,)
        )
    }
)
executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=model_stream),
    capabilities=(client_tools,),
    tool_search=search,
)
```

Si le modèle invoque `call_tool` (`{"group": "workspace", "tool": "open_document", "arguments": {"document_id": "guide"}}`), le nom d’appel enregistré devient `workspace__open_document`, tandis que `client_tool_name(call, requests.metadata.get(call.tool_call_id, {}))` renvoie toujours `"open_document"`. Conservez la cible enregistrée telle quelle et indexez les résultats, succès comme `ToolFailed`, par `call.tool_call_id`.
