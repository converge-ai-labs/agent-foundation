---
title: Intégrer Harness dans une application hôte
description: Concevez un hôte Python multi-tenant autour de Harness, avec des checkpoints durables, des outils qui persistent entre les tours, des droits propres à chaque exécution et un flux d’événements.
---

L’**hôte** est l’application qui englobe Harness. Elle reconstitue les définitions d’Agents de confiance, fournit les identifiants et les sources d’environnement propres à chaque exécution via `RunBindings`, diffuse les événements et sauvegarde les checkpoints `HarnessState` acceptés. Consultez [`examples/agent-app`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app) pour un exemple complet et exécutable.

```mermaid
sequenceDiagram
    participant Client
    participant Host
    participant Harness
    Client->>Host: Envoyer une entrée
    Host->>Harness: stream(input, previous_state, nouvelles RunBindings)
    Harness-->>Host: HarnessEvent …, puis HarnessRunResultEvent
    Host->>Host: Vérifier le statut et sauvegarder l’état atomiquement
    Host-->>Client: Confirmer le résultat durable
```

## Reconstituer les définitions de confiance

Stockez la configuration sérialisable et sa révision dans votre base de données. Résolvez les modèles, fonctionnalités, plugins et sous-agents à l’aide de fabriques Python de confiance. Gardez en cache l’exécutable issu de `HarnessBuilder().build(...)` tant que sa révision ne change pas. Pour les catalogues volumineux, assemblez les sources avec [ToolSearch](tool-search.md#host-integration).

## Maintenir les outils actifs entre les tours

Conservez un même `ToolExecutionRuntime` pendant toute la durée de vie du processus hôte. Si vous utilisez l’état CodeAct, ajoutez un `CodeActStateOwner` par fil. Les appels shell et les exécuteurs compatibles peuvent ainsi se poursuivre en arrière-plan d’un tour à l’autre :

```python
from a13n_harness import (
    AgentSpec,
    CodeActStateOwner,
    HarnessBuilder,
    RunBindings,
    ToolExecutionConfig,
    ToolExecutionRuntime,
)
from a13n_harness.capabilities import ToolExecutionCapability


async def run_host(model) -> None:
    runtime = ToolExecutionRuntime()
    thread_values = CodeActStateOwner()
    try:
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            capabilities=(
                ToolExecutionCapability(
                    ToolExecutionConfig(mode="auto", foreground_wait_seconds=5.0)
                ),
            ),
        )
        result = await executable.run(
            "Start the task",
            bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=thread_values),
        )
        print(result.output_or_raise())
    finally:
        await runtime.close(timeout_seconds=5.0)
        await runtime.join()
```

Les Agents associés reçoivent `tool_execution_info`, `tool_execution_result`, `tool_execution_wait` et `tool_execution_cancel`. Sur un flux actif, guidez l’agent avec `await stream.steer(msg)` (mise en file d’attente), avec `immediate=True` (passage de relais immédiat strict) ou avec `immediate=True, best_effort=True`.

## Renouveler les droits et contrôler les requêtes avant envoi

Reconstituez l’identité, les identifiants, `RequestContext(headers={...})` et les montages `EnvironmentSource` dans de nouvelles liaisons `RunBindings` pour chaque exécution. `HarnessState` conserve uniquement l’historique de conversation et l’état sérialisable des fonctionnalités.

### Vérifier les appels au modèle avant leur envoi

Ajoutez `RunBindings(model_call_check=...)` (`check(ModelCall)`) si l’hôte doit autoriser ou limiter le débit de chaque requête sortante avant envoi. Rapprochez ensuite les frais des [enregistrements d’utilisation](usage-and-limits.md#usage).

## Événements et flux continu

Consommez tous les éléments `HarnessEvent` dans `async with executable.stream(...) as stream:`. Attendez le `HarnessRunResultEvent` final, émis après la libération des ressources de l’exécution. Vérifiez `result.status`, puis sauvegardez dans une même transaction le `HarnessState` accepté, l’état de l’environnement, les appels différés en attente et le bail ou jeton d’exclusion du worker ([Checkpoints côté hôte](state-and-resume.md#host-checkpointing)).
