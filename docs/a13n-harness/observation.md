---
title: Observation
description: Export structured OpenTelemetry traces, spans, and metrics from Harness runs to Logfire, Langfuse, or any OTLP collector with fine-grained privacy filters.
---

The Host configures OpenTelemetry providers and exporters once at process startup; Harness instruments every Run, model call, tool execution, recovery step, and child Agent automatically through `HarnessInstrumentation` (do not wrap built Agents in duplicate `logfire.instrument_pydantic_ai()` or `InstrumentedModel`).

## Configure OpenTelemetry in Python

Install `opentelemetry-sdk`, save `observe.py`, and run `uv run python observe.py`:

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

## Privacy levels, spans, and metrics

Control exported payload detail via `trace_content` (`HarnessTraceContent` or `A13N_HARNESS_TRACE_CONTENT`):

| Content policy | Text & tool payloads | Binary media | Model request parameters |
| -------------- | -------------------- | ------------ | ------------------------ |
| `none`         | Omitted              | Omitted      | Omitted                  |
| `standard`     | Included (default)   | Omitted      | Omitted                  |
| `full`         | Included             | Included     | Included                 |

- Use `metadata` for context such as a channel that should also appear on selected child spans. Use `root_attributes` for exact business identifiers, such as an order ID, that belong only on the Run's `harness.run` span.
- Set up to 32 attributes with keys of 1–128 characters and string values of up to 256 UTF-8 bytes. They are exported even with `trace_content="none"`, so redact sensitive values in the Host before passing them to Harness.
- `root_attributes` reserves `a13n.*`, `langfuse.*`, `session.id`, and `user.id`. Set `HarnessObservationContext.session_id` to group traces by conversation; the default is the Thread ID. Inline Runs share the enclosing session and keep their own `a13n.thread.id`. Harness exports `user.id` only from a trusted `user_id` claim.

Traces nest `harness.prepare`, `harness.skills.resolve`, native Agent/Model/tool spans, `harness.operation` (recovery, delegation, handoff, compaction, tool review), and `harness.finalize` inside `harness.run` (or under an active Host span from `instrumentation.get_tracer("agent-host")`). Metrics are emitted under the `a13n-harness` scope:

| Instrument                        | Type          | Unit        | Attributes            |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histogram     | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | none                  |
| `a13n.harness.run.model_attempts` | Histogram     | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histogram     | `s`         | `a13n.operation.kind` |

## Export via environment variables, Logfire, or Langfuse

`HarnessBuilder()` defaults to `instrumentation="environment"`, reading `A13N_HARNESS_TRACE_LEVEL` (`off` | `verbose`), `A13N_HARNESS_TRACE_CONTENT` (`none` | `standard` | `full`), and `A13N_HARNESS_METRICS` (`off` | `standard`) from `os.environ`:

- **Generic OTLP collector (`opentelemetry-distro[otlp]`):**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire:** Set `LOGFIRE_TOKEN`, `LOGFIRE_SERVICE_NAME=agent-worker`, `A13N_HARNESS_TRACE_LEVEL=verbose`, and `A13N_HARNESS_METRICS=standard`, then call `logfire.configure()` **before** constructing `HarnessBuilder()`.
- **Langfuse (traces via OTLP v4; keep `A13N_HARNESS_METRICS=off`):** Set `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"` and `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"` (or run `make langfuse-up` locally at `http://127.0.0.1:3000`). When using `LangfuseSpanProcessor` in Python, include `"a13n-harness"` in `should_export_span`.

### Limit OTLP trace request size

When your application owns the OpenTelemetry provider, use the Harness exporter to send byte-bounded OTLP/HTTP traces:

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

Configure the endpoint and credentials with the standard `OTEL_EXPORTER_OTLP_*` variables. At application shutdown, call `provider.shutdown()` to drain queued spans. Use one trace export path for the provider; automatic OpenTelemetry and native Logfire setups manage their own exporters.

The Harness exporter defaults to gzip and limits each request to 16 MiB of uncompressed protobuf. Set `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` to a positive byte count that fits your collector or proxy, or pass `max_request_bytes` to the factory to override it. A span that cannot fit on its own is dropped and logged by size. Set `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` or `OTEL_EXPORTER_OTLP_COMPRESSION` to override gzip.

For Service-managed telemetry, see [Service logs, metrics and traces](../a13n-service/configuration.md#logs-metrics-and-traces).
