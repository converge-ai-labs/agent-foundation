---
title: Observabilité
description: Exportez les traces, spans et métriques OpenTelemetry des exécutions Harness vers Logfire, Langfuse ou un collecteur OTLP, avec des filtres de confidentialité précis.
---

L’hôte configure les fournisseurs et exportateurs OpenTelemetry une fois au démarrage du processus. Avec `HarnessInstrumentation`, Harness instrumente automatiquement les exécutions, les appels au modèle, les outils, les étapes de reprise et les sous-agents. Évitez de doubler cette instrumentation avec `logfire.instrument_pydantic_ai()` ou `InstrumentedModel` sur les Agents déjà construits.

## Configurer OpenTelemetry en Python

Installez `opentelemetry-sdk`, enregistrez `observe.py`, puis lancez `uv run python observe.py` :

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

## Niveaux de confidentialité, spans et métriques

Réglez le niveau de détail des données exportées avec `trace_content` (`HarnessTraceContent` ou `A13N_HARNESS_TRACE_CONTENT`) :

| Règle de contenu | Texte et données des outils | Médias binaires | Paramètres de requête au modèle |
| ---------------- | --------------------------- | --------------- | ------------------------------- |
| `none`           | Exclu                       | Exclus          | Exclus                          |
| `standard`       | Inclus (par défaut)         | Exclus          | Exclus                          |
| `full`           | Inclus                      | Inclus          | Inclus                          |

- Utilisez `metadata` pour les informations de contexte, comme un canal, qui doivent aussi figurer sur certains spans enfants. Utilisez `root_attributes` pour les identifiants métier précis, par exemple un identifiant de commande, réservés au span `harness.run` de l’exécution.
- Définissez jusqu’à 32 attributs dont les clés font de 1 à 128 caractères et les valeurs textuelles jusqu’à 256 octets UTF-8. Ces attributs sont exportés même avec `trace_content="none"`. Masquez les valeurs sensibles dans l’hôte avant de les passer à Harness.
- `root_attributes` réserve `a13n.*`, `langfuse.*`, `session.id` et `user.id`. Utilisez `HarnessObservationContext.session_id` pour regrouper les traces par conversation. La valeur par défaut est l’identifiant du Thread. Les Runs en ligne partagent la session parente et conservent leur propre `a13n.thread.id`. Harness exporte `user.id` uniquement à partir d’une déclaration `user_id` de confiance.

Les traces imbriquent `harness.prepare`, `harness.skills.resolve`, les spans natifs des Agents, des modèles et des outils, `harness.operation` (reprise, délégation, passage de relais, compactage, revue d’outil) et `harness.finalize` sous `harness.run` ou sous un span actif de l’hôte issu de `instrumentation.get_tracer("agent-host")`. Les métriques utilisent la portée `a13n-harness` :

| Instrument                        | Type          | Unité       | Attributs             |
| --------------------------------- | ------------- | ----------- | --------------------- |
| `a13n.harness.run.duration`       | Histogram     | `s`         | `a13n.run.outcome`    |
| `a13n.harness.run.active`         | UpDownCounter | `{run}`     | aucun                 |
| `a13n.harness.run.model_attempts` | Histogram     | `{attempt}` | `a13n.run.outcome`    |
| `a13n.harness.operation.duration` | Histogram     | `s`         | `a13n.operation.kind` |

## Exporter via les variables d’environnement, Logfire ou Langfuse

Par défaut, `HarnessBuilder()` utilise `instrumentation="environment"` et lit dans `os.environ` les variables `A13N_HARNESS_TRACE_LEVEL` (`off` | `verbose`), `A13N_HARNESS_TRACE_CONTENT` (`none` | `standard` | `full`) et `A13N_HARNESS_METRICS` (`off` | `standard`) :

- **Collecteur OTLP générique (`opentelemetry-distro[otlp]`) :**
  ```bash
  export A13N_HARNESS_TRACE_LEVEL=verbose A13N_HARNESS_METRICS=standard
  export OTEL_SERVICE_NAME=agent-worker OTEL_TRACES_EXPORTER=otlp OTEL_METRICS_EXPORTER=otlp OTEL_LOGS_EXPORTER=none
  export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
  opentelemetry-instrument python app.py
  ```
- **Logfire :** définissez `LOGFIRE_TOKEN`, `LOGFIRE_SERVICE_NAME=agent-worker`, `A13N_HARNESS_TRACE_LEVEL=verbose` et `A13N_HARNESS_METRICS=standard`, puis appelez `logfire.configure()` **avant** de construire `HarnessBuilder()`.
- **Langfuse (traces via OTLP v4 ; conservez `A13N_HARNESS_METRICS=off`) :** définissez `OTEL_EXPORTER_OTLP_ENDPOINT="$LANGFUSE_BASE_URL/api/public/otel"` et `OTEL_EXPORTER_OTLP_HEADERS="Authorization=Basic%20<base64(pk:sk)>,x-langfuse-ingestion-version=4"`, ou lancez `make langfuse-up` pour un accès local sur `http://127.0.0.1:3000`. Si vous utilisez `LangfuseSpanProcessor` en Python, incluez `"a13n-harness"` dans `should_export_span`.

### Limiter la taille des requêtes de traces OTLP

Si votre application gère le fournisseur OpenTelemetry, utilisez l’exportateur Harness pour envoyer les traces OTLP/HTTP avec une limite de taille en octets :

```python
from a13n_harness import HarnessBuilder, HarnessInstrumentation
from a13n_harness.otlp import create_otlp_span_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(shutdown_on_exit=False)
provider.add_span_processor(BatchSpanProcessor(create_otlp_span_exporter()))
builder = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider))
```

Configurez le point d’accès et les identifiants avec les variables standard `OTEL_EXPORTER_OTLP_*`. À l’arrêt, appelez `provider.shutdown()` pour vider la file de spans. Utilisez un seul chemin d’export de traces par fournisseur : la configuration automatique d’OpenTelemetry et l’intégration native de Logfire gèrent leurs propres exportateurs.

L’exportateur Harness utilise gzip par défaut et limite chaque requête à 16 Mio de protobuf non compressé. Donnez à `A13N_OTLP_TRACES_MAX_REQUEST_BYTES` une valeur positive en octets adaptée au collecteur ou au proxy, ou passez `max_request_bytes` à la fabrique pour la remplacer. Si un span dépasse à lui seul cette limite, il est écarté et sa taille est journalisée. Définissez `OTEL_EXPORTER_OTLP_TRACES_COMPRESSION` ou `OTEL_EXPORTER_OTLP_COMPRESSION` pour remplacer gzip.

Pour la télémétrie gérée par Service, consultez [Journaux, métriques et traces de Service](../a13n-service/configuration.md#logs-metrics-and-traces).
