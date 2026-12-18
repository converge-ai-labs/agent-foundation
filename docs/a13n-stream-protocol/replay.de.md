---
title: Wiedergabe und Wiederherstellung
description: Exportiere kompakte Anzeige-Checkpoints während aktiver Streams und stelle den AG-UI-Frontendzustand nach einem Verbindungsaufbau deterministisch wieder her.
---

Mit einem Checkpoint kann ein Consumer nach einem Neustart mitten im Turn an derselben Stelle einer laufenden Nachricht weitermachen. Speichere den Anzeigeinhalt und den zugehörigen Parserzustand an derselben Position und übergib anschließend den lückenlosen Rest des Streams. Die Beispiele zeigen, wie du die Anzeige wiederherstellst, die Quellhistorie wiedergibst und die Ausführung des Agents davon getrennt fortsetzt.

## Wiederherstellungsweg wählen

Wähle den Weg anhand der Daten, die dein Host gespeichert hat:

| Gespeicherte Daten                      | API                                                              | Ergebnis                                                               |
| --------------------------------------- | ---------------------------------------------------------------- | ---------------------------------------------------------------------- |
| Anzeigeelemente und Fortsetzungszustand | `DisplayFold.restore(snapshot)`                                  | Nachrichten, Tool-Aufrufe und Parserzustand wiederherstellen           |
| Observer-Fortsetzungszustand            | `HarnessAguiStreamObserver.restore(continuation, processor=...)` | Die Konvertierung desselben Root-Streams fortsetzen                    |
| Exakter endlicher Harness-Quellpräfix   | `await observer.resume(history)`                                 | Die Konvertierung durch Wiedergabe der Quellbeobachtungen neu aufbauen |
| `HarnessState`                          | Neuen Harness-Run starten                                        | Agent-Ausführung fortsetzen                                            |

Speichere den Checkpoint zusammen mit der Host-Position, anhand derer du den Rest des Streams auswählst. Setze direkt nach dieser Position ohne Lücke oder Überlappung fort. Verwende beim Wiederaufbau dieselbe Harness- und Protocol-Version sowie dieselbe Prozessorrichtlinie.

## Einen kompakten Anzeige-Checkpoint wiederherstellen

Führe dieses vollständige Beispiel in der [Schnellstart-Umgebung](getting-started.md) aus. Es unterbricht eine Nachricht nach `Hello`, serialisiert den Checkpoint und stellt ihn wieder her, bevor ` world` eintrifft:

```python
from a13n_stream_protocol.display import DisplayFold, DisplaySnapshot

prefix = [
    {"type": "TEXT_MESSAGE_START", "messageId": "message-1", "role": "assistant", "timestamp": 1000},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": "Hello", "timestamp": 1001},
]
suffix = [
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": " world", "timestamp": 1002},
    {"type": "TEXT_MESSAGE_END", "messageId": "message-1", "timestamp": 1003},
]
fold = DisplayFold("run-example")
fold.fold(prefix)
checkpoint_json = fold.export().model_dump_json()

restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(checkpoint_json))
restored.fold(suffix)

uninterrupted = DisplayFold("run-example")
uninterrupted.fold(prefix + suffix)
assert restored.export() == uninterrupted.export()
item = next(iter(restored.items.values()))
assert item.content["text"] == "Hello world"
assert item.state == "completed"
```

Die Assertions prüfen den gesamten wiederhergestellten Snapshot, den fertigen Text und den Abschlusszustand. `export()` gibt eine unabhängige Kopie zurück und lässt laufende Nachrichten und Tool-Aufrufe offen. Speichere in deinem Host `checkpoint_json` zusammen mit der zugehörigen Zustellposition. Übergib dasselbe `processor=`, wenn du einen Fold mit Prozessor erstellst und wiederherstellst.

Verwende für einen nativen Harness-Stream den eingebauten Konverter des Folds. Das folgende Integrationsbeispiel setzt `run_id`, `run_stream` und die Speicher- bzw. Zustellmethode deines Hosts voraus:

```python
fold = DisplayFold(run_id)
async for source in run_stream:
    observed = fold.fold(fold.events(source), source)
    await host.persist_and_publish(observed)
```

Mit `source` kann der Fold neben der Normalisierung der konvertierten Ereignisse auch fehlgeschlagene Tool-Ergebnisse markieren. Exportiere den Checkpoint nach der Verarbeitung eines Quellelements. Er enthält den nativen Konvertierungszustand. Der wiederhergestellte Fold kann deshalb das nächste Quellelement in derselben Schleife verarbeiten.

Wenn vollständige Exporte zu aufwendig werden, verwende `capture_delta()`:

1. Behalte die Elemente aus früheren Erfassungen.
2. Führe die erfassten Änderungen anhand der Element-ID zusammen. Eine Korrektur behält die vorhandene ID.
3. Speichere die zusammengeführten Elemente mit dem Fortsetzungszustand der neuen Erfassung und der passenden Host-Position.

Das Delta enthält nur geänderte Elemente und benötigt für einen vollständigen Checkpoint den bisherigen Präfix. Checkpoint-Erfassung und die Verfolgung der Live-Zustellung sind unabhängig. Entferne bei seitenweiser Ausgabe nur unveränderliche Elemente und behalte die nächste laufende Nummer bei. Anzeigetypen und Inhaltslimits findest du in der [API-Referenz](api-reference.md#display-apis).

## Aus der Quellhistorie fortsetzen

Verwende die Quellwiedergabe, wenn dein Host rohe Harness-Beobachtungen speichert. Erstelle einen frischen Observer, baue seinen Zustand aus einem endlichen Präfix auf und verarbeite danach das nächste Quellelement. `source_journal`, `cursor` und `host` stammen hier aus deiner Anwendung:

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
await observer.resume(source_journal.read_prefix(run_id=run_id, through=cursor))

async for item in source_journal.tail(run_id=run_id, after=cursor):
    await host.persist_and_publish(observer.observe(item))
```

`resume()` verarbeitet ein asynchrones Iterable und gibt `None` zurück. Die Methode baut den Zustand wieder auf, ohne historische Ereignisse zu veröffentlichen. Mit `retain_events=True` erscheinen diese Ereignisse zusätzlich in `snapshot()`. Das Beispiel spart sich dieses Journal.

### Voraussetzungen für den Host

Liefere den exakten geordneten Präfix eines Root-Streams und seiner Inline-Sub-Agents, dekodiert als öffentliche Harness-Quellelemente. `observer.resume()` erwartet Harness-Quellelemente; serialisierte AG-UI-Ereignisse gehören zu `DisplayFold.fold()`.

Verwende denselben Host-Cursor für das Präfixende und den Beginn der Live-Zustellung. Verhindere doppelte Zustellung und erkenne Lücken vor der Konvertierung. Warte, bis die Wiedergabe abgeschlossen ist, bevor du Live-Beobachtungen übergibst. Ein Observer nimmt Aufrufe nacheinander entgegen.

Wenn du `observer.export()` gespeichert hast, stelle den Zustand direkt mit `HarnessAguiStreamObserver.restore(saved, processor=process_event)` wieder her. So entsteht ein Observer ohne Ereignisjournal. Übergib den Prozessor erneut: Ausführbare Callbacks gehören nicht zum gespeicherten Fortsetzungszustand.

### Fehler und Wiederholungsversuche

Nach einem fehlgeschlagenen oder abgebrochenen `resume()` bleibt der Observer im Ausgangszustand. Repariere die Verlaufsquelle und wiederhole den Aufruf mit dem vollständigen Präfix. Fahre nach einer erfolgreichen Beobachtung oder Wiedergabe mit `observe()` fort. Ein weiteres `resume()` auf demselben Observer wird abgelehnt.

## Observer-Fortsetzung und Agent-Wiederherstellung

Setze Modell- oder Tool-Ausführung mit [Harness-Zustand und Fortsetzung](../a13n-harness/state-and-resume.md) fort. Dabei entsteht ein neuer Run mit einem neuen Observer. Behalte die Anzeige des alten Runs separat. Dasselbe gilt für einen vom Host ausgelösten Kompaktierungs-Run: Sein Ausführungs-Checkpoint und die Anzeige seiner Zusammenfassung werden getrennt gespeichert.

## Fehler und Atomarität

`AguiObservationError` kennzeichnet eine ungültige Zuordnung, Wiedergabe oder Prozessorersetzung. `TypeError` kennzeichnet einen ungültigen Python-Eingabetyp. Schlägt `observe()` fehl, übernimmt der Observer das Quellelement nicht. Der Host kann die Ursache beheben und die Konvertierung wiederholen.

Nach erfolgreicher Konvertierung richten sich Speicherung und Zustellung nach dem Transaktionsvertrag deines Hosts. Tritt dabei ein Fehler auf, ist der Konvertierungszustand des Observers bereits fortgeschritten. Stelle die Zustellung aus dem behaltenen Ausgabebatch oder aus einem gespeicherten Checkpoint samt Suffix wieder her, damit jedes Quellelement nur einmal beobachtet wird.
