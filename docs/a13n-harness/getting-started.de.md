---
title: Schnellstart mit Harness
sidebarTitle: Schnellstart
description: Erstelle deinen ersten typsicheren Python-Agent offline, streame Token-Ereignisse, führe einen Thread über mehrere Gesprächsschritte fort und binde externe Modellanbieter an.
---

Erstelle und starte deinen ersten Agenten mit **Harness** offline und ohne API-Schlüssel. Erweitere ihn anschließend um Gesprächszustand über mehrere Schritte, Live-Streaming und die Anbindung an LLM-Anbieter.

## Voraussetzungen

Installiere Harness mit Python 3.13 oder neuer von PyPI in deinem [`uv`](https://docs.astral.sh/uv/)-Projekt oder in einer aktivierten virtuellen Umgebung:

```bash tab="uv"
uv add a13n-harness
```

```bash tab="pip"
pip install a13n-harness
```

Wenn du pip verwendest, führe in den folgenden Beispielen `python app.py` statt `uv run python app.py` aus.

> [!NOTE]
> Um mit dem Quellcode zu arbeiten, klone das Repository mit Git und synchronisiere den Workspace:
>
> ```bash
> git clone https://github.com/converge-ai-labs/agent-foundation.git
> cd agent-foundation
> uv sync --locked --package a13n-harness
> ```

## Einen Agenten offline ausführen und den Thread fortsetzen

Speichere das Beispiel als `app.py` und führe es mit `uv run python app.py` aus:

```python title="app.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "Hello from Harness!"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="You are a helpful assistant."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("First turn")
    second = await executable.run("Second turn", previous_state=first.state)
    assert second.thread_id == first.thread_id and second.run_id != first.run_id
    print(second.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

| Begriff                       | Aufgabe                                                                                   |
| ----------------------------- | ----------------------------------------------------------------------------------------- |
| `AgentSpec`                   | Deklarative Angaben zu Prompt, Modellroute, Limits und serialisierbaren Capabilities      |
| `HarnessBuilder().build(...)` | Erstellt aus `AgentSpec`, `output_type` und Capabilities einen wiederverwendbaren Agenten |
| `executable.run(...)`         | Führt einen logischen Run aus und gibt `HarnessRunResult` zurück                          |
| `result.state`                | Portabler Checkpoint vom Typ `HarnessState`, den du über `previous_state=` übergibst      |

## Ereignisse live streamen

Mit `async with executable.stream(...) as stream:` gibst du Tokens aus, sobald sie eintreffen. Der Kontextmanager stellt sicher, dass die Ressourcen freigegeben werden:

```python
from a13n_harness import HarnessEvent, HarnessRunResultEvent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

async with executable.stream("Stream a greeting") as stream:
    async for item in stream:
        if isinstance(item, HarnessRunResultEvent):
            item.result.raise_for_status()
        elif isinstance(item, HarnessEvent):
            ev = item.event
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                print(ev.part.content, end="", flush=True)
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                print(ev.delta.content_delta, end="", flush=True)
```

## Auf ein echtes Modell wechseln und Capabilities hinzufügen

Setze `model` in `AgentSpec`, lass das Argument `model=` beim Builder weg und füge modulare [Capabilities](capabilities.md) hinzu:

```python
import os
from a13n_harness.capabilities import RuntimeContextCapability, WorkingStateCapability

executable = HarnessBuilder().build(
    AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Provide concise, actionable answers.",
    ),
    output_type=str,
    capabilities=(RuntimeContextCapability(), WorkingStateCapability()),
)
```

```bash
export OPENAI_API_KEY="sk-..."
export HARNESS_MODEL="openai-responses:gpt-5"
uv run python app.py
```

## Nächste Schritte

- [Agents und Runs](agents-and-runs.md) – `RunBindings`, Steuerung, Limits und Wiederholungsversuche
- [Tools und Abhängigkeiten](tools-and-dependencies.md) – eigene Python-Tools und an einzelne Anfragen gebundene Abhängigkeiten
- [Zustand speichern und fortsetzen](state-and-resume.md) – JSON-Checkpoints speichern, Threads verzweigen und nach menschlicher Rückmeldung fortsetzen
- [Ausführungsumgebungen](environments.md) – Datei-, Shell- und Desktop-Tools in einer Sandbox
