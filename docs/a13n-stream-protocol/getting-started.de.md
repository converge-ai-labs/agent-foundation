---
title: Schnellstart für Stream Protocol
sidebarTitle: Schnellstart
description: Wandle einen laufenden Harness-Stream in Python in typisierte AG-UI-Ereignisse um und untersuche Text-Deltas, Tool-Aufrufe und Abschlussergebnisse.
---

Dieses Beispiel führt Harness mit einem Testmodell aus und gibt pro Ereignis ein JSON-Objekt aus. Du siehst, wo die Ausführung endet und ab welcher Stelle deine Anwendung die Speicherung oder Übertragung übernimmt. Du brauchst Python 3.13 und `uv`, aber keine Zugangsdaten für ein Modell.

## Lokalen Checkout vorbereiten

Klone das Repository und installiere die im Lockfile festgelegten Abhängigkeiten für Stream Protocol:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-stream-protocol
```

Führe die restlichen Schritte in diesem Verzeichnis aus. Installiere in einer bestehenden Anwendung das veröffentlichte Paket `a13n-stream-protocol` und folge der Dokumentation zu dessen Release. Das Paket legt die passende Harness-Version fest.

## Ereignisse eines einzelnen Runs umwandeln

Speichere den folgenden Code als `stream_example.py`:

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent
from a13n_stream_protocol import HarnessAguiObserver
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(custom_output_text="Hello from the stream"),
    )
    observer = HarnessAguiObserver()
    adapter = TypeAdapter(Event)
    terminal = None

    # This example has no children: every item belongs to the same Run.
    async with executable.stream("Say hello") as stream:
        async for item in stream:
            for event in observer.observe(item):
                print(adapter.dump_json(event, by_alias=True).decode())
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None
    assert terminal.output_or_raise() == "Hello from the stream"
    assert observer.snapshot()


if __name__ == "__main__":
    asyncio.run(main())
```

Starte das Skript:

```console
uv run python stream_example.py
```

Das Programm endet, sobald alle Assertions erfolgreich waren. In der Ausgabe findest du `RUN_STARTED`, den Text mit `Hello from the stream` und `RUN_FINISHED`. Dort erscheinen auch öffentliche `CUSTOM`-Beobachtungen. IDs und Zeitstempel ändern sich von Ausführung zu Ausführung.

Die Schleife arbeitet in drei Schritten:

1. `executable.stream()` führt den Agenten aus und liefert öffentliche Harness-Stream-Elemente. Der Context Manager übernimmt beim Verlassen des Blocks die Aufräumarbeiten.
2. `observer.observe(item)` wandelt ein Element in null oder mehr typisierte AG-UI-Ereignisse um.
3. `dump_json(..., by_alias=True)` verwendet die Feldnamen des Übertragungsformats, etwa `messageId`. Dein Host kann das Ereignis an der Stelle speichern oder senden, an der das Beispiel es ausgibt.

Das Ausgabeformat ist JSON Lines. Ein SSE-Endpunkt würde die Ereignisse zusätzlich in SSE-Frames verpacken.

## Untergeordnete oder mehrere parallele Runs hinzufügen

Wechsle zu `HarnessAguiStreamObserver`, wenn der Root-Stream Beobachtungen von untergeordneten Inline-Runs weiterleitet. Der Observer verfolgt die Ausgabe jedes untergeordneten Runs innerhalb dieses Streams. Verwende für jeden unabhängig ausgeführten Root-Run und jeden asynchronen untergeordneten Run einen eigenen Observer. Das gilt auch für einen weiteren Run im selben Thread.

Wenn du Delegation hinzufügst, orientiere dich am [Beispiel für den Stream-Observer](events.md#observe-a-harness-run). Der Observer im Schnellstart ist auf einen einzelnen Run ausgelegt und weist Beobachtungen aus anderen Runs zurück.

## Transport gezielt einbinden

Ersetze für eine Live-Integration die Ausgabe durch die Funktion, mit der dein Host Ereignisse speichert und ausliefert. Veröffentliche jeden neuen Batch genau einmal und entscheide dann, welche Daten die Empfänger nach dem Wiederverbinden wiederherstellen können:

| Was Empfänger brauchen                          | Konfiguration des Hosts                                                                                                |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| An anderer Stelle gespeicherte Live-Ereignisse  | Setze `retain_events=False` und speichere die von `observe()` zurückgegebenen Batches dauerhaft                        |
| Einblick in Ereignisse im laufenden Prozess     | Behalte das Standardjournal bei und lies die Ereignisse mit `snapshot()` aus                                           |
| Wiederherstellbare Nachrichten und Tool-Aufrufe | Verwende `DisplayFold` und speichere [Checkpoints des Anzeigezustands](replay.md#restore-a-compact-display-checkpoint) |

Lege für den Transport dauerhafte IDs, die Ereignisreihenfolge, die Aufbewahrung und den Übergang vom Replay zum Live-Stream fest. Definiere, wie Clients von einer Lücke in der Auslieferung erfahren. Wende vor der Veröffentlichung die Sichtbarkeitsregeln an. Diese Entscheidungen liegen bei deiner Anwendung. Stream Protocol wandelt die Ereignisse um und stellt den Anzeigezustand bereit.

## Nächste Schritte

Unter [Ereignisse und Prozessoren](events.md) erfährst du, wie du den Live-Stream anbindest und Inhalte filterst. Unter [Replay und Wiederherstellung](replay.md) siehst du, wie du eine unvollständige Nachricht wiederherstellst und prüfst, ob ihr endgültiger Inhalt mit dem einer unterbrechungsfreien Auslieferung übereinstimmt.
