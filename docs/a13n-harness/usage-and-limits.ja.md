---
title: 利用量、上限、料金
description: Harness の実行にリクエスト数とトークン数の予算を設け、ターンやサブエージェントをまたいで利用量を集計し、カスタマイズ可能な料金カタログでコストを算出します。
---

`AgentSpec.usage_limits`（`pydantic_ai.usage.UsageLimits`）でリクエスト数とトークン数の予算を設定します。呼び出し元ごとの利用量や米ドル建てのコストは `result.usage` / `result.usage_records` で読み取り、途中経過はホストの `usage_reporter` に送れます。

## 予算を設定して利用量を報告する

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

## 利用量

- **`result.usage` / `stream.usage`:** 独立した `RunUsageSummary` です。リクエスト数、入力・出力・キャッシュ・音声の各トークン数、ツール呼び出し数、`Decimal` の米ドル建てコスト、コスト不明を示すフラグを含みます。
- **`result.usage_records`:** 呼び出しごとのレコードです。[送信前チェック](hosting.md#check-model-calls-before-dispatch)と対応する `call_id`、主モデル、`tool.review`、`files.media_understanding`、サブエージェントなどを示す `source`、料金ルールのメタデータを含みます。
- **集計の単位:** 通常の `run()` / `stream()` は新しい `usage_id` のスコープを開始します。保存済みの `a13n.usage` スコープを実行の間で引き継ぐには `resume_usage=True` を渡します。差分を保存する場合は `UsageDeltaReporter.report_delta(delta)` を実装します。

## 料金カタログと独自の料金設定

`HarnessBuilder` は、同梱および更新された料金データを使う `CatalogModelCostCapability` を既定で追加します。`a13n_harness.pricing` の `get_current_pricing_catalog()` を使い、モデルの応答が返す `service_tier` メタデータを反映します。

- **カタログのバックグラウンド更新:** 長時間稼働するホストプロセスで、`prices.update_in_background()` と `run_official_model_updates`（`a13n_harness.model_catalog_updates`）を一度起動します。`A13N_OFFICIAL_MODELS_AUTO_UPDATE=0` で公式データの更新を無効にできます。
- **モデルの独自料金:** 構築時に特定の `provider:model` の項目を上書きできます。ローカルでの費用計算を無効にするには `NoModelCostCapability()` を渡します。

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
