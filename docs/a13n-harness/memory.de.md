---
title: Memory
description: Binde versionierte Dateispeicher oder semantische Mem0-Speicher an Harness-Agents an, damit Wissen und Nutzereinstellungen über mehrere Threads hinweg verfügbar bleiben.
---

Nutze **Memory**, wenn Wissen aus einem Thread dauerhaft auch in späteren Threads verfügbar sein soll. Für Aufgaben und Notizen innerhalb eines einzelnen Threads nutze den [Arbeitszustand](context.md#working-state).

| Speichertyp       | Capability               | Wie das Modell liest und schreibt                                                              |
| ----------------- | ------------------------ | ---------------------------------------------------------------------------------------------- |
| Dateispeicher     | `FileMemoryCapability`   | Verzeichnisbaum mit UTF-8-Markdown (`DirectoryFileStore`); Änderungen prüfen die Dateiversion. |
| Datensatzspeicher | `RecordMemoryCapability` | Kurze Fakten (`MEM0_OSS` / `MEM0_PLATFORM`), die das Modell nach ihrer Bedeutung abruft.       |

## Dateispeicher

Binde ein dauerhaftes Verzeichnis mit `DirectoryFileStore` und `FileMount` ein. Speichere pro Thread einen `MemoryCursors`-Snapshot zusammen mit `HarnessState`, damit unveränderte Dateien nicht bei jedem Gesprächsschritt erneut gesendet werden:

```python title="memory_demo.py"
import asyncio
from tempfile import TemporaryDirectory
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import FileMemoryCapability, FileMemoryLimits, FileMount, MemoryCursors
from a13n_harness.providers.memory import DirectoryFileStore


async def main() -> None:
    with TemporaryDirectory() as directory:
        store = DirectoryFileStore(directory)
        cursors = MemoryCursors()
        memory = FileMemoryCapability(
            [FileMount("user", store, "write", always_load=("preferences.md",))],
            limits=FileMemoryLimits(context_bytes=16_384, always_load_bytes=4_096),
            cursors=cursors,
        )
        executable = HarnessBuilder().build(
            AgentSpec(model="openai-responses:gpt-5"),
            output_type=str,
            capabilities=(memory,),
        )
        result = await executable.run("Remember that I prefer concise Chinese replies.")
        print(result.output_or_raise())
        # Persist result.state.model_dump_json() and cursors.snapshot() together.
```

### Was das Modell erhält

Jeder `FileMount` erweitert den Modellkontext um einen `<memory-context>`-Index und die Dateien aus `always_load`. Außerdem stellt er die Tools `memory_file_*` bereit (Mounts mit `read` nur `view` und `grep`):

| Tool                 | Aktion                                                                            |
| -------------------- | --------------------------------------------------------------------------------- |
| `memory_file_view`   | Verzeichnis auflisten oder eine Datei lesen und ihre gelesene Version festhalten  |
| `memory_file_grep`   | Zeilen dateiübergreifend durchsuchen (optional mit `regex=True`)                  |
| `memory_file_create` | Neue Datei erstellen (optional mit YAML-Feld `description` im Front Matter)       |
| `memory_file_edit`   | `old_string` durch `new_string` ersetzen und dabei die gelesenen Versionen prüfen |
| `memory_file_append` | Text an eine bestehende Datei anhängen                                            |
| `memory_file_move`   | Datei umbenennen oder verschieben                                                 |
| `memory_file_delete` | Datei in der zuvor gelesenen Version löschen                                      |

Wenn ein anderer Thread eine bereits gelesene Datei zwischenzeitlich ändert, liefern Schreibversuche `read_conflict` zurück. Das Modell liest die Datei daraufhin erneut, bevor es den Schreibvorgang wiederholt. Implementiere `FileStore` aus `a13n_harness.providers.memory`, um eine eigene Datenbank als Backend für den Dateispeicher zu nutzen.

## Datensatzspeicher

Binde einen Speicher von Mem0 OSS oder Mem0 Platform an einen Mandanten- oder Nutzer-Namespace (`namespace`) und füge `RecordMemoryCapability` hinzu:

```python
import httpx2
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import RecordMemoryCapability, RecordMemoryLimits, RecordMount
from a13n_harness.providers.memory import MEM0_OSS  # or MEM0_PLATFORM

async with (
    httpx2.AsyncClient(timeout=30) as http,
    MEM0_OSS.open({"base_url": "http://localhost:8888"}, namespace="alice", http=http) as store,
):
    memory = RecordMemoryCapability(
        [RecordMount("facts", store, "write")],
        limits=RecordMemoryLimits(record_chars=8000, recall_limit=5, recall_bytes=8192),
    )
    executable = HarnessBuilder().build(
        AgentSpec(model="openai-responses:gpt-5"), output_type=str, capabilities=(memory,)
    )
    await executable.run("Remember that I drink green tea.")
```

Zu Beginn eines Runs ergänzt `<memory-recall>` den Kontext um die semantisch ähnlichsten Datensätze. `recall=False` schaltet den automatischen Abruf ab. Modelle fragen Datensätze mit `memory_record_search` und `memory_record_list` ab und ändern sie mit `memory_record_add`, `memory_record_update` und `memory_record_delete`. Mounts mit `read` bieten nur Suche und Auflistung an. Implementiere `RecordStore`, um ein eigenes Vektor- oder Such-Backend anzubinden.
