---
title: 'Unter der Haube: App-Engine, hybride Speicherung und Zusammenarbeit'
sidebarTitle: Architektur im Detail
description: So funktionieren der prozesslokale HarnessUiApp-Kern, die fünf Speicherebenen mit YAML, SQLite und inhaltsadressierten Objekten, der Schutz der POSIX-WAL-Sperren und gemeinsame CRDT-Entwürfe.
---

`a13n-harness-ui` betreibt Terminaloberfläche (TUI), Browser-WebUI, ACP-stdio-Adapter, HTTP API, Management MCP, Bot und Coordinator gleichzeitig mit einer einzigen lokalen Engine. Dafür braucht es weder PostgreSQL noch Redis oder Worker-Daemons im Hintergrund. Zur Einrichtung und Einbettung siehe [Konfigurationsreferenz](configuration.md) und [Python-App einbetten](embedding.md).

## Ein `HarnessUiApp`-Kern für alle Schnittstellen

Alle interaktiven Schnittstellen und Automatisierungsschnittstellen verwenden dieselbe asynchrone `HarnessUiApp`-Schnittstelle im jeweiligen Prozess:

```mermaid
flowchart TB
    subgraph Surfaces["Interaktive und programmatische Schnittstellen"]
        TUI["Terminal (TUI)"]
        WebUI["Browser-WebUI (HTTP + WS)"]
        ACP["ACP (stdio)"]
        MgmtMCP["Management MCP (/api/automation/mcp)"]
        Bot["Bot und Connectors"]
    end

    App["HarnessUiApp (prozesslokaler Koordinator)"]

    subgraph Storage["Fünf lokale Speicherebenen"]
        YAML["1. Sollkonfiguration in YAML und Markdown<br/>(models/, agents/, mcp/, subagents/)"]
        Plugins["2. Content Plugins im Datenverzeichnis<br/>(Skill- und Agent-Pakete mit Git)"]
        SQLite["3. Aktuelle Zeiger in SQLite WAL<br/>(Threads, Auswahlen, Entwürfe, Posteingang, OAuth)"]
        Objects["4. Unveränderliche inhaltsadressierte Objekte<br/>(Generationen, Run-Kompositionen, HarnessState)"]
        Memory["5. Prozessspeicher<br/>(RootRunReceipt, aktive Tasks, PTYs, Anwesenheit)"]
    end

    Surfaces --> App
    App --> YAML & Plugins & SQLite & Objects & Memory

    class TUI,WebUI,ACP,MgmtMCP,Bot app
    class App a13n
    class YAML,Plugins,SQLite,Objects,Memory store
```

Anders als [Service](../a13n-service/architecture.md) verzichtet Harness UI bewusst auf verteilte Worker-Leases, PID-Prüfungen und die prozessübergreifende Übernahme von Tasks. Getrennte TUI- und WebUI-Prozesse können sich ein Datenverzeichnis sicher teilen: Kurze SQLite-WAL-Transaktionen prüfen optimistisch die erwartete Version oder Referenz der veränderlichen Zeiger. Aktive `RootRunReceipt`-Handles gehören ausschließlich dem Prozess, der sie ausführt.

## Fünf hybride Speicherebenen und Snapshots der Konfigurationsgenerationen

Die Trennung zwischen Sollkonfiguration, veränderlichen Zeigern und unveränderlichen Snapshots schützt laufende Runs vor Änderungen an Konfigurationsdateien. Sie bewahrt außerdem den letzten gültigen Gesprächszustand, wenn ein Gesprächsschritt fehlschlägt oder abgebrochen wird:

| Ebene und Speicherort                              | Inhalt                                                                                                                                                                                    | Nebenläufigkeit und Dauerhaftigkeit                                                                                                                |
| -------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Sollkonfiguration (`~/.a13n-harness-ui/`)**   | `a13n-harness-ui.yaml`, `models/`, `agents/`, `projects/`, `devices/`, `mcp/`, `subagents/*.md`                                                                                           | Die Validierung erzeugt eine unveränderliche **akzeptierte Generation**. Bei ungültigen YAML-Änderungen bleibt die vorherige Generation aktiv.     |
| **2. Content Plugins (`<data>/plugins/`)**         | Geklonte oder lokale Plugin-Verzeichnisse (`SKILL.md`, Markdown-Sub-Agenten, MCP-Deklarationen)                                                                                           | Die akzeptierte Generation nimmt die Plugins in ihren Index auf. Die von dir gepflegten YAML-Dateien bleiben unverändert.                          |
| **3. SQLite WAL (`<data>/metadata.db`)**           | Veränderliche Thread-Metadaten und aktuelle Zeiger auf persistente Konfigurationen, `last_execution`, `webui_draft`, `inbox_item`, `coordinator`, MCP-OAuth-Freigaben, Web-Push-Schlüssel | Kurze, nicht blockierende WAL-Transaktionen laufen außerhalb von Modellaufrufen, Tool-I/O und Streams.                                             |
| **4. Unveränderliche Objekte (`<data>/objects/`)** | Normalisierte Konfigurationsgenerationen, **aufgelöste Kompositionen** pro Run, `HarnessState`-Checkpoints für Haupt- und untergeordnete Threads                                          | Die Objekte sind inhaltsadressiert und unveränderlich. SQLite aktualisiert seine Zeiger atomar, sobald die Objektdaten auf dem Datenträger liegen. |
| **5. Zugangsdaten und Prozessspeicher**            | Lokale API-Schlüssel mit Dateimodus `0600`, gemeinsam genutzte CLI-Anmeldedaten für Abos (`~/.codex`, `~/.copilot`), aktive `RootRunReceipt`-Objekte                                      | Geheimnisse bleiben in Zugangsdaten-Dateien und im Speicher des jeweiligen Runs, getrennt von `HarnessState` und Gesprächsprotokollen.             |

### Schutz der beratenden POSIX-Sperren für SQLite WAL

Auf POSIX-Systemen gibt ein Prozess seine beratenden `fcntl`-Sperren frei, wenn er einen Dateideskriptor für eine aktive SQLite-Datenbank oder eine ihrer Begleitdateien (`-wal`, `-shm` oder `-journal`) öffnet *und wieder schließt*. Das gilt selbst bei rein lesendem Zugriff. Andere Schreibprozesse können dadurch aktive Begleitdateien beschädigen oder ihre Verzeichniseinträge entfernen. Vor Migrationen registriert `HarnessUiApp` die exakten Pfade der Datenbank und ihrer Begleitdateien (einschließlich symbolischer Links und Hardlinks) in einem nativen, prozesslokalen Leseschutz. Direct-Local-Datei-Tools, Host-Dateivorschauen, Lesezugriffe auf die Zwischenablage oder Anhänge und die Erstellung von Thread-Forks prüfen diesen Schutz.

## Persistente Thread-Konfiguration und unveränderliche Run-Kompositionen

Jeder Thread hat einen veränderlichen Zeiger `thread_configuration` für den ausgewählten Agenten, eine mögliche Überschreibung des Standard-Models, das Profil der Ausführungsumgebung, Device-Bindings und MCP-Server. Wenn `submit_thread()` einen Run annimmt, passiert Folgendes:

1. Die App löst die aktuellen Auswahlen des Threads anhand der **akzeptierten Konfigurationsgeneration** auf und schreibt die **unveränderliche Run-Komposition**. Sie enthält den exakten Prompt, die Model-Route, die Capabilities, die gewählten MCP-Server und die Workspace-Wurzeln.
2. `last_execution` speichert den angenommenen Ausführungsversuch in SQLite, bevor das Model zum Einsatz kommt.
3. Wenn du während eines laufenden Streams `agents/*.yaml` bearbeitest oder mit `/model` das Model wechselst, läuft der aktuelle Run mit seiner gespeicherten Komposition zu Ende. Deine Änderungen greifen beim nächsten Run.
4. Schlägt ein Run fehl oder wird er abgebrochen, speichert `last_execution` den abschließenden Fehler zur Anzeige in der Oberfläche. Der **ausgewählte Zeiger für die Fortsetzung** des Threads bleibt beim letzten gültigen Checkpoint, der, soweit verfügbar, auch sicher exportierten Teilzustand enthält.
5. Der Checkpoint speichert beobachtete Dateiänderungen in den Metadaten der Tool-Rückgabe (`a13n.harness-ui.applied_edit` mit exakten `before`- und `after`-Snapshots). So zeigt die Diff-Ansicht auch nach weiteren Änderungen im Workspace genau die damalige Änderung.

Die SQLite-Migrationen sind ausschließlich vorwärtsgerichtet. Dadurch können sich mehrere offene TUI- und WebUI-Prozesse bei Minor-Upgrades des Pakets dieselbe Datenbank teilen, ohne dass Sperren durch Schema-Downgrades entstehen.

## Sub-Agent-Segmente, fortsetzbare Shell-Überwachung und Live-Synchronisierung

- **Delegierte Segmente:** Asynchrone Sub-Agenten (`SubagentOperator`) laufen in unabhängigen untergeordneten Threads. `execution_id` und ein monoton steigender Segmentindex ordnen die Segmente zu. Jeder Aufruf von `delegate` oder `resume_subagent` öffnet ein neues unveränderliches Segment. Wenn ein Folgesegment fehlschlägt, bleibt die letzte abgeschlossene Antwort in der paginierten Ansicht verfügbar.
- **Coordinator-Topologie:** Wenn ein an ein Project gebundener Thread zum Coordinator wird, schreibt SQLite in einer atomaren Transaktion einen `coordinator`-Datensatz (`auto_followup`) und die Zuordnungen in `coordinator_worker`. Die Tabellen mit dem Thread-Verlauf bleiben unverändert und werden nicht dupliziert.
- **Shell-Überwachung nach einem Neustart wieder aufnehmen:** Wenn `tools.execution.mode: auto` oder eine Hintergrund-Shell einen lang laufenden Befehl entkoppelt, speichert SQLite den eingefrorenen Ausführungsdatensatz und die exakte Identität der Envd Session und des Prozesses. Startet `HarnessUiApp` neu, während der externe `a13n-envd`-Daemon und die Session noch laufen, übernimmt die neue App die Überwachung und erfasst den Abschluss, ohne den Befehl erneut auszuführen. Prozessinterne Python-Aufrufe ohne externen Daemon erhalten den Status `lost`.
- **`watch_thread` ohne Race Condition und CRDT-Entwürfe:** Beim Aufruf von `app.watch_thread()` registriert die App den Empfänger im Arbeitsspeicher, **bevor** sie den Snapshot aus SQLite und dem Checkpoint liest. So gehen zwischen der ersten Darstellung und dem Livestream keine Zustandsübergänge verloren. `LiveCursor` und `SummaryCursor` enthalten dazu eine Prozess-Epoche, die bei einem Serverneustart ein erneutes Laden erzwingt. Den Entwurf im Browser-Eingabefeld synchronisiert die WebUI separat über einen größenbegrenzten (`<= 512 KiB`) Yjs-CRDT-Datensatz in `webui_draft`. Gemeinsame Eingaben und noch nicht gesendete Anhänge bleiben beim Neuladen erhalten, bis jemand auf **Send** klickt.
