---
title: Kontext und Arbeitszustand
description: Ergänze dynamischen Laufzeit- und Workspace-Kontext, verwalte persistente Arbeitsnotizen und Aufgabenlisten und kompaktiere lange Gesprächsverläufe.
---

Kontext-Capabilities ergänzen jede Modellanfrage. Der Arbeitszustand hält strukturierte Aufgaben und Notizen über mehrere Turns hinweg fest. Kompaktierung hält lange Unterhaltungen innerhalb des Kontextfensters des Modells.

## Passenden Mechanismus wählen

| Bedarf                                               | Mechanismus                                                               |
| ---------------------------------------------------- | ------------------------------------------------------------------------- |
| Aktuelle Uhrzeit, Nutzung oder Run-Metadaten         | `RuntimeContextCapability`                                                |
| Workspace-Struktur oder Projekt-`AGENTS.md`          | `WorkspaceOutlineCapability` and `FileContextCapability`                  |
| Aufgaben und Notizen über mehrere Turns hinweg       | [Arbeitszustand](#working-state) (`WorkingStateCapability`)               |
| Kürzerer Verlauf für lange laufende Threads          | `CompactionCapability`, `HandoffCapability`, or `executable.compact(...)` |
| Wiederherstellung nach Kontextüberlauf beim Provider | Kontextwiederherstellung (standardmäßig aktiviert)                        |
| Dauerhaftes Wissen über mehrere Threads hinweg       | [Datei- oder Record-Speicher](memory.md)                                  |

## Integrierte und eigene Kontextanreicherung

Binde integrierte Workspace-Kontext-Capabilities am `HarnessBuilder` an oder implementiere `AbstractModelContextCapability`. Nutze `request.history.matches_latest(block)`, damit statische Blöcke nur nach einer Änderung angehängt werden:

```python
from a13n_harness.capabilities import (
    FileContextCapability,
    RuntimeContextCapability,
    WorkspaceOutlineCapability,
)
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextPlacement,
    ModelContextProjection,
)


class WorkspaceGuide(AbstractModelContextCapability):
    async def wrap_model_context(self, ctx, request, handler):
        projection = await handler(request)
        block = ModelContextBlock(
            source_id="example.guide",
            key="workspace",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="Workspace guidance: run focused tests before committing.",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
```

`FileContextCapability` lädt `AGENTS.md` im Workspace-Stammverzeichnis einmal pro logischem Run und erkennt Hinweise auf `AGENTS.md` und `.agents/skills` in direkten Unterverzeichnissen.

## Arbeitszustand

`WorkingStateCapability` speichert strukturierte Notizen und Aufgabenlisten im `HarnessState`. So überdauern sie Turns, Checkpoints und die Kompaktierung des Verlaufs, ohne den rohen Nachrichtenverlauf aufzublähen. Nutze [Speicher](memory.md) für Fakten, die über unabhängige Threads hinweg verfügbar sein sollen.

## Run-Konfiguration und Host-Regeln

Übergib `RunConfiguration` in `RunBindings`, um Erweiterungseinstellungen und eine HTTP(S)-Host-Allowlist mit Tools und Plugins zu teilen:

SDK-Runs verwenden standardmäßig `private_network_access="deny"` und verbinden sich direkt nur mit öffentlichen Adressen. Für lokales Ollama, einen Entwicklungsserver oder einen lokalen MCP-Endpunkt verwende `RunBindings(configuration=RunConfiguration(private_network_access="allow_local"))`. `allowed_hosts` gilt unabhängig davon; bekannte Cloud-Metadatenadressen bleiben bei direkten Verbindungen gesperrt.

### Host-Regeln und reguläre Ausdrücke

`allowed_hosts=None` erlaubt alle Hosts; eine leere Menge sperrt alle. Einträge werden gegen den vollständigen normalisierten Hostnamen abgeglichen (`re.fullmatch`), als exakte Hostnamen oder als `regex:`-Muster:

```python
from a13n_harness import RunBindings, RunConfiguration

configuration = RunConfiguration(
    allowed_hosts={
        "api.vendor.example",
        r"regex:(api|docs)\.example\.com",
        r"regex:(?:[a-z0-9-]+\.)*assets\.example\.com",
    },
    extensions={"example.reader": {"images": True}},
)
bindings = RunBindings.embedded(configuration=configuration)
```

## Filter

Anfragefilter ändern ausgehende Modellanfragen, ohne den gespeicherten Verlauf zu verändern:

- **Kaltstartfilter:** Kürzt nach Inaktivität übergroße Strings in älteren, bereits verarbeiteten Tool-Ergebnissen. Gelesene `SKILL.md`-Dateien sind ausgenommen.
- **Bildvorbereitungsfilter:** Setzt `model_characteristics.image_input`-Limits für Anzahl, Aufbewahrungsanteil, maximale Base64-Bytes und GIF-Richtlinie durch.

## Lange Threads kompaktieren

Wähle zwischen automatischer Kompaktierung im Run, ausdrücklich vom Agent gestarteter Übergabe oder vom Host ausgelöster Kompaktierung zwischen Runs:

```python
from a13n_harness.capabilities import (
    CompactionCapability,
    CompactionPolicy,
    HandoffCapability,
)

# 1. Automatic compaction during a Run (defaults to 90% of context_window_tokens):
compaction = CompactionCapability(CompactionPolicy(trigger_tokens=100_000))

# 2. Agent-called summarize tool:
handoff = HandoffCapability()

# 3. Host-triggered out-of-band compaction on a settled checkpoint between Runs:
# compacted = await executable.compact(previous_state=saved_state)
```

Übergib `RunBindings.embedded(task_summary_reminder="initial_input")`, um vor einer neuen Aufgabe eine Zusammenfassung anzuregen. `HandoffConfiguration.new_task_summary_reminder_threshold` beträgt standardmäßig `0.50` des Modellkontextfensters. Setze den Wert auf `None`, um die anfängliche Erinnerung für diesen Agent auszuschalten. `summary_reminder_tokens` steuert Erinnerungen nach Tool-Ergebnissen separat, und `include_summary_reminder=False` schaltet beide Erinnerungen aus.

Nach der Zusammenfassung behält Harness die aktuellen Arbeitsnotizen und Aufgaben im kompaktierten `HarnessState` und sendet `CompactionSummaryEvent`. Hosts mit separater Hintergrundkompaktierung können `compaction_result` zusätzlich zu `previous_state` an `run()` oder `stream()` übergeben.
