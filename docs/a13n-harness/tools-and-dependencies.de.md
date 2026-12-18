---
title: Tools und Abhängigkeiten
description: Registriere typisierte Python-Funktionen als Tools in Capabilities, lies RunContext[AgentContext] und binde Anwendungsdienste pro Run sicher an.
---

Stelle dem Modell typisierte Python-Funktionen oder asynchrone Coroutinen zur Verfügung. Registriere sie dazu in einer `Capability` und übergib diese an `HarnessBuilder().build(...)`. Pydantic AI erzeugt das JSON-Schema und validiert Argumente. Harness setzt die Ausgabegrenzen und den Ausführungslebenszyklus durch.

## Funktions-Tool offline ausführen

Speichere dieses eigenständige Beispiel als `tools_example.py` und führe `uv run python tools_example.py` aus:

```python title="tools_example.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)


def double(value: int) -> int:
    """Return twice the supplied integer."""
    return value * 2


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str | DeltaToolCalls]:
    del info
    results = [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "double"
    ]
    if results:
        yield f"Result: {results[-1]}"
    else:
        yield {
            0: DeltaToolCall(
                name="double", json_args='{"value": 4}', tool_call_id="call-double"
            )
        }


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(Capability(id="math", tools=[double]),),
    )
    result = await executable.run("Double four.")
    print(result.output_or_raise())  # Result: 8


if __name__ == "__main__":
    asyncio.run(main())
```

Typannotationen definieren die für das Modell sichtbaren Parameter. Der Docstring erklärt, wann das Tool aufgerufen werden soll. Kapsle Funktionen für größere Tool-Gruppen mit `FunctionToolset([...], id="...")` aus `pydantic_ai.toolsets` in `Capability(toolsets=[...])`.

## Auf den aktuellen Run zugreifen

Deklariere `ctx: RunContext[AgentContext]` als ersten Parameter, wenn ein Tool die Run-Identität, die Ausführungsumgebung, Plugins, Zustand oder begrenzte JSON-Metadaten braucht. Harness fügt `ctx` automatisch hinzu; im Modellschema erscheint der Parameter nicht:

```python
from a13n_harness import AgentContext, RunBindings
from pydantic_ai import RunContext


def request_label(ctx: RunContext[AgentContext]) -> str:
    """Return the application's label for this request."""
    label = ctx.deps.metadata.get("request_label", "unlabeled")
    if not isinstance(label, str):
        raise TypeError("request_label must be a string")
    return label


# Pass per-Run JSON metadata via RunBindings:
# bindings = RunBindings.embedded(metadata={"request_label": "support-triage"})
```

`ctx` stellt Nachrichten, Nutzung und Limits bereit. `ctx.deps` (`AgentContext`) liefert `run_id`, `thread_id`, `instance`, `environment`, `plugins`, `state` und `metadata`. Halte Zugangsdaten und aktive Clients aus `metadata` und `HarnessState` heraus.

## Aktive Anwendungsabhängigkeit bereitstellen

Harness legt für Pydantic AI den Abhängigkeitstyp `AgentContext` fest. Übergib daher keinen eigenen `deps_type`. Wähle das Bindungsmuster passend zur Lebensdauer deines Executables:

| Anwendungsmuster                              | Abhängigkeit bereitstellen                                                                                                                                                    |
| --------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Executable pro Anfrage erstellen              | Binde den autorisierten Dienst über eine Closure in die Tool-Funktion ein.                                                                                                    |
| Ein Executable für mehrere Anfragen verwenden | Löse einen frischen Dienst über `AbstractCapability[AgentContext].for_run(ctx)` oder ein [Harness-Plugin](plugins.md#plugin-lifecycle) (`ctx.deps.plugins.require(...)`) auf. |
| Integrierte Integration nutzen                | Übergib das zugehörige typisierte `RunBindings`-Feld, etwa `environment`, `web` oder `document_converter`.                                                                    |

Binde bei einem Executable für eine einzelne Anfrage den vorab autorisierten Dienst als Closure ein und begrenze Datenbanktransaktionen auf einzelne Tool-Abfragen:

```python
from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.capabilities import Capability


async def inspect_inventory(inventory, model):
    async def stock_count(sku: str) -> int:
        """Look up stock for one product in the current authorized inventory."""
        return await inventory.stock_count(sku)

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=model,
        capabilities=(Capability(id="inventory", tools=[stock_count]),),
    )
    return await executable.run("Check stock for SKU-123")
```

## Tool-Ausführung, Wiederholungen und Ausgabegrenzen

| Aktion                                                             | Integration                                                                          |
| ------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| Vertrauenswürdigen Python-Anwendungscode ausführen                 | Python-Funktion in `Capability(tools=[...])`                                         |
| Dateien bearbeiten oder Befehle gemäß Sandbox-Richtlinie ausführen | [Verwaltete Tools](managed-tools.md) und [Ausführungsumgebungen](environments.md)    |
| Externe Tool-Server aufrufen                                       | [MCP](mcp.md)                                                                        |
| Für menschliche Freigabe oder Frontend-Ausführung pausieren        | [Menschliche Interaktion](human-in-the-loop.md) oder [Client-Tools](client-tools.md) |
| Mehrere Tools in Python orchestrieren                              | [Delegation und CodeAct](delegation-and-codeact.md)                                  |

Schlägt die Argumentvalidierung fehl, erhält das Modell bis zum Limit `AgentSpec.retries` strukturierte Wiederholungsmeldungen. Prüfe den externen Zustand, bevor du nicht idempotente Änderungen wiederholst. Zu große Tool-Ausgaben werden automatisch begrenzt, bevor sie in den Modellverlauf gelangen.
