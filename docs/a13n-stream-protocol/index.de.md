---
title: Stream Protocol
sidebarTitle: Überblick
description: Stream Protocol überträgt Laufzeitbeobachtungen aus Harness detailgetreu als typisierte AG-UI-Ereignisse an moderne Frontends.
---

**Stream Protocol** wandelt die internen Ausführungsbeobachtungen von Harness in standardisierte, typisierte Ereignisse nach dem AG-UI-Protokoll um. Es verbindet die Agent-Ausführung im Backend mit interaktiven Benutzeroberflächen: Text wird Token für Token übertragen, dazu kommen Reasoning-Deltas, Zeitachsen für Tool-Aufrufe und strukturierte Daten zum Abschluss eines Runs.

## Einstieg

Wenn du eine interaktive Chat-Oberfläche, ein Live-Dashboard oder einen eigenen Desktop-Client entwickelst, beginne mit diesen Integrationsschritten:

1. [Stream Protocol: Schnellstart](getting-started.md): Binde einen `HarnessAguiObserver` an einen Harness-Run und verarbeite die erzeugten AG-UI-Ereignisse.
2. [Ereignisreferenz](events.md): Hier findest du alle Ereignistypen im Stream, darunter Textabschnitte, Reasoning-Inhalte, Tool-Aufrufe und Statuswechsel.
3. [Replay und Wiederherstellung](replay.md): Spiele gespeicherte Ereignisfolgen ab einem Checkpoint erneut ab, um Browser-Clients nach dem Wiederverbinden auf den aktuellen Stand zu bringen.
4. [API-Referenz](api-reference.md): Schlage die Pydantic-Ereignismodelle, Serialisierungssignaturen und Schemavorgaben nach.

| Meilenstein          | Was du umsetzt                        | So prüfst du es                                                                |
| :------------------- | :------------------------------------ | :----------------------------------------------------------------------------- |
| **Einfacher Stream** | Agent-Stream für einen einzelnen Turn | Prüfe den Eingang von `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` und `RUN_FINISHED` |
| **Tool-Zeitachse**   | Stream für Funktionsaufrufe           | Beobachte `TOOL_CALL_START`, Argument-Deltas und `TOOL_CALL_END`               |
| **Zustands-Replay**  | Wiederverbindung des Clients          | Setze den Ereignisstream ab einer beliebigen Sequenznummer fort                |

## Installation

Stream Protocol erscheint zusammen mit Harness als Paket `a13n-stream-protocol`:

```bash
uv add a13n-stream-protocol
```

Für vollständig identische Binärschemata benötigt Stream Protocol exakt die passende Release-Version von `a13n-harness`.

## Ein Observer pro Run

Lege für jeden logischen Run eine eigene Observer-Instanz an. Der Observer folgt dem Lebenszyklus des Runs, wandelt interne Ereignisse deterministisch in monotoner Reihenfolge um und schließt mit dem endgültigen Ergebnis des Runs ab.

## Zuständigkeiten im Überblick

Stream Protocol trennt die Ausführung von der Serialisierung:

| Architekturschicht             | Zuständigkeit                                                                                  |
| :----------------------------- | :--------------------------------------------------------------------------------------------- |
| **Harness Engine**             | Führt die Agent-Logik aus, koordiniert Modelle und steuert die Ausführung von Tools            |
| **Stream Protocol Observer**   | Erfasst interne Beobachtungen und wandelt sie in standardisierte AG-UI-Ereignisse um           |
| **Transportschicht des Hosts** | Serialisiert Ereignisse für die Übertragung per Server-Sent Events (SSE), WebSockets oder gRPC |
| **Frontend-Client**            | Liest eingehende Ereignisframes und stellt formatierten Text, Reasoning-Blöcke und Diffs dar   |

## Nächste Schritte

- Implementiere deinen ersten Streaming-Observer mit dem [Schnellstart](getting-started.md).
- Nutze die [Ereignisschemata](events.md), um eigene Webkomponenten mit Fortschrittsbalken für Tool-Aufrufe zu bauen.

## Umstieg auf AG-UI 1.0

Wenn du von einem früheren Protokollentwurf umsteigst, achte auf diese Neuerungen in AG-UI 1.0:

- **Einheitliches Delta-Streaming:** Textinhalte, interne Reasoning-Tokens und Tool-Argumente nutzen ein einheitliches Format für die Ausgabe in Teilstücken.
- **Streng monoton steigende Sequenznummern:** Jedes ausgegebene Ereignis trägt einen fortlaufenden `seq`-Zähler, mit dem der Client die Ereignisse abgleichen kann.
- **Nachvollziehbare Run-Zuordnung:** Runs von Sub-Agenten geben explizite Verweise auf ihre übergeordnete Ausführung aus. So lassen sich verschachtelte Threads leichter darstellen.

## Referenz

- [API-Spezifikation](api-reference.md)
- [Lebenszyklus der Ereignisfolge](events.md)
- [Protokoll für Wiederverbindung und Replay](replay.md)
