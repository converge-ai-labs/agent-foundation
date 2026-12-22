---
title: Démarrage rapide avec Harness
sidebarTitle: Démarrage rapide
description: Créez votre premier agent Python à typage sûr hors ligne, diffusez les tokens en temps réel, conservez l’état du fil entre les tours et connectez des fournisseurs de modèles externes.
---

Créez et exécutez votre premier agent **Harness** hors ligne, sans clé d’API. Poursuivez ensuite la conversation sur plusieurs tours, affichez les réponses en temps réel et connectez un fournisseur de LLM.

## Prérequis

Avec Python 3.13 ou une version ultérieure, installez Harness depuis PyPI dans votre projet [`uv`](https://docs.astral.sh/uv/) ou dans un environnement virtuel actif :

```bash tab="uv"
uv add a13n-harness
```

```bash tab="pip"
pip install a13n-harness
```

Si vous utilisez pip, exécutez `python app.py` à la place de `uv run python app.py` dans les exemples qui suivent.

> [!NOTE]
> Pour travailler à partir du code source, clonez le dépôt avec Git et synchronisez l’espace de travail :
>
> ```bash
> git clone https://github.com/converge-ai-labs/agent-foundation.git
> cd agent-foundation
> uv sync --locked --package a13n-harness
> ```

## Exécuter un agent hors ligne et poursuivre un fil

Enregistrez le code suivant dans `app.py`, puis lancez `uv run python app.py` :

```python title="app.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "Hello from Harness!"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="You are a helpful assistant."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("First turn")
    second = await executable.run("Second turn", previous_state=first.state)
    assert second.thread_id == first.thread_id and second.run_id != first.run_id
    print(second.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

| Concept                       | Rôle                                                                                         |
| ----------------------------- | -------------------------------------------------------------------------------------------- |
| `AgentSpec`                   | Déclare les instructions, la référence du modèle, les limites et les capacités sérialisables |
| `HarnessBuilder().build(...)` | Compile `AgentSpec`, `output_type` et les capacités pour créer un agent réutilisable         |
| `executable.run(...)`         | Lance une exécution logique et renvoie un `HarnessRunResult`                                 |
| `result.state`                | Point de contrôle portable `HarnessState` à transmettre via `previous_state=`                |

## Diffuser les événements en temps réel

Utilisez `async with executable.stream(...) as stream:` pour afficher les tokens au fil de leur arrivée et libérer les ressources en sortie :

```python
from a13n_harness import HarnessEvent, HarnessRunResultEvent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

async with executable.stream("Stream a greeting") as stream:
    async for item in stream:
        if isinstance(item, HarnessRunResultEvent):
            item.result.raise_for_status()
        elif isinstance(item, HarnessEvent):
            ev = item.event
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                print(ev.part.content, end="", flush=True)
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                print(ev.delta.content_delta, end="", flush=True)
```

## Connecter un fournisseur de modèles et ajouter des capacités

Renseignez `model` dans `AgentSpec` (sans passer `model=` au constructeur), puis ajoutez des [capacités](capabilities.md) selon vos besoins :

```python
import os
from a13n_harness.capabilities import RuntimeContextCapability, WorkingStateCapability

executable = HarnessBuilder().build(
    AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Provide concise, actionable answers.",
    ),
    output_type=str,
    capabilities=(RuntimeContextCapability(), WorkingStateCapability()),
)
```

```bash
export OPENAI_API_KEY="sk-..."
export HARNESS_MODEL="openai-responses:gpt-5"
uv run python app.py
```

## Étapes suivantes

- [Agents et exécutions](agents-and-runs.md) — `RunBindings`, réorientation en cours d’exécution, limites et nouvelles tentatives
- [Outils et dépendances](tools-and-dependencies.md) — outils Python personnalisés et dépendances propres à chaque requête
- [État et reprise](state-and-resume.md) — persistance des points de contrôle JSON, création de branches à partir d’un fil et reprise après intervention humaine
- [Environnements](environments.md) — outils de gestion des fichiers, shell et bureau isolés dans un sandbox
