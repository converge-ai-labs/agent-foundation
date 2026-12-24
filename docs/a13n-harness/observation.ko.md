---
title: 관찰
description: Harness 실행의 구조화된 OpenTelemetry 추적, 스팬, 메트릭을 세부적인 개인정보 필터와 함께 Logfire, Langfuse, OTLP 수집기로 내보냅니다.
---

호스트는 프로세스를 시작할 때 OpenTelemetry 제공자와 내보내기를 한 번 설정합니다. Harness는 `HarnessInstrumentation`으로 모든 실행, 모델 호출, 도구 실행, 복구 단계, 하위 에이전트를 자동 계측합니다. 빌드한 에이전트에 `logfire.instrument_pydantic_ai()`나 `InstrumentedModel`을 중복으로 적용하지 마세요.

## Python에서 OpenTelemetry 설정

`opentelemetry-sdk`를 설치하고 `observe.py`를 저장한 뒤 `uv run python observe.py`를 실행하세요.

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

## 개인정보 보호 수준, 스팬, 메트릭

내보내는 페이로드의 상세 수준은 `trace_content`(`HarnessTraceContent` 또는 `A13N_HARNESS_TRACE_CONTENT`)로 제어합니다.

| 콘텐츠 정책 | 텍스트와 도구 페이로드 | 바이너리 미디어 | 모델 요청 매개변수 |
| ----------- | ---------------------- | --------------- | ------------------ |
| `none`      | 생략                   | 생략            | 생략               |
| `standard`  | 포함(기본값)           | 생략            | 생략               |
| `full`      | 포함                   | 포함            | 포함               |

선택한 하위 스팬에도 표시할 정보(채널 등)는 `metadata`에 넣으세요. 실행의 `harness.run` 스팬에만 넣을 정확한 업무 식별자(주문 ID 등)는 `root_attributes`에 넣습니다. 속성은 최대 32개이며, 키는 1~128자, 문자열 값은 UTF-8 기준 최대 256바이트입니다. `trace_content="none"`이어도 속성은 내보내므로 민감한 값은 호스트에서 가린 뒤 Harness에 전달하세요.

`root_attributes`에서 `a13n.*`, `langfuse.*`, `session.id`, `user.id`는 예약되어 있습니다. 대화별로 추적을 묶으려면 `HarnessObservationContext.session_id`를 설정하세요. 기본값은 스레드 ID입니다. 인라인 실행은 상위 세션을 공유하면서 자체 `a13n.thread.id`를 유지합니다. Harness는 신뢰할 수 있는 `user_id` 클레임에서만 `user.id`를 내보냅니다.

추적은 `harness.prepare`, `harness.skills.resolve`, 네이티브 에이전트·모델·도구 스팬, `harness.operation`(복구, 위임, 인계, 압축, 도구 검토), `harness.finalize`를 `harness.run` 안에 중첩합니다. `instrumentation.get_tracer("agent-host")`에서 가져온 활성 호스트 스팬이 있으면 그 아래에 중첩합니다. 메트릭은 `a13n-harness` 범위에 내보냅니다.

| 계측기                            | 타입          | 단위        | 속성                  |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histogram     | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | 없음                  |
| `a13n.harness.run.model_attempts` | Histogram     | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histogram     | `s`         | `a13n.operation.kind` |

## 환경 변수, Logfire 또는 Langfuse로 내보내기

`HarnessBuilder()`는 기본적으로 `instrumentation="environment"`를 사용하고, `os.environ`에서 `A13N_HARNESS_TRACE_LEVEL`(`off` | `verbose`), `A13N_HARNESS_TRACE_CONTENT`(`none` | `standard` | `full`), `A13N_HARNESS_METRICS`(`off` | `standard`)를 읽습니다.

- **일반 OTLP 수집기(`opentelemetry-distro[otlp]`):**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire:** `LOGFIRE_TOKEN`, `LOGFIRE_SERVICE_NAME=agent-worker`, `A13N_HARNESS_TRACE_LEVEL=verbose`, `A13N_HARNESS_METRICS=standard`를 설정한 뒤 `HarnessBuilder()`를 구성하기 **전에** `logfire.configure()`를 호출하세요.
- **Langfuse(OTLP v4로 추적을 내보내며 `A13N_HARNESS_METRICS=off` 유지):** `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"`과 `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"`를 설정합니다. 또는 `make langfuse-up`으로 `http://127.0.0.1:3000`에서 로컬 실행합니다. Python에서 `LangfuseSpanProcessor`를 사용하는 경우 `should_export_span`에 `"a13n-harness"`를 포함하세요.

### OTLP 추적 요청 크기 제한

애플리케이션이 OpenTelemetry 제공자를 직접 관리한다면 Harness 내보내기를 사용해 크기가 제한된 OTLP/HTTP 추적을 전송하세요.

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

엔드포인트와 자격 증명은 표준 `OTEL_EXPORTER_OTLP_*` 변수로 설정합니다. 애플리케이션을 종료할 때 `provider.shutdown()`을 호출해 대기 중인 스팬을 마저 보냅니다. 제공자마다 추적 내보내기 경로는 하나만 사용하세요. OpenTelemetry 자동 설정과 Logfire 기본 설정은 각각 자체 내보내기를 관리합니다.

Harness 내보내기는 기본값으로 gzip을 사용하고 각 요청을 압축 전 protobuf 기준 16 MiB로 제한합니다. `A13N_OTLP_TRACES_MAX_REQUEST_BYTES`를 수집기 또는 프록시에 맞는 양수 바이트 값으로 지정하거나 팩터리에 `max_request_bytes`를 전달해 재정의하세요. 스팬 하나가 한도를 넘으면 폐기하고 크기를 로그에 남깁니다. gzip을 바꾸려면 `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` 또는 `OTEL_EXPORTER_OTLP_COMPRESSION`을 설정합니다.

Service에서 관리하는 텔레메트리는 [Service 로그, 메트릭, 추적](../a13n-service/configuration.md#logs-metrics-and-traces)을 참고하세요.
