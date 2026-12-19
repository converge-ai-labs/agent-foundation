---
title: Plattformarchitektur und Zuständigkeiten
sidebarTitle: Architektur im Detail
description: So greifen Harness, Stream Protocol, Ausführungsumgebungen, Envd, Harness UI und Service ineinander, trennen ihre Zuständigkeiten für persistenten Zustand und koordinieren die Wiederherstellung über mehrere Schichten.
---

Die Einstiegsanleitungen zeigen, wie du Agenten konfigurierst und ausführst. Hier geht es um den Aufbau darunter: Die Komponenten von Agent Foundation hängen nur in eine Richtung voneinander ab, jede dauerhaft gespeicherte Information hat genau eine maßgebliche Quelle, und sieben Schichten fangen vorübergehende Fehler, Kontextüberläufe und Worker-Abstürze ab. So bleiben gespeicherter Zustand und externe Seiteneffekte kontrollierbar.

## Abhängigkeiten zwischen den Schichten

Jede interaktive Arbeitsoberfläche und jede verteilte Laufzeit in Agent Foundation bettet dieselbe Ausführungsengine (`a13n-harness`) ein. Die Abhängigkeiten zeigen nach unten. `a13n-harness` ist unabhängig von `a13n-harness-ui` und `a13n-service`, hält keine Datenbankverbindungen und setzt keine bestimmte Deployment-Topologie voraus:

```mermaid
flowchart TB
    subgraph Hosts["Hosting und Produktoberflächen"]
        Service["Service (Control + Worker)<br/>Mandantenfähige RBAC, Inbox, Leases, S3/PG"]
        HUI["Harness UI (HarnessUiApp)<br/>Lokales YAML, SQLite-WAL, TUI und WebUI"]
        CustomHost["Eigene Python-Anwendung"]
    end

    subgraph Core["Agentenengine im lokalen Prozess"]
        Harness["Harness (ExecutableAgent)<br/>AgentDefinition, RunBindings, AgentContext, HarnessState"]
        Protocol["Stream Protocol<br/>HarnessEvent → AG-UI, Replay"]
        EnvExec["Ausführung in Umgebungen<br/>EnvironmentConnector und EnvironmentExecution"]
    end

    subgraph Sandbox["Ausführungs-Backends und Übertragungsprotokoll"]
        Native["Native Adapter<br/>Direct Local, Docker exec, Cloud-SDKs"]
        EIP["a13n-envd-client (EIP 1.0)<br/>ControlFrame mit JSON-RPC, binärer DataFrame"]
        Envd["a13n-envd (Rust-Daemon)<br/>OS-Namespaces, Seatbelt, MXC, MicroVM, Egress-Broker"]
    end

    Service & HUI & CustomHost --> Harness
    Service & HUI --> Protocol
    Harness --> EnvExec
    EnvExec --> Native & EIP
    EIP --> Envd

    class Service,HUI,Harness,Protocol,EnvExec,EIP,Envd a13n
    class CustomHost app
    class Native ext
```

| Schicht                  | Komponente                                                                                 | Verhalten                                                                                                                                                                             |
| ------------------------ | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Ausführungsschleife**  | [Harness](../a13n-harness/architecture.md)                                                 | Arbeitet im Speicher. Nimmt eine unveränderliche `AgentDefinition`, frische `RunBindings` und optional einen `HarnessState` entgegen und gibt genau ein Endergebnis zurück.           |
| **Ereignisformat**       | [Stream Protocol](../a13n-stream-protocol/index.md)                                        | Übersetzt `HarnessEvent`-Einträge zustandslos in standardisierte AG-UI-Frames (`TEXT_MESSAGE_*`, `TOOL_CALL_*`, `STATE_SNAPSHOT`).                                                    |
| **Sandbox-Laufzeit**     | [Ausführungsumgebungen](../environments/index.md) und [Envd](../a13n-envd/architecture.md) | Trennt den **Lebenszyklus des Ziels** (VMs oder Container erstellen und stoppen) von der **Ausführung pro Run** (`connector.open()` über Native oder EIP).                            |
| **Lokaler Host**         | [Harness UI](../a13n-harness-ui/architecture.md)                                           | Lokale Arbeitsoberfläche mit einem Eigentümer: editierbare YAML-/Markdown-Dateien, aktuelle Metadatenzeiger in SQLite im WAL-Modus und inhaltsadressierte Checkpoints.                |
| **Verwaltete Plattform** | [Service](../a13n-service/architecture.md)                                                 | Verteilte, mandantenfähige Laufzeit. Die zustandslose `control`-API ist von den per Lease abgesicherten `worker`-Versuchen getrennt. PostgreSQL, S3 und Redis stützen die Ausführung. |

## Eine maßgebliche Quelle pro Information

In verteilten Agentensystemen muss klar sein, wann ein Ausführungsschritt abgeschlossen ist. Wenn Cache, Ereignisstrom oder Telemetrie dafür andere Maßstäbe als der Transaktionsspeicher anlegen, können sich die Angaben widersprechen. Agent Foundation weist jeder Information eine maßgebliche Quelle zu:

```mermaid
flowchart LR
    Accept["1. Host nimmt Eingabe an<br/>(Inbox / Empfangsbestätigung)"] --> Attempt["2. Harness führt Run aus<br/>(Versuche im lokalen Prozess)"]
    Attempt --> Candidate["3. Vorläufiger HarnessState<br/>(Ausgabe und Zustand im Speicher)"]
    Candidate --> Commit["4. Host speichert Checkpoint verbindlich<br/>(PG-Zeiger / SQLite-Zeiger)"]
    Commit --> Deliver["5. Externe Zustellung<br/>(Outbox / Webhook / Client)"]
    Attempt -. "Vorläufige Frames" .-> Stream["Live-Stream (Redis / WS)"]
    Attempt -. "Spans und Metriken" .-> OTel["OpenTelemetry"]

    class Accept,Commit store
    class Attempt,Candidate a13n
    class Deliver,Stream,OTel ext
```

1. **Annahme und Verarbeitung getrennt erfassen:** Ein Eintrag in `inbox_entries` bei Service oder ein `RootRunReceipt` in Harness UI dokumentiert die Annahme durch den Host. Erst der verbindlich gespeicherte Run-Checkpoint dokumentiert, wann das Modell diese Eingabe in den Gesprächsverlauf übernommen hat.
2. **Den Verlauf per abgesichertem Checkpoint-Commit fortschreiben:** `ExecutableAgent.run()` erzeugt einen vorläufigen `HarnessRunResult` und `HarnessState` im Speicher. Der neue Gesprächszustand gilt, sobald der Host den Checkpoint-Zeiger per abgesichertem Schreibvorgang verbindlich speichert.
3. **Live-Streams für schnelle Vorschauen nutzen:** Browser-WebSockets und die Redis-basierten SSE-Streams von Service (`GET /api/v1/sessions/{id}/stream`) liefern Daten mit geringer Latenz. Nach einem Reconnect oder Worker-Absturz gleichen Clients ihren Stand direkt mit dem verbindlich gespeicherten Zustand in PostgreSQL oder SQLite ab.
4. **Verbrauch separat erfassen:** OpenTelemetry kann Spans per Stichprobe erfassen oder bei einem Rückstau am Collector verwerfen. Die Verbrauchserfassung (`usage_records` in Service, `UsageSnapshot` in Harness) hält deshalb Token-Verbrauch und die zum Zeitpunkt des Aufrufs geltenden Preise separat fest.

## Drei Lebensdauern und feste Revisionen

Jeder Host trennt den Zustand nach drei Lebensdauern. Zugangsdaten und aktive Verbindungen bleiben im Arbeitsspeicher des jeweiligen Runs. Parallele Konfigurationsänderungen berühren laufende Runs nicht:

| Lebensdauer                          | Grundbaustein in Harness        | Umsetzung in Harness UI                                     | Umsetzung in Service                                                                                      |
| ------------------------------------ | ------------------------------- | ----------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| **1. Definition zur Build-Zeit**     | `AgentDefinition` / `AgentSpec` | Übernommene YAML-Version und aufgelöster Run-Snapshot       | Nummerierte, unveränderliche `agent_revisions` und `skill_revisions`                                      |
| **2. Aktive Zugriffsrechte pro Run** | `RunBindings` (`AgentContext`)  | Frisch aufgelöste Zugangsdaten, MCP-Verbindungen und Mounts | Worker-`Attempt` mit Lease sowie entschlüsselte Zugangsdaten für Provider und ausgehenden Netzwerkzugriff |
| **3. Portable Fortsetzung**          | `HarnessState` (JSON-Bytes)     | Unveränderliche Checkpoint-Datei, auf die SQLite verweist   | Zstd-komprimiertes S3-Objekt, auf das `runs.checkpoint` verweist                                          |

Wenn Service einen Run annimmt oder Harness UI einen Vorgang startet, fixiert der Host die aufgelösten Revisions-IDs, die Ausführungsregeln und die `RunConfiguration` (`allowed_hosts`, Erweiterungen). Änderungen am Agenten-Prompt oder ein Wechsel des Standardmodells gelten sofort für folgende Runs. Laufende Runs arbeiten deterministisch mit ihrem festgeschriebenen Snapshot weiter.

## Sieben Schichten für Fehler und Wiederherstellung

Ein Fehler wird auf der niedrigsten zuständigen Schicht behandelt. Bleibt der externe Zustand unklar, wird er vor einem erneuten Tool-Aufruf mit Seiteneffekten ausdrücklich geprüft:

| Schicht (von innen nach außen)                        | Zuständig                      | Fehlerbild                                                                     | Mechanismus und Absicherung                                                                                                                                                                      |
| ----------------------------------------------------- | ------------------------------ | ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **1. HTTP-Transport erneut versuchen**                | Provider-SDK / `RetryConfig`   | TCP-Reset, HTTP `429` / `502` / `503` vor dem Stream-Commit                    | Exponentielles Backoff auf Ebene des HTTP-Requests, bevor ein Tool ausgeführt wird.                                                                                                              |
| **2. Nachrichtenverlauf für den Provider reparieren** | `SelfHealingModel` in Harness  | Provider lehnt fehlerhafte oder verwaiste Sequenzen von Tool-Aufrufen ab       | Normalisiert den Verlauf einmal pro Anfrage deterministisch, damit die strikte Validierung des Providers die Fortsetzung akzeptiert.                                                             |
| **3. Semantischen `ModelAttempt` wiederholen**        | Run-Koordinator in Harness     | Verbindungsabbruch beim Provider während der Modellgenerierung                 | Wiederholt den Versuch im selben Harness-Run bis zur Grenze aus `ModelRecoveryPolicy`. Abgeschlossene Tools werden dabei nicht erneut aufgerufen.                                                |
| **4. Nach Kontextüberlauf fortsetzen**                | `ContextRecovery` in Harness   | Provider antwortet mit `context_length_exceeded`                               | Kompaktiert den Verlauf und startet einen neuen Versuch. Ist `context_recovery_pending` gesetzt, muss der Host zuvor den Checkpoint verbindlich speichern.                                       |
| **5. Offene Tool-Aufrufe abgleichen**                 | `tool_recovery` in Harness     | Absturz während laufender Tool-Aufrufe                                         | Führt nur Tools mit `idempotency="read_only"` und frisch ermittelten Berechtigungen erneut aus. Markiert Aufrufe mit Seiteneffekten als unterbrochen, damit das Modell zuerst den Zustand prüft. |
| **6. EIP-Operationen und Sessions wiederherstellen**  | `a13n-envd` und Client         | Kurze Netzwerkunterbrechung zwischen Host und Sandbox-Daemon                   | `terminal_evidence`-Belege geben abgeschlossene Ergebnisse über `operation_id` erneut aus. `session.attach` erhöht `owner_epoch` und sperrt damit veraltete Clients aus.                         |
| **7. Ausführung an einen anderen Worker übergeben**   | Service `control` und `worker` | Worker-Pod mit Speichermangel, Verdrängung des Knotens oder abgelaufenes Lease | Legt einen neuen `Attempt` mit Lease auf einem anderen Worker an. Ausgangspunkt sind der letzte verbindlich gespeicherte `runs.checkpoint` und noch nicht verarbeitete Inbox-Einträge.           |

## Weiterführende Architekturthemen

Die einzelnen Bausteine im Detail:

- **[Harness-Ausführungsengine](../a13n-harness/architecture.md):** verzögerte Stream-Vorbereitung, Koordination von `ModelAttempt`, sofortiges Steuern laufender Arbeit und vom Host weitergeführte Tool-Ausführungen, stabile Präfixe für den Prompt-Cache und Serialisierung von `HarnessState` ohne erneutes Dekodieren.
- **[Harness UI: App und Speicher](../a13n-harness-ui/architecture.md):** fünf lokale Persistenzschichten, kooperative POSIX-Sperren für SQLite im WAL-Modus, fortgeschriebene Thread-Zeiger und unveränderliche Run-Konfigurationen sowie gemeinsame Entwürfe auf CRDT-Basis.
- **[Verteilte Laufzeit von Service](../a13n-service/architecture.md):** Zustandsautomat `accept` → `claim` → `execute` → `seal`, per Lease abgesicherte Veröffentlichung von S3-Checkpoints, Bereinigung der Outbox durch ihren Eigentümer und monotone Erfassung von Verbrauchsdeltas.
- **[Envd und das EIP-Übertragungsprotokoll](../a13n-envd/architecture.md):** getrennte Kanäle für JSON-RPC und binäre Datenframes, Replay-Klassen für Operationen, Betriebssystem-Sandbox-Backends (`bubblewrap`, `Seatbelt`, `MXC`, MicroVMs) und vom Kernel geroutete HTTPS-Zugangsdateninjektion.
