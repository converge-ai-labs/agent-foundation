---
title: Nutzung, Limits und Preise
description: Setze Anfrage- und Token-Budgets für Harness-Runs durch, erfasse die Nutzung über Turns und Sub-Agents hinweg und berechne Kosten mit anpassbaren Preiskatalogen.
---

Setze Anfrage- und Token-Budgets über `AgentSpec.usage_limits` (`pydantic_ai.usage.UsageLimits`). Lies zugeordnete Nutzungsdaten und Kosten in USD aus `result.usage` und `result.usage_records` und streame Snapshots an einen `usage_reporter` des Hosts.

## Budgets setzen und Nutzung melden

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

## Nutzung

- **`result.usage` / `stream.usage`:** Unabhängiger `RunUsageSummary` mit Anfragen, Eingabe-, Ausgabe-, Cache- und Audio-Token, Tool-Aufrufen, USD-Kosten als `Decimal` und Kennzeichen für unbekannte Kosten.
- **`result.usage_records`:** Zugeordnete Einträge pro Aufruf mit `call_id` (wie bei [Prüfungen vor dem Auslösen](hosting.md#check-model-calls-before-dispatch)), `source` (primäres Modell, `tool.review`, `files.media_understanding`, Sub-Agents) und Metadaten zur Preisregel.
- **Abrechnungsbereiche:** Reguläre Aufrufe von `run()` oder `stream()` beginnen einen neuen `usage_id`-Bereich. Übergib `resume_usage=True`, um den gespeicherten Bereich `a13n.usage` über Runs hinweg fortzuführen, oder implementiere `UsageDeltaReporter.report_delta(delta)` für inkrementelle Speicherung.

## Preiskataloge und eigene Preisregeln

`HarnessBuilder` bindet standardmäßig `CatalogModelCostCapability` an. Sie verwendet mitgelieferte und aktualisierte Preise (`get_current_pricing_catalog()` in `a13n_harness.pricing`) und berücksichtigt die Metadaten `service_tier` der tatsächlich bedienten Stufe.

- **Katalog im Hintergrund aktualisieren:** Starte `prices.update_in_background()` und `run_official_model_updates` (`a13n_harness.model_catalog_updates`) einmal in einem lang laufenden Host-Prozess. `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0` deaktiviert die offiziellen Aktualisierungen.
- **Eigene Modellpreise:** Überschreibe bestimmte `provider:model`-Einträge beim Erstellen. Mit `NoModelCostCapability()` deaktivierst du die lokale Kostenberechnung:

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
