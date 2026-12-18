---
title: Uso, límites y precios
description: Aplica presupuestos de solicitudes y tokens a ejecuciones de Harness, acumula uso entre turnos y subagentes y calcula costos con catálogos de precios personalizables.
---

Establece presupuestos de solicitudes y tokens con `AgentSpec.usage_limits` (`pydantic_ai.usage.UsageLimits`), lee el uso atribuido y el costo en USD en `result.usage` y `result.usage_records`, y envía instantáneas a un `usage_reporter` del host.

## Fijar presupuestos e informar del uso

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

## Uso

- **`result.usage` / `stream.usage`:** Copia independiente de `RunUsageSummary` con solicitudes, tokens de entrada, salida, caché y audio, llamadas a herramientas, costo en USD en `Decimal` e indicadores de costo desconocido.
- **`result.usage_records`:** Registros con atribución por llamada. Incluyen `call_id`, que coincide con las [comprobaciones previas al envío](hosting.md#check-model-calls-before-dispatch), `source` (modelo principal, `tool.review`, `files.media_understanding` o subagentes) y metadatos de las reglas de precios.
- **Ámbitos de contabilización:** Las llamadas normales a `run()` o `stream()` crean un ámbito `usage_id`. Pasa `resume_usage=True` para continuar el ámbito `a13n.usage` guardado entre ejecuciones o implementa `UsageDeltaReporter.report_delta(delta)` para almacenar datos de forma incremental.

## Catálogos de precios y tarifas personalizadas

`HarnessBuilder` añade `CatalogModelCostCapability` por defecto con los precios incluidos y sus actualizaciones (`get_current_pricing_catalog()` en `a13n_harness.pricing`, que respeta los metadatos `service_tier` devueltos por el proveedor).

- **Actualización del catálogo en segundo plano:** Ejecuta `prices.update_in_background()` y `run_official_model_updates` (`a13n_harness.model_catalog_updates`) una vez en un proceso host de larga duración. `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0` desactiva las actualizaciones oficiales.
- **Tarifas personalizadas por modelo:** Sustituye entradas `provider:model` específicas al construir el agente o pasa `NoModelCostCapability()` para desactivar el cálculo local de costos:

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
