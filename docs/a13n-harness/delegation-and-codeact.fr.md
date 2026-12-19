---
title: Délégation et CodeAct
description: Orchestrez des workflows multi-agents avec des sous-agents ou pilotez des outils externes en parallèle avec CodeAct et Python.
---

La **délégation** isole les rôles spécialisés dans des contextes de prompt et des modèles distincts. Avec **CodeAct**, un Agent peut composer des boucles, des filtres et des appels concurrents avec `asyncio.gather` dans un environnement Python restreint, sans aller-retour supplémentaire au modèle.

| Besoin                                                       | Mécanisme                                          |
| ------------------------------------------------------------ | -------------------------------------------------- |
| Séparation des rôles ou relecture par un spécialiste         | `SubagentCapability` intégrée au tour (`delegate`) |
| Travail en arrière-plan qui se poursuit après le tour parent | [Sous-agents asynchrones](#asynchronous-children)  |
| Boucles, filtrage ou appels d’outils en parallèle            | `CodeActCapability` (`run_code`, `run_program`)    |

## Déléguer au sein du tour

Déclarez un `AgentDefinition` enfant et rattachez-le au parent avec `SubagentCapability` et `SubagentDefinition` :

```python title="delegation_demo.py"
import os
from a13n_harness import AgentDefinition, AgentSpec, HarnessBuilder, SubagentDefinition
from a13n_harness.capabilities import SubagentCapability

reviewer = AgentDefinition(
    agent=AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Analyze the plan and report concrete architectural risks.",
    ),
    output_type=str,
    definition_id="plan-reviewer-v1",
)

parent = HarnessBuilder().build(
    AgentDefinition(
        agent=AgentSpec(
            model=os.environ["HARNESS_MODEL"],
            instructions="Delegate deep reviews to 'reviewer', then synthesize.",
        ),
        output_type=str,
        definition_id="coordinator-v1",
        capabilities=(SubagentCapability(),),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Reviews plans for architectural and security risks.",
                agent=reviewer,
            ),
        ),
    )
)
```

Le parent appelle `delegate(subagent="reviewer", prompt=...)` pour démarrer un fil enfant, puis `resume_subagent(execution_id=..., prompt=...)` pour poursuivre ce même fil. Le `HarnessState` du parent conserve la filiation des sous-agents.

## CodeAct

Activez `CodeActCapability` et encapsulez les jeux d’outils concernés dans `CodeActPolicyToolset`. Le modèle peut alors les appeler comme des fonctions Python asynchrones dans `run_code` ou `run_program` :

```python title="codeact_demo.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from pydantic_ai.capabilities import Capability
from pydantic_ai.toolsets import FunctionToolset


def double(value: int) -> int:
    return value * 2


math_tools = Capability(
    id="math-tools",
    toolsets=[
        CodeActPolicyToolset(
            wrapped=FunctionToolset([double], id="math-functions"),
            policy=CodeActToolPolicy(tools={"double": True}),
            reject_unknown_tools=True,
        )
    ],
)

calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
    capabilities=(
        math_tools,
        CodeActCapability(CodeActConfig(max_tool_calls=32, max_concurrency=8, timeout_seconds=60)),
    ),
)
```

Dans `run_code`, le modèle peut paralléliser des appels avec `await asyncio.gather(double(value=10), double(value=20))`, lancer les scripts `.codeact.py` de l’espace de travail via `run_program` et conserver des valeurs JSON d’un tour à l’autre dans `HarnessState` avec `await store(key, value)`, `await load(key)` et `await forget(key)`.

### Soumettre directement une sortie structurée

Définissez `CodeActConfig(allow_final_output=True)` pour que CodeAct puisse soumettre un résultat structuré au cours du même aller-retour au modèle. Par exemple, configurez l’Agent avec un modèle de sortie Pydantic :

```python
import os

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from pydantic import BaseModel


class Answer(BaseModel):
    total: int


calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=Answer,
    capabilities=(CodeActCapability(CodeActConfig(allow_final_output=True)),),
)
```

Pour les exécutions hors temps réel à sortie structurée, le catalogue CodeAct répertorie les fonctions de sortie dans `run_code` et `run_program`. Pour cet Agent, le modèle peut terminer un extrait par `final_result(total=6 * 7)`. L’appel arrête l’extrait à cet endroit et soumet les arguments à validation. Si le schéma ou un validateur de sortie rejette le résultat, Pydantic AI transmet le retour au modèle par son mécanisme natif de nouvelle tentative. Le comportement reste inchangé pour `output_type=str` et pour les exécutions en temps réel.

## Sous-agents asynchrones

Pour que les exécutions des sous-agents se poursuivent après le tour parent, fournissez un `SubagentOperator` côté hôte :

```python
capability = SubagentCapability(async_enabled=True, operator=host_operator)
```

Vous disposez alors de `delegate`, `subagent_info`, `wait_subagent`, `steer_subagent`, `cancel_subagent` et `resume_subagent`.

### Gérer les réponses côté hôte

Les sous-agents intégrés au tour définissent `RunBindings.deferred_tools_supported=False`, car ils ne peuvent pas se mettre en pause indépendamment. Avec un `SubagentOperator` asynchrone, un sous-agent qui rencontre une question ou une approbation différée passe à l’état `suspended`, sauvegarde son `HarnessState` et reprend via `DeferredToolResume` une fois la réponse recueillie par l’hôte.
