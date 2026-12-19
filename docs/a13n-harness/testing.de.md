---
title: Harness-Anwendungen testen
sidebarTitle: Tests
description: Schreibe schnelle und deterministische Unit- und Integrationstests für Harness-Agents mit FunctionModel, TestModel und drei Prüfebenen für Ausführungsumgebungen.
---

Beginne mit drei schnellen Offline-Tests: eine Antwort zurückgeben, einen gespeicherten Thread wiederherstellen und einen Stream verarbeiten. Ergänze gezielte Tests für Tools, Ausführungsumgebungen und Plugins. Deterministische Modelle halten Tests ohne Netzwerkzugangsdaten reproduzierbar.

## Zentrale Offline-Tests mit `FunctionModel` schreiben

Installiere die Entwicklungsabhängigkeiten (`uv sync --locked --package a13n-harness --group dev`), speichere `test_agent.py` und führe `uv run python -m pytest -q test_agent.py` aus:

```python title="test_agent.py"
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent, HarnessState
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turns = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turns}"


def build_agent():
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )


async def test_agent_returns_expected_output() -> None:
    result = await build_agent().run("First turn")
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None


async def test_saved_state_resumes_a_rebuilt_agent(tmp_path: Path) -> None:
    first = await build_agent().run("First turn")
    assert first.state is not None
    checkpoint = tmp_path / "thread.json"
    checkpoint.write_text(first.state.model_dump_json(), encoding="utf-8")

    restored = HarnessState.model_validate_json(checkpoint.read_text(encoding="utf-8"))
    second = await build_agent().run("Second turn", previous_state=restored)

    assert second.output_or_raise() == "turn-2"
    assert second.thread_id == first.thread_id and second.run_id != first.run_id


async def test_stream_delivers_a_terminal_result() -> None:
    terminal = None
    async with build_agent().stream("First turn") as stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None and terminal.output_or_raise() == "turn-1"
```

Harness sendet Modellanfragen im Streaming-Modus. Übergib deshalb immer `FunctionModel(stream_function=...)` und liefere `str`-Chunks oder `DeltaToolCalls` wie unter [Tools und Abhängigkeiten](tools-and-dependencies.md). Teste auch die echte Speicher- und Ladelogik deines Hosts, damit fehlgeschlagene und abgebrochene Turns den zuletzt übernommenen Checkpoint bewahren. Prüfe außerdem das vorzeitige Aussteigen eines Consumers in `async with executable.stream(...)`.

## Capabilities, Prompt-Präfixe und Bindings prüfen

- **Stabile Prompt-Präfixe:** Wenn eine Capability Modellnachrichten verändert, führe einen mehrstufigen Test aus, etwa Tool-Aufruf und anschließende Endantwort. Prüfe, dass die Nachrichtenfolge der ersten Anfrage mit dem gleich langen Präfix der zweiten Anfrage übereinstimmt und im kanonischen Verlauf erhalten bleibt. So bleibt das Prompt-Caching des Providers wirksam.
- **Definition und Run-Berechtigungen:** Baue statische Anweisungen und Tools in das Executable ein. Übergib anfragebezogene Komponenten über frische `RunBindings` ([Tools und Abhängigkeiten](tools-and-dependencies.md#supply-a-live-application-dependency)). Prüfe das für das Modell sichtbare Schema ebenso wie Zugriffe, die die Richtlinie verweigert.
- **Installierte Plugins:** Teste die Entry-Point-Erkennung in einer isolierten virtuellen Umgebung mit installiertem Paket (siehe [`examples/plugins`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)).

## Ausführungsumgebungen auf drei Ebenen testen und einen Smoke-Test behalten

Wähle die schlankste Prüfebene, die den Vertrag belegt:

| Ebene                 | Aufbau                                                                            | Prüfziel                                                       |
| --------------------- | --------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| Unit-Test             | Typisierte Test-Doubles für Environment-Schnittstellen oder abhängige Komponenten | Argumente, Rückgabewerte, Richtlinien und Fehler               |
| Lokale Integration    | Direct Local mit `tmp_path`                                                       | Echte Datei- und Prozessoperationen und Bereinigung            |
| Isolationsintegration | Local-Envd-Daemon (`make local-envd-test`)                                        | EIP-Aushandlung, Isolation, Lebenszyklus und Wiederherstellung |

Halte Daemon-Tests und einen optionalen Smoke-Test mit echtem Provider von der Standard-Offline-Suite getrennt. Prüfe dabei typisierte Ausgabeschemata und Invarianten. Vollständige Muster findest du in [`examples/agent-app/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app/tests) und [`packages/a13n-harness/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/packages/a13n-harness/tests).
