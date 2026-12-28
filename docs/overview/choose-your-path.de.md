---
title: Den passenden Einstieg finden
description: Vergleiche Service, Harness und Harness UI nach Ausführungsmodell, Speicherung und Zielgruppe und finde den passenden Einstieg.
---

**Harness** ist die Ausführungsengine von Agent Foundation. Du kannst sie als Python-SDK einbetten, über die interaktive Arbeitsoberfläche **Harness UI** nutzen oder mit **Service** eine selbst gehostete Teamplattform betreiben.

Konkrete Abläufe und die jeweils prüfbaren Ergebnisse findest du in den [a13n-Anwendungsfällen](https://a13n.dev/use-cases/) (Englisch).

Wähle den Einstieg nach dem, was du zuerst entwickeln oder ausführen möchtest:

| Dein Ziel                                                                            | Was du brauchst                                                            | Hier geht’s los                                                     |
| ------------------------------------------------------------------------------------ | -------------------------------------------------------------------------- | ------------------------------------------------------------------- |
| **Eine gemeinsame Agentenplattform für dein Team betreiben**                         | Docker Compose und einen API-Schlüssel für einen Modellanbieter            | [Schnellstart für Service](../a13n-service/get-started.md)          |
| **Agenten auf einer vorhandenen Teamplattform nutzen**                               | Console-URL, ein Konto und die Berechtigung `run` im Workspace             | [Console nutzen](../a13n-service/use-platform.md)                   |
| **Verwaltete Agenten aus deiner Anwendung aufrufen**                                 | Service-URL, einen Workspace-API-Schlüssel und einen gespeicherten Agenten | [Deine Anwendung verbinden](../a13n-service/connect-application.md) |
| **Einen selbst gehosteten Agenten-Workflow in der Cloud eines Kunden bereitstellen** | Zugriff auf die Infrastruktur des Kunden und freigegebene Modellkonten     | [Forward Deployed Engineering](../a13n-service/forward-deployed.md) |
| **Agentenausführung in deine Python-Anwendung einbetten**                            | Python 3.13+ und `uv`; der Einstieg nutzt ein Offline-Modell               | [Schnellstart für Harness](../a13n-harness/getting-started.md)      |
| **Interaktiv mit einem Agenten in deinem Repository arbeiten**                       | Harness UI und ein Modellabo oder einen API-Schlüssel                      | [Harness UI einrichten](../a13n-harness-ui/setup.md)                |

## Ausführungsmodelle im Vergleich

Alle drei Produkte führen Agenten mit Harness aus. Sie teilen die Verantwortung für Identitäten, Speicherung und Prozesslebenszyklus unterschiedlich auf:

```mermaid
flowchart TB
    Console["Console"] -->|"Konfigurieren, testen, prüfen"| Service["Service-Installation"]
    Client["Deine Anwendung"] -->|"SDK oder HTTP-API"| Service
    Process["Dein Python-Prozess"]
    Workbench["Harness UI: Terminal oder Browser"]
    Service -->|"Verwaltete Worker"| Harness["Harness führt Agenten aus"]
    Process -->|"SDK im selben Prozess"| Harness
    Workbench -->|"Lokale Arbeitsoberfläche"| Harness

    class Console,Client,Process,Workbench app
    class Service,Harness a13n
```

| Merkmal                    | Service                                                                          | Harness                                                                                     | Harness UI                                                                                                      |
| -------------------------- | -------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| **Zielgruppe**             | Plattform-Teams, Team-Admins und Anwendungsteams                                 | Python-Entwickler, die eigene Agenten-Backends bauen                                        | Einzelne Entwickler, eigene Projekte und kleine Teams mit gegenseitigem Vertrauen                               |
| **Wo Agenten laufen**      | Eigene Worker-Prozesse übernehmen Runs per Lease aus PostgreSQL                  | Direkt im Prozess deiner Python-Anwendung                                                   | Auf deinem Rechner oder in einer verbundenen Ausführungsumgebung                                                |
| **Zustand und Zugriff**    | Service verwaltet Organisationen, Workspaces, RBAC, Zugangsdaten und Checkpoints | Deine Anwendung übernimmt Authentifizierung, Autorisierung und Datenbankpersistenz          | Die gemeinsam genutzte, vertrauenswürdige Instanz verwendet eine lokale SQLite-Datenbank und YAML-Konfiguration |
| **Bei Verbindungsabbruch** | Worker führen angenommene Runs im Hintergrund weiter                             | Deine Anwendung steuert Abbruch und Hintergrundausführung                                   | Aktive Runs laufen auf dem WebUI-Server weiter, wenn sich ein Browser-Tab schließt                              |
| **Browseroberfläche**      | **Console** für mandantenfähige Workspace-Verwaltung und Debugging               | Dein eigenes Frontend (oder AG-UI über [Stream Protocol](../a13n-stream-protocol/index.md)) | **WebUI** für gemeinsame Gespräche, Dateien, Git-Änderungen und Terminals                                       |

Installiere ein **[Service-SDK](../a13n-service/sdks.md)** (Python, TypeScript, Go oder Rust), um aus deinem Produkt auf eine laufende Service-Installation zuzugreifen. Für die Agentenausführung direkt in deinem eigenen Python-Prozess installiere **`a13n-harness`**.

## Bausteine einzeln nutzen

Die grundlegenden Pakete von Agent Foundation kannst du auch einzeln in Python- und Rust-Systemen verwenden:

| Aufgabe                                                                                                                                             | Komponente und Anleitung                            |
| --------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| Dateien lesen, Shell-Befehle ausführen und Prozesse in lokalen Verzeichnissen, Docker und Cloud-Sandboxes verwalten                                 | [Ausführungsumgebungen](../environments/index.md)   |
| Betriebssystem-Sandboxing und Domainregeln für ausgehenden Netzwerkzugriff durchsetzen sowie Desktop-Steuerung und Gerätetelemetrie über EIP nutzen | [Envd](../a13n-envd/index.md)                       |
| Harness-Ausführungsereignisse in typisierte AG-UI-Streams mit Checkpoint-Replay übersetzen                                                          | [Stream Protocol](../a13n-stream-protocol/index.md) |
| Strukturiertes JSON- und Konsolen-Logging für Bibliotheken und ausführbare Programme einrichten                                                     | [Logging](../a13n-logging/index.md)                 |
| PyPI-Distributionsnamen, Python-Importpfade und lauffähige Beispielanwendungen nachschlagen                                                         | [Paketkatalog](packages.md)                         |
