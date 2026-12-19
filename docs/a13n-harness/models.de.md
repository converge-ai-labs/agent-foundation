---
title: Models
description: Konfiguriere Model-Routing, dynamische Model-Resolver pro Run, Kontextbudgets, Bildeingaberichtlinien und Gateway-Session-Affinität in Harness.
---

Wähle passend zur Grenze deiner Anwendung, wie Harness ein Model auflöst:

| Bedarf                                                     | Konfiguration                                                                   |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Feste Provider-Route                                       | `AgentSpec(model="openai-responses:gpt-5")`                                     |
| Konkreter nativer Client oder Offline-`TestModel`          | `HarnessBuilder().build(..., model=native_model)` (`AgentSpec.model=None`)      |
| Auswahl von Mandant, Konto oder OAuth-Zugangsdaten pro Run | Logischer String in `AgentSpec.model` und frischer `RunBindings.model_resolver` |
| Gemeinsame eigene Gateway-Factory im Agent-Graphen         | `HarnessBuilder(gateway_provider_factory=...)` mit `gateway@provider:model`     |

## Model-Auswahl

Halte den portablen `HarnessState` frei von Zugangsdaten. Setze eine logische ID in `AgentSpec.model` und löse pro Run ein natives Pydantic-AI-`Model` auf:

```python title="models_demo.py"
import asyncio
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from pydantic_ai.models.function import FunctionModel


async def respond(messages, info):
    yield "Route selected"


async def resolve(context, model_id):
    assert model_id == "logical:support"
    return FunctionModel(stream_function=respond)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:support"), output_type=str
    )
    result = await executable.run(
        "First question", bindings=RunBindings.embedded(model_resolver=resolve)
    )
    print(result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Verwende `infer_model("openai-responses:gpt-5", provider_factory=..., patches=...)`, um native Models synchron zu erstellen oder anzupassen. Mit `get_official_model_catalog()` aus `a13n_harness.model_catalog` schlägst du offizielle Kontextmerkmale der Modelle nach.

## Model-Eigenschaften und Konfigurationsaliase

Setze `AgentSpec.model_characteristics` (`HarnessModelCharacteristics`) für lokale Kontextbudgets und `AgentSpec.model_settings` für Anfrageparameter des Providers. Benannte Presets löst du mit `resolve_model_characteristics` und `resolve_model_settings` auf:

```python
from a13n_harness import AgentSpec, HarnessModelCharacteristics
from a13n_harness.models import resolve_model_characteristics, resolve_model_settings
from pydantic_ai.settings import ModelSettings

model = "anthropic:claude-sonnet-5"
spec = AgentSpec(
    model=model,
    model_characteristics=resolve_model_characteristics(
        model,
        aliases=("anthropic:context-1m",),  # context-200k | context-400k | context-1m
        overrides=HarnessModelCharacteristics(compact_threshold=0.85),
    ),
    model_settings=resolve_model_settings(
        model,
        aliases=("anthropic:interleaved-thinking", "anthropic:max-output-128k"),
        overrides=ModelSettings(temperature=0.2),
    ),
)
```

### Richtlinie für Bildeingaben

Konfiguriere `HarnessModelCharacteristics.image_input` mit `ImageInputPolicy` oder deaktiviere die Bildvorbereitung zur Anfragezeit mit `None` (siehe [Filter](context.md#filters)):

| Feld                                                                   | Standardwert          | Bedeutung                                                                          |
| ---------------------------------------------------------------------- | --------------------- | ---------------------------------------------------------------------------------- |
| `support_gif`                                                          | `true`                | Binäre GIFs zulassen (`false` ersetzt sie durch erläuternden Text)                 |
| `max_images` / `image_retention_ratio`                                 | `20` / `0.6`          | Maximale Bildanzahl pro Anfrage und Anteil, der bei Überschreitung erhalten bleibt |
| `max_image_bytes` / `max_image_dimension`                              | `5242880` / `8000`    | Base64-Byte-Limit pro Bild (5 MiB) und maximale Pixelzahl pro Achse                |
| `split_large_images` (`image_split_max_height`, `image_split_overlap`) | `true` (`4096`, `50`) | Hohe Bilder vor dem Komprimieren teilen                                            |

## Affinität von Modellanfragen

Konfiguriere Gateway-Session-Header und das automatische Setzen von `openai_prompt_cache_key`. Die Funktion ist für `gpt-<digit>*`- und `openai/gpt-<digit>*`-Modelle standardmäßig aktiv und lässt sich über `A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED` umschalten:

```python
from a13n_harness import HarnessBuilder

builder = HarnessBuilder(
    session_affinity_header="x-litellm-session-id",
    openai_prompt_cache_key_enabled=True,
)
```

Harness befüllt beide anhand einer deterministischen UUID v5 aus `thread_id` (`derive_model_affinity_id` in `a13n_harness.model_affinity`).

## Ausgehende HTTP-Proxys

Routen aus `create_model_http_client()` berücksichtigen `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` und `NO_PROXY`, einschließlich CIDR-Blöcken und Domain-Suffixen.

## TLS-Prüfung für ausgehende Verbindungen

Eigene HTTP-Clients prüfen standardmäßig Zertifikate und Hostnamen. Setze `A13N_OUTBOUND_TLS_VERIFY=false` vor dem Start in der Prozessumgebung des Hosts ausschließlich zum lokalen Debugging mit abgefangenen Verbindungen.
