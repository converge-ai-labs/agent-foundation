---
title: 사용량, 한도, 가격
description: Harness 실행의 요청 및 토큰 예산을 적용하고, 여러 턴과 서브에이전트의 사용량을 누적하며, 사용자 정의 가격 카탈로그로 비용을 계산합니다.
---

`AgentSpec.usage_limits`(`pydantic_ai.usage.UsageLimits`)로 요청·토큰 예산을 설정합니다. `result.usage` / `result.usage_records`에서 호출에 귀속된 사용량과 USD 비용을 읽거나 호스트의 `usage_reporter`에 스냅샷을 스트리밍할 수 있습니다.

## 예산 설정과 사용량 보고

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

## 사용량

- **`result.usage` / `stream.usage`:** 실행 상태와 분리된 `RunUsageSummary`를 반환합니다. 요청 수, 입력·출력·캐시·오디오 토큰, 도구 호출 수, `Decimal` USD 비용, 비용을 알 수 없음을 나타내는 플래그가 포함됩니다.
- **`result.usage_records`:** 호출별 레코드로, [발송 전 검사](hosting.md#check-model-calls-before-dispatch)와 일치하는 `call_id`, `source`(기본 모델, `tool.review`, `files.media_understanding`, 서브에이전트), 가격 규칙 메타데이터를 담습니다.
- **집계 범위:** 일반 `run()` / `stream()` 호출은 새 `usage_id` 범위를 시작합니다. 여러 실행에서 저장된 `a13n.usage` 범위를 이어가려면 `resume_usage=True`를 전달하고, 사용량 변경분을 저장하려면 `UsageDeltaReporter.report_delta(delta)`를 구현하세요.

## 가격 카탈로그와 사용자 정의 재정의

`HarnessBuilder`는 기본으로 `CatalogModelCostCapability`를 연결합니다. 번들에 포함되거나 갱신된 가격 정보(`a13n_harness.pricing`의 `get_current_pricing_catalog()`)를 사용하며, 제공된 `service_tier` 메타데이터를 반영합니다.

- **백그라운드 카탈로그 갱신:** 오래 실행되는 호스트 프로세스에서 `prices.update_in_background()`와 `run_official_model_updates`(`a13n_harness.model_catalog_updates`)를 한 번 실행합니다. 공식 갱신을 끄려면 `A13N_OFFICIAL_MODELS_AUTO_UPDATE=0`을 설정하세요.
- **모델 단가 재정의:** 빌드 시 특정 `provider:model` 항목을 덮어씁니다. 로컬 비용 계산을 끄려면 `NoModelCostCapability()`를 전달하세요.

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
