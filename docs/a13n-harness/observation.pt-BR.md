---
title: Observação
description: Exporte traces, spans e métricas OpenTelemetry das execuções do Harness para Logfire, Langfuse ou um coletor OTLP com controles de privacidade granulares.
---

O Host configura os provedores e exportadores do OpenTelemetry uma vez, na inicialização do processo. A partir daí, `HarnessInstrumentation` instrumenta automaticamente cada execução, chamada de modelo, ação de ferramenta, passo de recuperação e subagente. Evite duplicar essa instrumentação com `logfire.instrument_pydantic_ai()` ou `InstrumentedModel` nos agentes já construídos.

## Configure o OpenTelemetry em Python

Instale `opentelemetry-sdk`, salve `observe.py` e execute `uv run python observe.py`:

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

## Níveis de privacidade, spans e métricas

Controle o nível de detalhe dos payloads exportados com `trace_content` (`HarnessTraceContent` ou `A13N_HARNESS_TRACE_CONTENT`):

| Política de conteúdo | Texto e payloads de ferramentas | Mídia binária | Parâmetros de requisição do modelo |
| -------------------- | ------------------------------- | ------------- | ---------------------------------- |
| `none`               | Omitidos                        | Omitida       | Omitidos                           |
| `standard`           | Incluídos (padrão)              | Omitida       | Omitidos                           |
| `full`               | Incluídos                       | Incluída      | Incluídos                          |

- Use `metadata` para contexto, como um canal que deve aparecer também em determinados spans filhos. Use `root_attributes` para identificadores de negócio exatos, como um número de pedido, que devem constar somente no span `harness.run` da execução.
- Defina até 32 atributos com chaves de 1 a 128 caracteres e valores de string de até 256 bytes em UTF-8. Eles são exportados mesmo com `trace_content="none"`. Oculte os valores sensíveis no Host antes de passá-los ao Harness.
- `root_attributes` reserva `a13n.*`, `langfuse.*`, `session.id` e `user.id`. Use `HarnessObservationContext.session_id` para agrupar traces por conversa. O valor padrão é o ID da Thread. As execuções inline compartilham a sessão principal e mantêm o próprio `a13n.thread.id`. O Harness só exporta `user.id` a partir de uma declaração `user_id` confiável.

Os traces aninham `harness.prepare`, `harness.skills.resolve`, os spans nativos de agente, modelo e ferramenta, `harness.operation` (recuperação, delegação, transferência de contexto, compactação e revisão de ferramentas) e `harness.finalize` dentro de `harness.run` ou em um span ativo do Host criado com `instrumentation.get_tracer("agent-host")`. As métricas são emitidas no escopo `a13n-harness`:

| Instrumento                       | Tipo          | Unidade     | Atributos             |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histogram     | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | nenhum                |
| `a13n.harness.run.model_attempts` | Histogram     | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histogram     | `s`         | `a13n.operation.kind` |

## Exporte por variáveis de ambiente, Logfire ou Langfuse

Por padrão, `HarnessBuilder()` usa `instrumentation="environment"` e lê `A13N_HARNESS_TRACE_LEVEL` (`off` | `verbose`), `A13N_HARNESS_TRACE_CONTENT` (`none` | `standard` | `full`) e `A13N_HARNESS_METRICS` (`off` | `standard`) de `os.environ`:

- **Coletor OTLP genérico (`opentelemetry-distro[otlp]`):**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire:** defina `LOGFIRE_TOKEN`, `LOGFIRE_SERVICE_NAME=agent-worker`, `A13N_HARNESS_TRACE_LEVEL=verbose` e `A13N_HARNESS_METRICS=standard`. Chame `logfire.configure()` **antes** de construir `HarnessBuilder()`.
- **Langfuse (traces via OTLP v4; mantenha `A13N_HARNESS_METRICS=off`):** defina `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"` e `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"` ou execute `make langfuse-up` localmente em `http://127.0.0.1:3000`. Ao usar `LangfuseSpanProcessor` em Python, inclua `"a13n-harness"` em `should_export_span`.

### Limite o tamanho das requisições OTLP de trace

Se a aplicação gerencia o provedor OpenTelemetry, use o exportador do Harness para enviar traces OTLP/HTTP com limite de bytes:

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

Configure o endpoint e as credenciais com as variáveis padrão `OTEL_EXPORTER_OTLP_*`. No encerramento da aplicação, chame `provider.shutdown()` para enviar os spans na fila. Use um caminho de exportação de traces por provedor. As configurações automáticas do OpenTelemetry e a integração nativa do Logfire gerenciam seus próprios exportadores.

O exportador do Harness usa gzip por padrão e limita cada requisição a 16 MiB de protobuf descompactado. Defina `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` com um número positivo de bytes aceito pelo coletor ou proxy, ou passe `max_request_bytes` à fábrica para definir outro limite. Um span que exceder o limite sozinho é descartado, e seu tamanho é registrado no log. Para substituir gzip, defina `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` ou `OTEL_EXPORTER_OTLP_COMPRESSION`.

Para a telemetria gerenciada pelo Service, veja [Logs, métricas e traces do Service](../a13n-service/configuration.md#logs-metrics-and-traces).
