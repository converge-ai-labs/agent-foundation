---
title: Referenz für eigenständige Agent-Speicher
description: Erstelle eigenständige Speicher mit versionierten Dateien oder semantischen Mem0-Einträgen, binde sie direkt in Service-Threads ein und verwalte den Revisionsverlauf.
---

Wenn du keinen gemeinsamen [Memory Space](memory.md) brauchst, kannst du eigenständige **Dateispeicher** (Markdown-Verzeichnisbäume mit Revisionsverlauf in PostgreSQL) oder **Eintragsspeicher** (semantische Vektorspeicher in Mem0) direkt in Threads einbinden.

## Dateispeicher anlegen

Lege einen Dateispeicher in PostgreSQL an. Du brauchst die Berechtigung `write`. Für `guidance.system_preset` stehen `"general"` und `"journal"` zur Auswahl:

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "Team conventions", "type": "postgres",
       "guidance": {"system_preset": "general", "custom": "Record decisions with their reason.", "timezone": "UTC"},
       "always_load": ["README.md"]}'
```

Ändere die Metadaten oder `always_load` per `PATCH /api/v1/memories/{id}` mit `If-Match` oder lösche den Speicher per `DELETE /api/v1/memories/{id}`.

### Dateien und Verlauf

Du kannst versionierte Dateien lesen, bearbeiten und wiederherstellen. Pro Datei sind bis zu 64 KiB möglich, pro Speicher bis zu 32 MiB:

| Endpunkt                                              | Aktion                                                                              |
| ----------------------------------------------------- | ----------------------------------------------------------------------------------- |
| `GET /api/v1/memories/{id}/files?prefix=` / `/{path}` | Verzeichnispfade auflisten oder Dateiinhalt und ETag abrufen                        |
| `POST /api/v1/memories/{id}/files`                    | Datei mit `{path, content}` anlegen                                                 |
| `PUT` / `DELETE /api/v1/memories/{id}/files/{path}`   | Datei mit ihrem `If-Match`-Wert bearbeiten oder löschen                             |
| `POST /api/v1/memories/{id}/files/move`               | Datei mit `{source, destination}` und dem `If-Match`-Wert der Quelldatei umbenennen |
| `GET /api/v1/memories/{id}/revisions` / `/{seq}`      | Änderungsverlauf und einzelne Diff-Abschnitte ansehen                               |
| `POST /api/v1/memories/{id}/revisions/{seq}/restore`  | Frühere Revision als neuen Commit wiederherstellen                                  |

## Eintragsspeicher

1. **Speicheranbieter anlegen:** Registriere `mem0_platform` (`https://api.mem0.ai`) oder ein selbst gehostetes `mem0_oss` (`config.base_url`) per `POST /api/v1/memory-providers`. Prüfe die Verbindung mit `POST /api/v1/memory-providers/{provider_id}/test`.
2. **Eintragsspeicher anlegen:**

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -d '{"name": "User facts", "type": "mem0_platform", "provider_id": "memprov_...",
       "guide": "Record one stable fact about the user per record."}'
```

### Einträge lesen und bearbeiten

Ist `recall` aktiviert (standardmäßig `true`), ergänzt Service zum Start des Runs den Kontext um die relevantesten Einträge (`memory.recall_limit`, Standard: 5). Verwalte die Einträge direkt über `/api/v1/memories/{id}/records`: `GET` (seitenweise abrufen), `POST .../search` (`{query}`), `POST` (`{text}`), `PUT .../{record_id}` (`{text}`) und `DELETE .../{record_id}`.

## Speicher in einen Thread einbinden

Binde bis zu 8 eigenständige Speicher pro Thread ein. Übergib dafür den `If-Match`-Wert des **Threads**. Standardwerte für den gesamten Agenten kannst du in `agent.config.memory_mounts` festlegen:

```sh
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/memories" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d '{"name": "team", "memory_id": "mem_...", "access": "write"}'
```

Wenn das [Toolset](tools.md#built-in-toolsets) `memory` aktiviert ist, stehen für eingebundene Dateispeicher `memory_file_*` ([Datei-Tools](../a13n-harness/memory.md#what-the-model-gets)) und für eingebundene Eintragsspeicher `memory_record_*` zur Verfügung. Bei Einbindungen mit `read` stehen nur Tools zum Lesen und Suchen bereit.
