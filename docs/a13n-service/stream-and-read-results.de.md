---
title: Ergebnisse streamen und abrufen
description: Abonniere SSE-Livestreams für Sitzungen und Threads in Service, ordne Inbox-Einträge ihren Runs zu und stelle nach einem Verbindungsabbruch den Gesprächsstand wieder her.
---

Nutze diese Anleitung, nachdem du [einen Auftrag aus deiner Anwendung gesendet](connect-application.md) hast. Speichere die IDs für Sitzung, Thread und Inbox-Eintrag aus der Bestätigung. Rufe die gespeicherte Ausgabe des Runs für das endgültige Ergebnis ab. Nutze zusätzlich den Sitzungsstream, wenn deine Benutzeroberfläche den Fortschritt anzeigen soll. Die Ausführung läuft auch weiter, wenn die Verbindung des beobachtenden Clients abbricht.

## Ergebnisse

Rufe `GET /runs/{run_id}` ab. Der Wert von `status` bestimmt den nächsten Schritt:

| Status                | Nächster Schritt                                                                                            |
| --------------------- | ----------------------------------------------------------------------------------------------------------- |
| `accepted`, `running` | Beobachte den Run weiter.                                                                                   |
| `completed`           | Lies `output`. Es enthält Text oder JSON gemäß `output_spec`.                                               |
| `waiting`             | Lies `pending` und sende alle Antworten, die zum Fortsetzen nötig sind.                                     |
| `failed`              | Prüfe `failure.code` und `failure.message`.                                                                 |
| `cancelled`           | Prüfe den gespeicherten Verlauf, bevor du eine weitere Nachricht sendest oder einen neuen Thread abzweigst. |

Prüfe für jede gesendete Nachricht, welcher Run den Inbox-Eintrag tatsächlich verarbeitet hat (`assigned_run_id` + `consumed`). Wenn ein Run den ihm zugewiesenen Eintrag nicht übernimmt, kann der Eintrag wieder den Status `pending` erhalten. Im selben Thread können außerdem weitere Runs ausgeführt werden.

Über `/runs/{run_id}/items` rufst du den Anzeigeverlauf in der richtigen Reihenfolge ab. Der Endpunkt liefert die neuesten Einträge und `complete`. Verwende die Positionsnummer des ersten Eintrags als `before`, um zurückzublättern, oder `after`, um vorzublättern. Felder über 32 KiB nutzen `content_refs`; die gespeicherten Inhalte rufst du über `/runs/{run_id}/contents/{content_id}` ab. Pro Feld bleiben bis zu 16 MiB gespeichert. `truncated` kennzeichnet, dass nur der Anfang gespeichert wurde. Console verwendet diese Referenzen, wenn du vollständige oder gespeicherte Inhalte abrufst.

Zur Diagnose liefert `/runs/{run_id}/agent` die bei der Ausführung verwendete Konfiguration und `/lineage` die Vorgänger-Runs. `/attempts` gibt Aufschluss über die erste Ausführung, eine Wiederherstellung oder die Übergabe an einen anderen Worker. `/threads/{thread_id}/runs` listet die neuesten Runs zuerst. `current_run_id` verweist auf den aktiven Run; `last_run_id` verweist auf den beendeten Run, an dessen Verlauf die Fortsetzung anknüpft.

## Einen Sitzungsstream verfolgen

Verwende `GET /sessions/{session_id}/stream` zur Live-Anzeige über die gesamte Sitzung hinweg. Bei jeder Verbindung startet der SSE-Stream mit dem aktuellen Stand. Beim erneuten Verbinden gibt es keinen Cursor.

| Ereignis    | Aktion des Clients                                                                                                                                       |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread`    | Ersetze den Thread sowie den angegebenen aktuellen und letzten Run.                                                                                      |
| `items`     | Ersetze die Einträge des Runs ab der Positionsnummer `first`. Behalte frühere endgültige Einträge bei und setze die Live-Anzeige ab `continuation` fort. |
| `delta`     | Übernimm die vorläufige Ausgabe in die Anzeige des Runs.                                                                                                 |
| `gap`       | Markiere die fehlende Ausgabe und warte auf den nächsten `items`-Frame, um die Lücke zu schließen.                                                       |
| `app_ready` | Aktiviere die angegebenen [MCP Apps](mcp-apps.md#mcp-apps-for-embedding-applications).                                                                   |

Ein `items`-Frame mit `complete: true` liefert den endgültigen Anzeigestand des Runs. Ob der Run erfolgreich war, steht in seinem Status. Verwirf nach einem Verbindungsabbruch beim erneuten Verbinden unvollständige Anzeigen und baue die Anzeige aktiver Runs aus dem neuen Snapshot wieder auf. Rufe für Runs, die während der Unterbrechung endeten, `/runs/{run_id}/items` ab. Ignoriere unbekannte Ereignisnamen.

Warte vor jedem neuen Verbindungsversuch eine zufällig gestaffelte Zeitspanne von höchstens 30 Sekunden. Beachte bei 429 oder 503 den Header `Retry-After`. Prüfe und korrigiere bei anderen 4xx-Fehlern oder ungültigen Frames die Anfrage oder Nutzlast, bevor du es erneut versuchst. Der Stream liefert vorläufige Updates; die gespeicherten Einträge bilden den dauerhaften Anzeigeverlauf. Die Frame-Schemas sind in `proto/a13n-service/session-stream.schema.json` exportiert.
