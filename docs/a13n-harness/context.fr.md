---
title: Contexte et état de travail
description: Injectez le contexte dynamique de l’exécution et de l’espace de travail, conservez les notes et listes de tâches, et compactez les longs historiques de conversation.
---

Les fonctionnalités de contexte enrichissent chaque requête au modèle. L’état de travail conserve les tâches et les notes structurées d’un tour à l’autre. Le compactage maintient les conversations longues dans la fenêtre de contexte du modèle.

## Choisir le bon mécanisme

| Besoin                                                             | Mécanisme                                                                |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------ |
| Heure courante, utilisation ou métadonnées de l’exécution          | `RuntimeContextCapability`                                               |
| Arborescence de l’espace de travail ou `AGENTS.md` du projet       | `WorkspaceOutlineCapability` et `FileContextCapability`                  |
| Tâches et notes entre les tours                                    | [État de travail](#working-state) (`WorkingStateCapability`)             |
| Historique allégé pour les fils de longue durée                    | `CompactionCapability`, `HandoffCapability` ou `executable.compact(...)` |
| Reprise après dépassement de la fenêtre de contexte du fournisseur | Récupération du contexte (activée par défaut)                            |
| Connaissances durables partagées entre plusieurs fils              | [Mémoire par fichiers ou par enregistrements](memory.md)                 |

## Injecter du contexte intégré ou personnalisé

Ajoutez les fonctionnalités de contexte intégrées à `HarnessBuilder` ou implémentez `AbstractModelContextCapability`. Utilisez `request.history.matches_latest(block)` pour n’ajouter les blocs statiques qu’en cas de changement :

```python
from a13n_harness.capabilities import (
    FileContextCapability,
    RuntimeContextCapability,
    WorkspaceOutlineCapability,
)
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
)


class WorkspaceGuide(AbstractModelContextCapability):
    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        block = ModelContextBlock(
            source_id="example.guide",
            key="workspace",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="Workspace guidance: run focused tests before committing.",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
```

`FileContextCapability` charge le fichier `AGENTS.md` à la racine de l’espace de travail une fois par exécution logique. Elle détecte aussi les fichiers `AGENTS.md` des sous-répertoires immédiats et les points d’entrée signalés par `.agents/skills`.

## État de travail

`WorkingStateCapability` enregistre les notes structurées et les listes de tâches dans `HarnessState`. Elles restent disponibles entre les tours, les checkpoints et les compactages d’historique sans alourdir l’historique brut des messages. Utilisez la [mémoire](memory.md) pour partager des informations entre des fils indépendants.

## Configuration de l’exécution et règles d’hôtes

Passez `RunConfiguration` via `RunBindings` pour partager les réglages d’extension et la liste des hôtes HTTP(S) autorisés entre les outils et les plugins :

Les exécutions du SDK utilisent `private_network_access="deny"` par défaut et ne se connectent directement qu’à des adresses publiques. Pour un serveur Ollama, un serveur de développement ou un point d’accès MCP local, passez `RunBindings(configuration=RunConfiguration(private_network_access="allow_local"))`. `allowed_hosts` s’applique séparément ; les adresses connues des services de métadonnées cloud restent bloquées en connexion directe.

### Règles d’hôtes et expressions régulières

`allowed_hosts=None` autorise tous les hôtes ; un ensemble vide les bloque tous. Chaque entrée correspond au nom d’hôte complet normalisé (`re.fullmatch`), sous forme de nom exact ou de motif `regex:` :

```python
from a13n_harness import RunBindings, RunConfiguration

configuration = RunConfiguration(
    allowed_hosts={
        "api.vendor.example",
        r"regex:(api|docs)\.example\.com",
        r"regex:(?:[a-z0-9-]+\.)*assets\.example\.com",
    },
    extensions={"example.reader": {"images": True}},
)
bindings = RunBindings.embedded(configuration=configuration)
```

## Filtres

Les filtres transforment les requêtes sortantes au modèle sans modifier l’historique sauvegardé :

- **Filtre de reprise à froid :** après une période d’inactivité, tronque les chaînes trop longues dans les anciens résultats d’outils déjà traités. Les fichiers `SKILL.md` lus font exception.
- **Filtre de préparation des images :** applique les limites de `model_characteristics.image_input` (nombre, proportion conservée, taille maximale en octets base64 et traitement des GIF).

## Compacter les fils volumineux

Choisissez entre le compactage automatique en cours d’exécution, le passage de relais demandé par l’agent et le compactage déclenché par l’hôte entre deux exécutions :

```python
from a13n_harness.capabilities import (
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
)

# 1. Automatic compaction during a Run (defaults to 90% of context_window_tokens):
compaction = CompactionCapability(CompactionPolicy(trigger_tokens=100_000))

# 2. Agent-called summarize tool:
handoff = HandoffCapability()

# 3. Host-triggered out-of-band compaction on a settled checkpoint between Runs:
# compacted = await executable.compact(previous_state=saved_state)
```

Pour suggérer un résumé avant une nouvelle tâche, passez `RunBindings.embedded(task_summary_reminder="initial_input")`. Par défaut, `HandoffConfiguration.new_task_summary_reminder_threshold` correspond à `0.50` de la fenêtre de contexte du modèle ; passez à `None` pour désactiver le rappel initial de cet Agent. `summary_reminder_tokens` règle séparément les rappels après réception de résultats d’outils. `include_summary_reminder=False` désactive les deux rappels.

Après avoir résumé l’historique, Harness conserve les tâches et notes de travail courantes dans le `HarnessState` compacté et émet `CompactionSummaryEvent`. Si l’hôte compacte l’historique séparément en arrière-plan, il peut aussi passer `compaction_result` avec `previous_state` à `run()` ou à `stream()`.
