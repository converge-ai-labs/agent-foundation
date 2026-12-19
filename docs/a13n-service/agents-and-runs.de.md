---
title: Agenten, Threads und Runs
description: 'Runs über die Service-API steuern: Agent-Revisionen festlegen, Nachrichten idempotent an die Inbox senden, Freigaben für wartende Runs bündeln und laufende Runs steuern.'
---

Alle Endpunkte zur Ausführung liegen unter `/api/v1` und verwenden einen [Workspace-API-Schlüssel](http.md#authentication) (`read` zum Prüfen, `run` zum Ausführen, Steuern und Stoppen, `write` zum Bearbeiten von Agenten). Ein Shell-Skript zum Kopieren findest du unter [Deine Anwendung anbinden](connect-application.md#direct-http-integration).

- **Agent-Revision:** Unveränderliche, versionierte Konfiguration (`ap_...` + Revision).
- **Sitzung und Thread:** Ein Thread enthält den Verlauf einer Unterhaltung. Eine Sitzung bündelt zusammengehörige Threads, etwa Abzweigungen und asynchrone untergeordnete Threads.
- **Run:** Eine zur Ausführung angenommene Anfrage, die Verarbeitung der Inbox eines Threads voranzubringen.

## Agenten

Erstelle einen Agenten in Console (**Agents → Create manually**) oder über `POST /api/v1/agents`. Verwende dafür einen gespeicherten Modellschlüssel aus `GET /api/v1/models`:

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

Änderungen über `POST /api/v1/agents/{agent_id}/revisions` mit `{config, note?, make_default?}` und `If-Match` veröffentlichen eine neue nummerierte Revision. Runs ohne fest vorgegebene Revision verwenden die aktuelle Standardrevision; aktive Runs behalten die bereits für sie erfasste Revision. Prüfe Entwürfe über `POST /api/v1/agents/validate`.

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [Einen Agenten konfigurieren](agent-configuration.md)

## Eine Unterhaltung starten

Rufe `POST /api/v1/threads` mit einem eindeutigen `Idempotency-Key`-Header auf. Damit erstellst du einen Thread samt erstem Inbox-Eintrag und, wenn `session_id` fehlt, auch eine Sitzung. Speichere `{thread.id, thread.session_id, entry.id}` aus der Bestätigung und verfolge `entry.assigned_run_id` ([Ergebnisse streamen und abrufen](stream-and-read-results.md#results)).

Mit `?text_query=...` durchsuchst du frühere Unterhaltungen über `/sessions`, `/threads` und `/runs`.

## Eine Echtzeitunterhaltung aus einer App starten

Nutze die [Realtime API (Alpha)](realtime.md) auf einer Replik mit der Rolle `control` oder `all`. Wähle ein echtzeitfähiges Primärmodell, fordere über dein App-Backend ein einmalig verwendbares Ticket an und übergib es dem Client für den Verbindungsaufbau. Nach `ready` kann der Client Text, Audio oder Bilder senden, soweit das Modell den Transport und die Eingabeformate unterstützt. Ein neuer Anruf kann am gespeicherten Gesprächsverlauf desselben Threads anknüpfen, sobald der Thread frei ist.

## Eine Nachricht senden

Sende weitere Nachrichten mit `agent_id`, `input`, optional `delivery` und einem neuen `Idempotency-Key` an `POST /api/v1/threads/{thread_id}/inbox`:

- **`delivery: "steer"` (Standard):** Die Nachricht fließt in einen kompatiblen aktiven Run ein. Bei einem inkompatiblen Agenten, einer inkompatiblen Revision oder inkompatiblen Optionen antwortet Service mit HTTP 409 und `reason: "steer_incompatible"`. Nutze `next_run`, um einen separaten Run zu starten. Wenn der Thread frei ist, kann `steer` einen Run starten.
- **`delivery: "next_run"`:** Die Nachricht wartet in der Inbox und startet einen separaten Run, sobald der aktuelle Run beendet ist.

Bei einem ausstehenden Eintrag nennt `blocked_by_run_id` den Run, der wartet oder den Thread pausiert hat. Verwalte Einträge mit Status `pending` über `PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` und `PUT .../inbox/order` mit dem `If-Match` des Threads. Mit `options` kannst du Einstellungen für einen einzelnen Run überschreiben oder die Zahl der Anfragen begrenzen:

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

Unter [Erweiterte Ausführungsoptionen](execution-options.md) findest du Informationen zu importierten Gesprächsverläufen, Headern des Aufrufers und Richtlinien für die Ausführung.

### Dateianhänge

Gib 1–32 Teile an (`text`, ein hochgeladenes [Workspace-`asset`](files-and-webhooks.md#assets), eine HTTP(S)-URL oder JSON):

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

Service übermittelt Medien direkt, wenn das Modell das jeweilige Format als unterstützt ausweist. Text bis 64 KiB bindet Service direkt ein. Bei eingebundener `workspace`-Umgebung schreibt Service Dateien nach `/workspace/.a13n/attachments/`.

## Wartestatus, Freigaben und Rückfragen

Braucht ein Run eine Freigabe durch einen Menschen (`pending.approvals`) oder eine Antwort auf einen Client-Tool-Aufruf oder `ask_user_question` (`pending.calls`), schließt Service ihn im Status `waiting` ab.

```mermaid
sequenceDiagram
    participant App as Deine Anwendung
    participant Service
    App->>Service: POST /threads oder /inbox
    Service-->>App: Status von Run 1 = waiting (pending.approvals und pending.calls)
    App->>Service: POST /runs/{run_1}/resume (alle Antworten)
    Service-->>App: Ausgabe des nachfolgenden Runs 2
```

### Einen wartenden Run fortsetzen

Sende **sowohl** `approvals` als auch `calls` mit allen ausstehenden IDs an `POST /api/v1/runs/{run_id}/resume`. Verwende einen neuen `Idempotency-Key` und gib bei Bedarf zusätzliche Eingaben über `input` mit. Service erstellt einen neuen Folge-Run; der pausierte Run bleibt im Status `waiting` abgeschlossen:

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

Für Freigaben stehen `{"action": "approve"}` und `{"action": "deny", "reason": "..."}` zur Verfügung. Aufrufergebnisse haben die Form `{"status": "returned", "value": ...}` oder `{"status": "failed", "message": "..."}`.

<span id="interrupt-fork-and-archive"></span>

## Abbrechen, abzweigen und archivieren

| Ziel                                                    | Endpunkt                                                             |
| ------------------------------------------------------- | -------------------------------------------------------------------- |
| Einen aktiven oder vorgemerkten Run stoppen             | `POST /api/v1/runs/{run_id}/cancel`                                  |
| Von einem beendeten Run in einen neuen Thread abzweigen | `POST /api/v1/runs/{run_id}/fork` (`fresh_environments` optional)    |
| Einen Thread dauerhaft schließen                        | `POST /api/v1/threads/{thread_id}/archive` (`If-Match` erforderlich) |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [Ergebnisse streamen und abrufen](stream-and-read-results.md)
- [Runs untersuchen und Agenten verbessern](inspect-runs.md)
