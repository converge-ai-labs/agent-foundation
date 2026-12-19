---
title: Agents und Runs
description: Erstelle wiederverwendbare ExecutableAgent-Instanzen in Python, führe Turns mit frischen RunBindings aus, streame Ereignisse, steuere aktive Runs und konfiguriere Limits und Wiederherstellung.
---

Erstelle einen wiederverwendbaren `ExecutableAgent` aus einem `AgentSpec`. Rufe dann `run()` für das Endergebnis oder `stream()` für Live-Ereignisse auf. Jeder Aufruf startet einen neuen Run. Mit `previous_state=first.state` setzt du denselben Thread fort.

## Agent erstellen und ausführen

Speichere das Offline-Beispiel als `runs.py` und führe `uv run python runs.py` aus:

```python title="runs.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessRunResultEvent,
    RunBindings,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turn = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turn}"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Answer concisely."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("Draft a plan")
    print(first.output_or_raise())

    async with executable.stream(
        "Review the plan",
        previous_state=first.state,
        bindings=RunBindings.embedded(metadata={"stage": "review"}),
    ) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                print(f"event {item.sequence}")
            elif isinstance(item, HarnessRunResultEvent):
                print(item.result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### Eingaben beim Erstellen

| Eingabe                                                 | Konfiguration                                  |
| ------------------------------------------------------- | ---------------------------------------------- |
| Prompt, Model-ID, Einstellungen und Budgets             | `AgentSpec`                                    |
| Typisierter Ausgabevertrag                              | `output_type` (oder `AgentSpec.output_schema`) |
| Konkrete Model-Instanz                                  | `model` (mit `AgentSpec.model=None`)           |
| Tools und Verhalten der Funktionen                      | `capabilities`                                 |
| Middleware und Sub-Agents                               | `plugins`, `subagents`                         |
| Wiederholungsrichtlinie bei unterbrochenem Modellaufruf | `model_recovery`                               |

## Bis zum Ergebnis ausführen

Rufe im üblichen Erfolgsfall `result.output_or_raise()` auf oder verzweige nach `result.status`:

| Status      | Nächster Schritt                                                                      | Wichtige Felder                       |
| ----------- | ------------------------------------------------------------------------------------- | ------------------------------------- |
| `completed` | Nutze `output` und speichere `state`, wenn du den Thread fortsetzt.                   | `output`, `state`, `usage`            |
| `suspended` | Sammle zurückgestellte Tool-Ergebnisse oder Freigaben und setze den Thread dann fort. | `state`, `deferred`, `suspend_reason` |
| `failed`    | Prüfe `failure` und entscheide, ob du `state` behältst.                               | `failure`, optional `state`           |
| `cancelled` | Behandle den Abbruch und prüfe einen ggf. vorhandenen Teilzustand in `state`.         | optional `state`                      |

Verwende `all_messages()` für den vollständigen Verlauf und `new_messages()` für Nachrichten aus diesem Run. Siehe [Zustand und Fortsetzung](state-and-resume.md) für das Speichern von Checkpoints und [Client-Tools](client-tools.md) für zurückgestellte Tools.

## Ereignisse streamen

`executable.stream(...)` liefert zwei Arten von Elementen. Beide tragen `thread_id`, `run_id` und eine monoton steigende `sequence`:

- `HarnessEvent` – native Agent-Ereignisse und Harness-Erweiterungsereignisse.
- `HarnessRunResultEvent` – Endergebnis nach dem Schließen der Run-Ressourcen.

Verarbeite den gesamten Stream innerhalb von `async with`. Projiziere die Ereignisse mit [Stream Protocol](../a13n-stream-protocol/index.md) auf AG-UI.

### Operationen am aktiven Stream

| Operation                                  | Zweck                                                              |
| ------------------------------------------ | ------------------------------------------------------------------ |
| `stream.context` / `stream.usage`          | Den aktiven `AgentContext` oder aktuelle Nutzungswerte prüfen      |
| `await stream.export_state()`              | Den neuesten sicheren portablen Checkpoint exportieren             |
| `await stream.steer(input, input_id=None)` | Steuerungshinweise in die Warteschlange des aktiven Runs einreihen |
| `stream.cancel()`                          | Abbruch anfordern                                                  |
| `stream.result`                            | Endergebnis lesen, sobald das Abschlussereignis eingetroffen ist   |

## Neue Bindings pro Run

Erstelle für jeden Root-, fortgesetzten oder Sub-Agent-Run frische `RunBindings`. Darin übergibst du auf Anfrage begrenzte Komponenten, Identität, Berechtigungen für Ausführungsumgebungen und Metadaten:

```python
from a13n_harness import HarnessObservationContext

bindings = RunBindings.embedded(
    metadata={"request_kind": "interactive"},
    observation=HarnessObservationContext(
        name="interactive-agent-run",
        labels=("interactive",),
        metadata={"channel": "web"},
    ),
)
result = await executable.run("Summarize the change", bindings=bindings)
```

Halte aktive Bindings aus dem gespeicherten `HarnessState` heraus. Wenn der Aufbau der Eingabe eine bereits geöffnete Ausführungsumgebung benötigt, übergib `input_factory=make_input`.

## Definition konfigurieren

### Presets laden und anpassen

Lade ein YAML-Preset und erstelle mit `with_updates()` eine unveränderliche Variante:

```python
preset = AgentSpec.from_file("research-agent.yaml")
local = preset.with_updates(
    model_settings={"temperature": 0.1, "max_tokens": 8_000},
    toolset_instructions=False,
)
```

- `system_prompt` setzt statische Prompt-Blöcke. Bei Folgeruns mit gespeichertem Verlauf werden sie automatisch aktualisiert.
- `instructions` liefert Anweisungen pro Anfrage. Mit `toolset_instructions=False` unterdrückst du automatische Toolset-Hinweise.

### Nutzungsgrenzen und Wiederholungen

```python
from pydantic_ai.usage import UsageLimits

spec = AgentSpec(
    usage_limits=UsageLimits(request_limit=100, total_tokens_limit=200_000),
    retries={"tools": 2, "output": 1},
)
```

- Die Standardlimits von Harness erlauben `1,000` Modellanfragen pro Run. Übergib `UsageLimits(request_limit=None)`, um die Obergrenze aufzuheben. `usage_limits=` in `run()` ersetzt das gesamte Budget der Definition.
- `AgentSpec.retries` erlaubt standardmäßig `5` Wiederholungen bei Tool-Fehlern und `3` bei Fehlern der Ausgabevalidierung.
- Konfiguriere für unterbrochene Modellstreams `model_recovery=ModelRecoveryPolicy(...)` in `HarnessBuilder().build(...)`.

### Aufbewahrung nach Inaktivität

Nach einer Stunde ohne neue Modellantwort kürzt Harness übergroße Strings in älteren, bereits verarbeiteten Tool-Ergebnissen automatisch. Gelesene `SKILL.md`-Dateien bleiben davon ausgenommen. Passe das Verhalten über `AgentSpec` an oder deaktiviere es:

```python
from a13n_harness.filters import ColdStartFilterConfiguration

spec = AgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=3_600))
disabled = spec.with_updates(cold_start_filter=None)
```

## Weiterführende Anleitungen

- [Models](models.md) – Modellauswahl, Aliase, Eigenschaften und Anfrageaffinität
- [Nutzung und Limits](usage-and-limits.md) – Token-Abrechnung und Kostenerfassung
- [Beobachtung](observation.md) – Korrelations-IDs und OpenTelemetry-Tracing
- [Hosting](hosting.md) – Aufbau und Bereinigung im Betrieb
