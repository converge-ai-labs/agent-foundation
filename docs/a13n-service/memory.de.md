---
title: Memory
description: Pflege langfristiges Teamwissen über Gespräche hinweg, verdichte Erkenntnisse mit automatisierten Workflows nach dem Dreams-Prinzip und prüfe Änderungsvorschläge vor der Veröffentlichung.
---

Mit **Memory Spaces** hältst du Wissen sitzungsübergreifend fest: Service verwaltet strukturierte Markdown-Dateien für Teams und Sitzungen und führt sie automatisch zusammen. Alternativ bieten [eigenständige Speicher](standalone-memory.md) Dateibäume, die du in Threads einbindest, und semantische Mem0-Einträge.

| Bedarf                                                       | Ansatz                                                                    |
| ------------------------------------------------------------ | ------------------------------------------------------------------------- |
| Gemeinsames Teamwissen, Sitzungsnotizen und kuratierte Diffs | [Memory Spaces](#memory-spaces)                                           |
| Isolierter, versionierter Dateibaum für bestimmte Threads    | [Eigenständiger Dateispeicher](standalone-memory.md#create-a-file-memory) |
| Kurze Fakten über semantische Ähnlichkeit abrufen            | [Eintragsspeicher mit Mem0](standalone-memory.md#record-memories)         |

## Memory Spaces

Jeder Memory Space (`POST /api/v1/memory-spaces` mit `{"name": "Engineering Guidelines"}` oder **Memories → Spaces → Create Space**) legt Dateien unter `global/` und `sessions/{session_id}/` ab. `global/MEMORY.md` lädt Service in den Prompt-Kontext.

Binde einen Memory Space in einer Agent-Revision oder einer Sitzung ein:

```json
{
  "memory": {
    "enabled": true,
    "spaces": [{"name": "team_kb", "space_id": "mspace_abc123", "access": "write"}]
  }
}
```

Wenn Agents gleichzeitig Änderungen vornehmen, kommen optimistische Versionsprüfungen zum Einsatz. Bei `read_conflict` liest der Agent die Datei vor dem nächsten Versuch erneut mit `memory_file_view`. Welche Dateien in eine Antwort eingeflossen sind, siehst du in der Console unter **Debug info** oder im Feld `memory_sources` des Stream-Ereignisses `TEXT_MESSAGE_END`.

### Automatische Organisation und Wissensextraktion aus Gesprächen

Konfiguriere eine **Organizer**-Richtlinie für einen Memory Space oder klicke in der Console auf **Organize now**, um doppelte Notizen zusammenzuführen und `global/MEMORY.md` zu aktualisieren:

```json
{
  "organization": {
    "enabled": true,
    "model": "model-gemini-pro",
    "check_interval_seconds": 60,
    "cooldown_seconds": 900,
    "trigger": {"type": "change_count", "count": 10}
  }
}
```

### Wissen automatisch aus Gesprächen extrahieren

Starte einmalige Aufträge oder werte den Gesprächsverlauf aus: Sende dazu einen Auftrag an `POST /api/v1/memory-organizations` (bis zu 100 `session_ids`). Mit `"output": "candidate"` landen die Änderungen zunächst in einem isolierten **Candidate Tree**. Admins können vor der Veröffentlichung in der Console die Änderungen nebeneinander vergleichen (**Review candidate → Apply all changes**):

```json
{
  "target": {"kind": "space", "id": "mspace_abc123"},
  "model": "model-flagship-reasoning",
  "output": "candidate",
  "instructions": "Extract verified architecture decisions and production deployment policies.",
  "history": {
    "session_ids": ["ses_backend_refactor", "ses_auth_redesign"],
    "after": "2026-10-01T00:00:00Z",
    "max_runs": 50
  }
}
```

## Eigenständige Speicher

<span id="create-a-file-memory"></span> <span id="record-memories"></span> <span id="set-up-a-memory-provider"></span> <span id="create-a-record-memory"></span> <span id="read-and-edit-records"></span> <span id="recall"></span> <span id="mount-a-memory-on-a-thread"></span> <span id="what-agents-get"></span> <span id="files-and-history"></span> <span id="what-the-model-gets"></span>

- [Eigenständige Datei- und Eintragsspeicher](standalone-memory.md)
