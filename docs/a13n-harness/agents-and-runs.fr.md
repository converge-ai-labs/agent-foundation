---
title: Agents et exécutions
description: Créez des instances ExecutableAgent réutilisables en Python, exécutez des tours ou suivez-les en direct avec de nouvelles liaisons RunBindings, guidez une exécution et configurez les limites et la reprise.
---

Créez un `ExecutableAgent` réutilisable à partir d’un `AgentSpec`, puis appelez `run()` pour obtenir un résultat final ou `stream()` pour recevoir les événements en direct. Chaque appel démarre une nouvelle exécution. Passez `previous_state=first.state` pour poursuivre le même fil.

## Créer et exécuter un Agent

Enregistrez cet exemple autonome dans `runs.py`, puis lancez `uv run python runs.py` :

```python title="runs.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessRunResultEvent,
    RunBindings,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turn = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turn}"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Answer concisely."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("Draft a plan")
    print(first.output_or_raise())

    async with executable.stream(
        "Review the plan",
        previous_state=first.state,
        bindings=RunBindings.embedded(metadata={"stage": "review"}),
    ) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                print(f"event {item.sequence}")
            elif isinstance(item, HarnessRunResultEvent):
                print(item.result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### Paramètres à la construction

| Paramètre                                          | Où le définir                                |
| -------------------------------------------------- | -------------------------------------------- |
| Prompt, identifiant du modèle, réglages et budgets | `AgentSpec`                                  |
| Contrat de sortie typée                            | `output_type` (ou `AgentSpec.output_schema`) |
| Instance concrète du modèle                        | `model` (avec `AgentSpec.model=None`)        |
| Outils et comportement des fonctionnalités         | `capabilities`                               |
| Middlewares et sous-agents                         | `plugins`, `subagents`                       |
| Politique de relance après interruption du modèle  | `model_recovery`                             |

## Exécuter jusqu’au résultat

Pour le cas nominal, appelez `result.output_or_raise()`. Pour traiter chaque issue séparément, examinez `result.status` :

| Statut      | Étape suivante                                                                  | Champs utiles                         |
| ----------- | ------------------------------------------------------------------------------- | ------------------------------------- |
| `completed` | Utilisez `output` et sauvegardez `state` si vous comptez reprendre le fil       | `output`, `state`, `usage`            |
| `suspended` | Récupérez les résultats différés ou les approbations, puis reprenez l’exécution | `state`, `deferred`, `suspend_reason` |
| `failed`    | Examinez `failure` et décidez s’il faut conserver `state`                       | `failure`, `state` facultatif         |
| `cancelled` | Traitez l’annulation et examinez l’éventuel `state` partiel                     | `state` facultatif                    |

Utilisez `all_messages()` pour lire l’historique complet et `new_messages()` pour récupérer les messages ajoutés par cette exécution. Consultez [État et reprise](state-and-resume.md) pour la sauvegarde des checkpoints et [Outils côté client](client-tools.md) pour les outils différés.

## Recevoir les événements en continu

`executable.stream(...)` produit deux types d’éléments, chacun portant un `thread_id`, un `run_id` et un numéro `sequence` strictement croissant :

- `HarnessEvent` : événements natifs de l’agent et événements propres à Harness.
- `HarnessRunResultEvent` : résultat final, émis après la fermeture des ressources de l’exécution.

Consommez le flux intégralement dans le bloc `async with`. Utilisez [Stream Protocol](../a13n-stream-protocol/index.md) pour projeter ces événements en AG-UI.

### Opérations sur le flux actif

| Opération                                  | Utilité                                                        |
| ------------------------------------------ | -------------------------------------------------------------- |
| `stream.context` / `stream.usage`          | Consulter l’`AgentContext` actif ou l’utilisation courante     |
| `await stream.export_state()`              | Exporter le dernier checkpoint portable sûr                    |
| `await stream.steer(input, input_id=None)` | Mettre une consigne en file d’attente pendant l’exécution      |
| `stream.cancel()`                          | Demander l’annulation                                          |
| `stream.result`                            | Lire le résultat final après réception de l’événement terminal |

## Liaisons propres à chaque exécution

Créez de nouvelles liaisons `RunBindings` pour chaque exécution, qu’elle soit racine, reprise ou issue d’un sous-agent. Fournissez-y les services de la requête, l’identité, les droits sur l’environnement et les métadonnées :

```python
from a13n_harness import HarnessObservationContext

bindings = RunBindings.embedded(
    metadata={"request_kind": "interactive"},
    observation=HarnessObservationContext(
        name="interactive-agent-run",
        labels=("interactive",),
        metadata={"channel": "web"},
    ),
)
result = await executable.run("Summarize the change", bindings=bindings)
```

Conservez les liaisons actives en dehors de l’état `HarnessState` sauvegardé. Si la préparation de l’entrée nécessite que l’environnement soit déjà ouvert, passez `input_factory=make_input`.

## Configurer la définition

### Charger et adapter des préréglages

Chargez un préréglage YAML et créez une variante immuable avec `with_updates()` :

```python
preset = AgentSpec.from_file("research-agent.yaml")
local = preset.with_updates(
    model_settings={"temperature": 0.1, "max_tokens": 8_000},
    toolset_instructions=False,
)
```

- `system_prompt` définit les blocs de prompt statiques, actualisés automatiquement lors des exécutions suivantes sur l’historique sauvegardé.
- `instructions` fournit les consignes propres à la requête. Réglez `toolset_instructions=False` pour désactiver les consignes automatiques des jeux d’outils.

### Limites d’utilisation et nouvelles tentatives

```python
from pydantic_ai.usage import UsageLimits

spec = AgentSpec(
    usage_limits=UsageLimits(request_limit=100, total_tokens_limit=200_000),
    retries={"tools": 2, "output": 1},
)
```

- Par défaut, Harness autorise `1,000` requêtes au modèle par exécution. Passez `UsageLimits(request_limit=None)` pour lever ce plafond. Passer `usage_limits=` à `run()` remplace l’ensemble du budget de la définition.
- Les valeurs par défaut de `AgentSpec.retries` sont de `5` pour les échecs des outils et de `3` pour les échecs de validation de la sortie.
- Pour reprendre un flux du modèle qui a été interrompu, configurez `model_recovery=ModelRecoveryPolicy(...)` sur `HarnessBuilder().build(...)`.

### Conservation à la reprise à froid

Une heure après la dernière réponse du modèle, si le fil est resté inactif, Harness tronque les chaînes trop longues des anciens résultats d’outils déjà traités. Les fichiers `SKILL.md` lus font exception. Réglez ou désactivez ce comportement dans `AgentSpec` :

```python
from a13n_harness.filters import ColdStartFilterConfiguration

spec = AgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=3_600))
disabled = spec.with_updates(cold_start_filter=None)
```

## Guides associés

- [Modèles](models.md) : choix du modèle, alias, caractéristiques et affinité des requêtes.
- [Utilisation et limites](usage-and-limits.md) : comptage des tokens et suivi des coûts.
- [Observation](observation.md) : identifiants de corrélation et traçage OpenTelemetry.
- [Hébergement](hosting.md) : assemblage et libération des ressources en production.
