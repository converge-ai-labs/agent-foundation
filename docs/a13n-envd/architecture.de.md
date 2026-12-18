---
title: 'So funktioniert Envd: EIP-Drahtprotokoll, Sandbox-Worker und Egress-Broker'
sidebarTitle: Architektur im Detail
description: a13n-envd und EIP 0.5 im Detail – getrennte Steuer- und Datenebenen, binäre Frames, Replay-Klassen, seitenweise gelesene Ausgaben auf Datenträgern, Betriebssystem-Sandboxes und per Kernel-Routing eingeschleuste HTTPS-Zugangsdaten.
---

Diese Seite zeigt, wie `a13n-envd` (Rust-Daemon) und `a13n-envd-client` (Python-Client) Datei-, Prozess- und Desktop-Operationen über stdio, HTTPS und Reverse-WebSocket-Tunnel ausführen. Dabei gelten deterministische Regeln für wiederholte Aufrufe, der Betriebssystemkernel sorgt für Isolation, und Prozesse erhalten bei ausgehenden HTTPS-Anfragen keine echten Zugangsdaten. Hinweise zur Konfiguration und Nutzung findest du unter [Ausführungsgrenzen](isolation.md), [Ausgehender Netzwerkzugriff pro Session](egress.md) und in der [Python-Client-Referenz](python-client.md).

## Device, Session und getrennte Steuer- und Datenframes in EIP 0.5

EIP unterscheidet zwischen einem **Device** und den unabhängigen **Sessions**, die darüber gemultiplext werden. Ein Device entspricht einem laufenden `a13n-envd`-Prozess und wird durch `device_id` und die bei Neustarts monoton steigende `generation` identifiziert. Eine Session wird durch `session_id` und `owner_epoch` identifiziert:

```mermaid
flowchart LR
    subgraph Client["a13n-envd-client (Python)"]
        Coord["RequestCoordinator<br/>Ein Reader, begrenzte Aufrufannahme"]
        Sess["EIPSession (eip_session + eip_owner_epoch)"]
    end

    subgraph Wire["Transport (stdio / HTTPS / Reverse-WebSocket)"]
        Control["ControlFrame: JSON-RPC 2.0"]
        Data["DataFrame: rohe Binärblöcke"]
    end

    subgraph Daemon["a13n-envd (Rust)"]
        Router["Device-Router und Session-Register"]
        Worker["Isolierter Session-Worker<br/>(Dateien, Shell, Desktop)"]
        Spool["Ausgabepuffer auf Datenträger"]
    end

    Sess --> Coord --> Control & Data --> Router
    Router --> Worker --> Spool

    class Coord,Sess,Router,Worker a13n
    class Control,Data ext
    class Spool store
```

1. **Multiplexing auf zwei Ebenen:** `ControlFrame`-Nachrichten transportieren größenbegrenzte JSON-RPC-2.0-Anfragen und -Antworten ohne Batch-Verarbeitung. Umfangreiche Lesezugriffe auf Dateien, Uploads und Desktop-Screenshots laufen über binäre `DataFrame`-Streams. So entfallen die 33 % Mehrvolumen durch Base64 und große Speicherallokationen für JSON auf dem Heap.
2. **Absicherung per Generation und Epoche:** `session.open` prüft `expected_device_id` und `expected_generation`, damit ein neu gestarteter Daemon Verbindungsversuche mit veraltetem Zustand ablehnt. Beim erneuten Verbinden über `session.attach` steigt `owner_epoch`. Dadurch werden verspätete Pakete einer abgelösten Client-Verbindung sofort ausgeschlossen.

## Operationsregister und die drei Replay-Klassen

Jede Session-Operation enthält `EIPCallContext(operation_id, timeout_ms)`. Envd bildet einen Hash über `(protocol, method, canonical_params)`. Nach einer erneuten Verbindung können Aufrufer so den Zustand laufender oder bereits abgeschlossener Änderungen eindeutig abgleichen. Für wiederholte Aufrufe gelten drei verschiedene Regeln:

| Replay-Klasse       | Beispielmethoden                                                                                                                   | Verhalten des Daemons bei doppelter `operation_id`                                                                                                                                                                                                                    |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ledger_external`   | `initialize`, `device.*`, `session.open`, `session.attach`, `session.close`, `egress.update`                                       | Außerhalb des Session-Registers über `generation`, `owner_epoch` oder einen Compare-and-Swap (CAS) mit `expected_revision` abgesichert.                                                                                                                               |
| `active_only`       | `file.read_text`, `file.list`, `file.search`, `process.wait`, `output.read`, `computer.observe`, `computer.a11y_*`                 | Erkennt Duplikate laufender Aufrufe (`operation_in_progress`) und berücksichtigt `operation.cancel`. Abgeschlossene Antwortseiten werden nicht gespeichert.                                                                                                           |
| `terminal_evidence` | `file.write_text`, `file.patch_text`, `shell.exec`, `process.start`, `process.kill`, `computer.click`, `computer.{ax,uia,atspi}_*` | Registriert die Operation vor der Weiterleitung und speichert den abschließenden Ergebnis- oder Fehlerbeleg. Bei gleichem Hash liefert der Daemon den gespeicherten Beleg erneut; bei abweichendem Hash liefert er `conflict`, ohne die Operation erneut auszuführen. |

Für `stdout` und `stderr` verwaltet der Daemon begrenzte Puffer auf dem Datenträger, unabhängig von einzelnen Netzwerk-Sockets. `EIPOutputReader` liest die Bytes mit `output.read` seitenweise und prüft lückenlose Offsets, monoton wachsende Bytezähler und unveränderliche Vorschaupräfixe. Bei beschädigten Ausführungsnachweisen sperrt er die Session mit `EIPProtocolError`.

## Plattformübergreifende Betriebssystem-Sandboxes und MicroVM-Isolation

Jedes `session.open` richtet innerhalb der beim Daemon-Start festgelegten Berechtigungsgrenzen eine unveränderliche `ExecutionBoundary` ein. Der Daemon meldet sie mit einem deterministischen SHA-256-`policy_digest`:

| Backend (`boundary.backend`) | Betriebssystem / Modus        | Durchsetzung und Schutz vor Berechtigungsausweitung                                                                                                                                                                                       |
| ---------------------------- | ----------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `linux_bubblewrap`           | Linux `sandbox: restricted`   | Mount-, PID- und IPC-Namespaces stellen nur die kanonischen `grants` und eine minimale schreibgeschützte `/usr`-Laufzeitumgebung bereit. Der Worker legt Linux-Capabilities ab und setzt `no_new_privs` (`privilege_gain_blocked: true`). |
| `linux_managed`              | Linux `egress: controlled`    | Klont den Worker aus einem vorab maskierten Systembaum in private Mount-, PID-, IPC- und Netzwerk-Namespaces. Die Beschränkungen durch `seccomp` und Linux-Capabilities gelten auch bei nativem `sudo` weiter.                            |
| `macos_seatbelt`             | macOS `sandbox: restricted`   | Setzt kanonische Pfadregeln über `sandbox-exec` durch (`privilege_gain_blocked: false`; übergeordnete Pfade der Freigaben müssen stabil bleiben).                                                                                         |
| `windows_mxc`                | Windows `sandbox: restricted` | Native Process Security Environments von Microsoft eXecution Container (MXC) sowie ein Job-Objekt mit Kill-on-close, das die Handles der Freigaben stabil hält.                                                                           |
| `boxlite` / `microsandbox`   | Linux `isolation: {mode: vm}` | Startet pro Session eine dedizierte Linux-MicroVM (Root im Gast: `0:0`). Sie kommuniziert über Loopback-RPC mit dem Host-Daemon und nutzt dafür ein einmaliges Token.                                                                     |

Wenn Befehle unter Linux von Root zu einer Nicht-Root-UID wechseln, behält der Envd-Supervisor genau die nötigen Berechtigungen, um die gesamte POSIX-Prozessgruppe zu beenden und die beendeten Prozesse abzuräumen, auch wenn Nachfahren `sudo` aufgerufen haben. Unter Windows wartet das Schließen der Session, bis das Kill-on-close-Job-Objekt keine Prozesse mehr enthält, und löscht erst danach den Worker-Zustand.

## Kontrollierter ausgehender Netzwerkzugriff über einen separaten Broker

Wenn `egress_mode: "controlled"` unter Linux aktiviert ist (ab 6.1.2 mit `unshare`, `ip`, `nft`, `seccomp` und `pidfds`), verbleiben die echten API-Zugangsdaten ausschließlich im privilegierten Broker außerhalb des Workers:

```mermaid
sequenceDiagram
    participant Host as Vertrauenswürdiger Aufrufer
    participant Broker as Envd-Root-Broker (Zugangsdaten im Speicher und CA)
    participant Worker as Session-Worker (privater Netzwerk-Namespace, maskiertes Dateisystem)
    participant Upstream as Zugelassener HTTPS-Host (443)

    Host->>Broker: session.open (GH_TOKEN="<real-secret>", inject_hosts=["api.github.com"])
    Broker->>Broker: .a13n/config/broker-Pfade maskieren, Sentinel a13n_7d4e9c2a_GH_TOKEN erzeugen
    Broker->>Worker: Worker mit GH_TOKEN=a13n_7d4e9c2a_GH_TOKEN und CA-Bundle der Session starten
    Worker->>Broker: curl https://api.github.com (Kernel/nftables leiten transparent weiter)
    Broker->>Broker: Private, Loopback- und Metadaten-IP-Adressen aus DNS ablehnen, Allowlist und inject_hosts prüfen
    Broker->>Upstream: TLS-Anfrage auf Port 443 mit echtem Wert im Authorization-Header
    Upstream-->>Broker: HTTP/1.1-Antwortheader und Blöcke des Antwortinhalts
    Broker->>Broker: Exakte Bytefolgen geheimer Werte über Blockgrenzen hinweg schwärzen
    Broker-->>Worker: Bereinigter Antwortstrom
```

1. **Maskierung vor dem Klonen und unveränderliche Laufzeit:** Bevor Envd eine Session annimmt, erstellt es in einem privaten Mount einen Snapshot der Broker-Binärdateien und des CA-Materials. Anschließend maskiert Envd die Daemon-Konfiguration, Transport-Token und `.a13n`-Verzeichnisse im Vorlagenbaum. So können selbst Root-Workloads mit `sandbox: disabled` diese Daten nicht durch Umbenennen übergeordneter Verzeichnisse freilegen. `seccomp` blockiert Socket-Umgehungen über `raw`, `packet`, `VSOCK` und `io_uring`.
2. **Ersetzung nur in HTTPS-Headern und Schwärzung im Antwortstrom:** Der Kernel leitet den IPv4-Verkehr des Workers ohne `HTTP_PROXY`-Variablen an den Broker. Die DNS-Auflösung verwirft private IP-Adressen, Loopback-, Link-Local- sowie Cloud-Metadatenadressen und bindet die Verbindung an die geprüfte öffentliche IP-Adresse. Nur bei HTTPS-Anfragen auf Port `443` an Ziele aus `inject_hosts` ersetzt der Broker Sentinels in den **Headerwerten**. Port `80` lehnt Header mit Sentinels direkt ab. Der Broker durchsucht Antwortheader, Antwortinhalt und Trailer auch über Blockgrenzen hinweg und schwärzt exakte Vorkommen der geheimen Werte.
3. **CAS-Rotation ohne Ausfallzeit (`egress.update`):** Bei der Rotation eines geheimen Werts mit `expected_revision` aktualisiert der Broker seine Zuordnung im Arbeitsspeicher und behält **dieselbe Sentinel-Zeichenfolge** bei. Laufende Prozesse der Session authentifizieren sich so bereits beim nächsten HTTPS-Aufruf mit dem neuen Token. Beim Entfernen eines geheimen Werts zieht der Broker den Sentinel zurück und lehnt künftige Header ab, die ihn enthalten.
