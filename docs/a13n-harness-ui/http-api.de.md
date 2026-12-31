---
title: HTTP-API
description: Binde Skripte per WebUI-HTTP-API und Management-MCP an Harness UI an, um Threads anzulegen, Runs zu steuern, Inbox-Einträge zu senden und Updates zu streamen.
---

Der WebUI-Listener stellt zur Automatisierung eine JSON-HTTP-API, WebSocket-Kanäle und einen Management-MCP-Endpunkt bereit. Authentifiziere dich mit dem Instanzschlüssel (`Authorization: Bearer $HUI_API_KEY`). Das vollständige Schema findest du unter `/api/openapi.json` oder `/reference/harness-ui-openapi.json`.

## Projects, Threads und Inbox über MCP verwalten

Verbinde einen MCP-Client per Streamable HTTP mit `$HUI_URL/api/automation/mcp` und sende den Header `Authorization: Bearer <instance-key>`:

- **Projects und Threads:** Verwalte Projects mit `list_projects`, `get_project` und `create_project`. Rufe Gespräche mit `list_threads` und `get_thread(thread_id)` ab oder starte eines mit `create_thread(prompt, project_id?)`. `send_thread_message(thread_id, message)` startet einen Run in einem inaktiven Thread oder gibt einem aktiven Run einen Steering-Hinweis. Filtere `list_threads` nach Project (`project_id` oder `projectless`), zuständigem Coordinator (`coordinator_thread_id`) oder Aktivität (`active_only`: `true` für aktiv, `false` für inaktiv). Erstelle einen Coordinator mit Project-ID und `coordinator: true`. Lies zum Anhalten die aktuelle `receipt_id` über `get_thread` und rufe `stop_thread(thread_id, expected_receipt_id)` auf. Prüfe den Abschluss erneut mit `get_thread`.
- **In die Inbox schreiben:** Rufe `post_to_inbox(thread_id, kind, title, message)` mit der `thread_id` eines vorhandenen gewöhnlichen Threads, Koordinators oder Bots auf. Gib als `kind` `result`, `needs_human` oder `milestone` und als `message` eine eigenständige Markdown-Nachricht an. Der Aufruf legt einen Eintrag in der [Inbox](webui.md#read-your-inbox) an und gibt eine `item_id` zurück, ohne einen Gesprächsschritt hinzuzufügen oder einen Run zu starten. Voraussetzung ist `inbox.enabled`; siehe [Inbox-Routen der HTTP-API](#inbox).

## Thread anlegen und Eingabe senden

Speichere das folgende Skript als `conversation.sh`. Es benötigt `HUI_URL` und `HUI_API_KEY`:

```bash title="conversation.sh"
#!/usr/bin/env bash
set -euo pipefail
: "${HUI_URL:?Set the listener origin}"
: "${HUI_API_KEY:?Set the instance key}"

api() {
  local path=$1
  shift
  curl --silent --show-error --fail-with-body \
    -H "Authorization: Bearer $HUI_API_KEY" \
    "$HUI_URL$path" "$@"
}

api /api/setup | jq .
api /api/selectors | jq .
thread=$(api /api/threads -H 'Content-Type: application/json' \
  --data '{"title":"API conversation"}')
thread_id=$(jq -er '.thread_id' <<<"$thread")
printf 'Thread: %s\n' "$thread_id"

receipt=$(api "/api/threads/$thread_id/submit" \
  -H 'Content-Type: application/json' \
  --data '{"parts":["Reply with one short greeting. Do not use tools."]}')
receipt_id=$(jq -er '.receipt_id' <<<"$receipt")
printf 'Receipt: %s\n' "$receipt_id"

while true; do
  operation=$(api "/api/operations/$receipt_id")
  status=$(jq -er '.status' <<<"$operation")
  case "$status" in
    preparing|running) sleep 1 ;;
    completed|suspended|failed|cancelled) break ;;
    *) printf 'Unexpected status: %s\n' "$status" >&2; exit 1 ;;
  esac
done

jq '{status, outcome, failure}' <<<"$operation"
api "/api/threads/$thread_id/transcript" | jq .
if [[ "$status" == suspended ]]; then
  api "/api/threads/$thread_id/decisions" | jq .
fi
```

### Einem Gespräch ein Project zuweisen

Wähle eine `project_id` aus `GET /api/selectors` und übergib sie beim Erstellen des Threads:

```json
{"title":"Repository conversation","defaults":{"project_id":"project-main"}}
```

Prüfe die aufgelösten Arbeitsverzeichnisse mit `GET /api/threads/{thread_id}/configuration`, bevor du Arbeit einreichst.

### Einen laufenden Vorgang ändern

- **Steering:** `POST /api/operations/{receipt_id}/steer` mit `{"parts":["Focus on the configuration files."]}`.
- **Abbrechen:** `POST /api/operations/{receipt_id}/cancel`.
- **Tool-Ausführungen:** Mit `GET /api/threads/{thread_id}/tool-executions` auflisten und mit `POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` abbrechen.

### Auf externe Tool-Ausführungen antworten

Rufe offene externe Ausführungen über die Eigentümer-API ab: `GET /api/threads/{thread_id}/tool-executions?kind=external&active=true`. Jeder externe Eintrag enthält `external.kind`, `external.awaiting_response` und `external.arguments`.

Sende an `POST /api/threads/{thread_id}/tool-executions/{execution_id}/respond` für eine Frage `{"status":"succeeded","value":{"answers":{"Which option?":"Option label"}}}` oder für einen Fehler `{"status":"failed","error":"Reason"}`. Bei Erfolg wird die Eingabe für den aktiven Run eingereiht, wartet hinter einer blockierenden Entscheidung oder startet einen neuen Run im inaktiven Thread. Wenn du dieselbe normalisierte Antwort erneut sendest, erhältst du `200`. Eine andere Antwort auf eine bereits erledigte oder verworfene Ausführung liefert `409`. Archivierte Threads nehmen keine Antworten an.

`POST /api/threads/{thread_id}/tool-executions/{execution_id}/cancel` verwirft eine offene externe Ausführung sofort, ohne den Agenten zu wecken. Gäste mit geteiltem Zugriff können externe Ausführungen weder einsehen noch abschließen.

## Ausführungsumgebung für einen einzelnen Run

Überschreibe Ausführungsumgebung, Model oder Reasoning-Einstellungen für einen einzelnen `/submit`-Aufruf. Die gespeicherte Thread-Konfiguration bleibt unverändert:

```json
{
  "parts": ["Review this project"],
  "environment": {
    "environment_profile_id": "environment-sandbox",
    "local_roots": ["/absolute/path/to/code"],
    "environment_bindings": [],
    "default_environment": "code"
  }
}
```

Nutze für `default_environment` den Verzeichnisalias. Aus `/absolute/path/to/code` ergibt sich `code`. Gespeicherte Auswahlen wie `workspace` und `workspace-N` adressieren lokale Ordner weiterhin nach Position.

`/submit` akzeptiert außerdem optional `model_id`, `thinking`, `fast` und `reasoning_mode`.

### Reihenfolge der Eingabeteile

Die Hauptendpunkte `/submit` und `/steer` akzeptieren in `parts` eine geordnete Folge aus Zeichenketten und IDs hochgeladener Anhänge:

```json
{
  "parts": [
    "Compare ",
    {"attachment_id": "attachment-first"},
    " with ",
    {"attachment_id": "attachment-second"}
  ]
}
```

Lade Anhänge zuerst per `POST /api/threads/{thread_id}/attachments` hoch.

## Häufig genutzte Endpunkte

### Entscheidungen, Verlauf und Lebenszyklus

| Route                                           | Zweck                                                                   |
| ----------------------------------------------- | ----------------------------------------------------------------------- |
| `GET /api/threads/{id}/decisions`               | Offene Fragen, Freigaben oder externe Tools auflisten                   |
| `POST /api/threads/{id}/decisions`              | Antworten auf Entscheidungen senden                                     |
| `GET /api/threads/{id}/inputs` / `/transcript`  | Nutzereingaben und vollständigen Nachrichtenverlauf seitenweise abrufen |
| `DELETE /api/threads/{id}?expected_version=<v>` | Einen inaktiven Haupt-Thread dauerhaft löschen                          |

### Wiederverwendbare Ressourcen bearbeiten

Lies und aktualisiere YAML-Dateien über `GET/PUT /api/configuration/sources/{path}` (zum Beispiel `devices/build.yaml` oder `web_providers/research.yaml`). Verwalte Geheimnisse über `/api/auth/keys`.

### Gespeicherte Thread-Auswahl ändern

Ändere sie mit `PATCH /api/threads/{id}/configuration` oder prüfe und übernimm die Project-Vorgaben.

### Bot

Verwalte das Gespräch und den Status des dauerhaft aktiven Bots über `/api/bot/*`. Siehe [Bot](bot.md).

### Inbox

Lies und erledige vom Agent erstellte Einträge über `/api/inbox/*` (siehe [Inbox lesen](webui.md#read-your-inbox)). `GET /api/inbox` gibt `unread_count` und `unread_by_group` für alle offenen Einträge unabhängig von der Seiteneinteilung zurück. Sende `{"group":"needs_you"}` für Fragen oder `{"group":"updates"}` für Ergebnisse und Meilensteine. `POST /api/inbox/mark-read` entfernt die Ungelesen-Markierung in der ausgewählten Gruppe. `POST /api/inbox/mark-done` verschiebt zusätzlich deren offene Einträge zu den erledigten. Beide Aufrufe geben `204 No Content` zurück, beziehen alle Seiten ein und lassen die übrigen Gruppen unverändert.

### Koordinatoren, MCP und Host-Tools

- **MCP und Connectors:** Prüfe oder schließe weitergeführte MCP-Clients, beantworte [MCP-Anfragen an Menschen](mcp.md#human-input-from-mcp-servers) und verwalte OAuth-Connectors über `/api/mcp/*` und `/api/connectors/*`.
- **Host-Dateien, Git und Terminal:** Ist die Computerfreigabe aktiv, kannst du Dateien durchsuchen (`GET /api/host/files`), Git-Diffs ansehen (`GET /api/host/git/diff`) und Terminals öffnen (`POST /api/host/terminals`).

## Speicher einsehen

Globale und Project-bezogene Speicherdateien sowie Runs zur automatischen Organisation kannst du über `/api/memory/*` prüfen.
