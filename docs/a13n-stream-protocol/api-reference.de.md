---
title: Referenz für öffentliche API und Payloads
sidebarTitle: API- und Payload-Referenz
description: Vollständige Referenz für Stream-Protocol-Observer, Anzeige-Checkpoints, benutzerdefinierte AG-UI-Ereignisschemas und die Ersetzungsregeln für Prozessoren.
---

Nutze diese Referenz beim Implementieren eines Consumers. Der [Schnellstart](getting-started.md) liefert ein ausführbares Beispiel. [Ereignisse und Prozessoren](events.md) und [Wiedergabe und Wiederherstellung](replay.md) erklären die Integrationsreihenfolge und den Umgang mit Checkpoints.

## Öffentliche Namen

Importiere diese Namen aus `a13n_stream_protocol`:

| Name                         | Verwendung                                                                              |
| ---------------------------- | --------------------------------------------------------------------------------------- |
| `HarnessAguiObserver`        | Eine Quelle mit genau einem Run konvertieren                                            |
| `HarnessAguiStreamObserver`  | Einen Root-Stream und seine zugeordneten Inline-Sub-Agents konvertieren                 |
| `AguiEventProcessor`         | Einen synchronen Callback `(source, event) -> event or None` typisieren                 |
| `AguiObservationError`       | Ungültige Beobachtungen, Zuordnungen, Wiedergaben oder Ersetzungen behandeln            |
| `AUTHORED_INPUT_EVENT_NAMES` | Explizite Nutzer- und Steuerungseingaben auswählen                                      |
| `ContentMetadata`            | Metadaten zu Anzeige, Quelle, Medien und Anwendung lesen                                |
| `tool_result_content`        | Öffentliche Tool-Werte ohne Medien-I/O als Text oder geordnete Inhaltsteile projizieren |
| `fragment_custom_event`      | Ein zu großes CUSTOM-Ereignis aufteilen                                                 |
| `CustomEventAssembler`       | Vollständige CUSTOM-Ereignisse aus geordneten Frames zusammensetzen                     |
| `__version__`                | Die Version des installierten Pakets lesen                                              |

Beide Observer-Klassen akzeptieren `processor=None` und `retain_events=True`:

| Member                                 | Verhalten                                                                                 |
| -------------------------------------- | ----------------------------------------------------------------------------------------- |
| `observe(item)`                        | Die neu konvertierten Ereignisse als unabhängiges Tupel zurückgeben                       |
| `event_count`                          | Gespeicherte Frames nach der Verarbeitung zählen                                          |
| `snapshot(*, start=0, stop=None)`      | Unabhängige Frame-Kopien aus dem halboffenen Bereich `[start, stop)` lesen                |
| `await resume(history)`                | Einen frischen Observer aus einem endlichen asynchronen Quellpräfix aufbauen              |
| `export()`                             | Den Fortsetzungszustand der Konvertierung ohne Ereignisjournal als Kopie ausgeben         |
| `restore(continuation, processor=...)` | Aus dem gespeicherten Konvertierungszustand einen Observer ohne Ereignisjournal erstellen |
| `thread_id`, `run_id`                  | Die gebundene Quellidentität lesen; der Anfangswert ist `None`                            |

### Anzeige-APIs

Importiere `DisplayFold`, `DisplaySnapshot`, `DisplayContinuation`, `Item` und `StreamPosition` aus `a13n_stream_protocol.display`.

| Operation                                                               | Ergebnis                                                                                            |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `DisplayFold(run_id, *, attempt=0, full_content=False, processor=None)` | Einen Fold für die Konvertierung und den schrittweisen Aufbau der Anzeige erstellen                 |
| `fold.events(source)`                                                   | Ein natives Quellelement in serialisierte AG-UI-Ereignisse konvertieren                             |
| `fold.fold(events, source=None)`                                        | Ereignisse einarbeiten und die Sequenz sowie den Element-Patch zurückgeben                          |
| `fold.export()`                                                         | Unabhängige Kopien aller Elemente und ihres Fortsetzungszustands ausgeben                           |
| `DisplayFold.restore(snapshot, processor=None)`                         | Den Checkpoint wiederherstellen                                                                     |
| `fold.capture_delta()`                                                  | Seit der letzten Erfassung geänderte Elemente samt aktuellem Fortsetzungszustand als Kopie ausgeben |
| `fold.export_continuation()`                                            | Den Parserzustand separat als Kopie ausgeben                                                        |

Die Standardvorschau begrenzt jedes Text-, Argument- und Ergebnisfeld auf 262.144 Zeichen und kennzeichnet Kürzungen. Von großen Beobachtungs-Payloads zeigt sie nur den Ereignisnamen. `full_content=True` behält den vollständigen Anzeigeinhalt bei; der Speicherbedarf wächst weiterhin mit Anzahl und Größe der Elemente. Mit dem [Checkpoint-Verfahren](replay.md#restore-a-compact-display-checkpoint) hältst du Inhalt, Fortsetzungszustand und Auswahl des Suffixes zusammen.

## Ein vollständiges benutzerdefiniertes Ereignis fragmentieren

Führe diesen In-Memory-Roundtrip aus, um die Frame-Verarbeitung deines Consumers zu prüfen:

```python
from ag_ui.core.events import CustomEvent
from a13n_stream_protocol import CustomEventAssembler, fragment_custom_event

original = CustomEvent(name="example.document", value={"text": "x" * 60_000})
frames = fragment_custom_event(original, identity="document-1")
assembler = CustomEventAssembler()
complete = None
for frame in frames:
    complete = assembler.accept(frame.model_dump(mode="json", by_alias=True))
assert complete is not None
assert complete["name"] == "example.document"
assert complete["value"] == original.value
assert not assembler.gap
```

Übergib den vollständigen serialisierten CUSTOM-Umschlag an `accept()`. Passt das Ereignis als UTF-8-JSON in höchstens 48 KiB, bleibt es unverändert. Größere Ereignisse werden in `a13n.stream.fragment`-Frames mit `id`, `index`, `count` und `data` als String aufgeteilt. Verwende unterschiedliche IDs für Ereignisse, deren Frames sich abwechseln können.

Der Assembler puffert standardmäßig bis zu 64 MiB und acht ausstehende IDs. Beide Limits müssen positiv sein. `accept()` gibt ein vollständiges Ereignis zurück oder `None`, solange weitere Frames fehlen oder die Sequenz verworfen wird. Ungültige, widersprüchliche, falsch sortierte, verschachtelte oder zu große Fragmente setzen `gap` für die verbleibende Lebensdauer des Assemblers.

Erstelle für jede neue Subscription einen frischen Assembler. Für die Fortsetzung aus einem Checkpoint erhalten `export()` und `restore(state)` ausstehende Fragmente; `DisplayFold` speichert diesen Zustand in seinem Checkpoint. Der Host behandelt Verbindungsenden und Timeouts, da sich ein fehlender letzter Frame erst daran erkennen lässt.

## Eingabemetadaten und Medien

Lies Eingaberollen und Nachrichten-IDs in den CUSTOM-Feldern `value.event.role` und `value.event.message_id`. Metadaten stehen weiterhin auf oberster Ebene. `ContentMetadata` verwendet standardmäßig `display=True`, `source_id=None` und `media=False`. `from_native()` liest ein Dict und gibt bei anderen Eingabetypen die Standardwerte zurück. Zusätzliche Anwendungsmetadaten bleiben als Anzeigedaten erhalten.

Blende Inhalte mit `display=False` in der normalen Anzeige aus. Verwende `AUTHORED_INPUT_EVENT_NAMES` für Nutzer- und Steuerungstext. Cache-Markierungen haben keinen Anzeigeinhalt. Medienbeobachtungen verwenden `a13n.input.media` und `media=True`:

| Native Eingabe      | Öffentlicher Deskriptor                          |
| ------------------- | ------------------------------------------------ |
| Binärdaten          | Art, Medientyp, Größe und `payload_omitted=True` |
| HTTP(S)-Datei-URL   | URL und ggf. Medientyp                           |
| Andere URL-Schemata | Ausgelassene Payload                             |
| Hochgeladene Datei  | Datei-ID, Anbietername und Medientyp             |

Löse Referenzen nach der aktuellen Zugriffsrichtlinie deines Hosts auf. Die Projektion lädt keine Medien und erteilt keine Dateizugriffsrechte. Speichere die ursprüngliche Modelleingabe getrennt, falls deine Anwendung sie später wiederherstellen muss.

## Abschlussereignisse

Wähle den nächsten UI-Schritt anhand des Ergebnisses:

| Ereignis                                                  | Bedeutung                                                                       |
| --------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `RUN_FINISHED`, Erfolg                                    | Abgeschlossenes Ergebnis und Nutzung anzeigen                                   |
| `RUN_FINISHED`, `outcome.type="interrupt"`                | Zurückgestellte Aufrufe oder Freigaben an den Antwortablauf des Hosts übergeben |
| `RUN_FINISHED`, `outcome.type="cancelled"`                | Abbruch anzeigen                                                                |
| `RUN_ERROR`                                               | Zur Anzeige freigegebenen Fehlercode bzw. Fehlertext und Nutzung anzeigen       |
| `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR` | Anzeige des zugeordneten Inline-Sub-Agents aktualisieren                        |

Bei einer Unterbrechung identifiziert `id` das zurückgestellte Ziel für Antworten, `toolCallId` dagegen den Modellaufruf für die Zuordnung im Transkript. Direkte Aufrufe verwenden für beides dieselbe ID. Für die Antwortvalidierung ist der Host zuständig. Ein nicht JSON-kompatibles Endergebnis wird ausgelassen und in `rawEvent` mit `result_omitted` markiert.

Quellmetadaten enthalten weiterhin Thread, Run, Sequenz und Ereigniszeitpunkt. Die UI richtet sich nach den Abschlussereignissen der Anzeige. Für dauerhafte Speicherung und Abrechnung sind die Datenbankeinträge deines Hosts maßgeblich.

## Grenzen für Ersetzungen durch Prozessoren

Ein Prozessor erhält das vollständige Ereignis vor der Fragmentierung. Gib `None` zurück, um es auszulassen, oder ersetze eines der folgenden Inhaltsfelder. Sämtliche Strukturfelder bleiben unverändert:

| Ereignisgruppe                                        | Änderbares Feld   |
| ----------------------------------------------------- | ----------------- |
| Deltas für Text, Reasoning-Inhalte und Tool-Argumente | `delta`           |
| Verschlüsseltes Reasoning                             | `encrypted_value` |
| Tool-Ergebnis                                         | `content`         |
| Abgeschlossener Run                                   | `result`          |
| Fehlgeschlagener Run                                  | `message`         |
| CUSTOM und nicht aufgeführte Ereignisse               | Keines            |

Lass Typ, IDs, Zeitstempel, Lebenszyklus und Quellzuordnung unverändert. Wenn eine Richtlinie die CUSTOM-Payload ausblenden muss, lass das gesamte Ereignis aus. Die Validierung endet, bevor der Observer das Quellelement übernimmt. Halte Prozessoren deterministisch und frei von Seiteneffekten. Speichere oder veröffentliche den Batch erst nach der Rückkehr von `observe()`.
