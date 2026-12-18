---
title: Outils gérés
description: Attribuez aux outils Pydantic AI des identifiants stables, des limites de sortie et des permissions configurables dans Harness.
---

Utilisez `HarnessTool` quand un outil a besoin d’un sélecteur de permission stable et de son propre budget de sortie. Configurez l’accès avec `ToolPermissionsCapability`, qui s’applique également aux outils natifs ordinaires et aux outils MCP locaux.

## Définir et autoriser un `HarnessTool`

Donnez à chaque outil un `tool_id` stable. Ciblez cet identifiant dans les règles de permission : elles continueront à s’appliquer si le regroupement des outils modifie le nom affiché.

```python
from a13n_harness.tools import (
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
    ToolPermissions,
    ToolPermissionsCapability,
)
from pydantic_ai.capabilities import Capability


def read_record(record_id: int) -> dict[str, int]:
    return {"record_id": record_id}


tool = HarnessTool(
    read_record,
    harness_metadata=HarnessToolMetadata(
        tool_id="records.read",
        output_policy=ToolOutputPolicy(max_inline_bytes=4096, max_output_bytes=16384),
    ),
)
permissions = ToolPermissionsCapability(ToolPermissions(rules={"records.read": "allow"}))
capabilities = (Capability(tools=[tool], id="records"), permissions)
```

Passez `capabilities` à `HarnessBuilder.build()`. Le schéma natif des paramètres reste la référence pour la validation. Harness vérifie que les arguments gérés tiennent dans 64 Kio de JSON à valeurs finies, puis transmet les valeurs typées. Si le délai de l’outil géré expire, l’issue est inconnue ; vérifiez l’état de la cible ou l’accusé de réception du fournisseur avant de réessayer.

## Choisir les permissions des outils

Ajoutez `ToolPermissionsCapability` au constructeur pour cibler les identifiants stables (`HarnessToolMetadata.tool_id`, `tool/<toolset-id>/<name>` ou `mcp/<source-id>/<name>`) :

```python
from a13n_harness.capabilities import ToolReviewConfig, ToolReviewRule, ToolRiskLevel
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability

permissions = ToolPermissionsCapability(
    ToolPermissions(
        default="inherit",
        rules={
            "environment.shell_exec": "review",
            "filesystem.remove": "ask",
            "tool/reporting/*": "review",
            "mcp/untrusted-source/*": "deny",
        },
    ),
    review=ToolReviewConfig(
        model="review-model",
        instruction="Treat private customer data exports as high risk.",
        shell_instruction="Treat irreversible shell operations as extra-high risk.",
        risk_threshold=ToolRiskLevel.EXTRA_HIGH,
        on_flagged="deny",
        rules={
            "tool/reporting/*": ToolReviewRule(
                risk_threshold=ToolRiskLevel.HIGH, on_flagged="approval_required"
            ),
        },
    ),
)
```

| Mode      | Effet                                                                                         |
| --------- | --------------------------------------------------------------------------------------------- |
| `inherit` | Conserve le réglage par défaut déclaré par l’outil et son paramètre natif `requires_approval` |
| `allow`   | Exécute l’outil sans demande de permission ni évaluation du risque                            |
| `deny`    | Refuse avant l’envoi (`ToolFailed` avec `error.code` en JSON)                                 |
| `ask`     | Suspend l’exécution avec une demande d’approbation différée (`deferred.approvals`)            |
| `review`  | Évalue le risque (de `low` à `extra_high`) via un modèle de revue ou `review()` personnalisé  |

## Gérer les approbations et limiter les sorties

- **Approbations :** un outil peut aussi consulter `ctx.deps.tool_approval` ou lever `ApprovalRequired`. Demandez l’approbation avant d’écrire des données, d’envoyer une requête ayant des effets de bord ou de lancer une opération payante. L’approbation peut faire exécuter la fonction à nouveau. Reprenez un lot d’approbations suspendu avec `DeferredToolResume(first.deferred, first.deferred.build_results(approvals={call_id: True}))` (voir [Intervention humaine](human-in-the-loop.md)).
- **Limites de sortie (`ToolOutputPolicy`) :** choisissez `overflow="spill"` (par défaut : enregistre la sortie intégrale après masquage des données sensibles dans `.a13n/tmp/tool-results/` si un montage de l’environnement est accessible en écriture), `"truncate"` ou `"fail"`.

### Exécutions sans intervention

Passez `RunBindings(unattended=True)` ou `RunBindings.embedded(unattended=True)` pour exécuter l’agent sans intervention humaine. L’exécution masque les outils nécessitant une entrée externe ou soumis à la permission effective `ask` ou `deny` avant qu’ils soient visibles par le modèle, la recherche d’outils ou CodeAct. Les sous-agents intégrés au tour héritent de ce mode. Les autres outils, y compris les outils MCP configurés et les outils natifs du fournisseur, restent disponibles selon les règles habituelles. Aucune métadonnée d’outil n’est requise pour activer ce mode.

Les vérifications qui dépendent des arguments s’appliquent toujours. Si une revue shell ou une autre vérification exige une approbation, l’appel échoue. Il en va de même pour les demandes imprévues de données externes. L’exécution ne donne pas d’approbation et ne se met pas en attente d’une réponse.
