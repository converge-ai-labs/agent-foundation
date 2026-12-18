---
title: Clientseitige Tools
description: Deklariere externe Client-Tools in Harness, pausiere die Ausführung beim Aufruf und setze den Thread mit Ergebnissen des Frontends oder Workers fort.
---

Verwende Client-Tools, wenn eine Aktion zu einer anderen Anwendung gehört, etwa beim Öffnen eines Dokuments im Editor, beim Bedienen einer lokalen UI oder beim Aufrufen einer Integration mit Zugangsdaten des Clients. Deklariere den Tool-Namen und das JSON-Schema in Harness. Ruft das Modell das Tool auf, pausiert der Run. Der Host leitet die Anfrage an den Client weiter und setzt den Thread mit dessen Ergebnis fort.

Für Python-Funktionen im selben Prozess siehe [Tools und Abhängigkeiten](tools-and-dependencies.md). Für integrierte strukturierte Rückfragen siehe [Tools für menschliche Interaktion](human-in-the-loop.md).

## Offline deklarieren, pausieren und fortsetzen

Speichere das folgende Offline-Beispiel als `client_demo.py` in deiner [Schnellstart-Umgebung](getting-started.md):

```python
import asyncio

from a13n_harness import DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.tools import (
    ClientToolDefinition,
    ClientToolsCapability,
    ClientToolsetDefinition,
    ClientToolsSpec,
)
from a13n_harness.tools.client import client_tool_name
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel


async def model_stream(messages, info):
    returns = [
        part
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    if returns:
        assert returns[-1].content == {"opened": True}
        yield "The client action finished."
    else:
        yield {
            0: DeltaToolCall(
                name="open_document",
                json_args='{"document_id":"guide"}',
                tool_call_id="external-1",
            )
        }


async def main():
    declaration = ClientToolsetDefinition(
        toolset_id="document-client",
        tools=(
            ClientToolDefinition(
                name="open_document",
                description="Open a document in the client application.",
                parameters_json_schema={
                    "type": "object",
                    "properties": {"document_id": {"type": "string"}},
                    "required": ["document_id"],
                    "additionalProperties": False,
                },
            ),
        ),
    )
    client_tools = ClientToolsCapability(
        spec=ClientToolsSpec(default_toolsets=(declaration,))
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
        capabilities=(client_tools,),
    )
    first = await executable.run("Open the guide", bindings=RunBindings.embedded())
    assert first.status == "suspended"
    assert first.state is not None and first.deferred is not None

    requests = first.deferred
    call = requests.calls[0].target_call
    assert client_tool_name(call, requests.metadata.get(call.tool_call_id, {})) == "open_document"
    assert call.args_as_dict() == {"document_id": "guide"}

    results = requests.build_results(calls={call.tool_call_id: {"opened": True}})
    resumed = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(requests, results),
    )
    assert resumed.thread_id == first.thread_id and resumed.run_id != first.run_id
    print(resumed.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

Führe `uv run --no-sync python client_demo.py` aus. Die Ausgabe lautet `The client action finished.`:

1. `ClientToolsCapability` registriert die Deklarationen für das Modell ohne lokale Ausführungs-Callbacks.
2. `first.deferred.calls` stellt ausstehende Client-Aufrufe zusammen mit `first.state` bereit. Validiere die Argumente im Host gegen dein Schema, bevor du Client-Arbeit ausführst. Speichere den Checkpoint und den ausstehenden Batch ([Zustand und Fortsetzung](state-and-resume.md)).
3. `requests.build_results(...)` ordnet Ergebnisse anhand von `tool_call_id` zu. `DeferredToolResume` startet den Fortsetzungs-Run. Einen clientseitigen Fehler meldest du mit `ToolFailed`:

```python
from pydantic_ai import ToolFailed

results = requests.build_results(
    calls={call.tool_call_id: ToolFailed("The client could not open the document.")}
)
```

## Definition, Run-Auswahl und Grenzen

Konfiguriere statische Deklarationen beim Aufbau oder lass den Host sie pro Run ersetzen:

| Feld/Grenze                        | Wert oder Verhalten                                                                                                                               |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `default_toolsets`                 | Standardmäßig `()`; verwendet diese Deklarationen, wenn es keinen Run-Override gibt.                                                              |
| `allow_run_override`               | Standardmäßig `False`. Bei `True` ersetzt `RunBindings.embedded(client_toolsets=(...,))` die Liste (`()` leert sie, `None` behält die Standards). |
| `permission`                       | `inherit` (standardmäßig `allow`), `allow` oder `deny`; `ask` und `review` werden nicht unterstützt. Bestätigungen gehören in den Host-Ablauf.    |
| Toolsets und Tools insgesamt       | Bis zu `32` Toolsets und `128` Tools insgesamt; eindeutige IDs und Namen nach `[A-Za-z_][A-Za-z0-9_.:-]*` (`<= 256` Zeichen)                      |
| Beschreibung, Anweisungen und JSON | Je `16,384` Zeichen; `parameters_json_schema` als Objekt `<= 64 KiB`; portable `metadata` `<= 16 KiB`                                             |

Übergib beim Fortsetzen eines ausstehenden Batches erneut exakt dieselben effektiven Deklarationen. Halte Zugangsdaten, aktive Verbindungen, Bestätigung, Idempotenz und Timeouts im Host. Starte die Client-Ausführung erst auf Basis des terminalen Ergebnisses `suspended`. Sub-Agents erben Client-Deklarationen des übergeordneten Agents nicht automatisch. Hosts, die keine Rückmeldungen einholen können, setzen `RunBindings.deferred_tools_supported=False`.

## Suche über den Proxy

Gruppiere große Client-Toolsets hinter [ToolSearch](tool-search.md), ohne das Zustellrouting zu ändern:

```python
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection

search = ToolSearchPlan(
    groups={
        "workspace": ToolSearchSelection(
            "Document actions", capabilities=(client_tools,)
        )
    }
)
executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=model_stream),
    capabilities=(client_tools,),
    tool_search=search,
)
```

Ruft das Modell `call_tool` auf (`{"group": "workspace", "tool": "open_document", "arguments": {"document_id": "guide"}}`), lautet der gespeicherte Aufrufname `workspace__open_document`. `client_tool_name(call, requests.metadata.get(call.tool_call_id, {}))` gibt weiterhin `"open_document"` zurück. Lass das gespeicherte Ziel unverändert und ordne sowohl Erfolgswerte als auch `ToolFailed`-Ergebnisse über `call.tool_call_id` zu.
