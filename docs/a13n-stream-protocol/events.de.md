---
title: Ereignisse und Prozessoren
description: Transformiere, filtere und bündele AG-UI-Ereignisse aus Harness-Runs mit eigenen Prozessoren und strukturierten Anzeigeprojektionen.
---

Sobald der [Offline-Schnellstart](getting-started.md) läuft, ersetze die Konsolenausgabe durch den Zustellweg deiner Anwendung. Konvertiere jedes öffentliche Quellelement in der ursprünglichen Reihenfolge, serialisiere den zurückgegebenen Batch und speichere oder versende ihn über deinen Host.

## Einen Harness-Run beobachten

Dieser Integrationsausschnitt setzt `executable`, `input_value`, `bindings` und die Host-Methode `persist_and_publish()` voraus:

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
async with executable.stream(input_value, bindings=bindings) as run_stream:
    async for item in run_stream:
        new_events = observer.observe(item)
        await host.persist_and_publish(new_events)
```

`new_events` enthält nur Ereignisse aus dem aktuellen Quellelement. Ein Textteil mit Anfangsinhalt kann sowohl ein Start- als auch ein Inhaltsereignis erzeugen. Eine ausgelassene Beobachtung kann einen leeren Batch ergeben. Veröffentliche jeden Batch, sobald er vorliegt.

Erstelle je einen Stream-Observer für jeden eigenständig ausgeführten Root-Run und jeden asynchronen Sub-Agent-Run. Bei der ersten erfolgreichen Beobachtung bindet der Observer `thread_id` und `run_id`. Weitergeleitete Inline-Sub-Agents verfolgt er getrennt. Für eine Quelle mit genau einem Run genügt `HarnessAguiObserver`.

Ausgaben von Inline-Sub-Agents tragen `subagentRunId` und behalten ihre ursprünglichen Nachrichten- und Tool-Aufruf-IDs. Nimm diese Zuordnung in deine Anzeigeschlüssel auf. Der Abschluss eines Sub-Agent-Runs richtet sich nach dem Delegationsergebnis, das Harness nach der Ausgabeprojektion und Zustandsspeicherung akzeptiert. Die Anzeige des übergeordneten Runs zeigt damit genau dieses Ergebnis.

### Ereignisse serialisieren

Der Observer gibt typisierte AG-UI-Modelle zurück. Serialisiere sie mit den Wire-Aliasen, bevor du die JSON-kompatiblen Payloads an eine Datenbank oder einen Transport übergibst:

```python
from ag_ui.core import Event
from pydantic import TypeAdapter

EVENT_ADAPTER = TypeAdapter(Event)

payloads = [
    EVENT_ADAPTER.dump_python(event, mode="json", by_alias=True)
    for event in new_events
]
```

Speichere die dauerhafte Zustell-ID und den Cursor in einem Host-Umschlag um das Ereignis. So bleiben die Quellzuordnungen des Protokolls erhalten, und Consumer haben eine stabile Position für den erneuten Verbindungsaufbau.

### Ereigniszuordnung

Verwende Standardereignistypen für Nachrichten, Tool-Aufrufe und Run-Ergebnisse. Verarbeite CUSTOM-Ereignisse anhand ihrer Namen und Payloads:

| Quellbeobachtung                                   | AG-UI-Ausgabe                                                                               |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| Logischer Start eines Runs                         | `RUN_STARTED` mit `protocolVersion: "1.0"`                                                  |
| Textstart, -inhalt und -ende                       | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`                            |
| Reasoning-Inhalt und -Signatur                     | Reasoning-Nachrichtenereignisse und `REASONING_ENCRYPTED_VALUE`                             |
| Vollständige Argumente eines Tool-Aufrufs          | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`                                        |
| Erfolgreiches Tool-Ergebnis                        | `TOOL_CALL_RESULT`                                                                          |
| Abgeschlossener, abgebrochener oder pausierter Run | `RUN_FINISHED` mit dem jeweiligen Ergebnis                                                  |
| Fehlgeschlagener Run                               | `RUN_ERROR`                                                                                 |
| Inline-Delegation                                  | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR`                                   |
| Natives `CapabilityEvent`                          | `CUSTOM` mit dem ursprünglichen `kind`                                                      |
| Sonstige öffentliche Beobachtung                   | `CUSTOM` mit Namensraum, etwa `a13n.harness.lifecycle` oder `a13n.pydantic_ai.final_result` |

`TOOL_CALL_END` markiert das Ende der gestreamten Eingabeargumente. `TOOL_CALL_RESULT` oder ein Abschlussereignis meldet das Ausführungsergebnis. Unter [Abschlussereignisse](api-reference.md#terminal-events) findest du die Ergebnisse und die IDs zurückgestellter Aufrufe.

### Inhalte und große benutzerdefinierte Ereignisse

Benutzerdefinierte Payloads behalten ihre Bedeutung: Dateibearbeitungen enthalten Vorher- und Nachher-Daten, Kompaktierungsereignisse die Zusammenfassung und Shell-Beobachtungen den Status. Zeige jede Beobachtung passend an. Eine Kompaktierungszusammenfassung kann vor der Veröffentlichung des Checkpoints eintreffen. Zeige „Checkpoint gespeichert“ erst an, wenn der Host das abgeschlossene Ergebnis akzeptiert und gespeichert hat.

Eingabebeobachtungen enthalten Rolle und Nachrichten-ID in `value.event` und Anzeigemetadaten auf oberster Ebene. Berücksichtige `display: false` in der normalen Anzeige. Tool-Ergebnisse können eine geordnete Folge aus Text-, Bild-, Audio-, Video- oder Dokumentteilen enthalten. Die öffentliche Projektion lässt Binärdaten aus und behält zusätzliche Tool-Medien nur für das Modell vor. Details findest du unter [Eingabemetadaten und Medien](api-reference.md#input-metadata-and-media).

Ein CUSTOM-Ereignis über 48 KiB wird in `a13n.stream.fragment`-Frames aufgeteilt. Verwende pro Subscription einen Assembler und übergib ihm jeden vollständigen serialisierten CUSTOM-Umschlag:

```python
from a13n_stream_protocol import CustomEventAssembler

assembler = CustomEventAssembler()

# payload is a complete serialized CUSTOM event from this subscription.
complete = assembler.accept(payload)
if complete is not None:
    render_custom(complete["name"], complete["value"])
```

Werte nur das vollständige Ereignis aus. Prüfe `assembler.gap`, um verworfene oder fehlende Fragmente zu melden. Beginne eine neue Subscription mit einem frischen Assembler. Einen fehlenden letzten Frame erkennt der Host über seine Behandlung von Verbindungsenden oder Timeouts. Das [Fragmentierungsbeispiel](api-reference.md#fragment-a-complete-custom-event) zeigt einen Offline-Roundtrip und nennt die Limits.

## Einen Host-Prozessor anwenden

Übergib einen synchronen Prozessor, wenn dein Host ein Ereignis ausblenden oder ein freigegebenes Inhaltsfeld ändern soll. Dieses Beispiel unterdrückt Diagnosebeobachtungen und entfernt führende und nachfolgende Nullzeichen aus Textdeltas:

```python
from typing import Any

from ag_ui.core import Event
from ag_ui.core.events import CustomEvent, TextMessageContentEvent
from a13n_harness import HarnessStreamEvent
from a13n_stream_protocol import HarnessAguiStreamObserver


def process_event(
    source: HarnessStreamEvent[Any],
    event: Event,
) -> Event | None:
    del source
    if isinstance(event, CustomEvent) and event.name == "a13n.harness.diagnostic":
        return None
    if isinstance(event, TextMessageContentEvent):
        return event.model_copy(update={"delta": event.delta.strip("\x00")})
    return event


observer = HarnessAguiStreamObserver(processor=process_event, retain_events=False)
```

Der Observer wendet den Prozessor vor der Fragmentierung an und prüft jede Ersetzung. Identität, Zuordnung und Struktur des Ereignisses bleiben unverändert. Die [Ersetzungstabelle](api-reference.md#processor-replacement-limits) nennt alle änderbaren Felder. Lass das gesamte Ereignis aus, wenn du CUSTOM-Inhalte unterdrücken willst.

Implementiere den Prozessor als reine Funktion seiner Eingaben und einer stabilen Host-Konfiguration. Die Wiedergabe derselben Quelle muss dieselben Ereignisse erzeugen. Speichere und veröffentliche erst nach der Rückkehr von `observe()`, außerhalb des Prozessors. So kann eine ungültige Ersetzung das aktuelle Quellelement nicht teilweise übernehmen.

## Den angesammelten Snapshot lesen

Erstelle den Observer für Debugging oder Prüfungen im selben Prozess mit dem Standardwert `retain_events=True`. Erfasse die aktuelle Anzahl und lies einen festen Präfix in Batches:

```python
stop = observer.event_count
for start in range(0, stop, 100):
    events = observer.snapshot(start=start, stop=min(start + 100, stop))
    inspect_batch(events)
```

Die zurückgegebenen Ereignisse sind unabhängige Kopien. Änderungen daran lassen den Observer unverändert. Das Journal wächst unbegrenzt im Arbeitsspeicher und verwendet lokale Listenindizes ab null. Verwalte Wiederverbindungs-Cursor im Transportumschlag des Hosts.

Mit `retain_events=False` gibt `observe()` dieselben konvertierten Ereignisse zurück. `event_count` bleibt null, und `snapshot()` löst `AguiObservationError` aus. Verwende [DisplayFold-Checkpoints](replay.md#restore-a-compact-display-checkpoint), um den angesammelten Anzeigeinhalt ohne jedes einzelne Token-Ereignis zu behalten.
