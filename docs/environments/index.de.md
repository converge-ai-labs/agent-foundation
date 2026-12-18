---
title: Ausführungsumgebungen
sidebarTitle: Überblick
description: Einheitliche Ausführungsumgebungen und Sandboxes für KI-Agenten. Dateien lesen, Shell-Befehle ausführen und Desktop-Oberflächen automatisieren – lokal, in Containern und in Cloud-Sandboxes.
---

**Ausführungsumgebungen** bieten eine portable Schnittstelle für Dateisysteme, Betriebssystemprozesse und die Steuerung grafischer Desktop-Oberflächen. Deine Anwendung oder dein Agent nutzt dieselbe API, egal ob im lokalen Verzeichnis, im Docker-Container oder in einer Cloud-MicroVM.

Die Schnittstelle ist Teil von `a13n-harness` und lässt sich auch eigenständig als Python-Bibliothek ohne LLM nutzen.

## Hier starten

Im [Schnellstart für Ausführungsumgebungen](getting-started.md) öffnest du einen Workspace, schreibst und liest eine Datei und gibst die Ressourcen sauber frei. Wähle danach die passende Anleitung:

| Aufgabe                                                                 | Anleitung                                                                    |
| ----------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| **Ausführungsziel auswählen**                                           | [Backend auswählen](#choose-a-backend) (lokal, Docker, E2B, Cloud-Sandboxes) |
| **Zugangsdaten und Laufzeitoptionen festlegen**                         | [Provider-Konfiguration](configuration.md)                                   |
| **Befehle ausführen und Ausgabeströme prüfen**                          | [Befehle und Prozesse](commands.md)                                          |
| **Dateien prüfen, suchen und begrenzt lesen**                           | [Operationen](operations.md)                                                 |
| **Lebenszyklus von Zielen verwalten und Verbindungen wiederherstellen** | [Lebenszyklus und Zustand](lifecycle.md)                                     |
| **Vorhandenen Daemon über EIP anbinden**                                | [Remote Envd](remote-envd.md)                                                |
| **Agenten Tools für die Ausführungsumgebung bereitstellen**             | [Harness-Integration](../a13n-harness/environments.md)                       |

## Backend auswählen

Es gibt zwei Ausführungswege:

- **Native Ausführung:** Nutzt die nativen Datei- und Shell-APIs des Backends (`direct_local`, `docker`, `e2b`, `vercel`, `sprites`, `boxd`, `kosa8`).
- **Ausführung über Envd:** Verbindet sich über das Environment Interaction Protocol (EIP) mit `a13n-envd`. Damit stehen Betriebssystem-Sandboxes, kontrollierter ausgehender Netzwerkzugriff, Computer Use (Desktop-Steuerung) und Live-Telemetrie zur Verfügung.

| Provider         | Ausführungstyp | Funktionsweise                                                                       |
| ---------------- | -------------- | ------------------------------------------------------------------------------------ |
| `direct_local`   | Nativ          | Greift mit der Identität des Host-Prozesses auf einen vorhandenen lokalen Pfad zu    |
| `local_envd`     | Envd           | Verbindet sich über stdio mit einem nativen `a13n-envd`-Daemon, den der Host startet |
| `docker`         | Nativ / Envd   | Führt Operationen in einem verwalteten Docker-Container aus                          |
| `e2b`            | Nativ / Envd   | Führt Operationen in einer isolierten E2B-Cloud-Sandbox aus                          |
| `daytona`        | Envd           | Führt Operationen in einer Daytona-Cloud-Sandbox aus                                 |
| `modal`          | Envd           | Führt Operationen in einer serverlosen Modal-Sandbox aus                             |
| `vercel`         | Nativ / Envd   | Führt Operationen in einer Vercel Sandbox aus                                        |
| `sprites`        | Nativ / Envd   | Führt Operationen in einem Fly.io Sprite aus                                         |
| `boxd`           | Nativ          | Führt Operationen in einer isolierten boxd-VM aus                                    |
| `kosa8`          | Nativ          | Führt Operationen in einer kosa8-MicroVM-Sandbox aus                                 |
| `http_envd`      | Envd           | Verbindet sich über HTTP(S) mit einem vorhandenen Remote-Envd-Daemon                 |
| `websocket_envd` | Envd           | Verbindet sich über einen Reverse-WebSocket-Tunnel mit einem Envd-Daemon             |

## Verwaltung, Verbindung und Ausführung

```mermaid
flowchart TB
    Host["Host: Ziel vorbereiten (lokaler Pfad / Container / Cloud-VM)"] --> Connector["EnvironmentConnector erstellen"]
    Connector --> Exec["Ausführung mit connector.open() öffnen"]
    Exec --> Ops["Datei-, Shell- und Desktop-Operationen ausführen"]
    Ops --> Close["Ausführung schließen"]
    Close --> Target["Ziel bleibt zur Wiederverwendung erhalten"]

    class Host app
    class Connector,Exec,Ops,Close a13n
    class Target store
```

1. **Ziel vorbereiten:** Der Host erstellt ein Verzeichnis, einen Container oder eine Cloud-Sandbox oder wählt ein registriertes Device aus.
2. **Konnektor erstellen:** Ein `EnvironmentConnector` beschreibt ein festes Ziel, ohne Netzwerk-I/O auszuführen.
3. **Ausführung öffnen:** `await connector.open()` liefert ein aktives `EnvironmentExecution`-Handle. Beim Schließen werden die Ressourcen der Ausführung freigegeben; das Ziel bleibt erhalten.

## Mit Harness nutzen

Stelle eine `EnvironmentSource` bereit, deren `ensure_ready()` einen `EnvironmentConnector` zurückgibt (siehe [Quelle bereitstellen](../a13n-harness/environments.md#supply-a-source)). Schränke bei Bedarf die Pfade mit `EnvironmentMount` ein und binde `DynamicEnvironmentCapability` über `HarnessBuilder` ein:

```python
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=model,
    capabilities=(
        DynamicEnvironmentCapability(
            DynamicEnvironmentConfiguration(files_enabled=True, shell_enabled=True)
        ),
    ),
)
# Beim Aufruf von await executable.run("...", environment=source) die Quelle übergeben.
```

## Local Envd nutzen

Erstelle eine vom Host verwaltete `LocalEnvdProviderRuntime`, wenn lokale Workloads native Betriebssystemisolation, kontrollierten ausgehenden Netzwerkzugriff oder Computer Use benötigen (siehe [Provider und Laufzeit](providers.md#local-envd-runtime)):

```python
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)

runtime = LocalEnvdProviderRuntime(
    executable=resolve_a13n_envd_executable(),
    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(),
)
```

## Ziele wiederverwenden und Zustand verwalten

Speichere den vom Provider zurückgegebenen `EnvironmentState` nach dem Erstellen oder Starten des Ziels und nutze dabei die Nebenläufigkeitskontrolle deines Hosts. Erstelle in späteren Runs die Konnektoren aus dem gespeicherten Zustand neu. Stoppe oder lösche das Ziel am Ende der Sitzung ausdrücklich. [Ausführungsumgebungen in Service](../a13n-service/environments.md) beschreibt verwaltete Vorlagen und die Orchestrierung des Lebenszyklus.
