---
title: Tester les applications Harness
sidebarTitle: Tests
description: Écrivez des tests unitaires et d’intégration rapides et déterministes pour les agents Harness avec FunctionModel, TestModel et trois niveaux de vérification des environnements.
---

Commencez par trois tests rapides hors ligne : produire une réponse, restaurer un fil sauvegardé et consommer un flux. Ajoutez ensuite des tests ciblés pour les outils, les environnements et les plugins. Les modèles déterministes rendent la suite reproductible sans identifiants réseau.

## Écrire la suite de base hors ligne avec `FunctionModel`

Installez les dépendances de développement (`uv sync --locked --package a13n-harness --group dev`), enregistrez `test_agent.py`, puis lancez `uv run python -m pytest -q test_agent.py` :

```python title="test_agent.py"
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent, HarnessState
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turns = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turns}"


def build_agent():
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )


async def test_agent_returns_expected_output() -> None:
    result = await build_agent().run("First turn")
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None


async def test_saved_state_resumes_a_rebuilt_agent(tmp_path: Path) -> None:
    first = await build_agent().run("First turn")
    assert first.state is not None
    checkpoint = tmp_path / "thread.json"
    checkpoint.write_text(first.state.model_dump_json(), encoding="utf-8")

    restored = HarnessState.model_validate_json(checkpoint.read_text(encoding="utf-8"))
    second = await build_agent().run("Second turn", previous_state=restored)

    assert second.output_or_raise() == "turn-2"
    assert second.thread_id == first.thread_id and second.run_id != first.run_id


async def test_stream_delivers_a_terminal_result() -> None:
    terminal = None
    async with build_agent().stream("First turn") as stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None and terminal.output_or_raise() == "turn-1"
```

Harness interroge les modèles par flux : passez toujours `FunctionModel(stream_function=...)`, qui produit des fragments `str` ou des `DeltaToolCalls` comme dans [Outils et dépendances](tools-and-dependencies.md). Testez aussi la sauvegarde et le chargement réels des checkpoints dans l’hôte : un tour annulé ou en échec doit conserver le dernier checkpoint validé. Vérifiez enfin le cas où le consommateur quitte prématurément `async with executable.stream(...)`.

## Vérifier les fonctionnalités, les préfixes de prompt et les liaisons

- **Stabilité du préfixe de prompt :** si une fonctionnalité transforme les messages du modèle, testez plusieurs étapes (appel d’outil puis réponse finale). Vérifiez que la séquence des messages de la première requête correspond au préfixe de même longueur de la seconde et qu’elle reste dans l’historique de référence. Le fournisseur peut ainsi réutiliser son cache de prompt.
- **Définition et droits de l’exécution :** intégrez les consignes et outils statiques à l’exécutable et fournissez les services propres à la requête via de nouvelles liaisons `RunBindings` ([Outils et dépendances](tools-and-dependencies.md#supply-a-live-application-dependency)). Vérifiez à la fois le schéma que voit le modèle et les chemins que la politique doit bloquer.
- **Plugins installés :** testez la découverte des points d’entrée dans un environnement virtuel isolé où votre paquet est installé (voir [`examples/plugins`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)).

## Tester les environnements à trois niveaux et garder un test de bon fonctionnement

Choisissez le niveau d’environnement le plus léger qui vérifie le contrat :

| Niveau                     | Configuration                                         | Points à vérifier                                                                |
| -------------------------- | ----------------------------------------------------- | -------------------------------------------------------------------------------- |
| Unitaire                   | Interfaces typées ou services d’environnement simulés | Arguments, valeurs renvoyées, règles et erreurs                                  |
| Intégration locale         | Direct Local avec `tmp_path`                          | Opérations réelles sur les fichiers et processus, puis libération des ressources |
| Intégration de l’isolation | Démon Envd local (`make local-envd-test`)             | Négociation EIP, isolation, cycle de vie et reprise                              |

Gardez les tests du démon et un test de bon fonctionnement facultatif sur un fournisseur réel à part de la suite hors ligne par défaut. Ce dernier vérifie les schémas de sortie typés et les invariants. Pour des exemples complets, consultez [`examples/agent-app/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app/tests) et [`packages/a13n-harness/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/packages/a13n-harness/tests).
