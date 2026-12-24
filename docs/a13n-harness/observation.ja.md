---
title: 実行の観測
description: Harness の実行から、構造化された OpenTelemetry のトレース、スパン、メトリクスを、詳細なプライバシーフィルターを通して Logfire、Langfuse、任意の OTLP コレクターにエクスポートします。
---

ホストはプロセス起動時に OpenTelemetry のプロバイダーとエクスポーターを一度設定します。Harness は `HarnessInstrumentation` を通じて、実行、モデル呼び出し、ツール実行、復旧ステップ、子エージェントを自動で計測します。二重計測を避けるため、構築済みのエージェントを `logfire.instrument_pydantic_ai()` や `InstrumentedModel` でさらにラップしないでください。

## Python で OpenTelemetry を設定する

`opentelemetry-sdk` をインストールし、`observe.py` を保存して `uv run python observe.py` を実行します。

```python title="observe.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessInstrumentation,
    HarnessObservationContext,
    HarnessTraceContent,
    RunBindings,
)
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del messages, info
    yield "Observed locally."


async def main() -> None:
    resource = Resource.create({"service.name": "observation-demo"})
    spans = InMemorySpanExporter()
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(resource=resource, metric_readers=[reader])
    try:
        instrumentation = HarnessInstrumentation(
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
            trace_content=HarnessTraceContent.STANDARD,
        )
        executable = HarnessBuilder(instrumentation=instrumentation).build(
            AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond)
        )
        bindings = RunBindings.embedded(
            observation=HarnessObservationContext(
                name="answer-question",
                session_id="conversation-42",
                labels=("interactive", "support"),
                metadata={"channel": "web"},
                root_attributes={"business.order_id": "order:123"},
            )
        )
        result = await executable.run("Check observation", bindings=bindings)
        print(result.output_or_raise())
        tracer_provider.force_flush()
        print("Spans:", [s.name for s in spans.get_finished_spans()])
    finally:
        meter_provider.shutdown()
        tracer_provider.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
```

## プライバシーレベル、スパン、メトリクス

`trace_content`（`HarnessTraceContent` または `A13N_HARNESS_TRACE_CONTENT`）で、エクスポートするペイロードの詳細度を設定します。

| コンテンツポリシー | テキストとツールのペイロード | バイナリメディア | モデルリクエストのパラメーター |
| ------------------ | ---------------------------- | ---------------- | ------------------------------ |
| `none`             | 含めない                     | 含めない         | 含めない                       |
| `standard`         | 含める（既定値）             | 含めない         | 含めない                       |
| `full`             | 含める                       | 含める           | 含める                         |

- チャネル名など、一部の子スパンにも引き継ぐコンテキストには `metadata` を使います。注文 ID のように、実行の `harness.run` スパンだけに記録する業務上の識別子には `root_attributes` を使います。
- 属性は最大 32 個、キーは 1〜128 文字、文字列値は UTF-8 で最大 256 バイトです。`trace_content="none"` の場合でもエクスポートされるため、機密性のある値は Harness に渡す前にホストでマスキングしてください。
- `root_attributes` では `a13n.*`、`langfuse.*`、`session.id`、`user.id` は予約済みです。会話ごとにトレースをまとめるには `HarnessObservationContext.session_id` を設定します。既定値は Thread ID です。インラインの Run は親とセッションを共有し、独自の `a13n.thread.id` を保持します。Harness は信頼できる `user_id` クレームからのみ `user.id` を出力します。

トレースでは `harness.run` の下に、`harness.prepare`、`harness.skills.resolve`、エージェント・モデル・ツールのネイティブスパン、`harness.operation`（復旧、委任、引き継ぎ、圧縮、ツール審査）、`harness.finalize` が入ります。ホストに `instrumentation.get_tracer("agent-host")` から取得したアクティブなスパンがある場合は、その配下に入ります。メトリクスは `a13n-harness` スコープで発行されます。

| 測定器                            | 型            | 単位        | 属性                  |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histogram     | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | なし                  |
| `a13n.harness.run.model_attempts` | Histogram     | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histogram     | `s`         | `a13n.operation.kind` |

## 環境変数、Logfire、Langfuse でエクスポートする

`HarnessBuilder()` は既定で `instrumentation="environment"` を使い、`os.environ` から `A13N_HARNESS_TRACE_LEVEL`（`off` または `verbose`）、`A13N_HARNESS_TRACE_CONTENT`（`none`、`standard`、`full`）、`A13N_HARNESS_METRICS`（`off` または `standard`）を読み取ります。

- **汎用 OTLP コレクター（`opentelemetry-distro[otlp]`）:**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire:** `LOGFIRE_TOKEN`、`LOGFIRE_SERVICE_NAME=agent-worker`、`A13N_HARNESS_TRACE_LEVEL=verbose`、`A13N_HARNESS_METRICS=standard` を設定し、`HarnessBuilder()` を構築する**前に** `logfire.configure()` を呼び出します。
- **Langfuse（OTLP v4 経由のトレース。`A13N_HARNESS_METRICS=off` は維持）:** `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"` と `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"` を設定します。ローカルの場合は `make langfuse-up` を実行し、`http://127.0.0.1:3000` を使うこともできます。Python で `LangfuseSpanProcessor` を使う場合は、`should_export_span` の対象に `"a13n-harness"` を含めます。

### OTLP トレースリクエストのサイズを制限する

アプリケーションが OpenTelemetry プロバイダーを所有する場合は、Harness のエクスポーターを使って、バイト数に上限を設けた OTLP/HTTP トレースを送信できます。

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

エンドポイントと認証情報は標準の `OTEL_EXPORTER_OTLP_*` 環境変数で設定します。アプリケーションの終了時に `provider.shutdown()` を呼び出して、キューのスパンを送信しきります。プロバイダーごとに一つのトレース送信経路を使います。OpenTelemetry の自動設定や Logfire のネイティブ設定では、それぞれがエクスポーターを管理します。

Harness のエクスポーターは既定で gzip を使い、リクエストごとに圧縮前の protobuf を 16 MiB までに制限します。コレクターやプロキシに収まる正のバイト数を `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` に指定するか、ファクトリーに `max_request_bytes` を渡して上書きできます。単独で上限に収まらないスパンは破棄され、サイズがログに記録されます。gzip の指定を上書きするには `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` または `OTEL_EXPORTER_OTLP_COMPRESSION` を設定します。

Service が管理するテレメトリーについては、[Service のログ、メトリクス、トレース](../a13n-service/configuration.md#logs-metrics-and-traces)を参照してください。
