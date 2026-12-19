---
title: Consumo, limites e preços
description: Aplique limites de requisições e tokens no Harness, acumule o consumo de turnos e subagentes e calcule custos com catálogos de preços personalizáveis.
---

Defina limites de requisições e tokens com `AgentSpec.usage_limits` (`pydantic_ai.usage.UsageLimits`). Consulte consumo atribuído e custo em USD em `result.usage` / `result.usage_records` e envie snapshots ao `usage_reporter` do Host.

## Defina limites e informe o consumo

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

## Consumo

- **`result.usage` / `stream.usage`:** cópia independente de `RunUsageSummary` com requisições, tokens de entrada, saída, cache e áudio, chamadas de ferramentas, custo em USD como `Decimal` e indicadores de custo desconhecido.
- **`result.usage_records`:** registros atribuídos a cada chamada, com `call_id` (correspondente às [verificações antes do envio](hosting.md#check-model-calls-before-dispatch)), `source` (modelo principal, `tool.review`, `files.media_understanding` ou subagentes) e metadados da regra de preço.
- **Escopos de contabilização:** chamadas comuns a `run()` e `stream()` abrem um novo escopo `usage_id`. Passe `resume_usage=True` para continuar o escopo salvo em `a13n.usage` entre execuções ou implemente `UsageDeltaReporter.report_delta(delta)` para armazenamento incremental.

## Catálogos de preços e substituição de valores

Por padrão, `HarnessBuilder` adiciona `CatalogModelCostCapability` com os preços empacotados e suas atualizações (`get_current_pricing_catalog()` em `a13n_harness.pricing`). A capacidade respeita os metadados de `service_tier` usados na requisição atendida.

- **Atualização do catálogo em segundo plano:** execute `prices.update_in_background()` e `run_official_model_updates` (`a13n_harness.model_catalog_updates`) uma vez em um processo Host de longa duração. `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0` desativa as atualizações oficiais.
- **Preços personalizados por modelo:** substitua entradas `provider:model` específicas durante a construção ou passe `NoModelCostCapability()` para desativar o cálculo local:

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
