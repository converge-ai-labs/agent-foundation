---
title: Observación
description: Exporta trazas estructuradas, spans y métricas de las ejecuciones de Harness mediante OpenTelemetry a Logfire, Langfuse o un colector OTLP, con controles detallados de privacidad.
---

El host configura los proveedores y exportadores de OpenTelemetry una vez al iniciar el proceso. `HarnessInstrumentation` instrumenta automáticamente cada ejecución, llamada al modelo, ejecución de herramienta, paso de recuperación y subagente. Evita duplicar la instrumentación envolviendo los agentes ya construidos en `logfire.instrument_pydantic_ai()` o `InstrumentedModel`.

## Configurar OpenTelemetry en Python

Instala `opentelemetry-sdk`, guarda `observe.py` y ejecuta `uv run python observe.py`:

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

## Niveles de privacidad, spans y métricas

Controla el detalle de la carga exportada con `trace_content` (`HarnessTraceContent` o `A13N_HARNESS_TRACE_CONTENT`):

| Política de contenido | Texto y cargas de herramientas | Contenido multimedia binario | Parámetros de solicitud al modelo |
| --------------------- | ------------------------------ | ---------------------------- | --------------------------------- |
| `none`                | Omitidos                       | Omitido                      | Omitidos                          |
| `standard`            | Incluidos (predeterminado)     | Omitido                      | Omitidos                          |
| `full`                | Incluidos                      | Incluido                     | Incluidos                         |

- Usa `metadata` para contexto, como un canal, que también deba aparecer en determinados spans hijos. Usa `root_attributes` para identificadores de negocio concretos, como el ID de un pedido, que solo correspondan al span `harness.run` de la ejecución.
- Configura hasta 32 atributos con claves de 1 a 128 caracteres y cadenas de hasta 256 bytes UTF-8 como valores. Se exportan incluso con `trace_content="none"`; oculta los valores sensibles en el host antes de pasarlos a Harness.
- `root_attributes` reserva `a13n.*`, `langfuse.*`, `session.id` y `user.id`. Usa `HarnessObservationContext.session_id` para agrupar trazas por conversación. El valor predeterminado es el ID del Hilo. Las Ejecuciones en línea comparten la sesión superior y conservan su propio `a13n.thread.id`. Harness solo exporta `user.id` a partir de una declaración `user_id` de confianza.

Las trazas anidan `harness.prepare`, `harness.skills.resolve`, los spans nativos del agente, el modelo y las herramientas, `harness.operation` (recuperación, delegación, traspaso, compactación y revisión de herramientas) y `harness.finalize` dentro de `harness.run` o bajo un span activo del host obtenido de `instrumentation.get_tracer("agent-host")`. Las métricas se emiten en el ámbito `a13n-harness`:

| Instrumento                       | Tipo          | Unidad      | Atributos             |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histograma    | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | Ninguno               |
| `a13n.harness.run.model_attempts` | Histograma    | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histograma    | `s`         | `a13n.operation.kind` |

## Exportar mediante variables de entorno, Logfire o Langfuse

`HarnessBuilder()` usa `instrumentation="environment"` de forma predeterminada. Lee `A13N_HARNESS_TRACE_LEVEL` (`off` | `verbose`), `A13N_HARNESS_TRACE_CONTENT` (`none` | `standard` | `full`) y `A13N_HARNESS_METRICS` (`off` | `standard`) de `os.environ`:

- **Colector OTLP genérico (`opentelemetry-distro[otlp]`):**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire:** Establece `LOGFIRE_TOKEN`, `LOGFIRE_SERVICE_NAME=agent-worker`, `A13N_HARNESS_TRACE_LEVEL=verbose` y `A13N_HARNESS_METRICS=standard`. Llama a `logfire.configure()` **antes** de construir `HarnessBuilder()`.
- **Langfuse (trazas por OTLP v4; conserva `A13N_HARNESS_METRICS=off`):** Establece `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"` y `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"`, o ejecuta `make langfuse-up` localmente en `http://127.0.0.1:3000`. Si usas `LangfuseSpanProcessor` en Python, incluye `"a13n-harness"` en `should_export_span`.

### Limitar el tamaño de las solicitudes de trazas OTLP

Si tu aplicación controla el proveedor de OpenTelemetry, usa el exportador de Harness para enviar trazas OTLP/HTTP con un límite de bytes:

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

Configura el endpoint y las credenciales mediante las variables estándar `OTEL_EXPORTER_OTLP_*`. Al cerrar la aplicación, llama a `provider.shutdown()` para enviar los spans que queden en cola. Usa una sola vía de exportación de trazas para el proveedor. Las configuraciones automáticas de OpenTelemetry y las nativas de Logfire administran sus propios exportadores.

El exportador de Harness usa gzip por defecto y limita cada solicitud a 16 MiB de protobuf sin comprimir. Establece `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` en un número positivo de bytes que admita tu colector o proxy, o pasa `max_request_bytes` a la fábrica para sustituir ese límite. Si un span no cabe por sí solo, se descarta y se registra su tamaño. Usa `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` o `OTEL_EXPORTER_OTLP_COMPRESSION` para cambiar la compresión gzip.

Para telemetría gestionada por Service, consulta [Registros, métricas y trazas de Service](../a13n-service/configuration.md#logs-metrics-and-traces).
