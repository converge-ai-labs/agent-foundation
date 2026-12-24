---
title: Beobachtung
description: Exportiere strukturierte OpenTelemetry-Traces, Spans und Metriken aus Harness-Runs mit abgestuften Datenschutzfiltern an Logfire, Langfuse oder einen OTLP-Collector.
---

Der Host konfiguriert OpenTelemetry-Provider und -Exporter einmal beim Prozessstart. Harness instrumentiert jeden Run, Modellaufruf, jede Tool-Ausführung, jeden Wiederherstellungsschritt und jeden Sub-Agent automatisch über `HarnessInstrumentation`. Verzichte bei so erstellten Agents auf eine doppelte Instrumentierung mit `logfire.instrument_pydantic_ai()` oder `InstrumentedModel`.

## OpenTelemetry in Python konfigurieren

Installiere `opentelemetry-sdk`, speichere `observe.py` und führe `uv run python observe.py` aus:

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

## Datenschutzstufen, Spans und Metriken

Lege den Detailgrad der exportierten Payloads mit `trace_content` fest (`HarnessTraceContent` oder `A13N_HARNESS_TRACE_CONTENT`):

| Inhaltsrichtlinie | Text und Tool-Payloads | Binärmedien | Parameter der Modellanfrage |
| ----------------- | ---------------------- | ----------- | --------------------------- |
| `none`            | Ausgelassen            | Ausgelassen | Ausgelassen                 |
| `standard`        | Enthalten (Standard)   | Ausgelassen | Ausgelassen                 |
| `full`            | Enthalten              | Enthalten   | Enthalten                   |

- Verwende `metadata` für Kontext wie einen Kanal, der auch auf ausgewählten untergeordneten Spans erscheinen soll. Setze konkrete Geschäfts-IDs wie eine Bestellnummer in `root_attributes`, wenn sie ausschließlich zum `harness.run`-Span des Runs gehören.
- Setze bis zu 32 Attribute mit 1–128 Zeichen pro Schlüssel und bis zu 256 UTF-8-Bytes pro String-Wert. Diese Attribute werden auch bei `trace_content="none"` exportiert. Maskiere sensible Werte daher im Host, bevor du sie an Harness übergibst.
- `root_attributes` reserviert `a13n.*`, `langfuse.*`, `session.id` und `user.id`. Mit `HarnessObservationContext.session_id` gruppierst du Traces nach Gespräch. Standardmäßig gilt die Thread-ID. Inline-Runs teilen die übergeordnete Sitzung und behalten ihre eigene `a13n.thread.id`. Harness exportiert `user.id` nur aus einem vertrauenswürdigen `user_id`-Claim.

Traces verschachteln `harness.prepare`, `harness.skills.resolve`, native Agent-, Model- und Tool-Spans, `harness.operation` (Wiederherstellung, Delegation, Übergabe, Kompaktierung, Tool-Prüfung) und `harness.finalize` unter `harness.run` beziehungsweise unter einem aktiven Host-Span aus `instrumentation.get_tracer("agent-host")`. Metriken erscheinen im Scope `a13n-harness`:

| Instrument                        | Typ           | Einheit     | Attribute             |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histogram     | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | Keine                 |
| `a13n.harness.run.model_attempts` | Histogram     | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histogram     | `s`         | `a13n.operation.kind` |

## Über Umgebungsvariablen, Logfire oder Langfuse exportieren

`HarnessBuilder()` verwendet standardmäßig `instrumentation="environment"` und liest `A13N_HARNESS_TRACE_LEVEL` (`off` | `verbose`), `A13N_HARNESS_TRACE_CONTENT` (`none` | `standard` | `full`) und `A13N_HARNESS_METRICS` (`off` | `standard`) aus `os.environ`:

- **Allgemeiner OTLP-Collector (`opentelemetry-distro[otlp]`):**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire:** Setze `LOGFIRE_TOKEN`, `LOGFIRE_SERVICE_NAME=agent-worker`, `A13N_HARNESS_TRACE_LEVEL=verbose` und `A13N_HARNESS_METRICS=standard`. Rufe dann `logfire.configure()` **vor** dem Erstellen von `HarnessBuilder()` auf.
- **Langfuse (Traces über OTLP v4; behalte `A13N_HARNESS_METRICS=off` bei):** Setze `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"` und `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"` oder starte lokal `make langfuse-up` unter `http://127.0.0.1:3000`. Wenn du `LangfuseSpanProcessor` in Python nutzt, nimm `"a13n-harness"` in `should_export_span` auf.

### Größe von OTLP-Trace-Anfragen begrenzen

Wenn deine Anwendung den OpenTelemetry-Provider selbst verwaltet, verwende den Harness-Exporter für OTLP/HTTP-Traces mit Byte-Obergrenze:

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

Konfiguriere Endpunkt und Zugangsdaten mit den Standardvariablen `OTEL_EXPORTER_OTLP_*`. Rufe beim Beenden der Anwendung `provider.shutdown()` auf, um ausstehende Spans zu versenden. Verwende pro Provider einen Trace-Exportweg. Automatische OpenTelemetry- und native Logfire-Setups verwalten ihre Exporter selbst.

Der Harness-Exporter verwendet standardmäßig gzip und begrenzt Anfragen auf jeweils 16 MiB unkomprimiertes Protobuf. Setze `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` auf eine positive Byte-Anzahl, die dein Collector oder Proxy akzeptiert, oder übergib `max_request_bytes` an die Factory. Ein Span, der allein das Limit überschreitet, wird verworfen; seine Größe wird protokolliert. Setze `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` oder `OTEL_EXPORTER_OTLP_COMPRESSION`, um gzip zu überschreiben.

Für durch Service verwaltete Telemetrie siehe [Logs, Metriken und Traces in Service](../a13n-service/configuration.md#logs-metrics-and-traces).
