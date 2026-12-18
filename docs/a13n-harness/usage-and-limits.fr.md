---
title: Utilisation, limites et tarification
description: Appliquez des budgets de requêtes et de tokens aux exécutions Harness, cumulez l’utilisation entre les tours et les sous-agents, et calculez les coûts à partir de catalogues personnalisables.
---

Fixez les budgets de requêtes et de tokens via `AgentSpec.usage_limits` (`pydantic_ai.usage.UsageLimits`). Consultez l’utilisation attribuée et le coût en dollars US dans `result.usage` ou `result.usage_records`, et transmettez les instantanés à un `usage_reporter` côté hôte.

## Fixer des budgets et suivre l’utilisation

```python title="usage_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.usage import UsageSnapshot, select_usage_snapshot
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import UsageLimits


class LatestUsage:
    def __init__(self) -> None:
        self.snapshots: dict[str, UsageSnapshot] = {}

    async def report(self, snapshot: UsageSnapshot) -> None:
        prev = self.snapshots.get(snapshot.usage_id)
        self.snapshots[snapshot.usage_id] = (
            snapshot.model_copy(deep=True) if prev is None else select_usage_snapshot(prev, snapshot)
        )


async def main() -> None:
    reporter = LatestUsage()
    executable = HarnessBuilder().build(
        AgentSpec(
            usage_limits=UsageLimits(request_limit=10, total_tokens_limit=50_000),
            retries={"tools": 2, "output": 1},
        ),
        output_type=str,
        model=TestModel(),
    )
    first = await executable.run("Start work", bindings=RunBindings.embedded(usage_reporter=reporter))
    continued = await executable.run(
        "Continue same accounting scope",
        previous_state=first.state,
        resume_usage=True,
        bindings=RunBindings.embedded(usage_reporter=reporter),
    )
    print(first.usage.requests, continued.usage.requests)


asyncio.run(main())
```

## Utilisation

- **`result.usage` et `stream.usage` :** `RunUsageSummary` autonome qui contient les requêtes, les tokens d’entrée, de sortie, de cache et audio, les appels d’outils, le coût en USD sous forme de `Decimal` et les indicateurs de coût inconnu.
- **`result.usage_records` :** enregistrements attribués par appel, avec `call_id` (correspondant aux [contrôles avant envoi](hosting.md#check-model-calls-before-dispatch)), `source` (modèle principal, `tool.review`, `files.media_understanding`, sous-agents) et métadonnées de la règle de tarification.
- **Périmètres de comptabilisation :** les appels ordinaires à `run()` ou à `stream()` ouvrent un nouveau périmètre `usage_id`. Passez `resume_usage=True` pour reprendre le périmètre `a13n.usage` sauvegardé entre les exécutions, ou implémentez `UsageDeltaReporter.report_delta(delta)` pour un stockage incrémental.

## Catalogues de prix et tarifs personnalisés

Par défaut, `HarnessBuilder` ajoute `CatalogModelCostCapability`. Cette fonctionnalité s’appuie sur les prix embarqués et actualisés (`get_current_pricing_catalog()` dans `a13n_harness.pricing`) et tient compte des métadonnées `service_tier` renvoyées par le fournisseur.

- **Actualisation du catalogue en arrière-plan :** lancez une seule fois `prices.update_in_background()` et `run_official_model_updates` (`a13n_harness.model_catalog_updates`) dans le processus hôte de longue durée. `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0` désactive les mises à jour officielles.
- **Tarifs personnalisés :** remplacez les entrées `provider:model` concernées à la construction, ou passez `NoModelCostCapability()` pour désactiver le calcul des coûts en local :

```python
from decimal import Decimal
from a13n_harness.pricing import (
    CatalogModelCostCapability,
    ModelPriceRule,
    ModelPricingEntry,
    PriceComponent,
)

entry = ModelPricingEntry(
    provider="demo",
    model="text-model",
    source="host",
    source_revision="v1",
    rules=(
        ModelPriceRule(
            rule_id="standard",
            prices=(
                PriceComponent(price_key="input_mtok", price=Decimal("1")),
                PriceComponent(price_key="output_mtok", price=Decimal("2")),
            ),
        ),
    ),
)
costs = CatalogModelCostCapability(pricing_updates={entry.key: entry})
```
