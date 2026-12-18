---
title: Zeitpläne
description: Automatisiere Agent-Runs im Hintergrund mit Cron-Zeitplänen, einmaligen Auslösern, Schutz vor Überschneidungen und einem Verlauf pro Auslösung.
---

Mit **Zeitplänen** sendet Service Prompts oder strukturierte Nutzdaten automatisch an KI-Agenten: einmalig zu einem festgelegten Zeitpunkt oder regelmäßig nach einem Zeitplan. So kannst du tägliche Zusammenfassungen für dein Entwicklungsteam erstellen, nachts Systemprotokolle prüfen oder Kundenberichte versenden. Die Aufgaben laufen selbstständig im Hintergrund auf deinen verteilten Workern.

## Zeitplan erstellen und verwalten

Einen wiederkehrenden Zeitplan kannst du direkt in Console erstellen und testen:

1. Öffne **Schedules → Create schedule**.
2. Gib dem Zeitplan einen Namen, z. B. `Daily Morning Standup Report`.
3. Wähle **Recurring** und gib einen Cron-Ausdruck mit fünf Feldern an, etwa `0 9 * * 1-5` für Montag bis Freitag um 09:00 Uhr. Gib außerdem die gewünschte IANA-Zeitzone an, z. B. `America/New_York` oder `Asia/Shanghai`.
4. Klicke auf **Preview next times**, um die nächsten fünf berechneten Ausführungszeitpunkte in Ortszeit und UTC zu sehen.
5. Wähle den gewünschten KI-Agenten aus. Lege fest, ob der Zeitplan eine bestimmte Revision verwenden oder der jeweils aktuellen Standardrevision folgen soll. Gib dann die Anweisung für den Prompt ein, etwa *„Fasse die Git-Commits vom Vortag und die offenen PRs für das Team zusammen.“*
6. Lege unter **Delivery target** fest, ob jede Auslösung einen neuen Thread erstellt (**New thread each time**, empfohlen für eigenständige Berichte) oder immer denselben Thread verwendet (**Reuses one thread**, für fortlaufende Protokolle).
7. Speichere den Zeitplan. Neue Zeitpläne beginnen im Status `paused`.
8. Klicke auf **Run once**, um sofort einen Test-Run zu starten. Prüfe in der Ausgabe die Tool-Aufrufe und Antworten.
9. Klicke auf **Enable**, um die automatische Ausführung nach Cron-Zeitplan zu aktivieren.

Service verhindert, dass sich Auslösungen desselben Zeitplans überschneiden: Wenn beim nächsten Cron-Termin noch Arbeit aus einer früheren Auslösung aussteht oder läuft, überspringt Service die neue Auslösung mit dem Grund `overlap`.

## Einmalige Zeitpläne

Für Aufgaben, die zu einem festgelegten Zeitpunkt genau einmal ausgeführt werden sollen, etwa für eine freigegebene Schemaänderung in einem Wartungsfenster:

1. Wähle beim Erstellen des Zeitplans **One time**.
2. Wähle das gewünschte Datum und die Uhrzeit aus.
3. Speichere und aktiviere den Zeitplan.
4. Zum festgelegten Zeitpunkt übergibt Service die Aufgabe zur Ausführung, setzt den Status des Zeitplans auf `completed` und protokolliert das Ausführungsergebnis.

Bei vorübergehenden Übergabefehlern sind Wiederholungsversuche innerhalb der maximal zulässigen Verspätung möglich (standardmäßig 300 Sekunden). Die Frist und die maximale Anzahl der Versuche begrenzen die Wiederholungen. Ob die Aufgabe ausgeführt wurde, siehst du am Ergebnis.

## Ergebnis lesen

Bei jeder Auslösung legt Service einen Datensatz (**Occurrence**) an, der den Verlauf dieser Auslösung erfasst:

| Status der Auslösung | Bedeutung                                                                  |
| :------------------- | :------------------------------------------------------------------------- |
| `pending`            | Auslösung gespeichert; die Übergabe ist noch nicht abgeschlossen.          |
| `submitted`          | Nachricht in Inbox gespeichert; sie kann noch warten oder bereits laufen.  |
| `completed`          | Der Run zur Auslösung ist beendet. Prüfe sein Ergebnis.                    |
| `failed`             | Die Übergabe wurde abgelehnt oder alle Versuche sind ausgeschöpft.         |
| `skipped`            | Eine Überschneidung oder der Ablauf der Frist hat die Übergabe verhindert. |
| `cancelled`          | Eine Änderung am Zeitplan hat die ausstehende Auslösung abgebrochen.       |

Klicke im Zeitplanverlauf auf eine Auslösung, um die Ausgabe und die exakten Tool-Argumente zu prüfen oder den vollständigen Ablauf in der Debug-Ansicht nachzuvollziehen.

## Fehler bei der Übergabe

Bei vorübergehenden Übergabefehlern wiederholt Service den Versuch mit exponentiell steigenden Wartezeiten und berücksichtigt dabei `Retry-After`, die Frist der Auslösung und die maximale Anzahl der Versuche. Nach Ablauf der Frist erhält die Auslösung den Status `skipped`, nach Ausschöpfen der Versuche den Status `failed`. Bleibt ein Berechtigungsproblem oder ein Fehler beim Ziel bestehen, kann Service den Zeitplan automatisch pausieren. Ungültige Eingaben und unerwartete interne Fehler lassen nur die aktuelle Auslösung fehlschlagen; spätere Auslösungen bleiben aktiv. Prüfe im Verlauf der Auslösung die Felder `reason` und `last_error`.

Der Status `submitted` bedeutet, dass die Nachricht in Inbox angekommen ist. Das gilt auch, wenn sie noch hinter einem aktiven Run wartet. Schlägt die Ausführung fehl, übergibt Service diese Nachricht nicht erneut.

## HTTP-API verwenden

Über die Service-API kannst du Zeitpläne erstellen, aktualisieren und manuell auslösen.

Sende `POST /api/v1/schedules` mit einem Idempotenzschlüssel:

```json title="create_schedule.json"
{
  "name": "Daily Morning Standup Report",
  "schedule": {
    "type": "cron",
    "expression": "0 9 * * 1-5",
    "timezone": "America/New_York"
  },
  "target": {
    "mode": "new_thread",
    "session_id": null
  },
  "invocation": {
    "agent_id": "agent_reporter_123",
    "agent_revision_id": null,
    "payload": {
      "content": [
        {
          "type": "text",
          "text": "Generate the morning engineering summary."
        }
      ]
    }
  }
}
```

Die Antwort enthält die ID des Zeitplans und seinen aktuellen ETag:

```json
{
  "id": "sched_abc123",
  "name": "Daily Morning Standup Report",
  "state": "paused",
  "created_at": "2026-11-20T10:00:00Z"
}
```

So löst du über die API sofort einen manuellen Test aus:

```bash
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/schedules/sched_abc123/dispatch" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "If-Match: $SCHEDULE_ETAG" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{}'
```

Häufig genutzte Endpunkte für Zeitpläne:

| Aktion                      | HTTP-Anfrage                                                 |
| :-------------------------- | :----------------------------------------------------------- |
| **Zeitplandetails abrufen** | `GET /api/v1/schedules/{id}`                                 |
| **Konfiguration ändern**    | `PATCH /api/v1/schedules/{id}` (erfordert `If-Match`)        |
| **Zeitplan aktivieren**     | `POST /api/v1/schedules/{id}/enable`                         |
| **Zeitplan pausieren**      | `POST /api/v1/schedules/{id}/pause`                          |
| **Zeitplan archivieren**    | `POST /api/v1/schedules/{id}/archive` (erfordert `If-Match`) |
| **Auslösungen auflisten**   | `GET /api/v1/schedules/{id}/occurrences`                     |

### Ausführungsumgebung und Browser über mehrere Auslösungen hinweg nutzen

Nutze dieselben Workspace-Dateien und dieselbe Browseranmeldung, während jede Auslösung ihren eigenen Gesprächsverlauf behält. Setze dazu `target.mode` auf `new_thread` und ergänze in der Anfrage zum Erstellen des Zeitplans `invocation` um diese Felder. Ersetze die Beispiel-IDs durch vorhandene Ressourcen im selben Workspace. Du kannst auch nur eine der beiden Ressourcen auswählen.

```json
{
  "environments": [{"name": "workspace", "environment_id": "env_0123456789abcdef01234567"}],
  "browser_binding": {"browser_id": "browser_0123456789abcdef01234567"}
}
```

Löse den Zeitplan einmal manuell aus und öffne den ersten Run der Auslösung. Prüfe in `environment_mounts` und `browser_binding`, ob dort die ausgewählten Ressourcen-IDs stehen. Bei der Übergabe prüft Service die Ressourcen-IDs, den Status und die Zugriffsrechte. Falls sich eine ID nicht auflösen lässt, die Ressource freigegeben oder der Zugriff widerrufen wurde, findest du den Fehlergrund bei der Auslösung.

Standardmäßig teilen sich Threads das Browserprofil und den Anmeldestatus. Jeder Thread verwaltet seine eigenen Tabs. Bei `target.mode: "thread"` bindest du die Ressourcen am Ziel-Thread und lässt diese beiden Felder in der Anfrage weg.

## Status live verfolgen und Verlauf laden

Verbinde dich mit dem Session-Stream, um den Fortschritt geplanter Aufgaben in Echtzeit zu verfolgen:

```text
GET /api/v1/sessions/{session_id}/stream
```

Der SSE-Stream liefert Statusänderungen zu `schedule` und `occurrence` zusammen mit den laufend eintreffenden Token-Blöcken. Für automatische Benachrichtigungen richtest du einen [Webhook](webhooks.md) für das Ereignis `schedule_occurrence.completed` ein. So leitest du Berichte direkt an Slack, per E-Mail oder an interne Monitoring-Systeme weiter.
