---
title: État et reprise
description: Sauvegardez des checkpoints de conversation, sérialisez HarnessState en JSON, créez des branches de fil et reprenez les exécutions en attente d’une approbation humaine.
---

`HarnessState` est un checkpoint Pydantic portable qui contient le `thread_id` du fil, l’historique des messages et l’état propre à chaque fonctionnalité, notamment les notes de travail, les valeurs `store` de CodeAct et la filiation des sous-agents. Les identifiants, sockets actives et règles de l’hôte restent exclusivement dans `RunBindings`.

## Poursuivre, sérialiser ou créer une branche de fil

```python title="continue_thread.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState

executable = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
)

# Turn 1 -> serialize to JSON for PostgreSQL / SQLite / disk
first = await executable.run("Remember code 8492.")
saved_json = first.state.model_dump_json()

# Turn 2 -> restore and continue the same thread_id in a new run_id
restored = HarnessState.model_validate_json(saved_json)
second = await executable.run("What code did I give you?", previous_state=restored)

# Or fork into an independent branch with a fresh thread_id
branch = restored.fork()
forked_result = await executable.run("Try an alternate approach.", previous_state=branch)
```

Pendant la diffusion (`async with executable.stream(...) as stream:`), appelez `await stream.export_state()` pour obtenir un checkpoint intermédiaire sûr. Vous pouvez aussi lire le `HarnessRunResultEvent.result.state` final une fois les ressources de l’exécution libérées.

## Suspension structurée

Lorsqu’un outil demande une approbation (`ask`) ou une entrée externe ou humaine (`ask_user_question` ou outils clients), l’exécution s’arrête proprement et renvoie `result.status == "suspended"`, `result.state` et `result.deferred` (`deferred.approvals` et `deferred.calls`).

### Relancer une reprise différée interrompue

Sauvegardez ensemble `result.state` et `result.deferred`. Après avoir recueilli les réponses ou approbations, lancez une nouvelle exécution avec `DeferredToolResume`. Si la reprise par flux est interrompue avant la validation de la première étape du modèle, associez le checkpoint exporté à `stream.pending_deferred_input` :

```python
from a13n_harness import DeferredToolResume

answers = first.deferred.build_results(
    approvals={approval_call_id: True},
    calls={question_call_id: {"answers": {"Which scope?": "Focused"}}},
)
resumed = await executable.run(
    previous_state=first.state,
    deferred_resume=DeferredToolResume(first.deferred, answers),
)
```

## Reprendre les appels d’outils restés sans réponse

Si un processus s’arrête au milieu d’un lot d’outils et que vous reprenez depuis un checkpoint interrompu, Harness rapproche les appels sans réponse selon leur déclaration explicite `recovery_retryable()` et votre politique de reprise. Seuls les appels déclarés sûrs sont relancés, sous de nouvelles permissions. Les appels non idempotents sont marqués comme interrompus, pour que le modèle examine d’abord l’état externe.

## Checkpoints côté hôte

En production, sur un hôte à plusieurs workers :

1. Protégez les écritures de checkpoints par un bail ou un jeton d’exclusion propre à chaque fil afin qu’un worker devenu obsolète n’écrase pas un état plus récent.
2. Validez atomiquement `result.state`, l’état de l’environnement, `MemoryCursors` et l’éventuelle enveloppe `deferred` en attente avant de confirmer l’achèvement au client.
3. En cas d’échec (`result.status == "failed"`), examinez `result.failure`, puis décidez de conserver `result.state` ou de revenir au checkpoint du tour précédent.
