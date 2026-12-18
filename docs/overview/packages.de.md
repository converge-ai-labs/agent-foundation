---
title: Paketkatalog
description: PyPI-Distributionsnamen, Python-Importpfade, native Daemons, SDKs für mehrere Sprachen, lauffähige Beispiele und Release-Gruppen.
---

Hier findest du installierbare Pakete, deren Quellverzeichnisse und lauffähige Beispielanwendungen aus dem Agent-Foundation-Ökosystem. Wenn du wissen möchtest, welches Produkt zu deiner Architektur passt, beginne mit [Den passenden Einstieg finden](choose-your-path.md).

## Python-Pakete

Installiere Python-Distributionen unter ihrem PyPI-Namen mit Bindestrichen (etwa `a13n-harness`). Verwende beim Import den Modulnamen mit Unterstrichen (etwa `a13n_harness`).

| Distribution           | Pfad im Repository              | Zweck und Dokumentation                                                                                                                                                             |
| ---------------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n-harness`         | `packages/a13n-harness`         | [Einbettbares Python-SDK für Agenten](../a13n-harness/index.md): Agenten zusammenstellen, Tools und Fähigkeiten anbinden, Zustand speichern und Ausführungsumgebungen bereitstellen |
| `a13n-stream-protocol` | `packages/a13n-stream-protocol` | [Übersetzung in AG-UI-Streams](../a13n-stream-protocol/index.md): Harness-Beobachtungen in typisierte Ereignisse umwandeln und per Checkpoint wiedergeben                           |
| `a13n-harness-ui`      | `packages/a13n-harness-ui`      | [Interaktive Oberfläche im Terminal und Browser](../a13n-harness-ui/index.md), auch als [einbettbare Python-App](../a13n-harness-ui/embedding.md) verfügbar                         |
| `a13n-envd-client`     | `packages/a13n-envd-client`     | [EIP-Client für Python](../a13n-envd/python-client.md) zur Kommunikation mit Envd-Sessions über HTTP, WebSocket oder stdio                                                          |
| `a13n-service`         | `packages/a13n-service`         | [Selbst gehostete, mandantenfähige Agentenplattform](../a13n-service/index.md) mit Console, RBAC, Memory Spaces, Zeitplänen und ausfallsicherer Ausführung durch Worker             |
| `a13n-logging`         | `packages/a13n-logging`         | [Einrichtung für strukturiertes Logging](../a13n-logging/index.md) in Bibliotheken und ausführbaren Programmen                                                                      |

Die portable Schicht für [Ausführungsumgebungen](../environments/index.md) ist in `a13n-harness` enthalten. Sie funktioniert sowohl in Agenten-Hosts als auch in eigenständigen Python-Skripten.

## Nativer Daemon (Envd)

**Envd** (`crates/a13n-envd`) ist ein in Rust geschriebener Ausführungsdaemon. Über EIP stellt er Dateioperationen, Shell-Befehle, Hintergrundprozesse, vorgehaltene Ausgabestreams, Desktop-Steuerung und Gerätetelemetrie bereit.

- Für eigenständige oder entfernte Hosts: [Installiere den Daemon](../a13n-envd/installation.md), [konfiguriere Sandboxing und ausgehenden Netzwerkzugriff](../a13n-envd/configuration.md) und verbinde dich mit dem [Python-Client](../a13n-envd/python-client.md).
- Für Harness und Harness UI: Wähle den Provider `local_envd` für Betriebssystem-Sandboxing auf dem lokalen Host. Harness UI kann die Binärdatei `a13n-envd` in der passenden Version automatisch beziehen.

## Service-SDKs und Remote-CLI

Verbinde deine Anwendung über die offiziellen Clientbibliotheken für Python, TypeScript, Go oder Rust mit einer laufenden Service-Installation. Mit `a13n-service-cli`, veröffentlicht aus dem Rust-SDK-Repository, verwaltest du Workspaces im Terminal.

- Unter [SDKs und CLI](../a13n-service/sdks.md) findest du Anleitungen zur Installation und Schnellstarts in jeder Sprache.
- Die [Referenz zur HTTP-API von Service](../a13n-service/api-reference/index.md) enthält die vollständigen Endpunktschemata.

## Frontend-Anwendungen

| Pfad im Repository              | Zweck                                                                                                      |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `frontend/apps/a13n-console`    | Browseroberfläche von Service (**Console**) für Workspace-Verwaltung, Agent Composer und Run-Debugging     |
| `frontend/apps/a13n-harness-ui` | Browseroberfläche von Harness UI (**WebUI**) für Gespräche, Dateibäume, Git-Diffs und den Live-Sprachmodus |
| `frontend/packages/a13n-ui`     | Gemeinsame React-Komponentenbibliothek, Design-Tokens und Marken-Assets                                    |
| `frontend/apps/a13n-docs`       | Fumadocs-Dokumentationswebsite aus `docs/` und `proto/a13n-service/openapi.json`                           |
| `frontend/apps/a13n-site`       | Öffentliche Startseite und technischer Blog                                                                |

Die Python-Wheels und Quelldistributionen von `a13n-service` und `a13n-harness-ui` enthalten die fertigen Browserdateien für Console und WebUI. Für den Betrieb ist daher kein Node.js nötig. Zur Entwicklung am Frontend siehe [`frontend/README.md`](https://github.com/converge-ai-labs/agent-foundation/blob/main/frontend/README.md).

## Lauffähige Beispielprojekte

Unter [`examples/`](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/README.md) findest du vollständige, eigenständige Anwendungen:

| Beispielprojekt                                                                                                                              | Was das Beispiel zeigt                                                                                                 |
| -------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| [Agentenanwendung](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/agent-app/README.md)                              | Offline-Streaming über mehrere Gesprächsschritte, Speicherung des Zustands als JSON und Fortsetzen nach einem Neustart |
| [Provider für Ausführungsumgebungen](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/environment-provider/README.md) | Lebenszyklus der Ziele sowie Datei- und Befehlsoperationen für Direct Local, Local Envd und Docker                     |
| [Fähigkeiten und Plugins](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/plugins/README.md)                         | Eigene Fähigkeiten, Harness-Plugins, Provider-Plugins für Ausführungsumgebungen und Run-Erweiterungen                  |
| [Installiertes Provider-Plugin](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/provider-plugin/README.md)           | Einen eigenen Provider als Paket veröffentlichen und über Python-Entry-Points laden                                    |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/mcp-apps/README.md)                                        | Einen MCP-Server über stdio erstellen, der ein interaktives Widget im Browser anzeigt                                  |

Weitere Skripte für Cloud- und Container-Umgebungen findest du in den [lauffähigen Beispielen für Ausführungsumgebungen](../environments/examples.md).

## Release-Gruppen und Versionskompatibilität

Die Komponenten veröffentlichen ihre Releases in koordinierten Gruppen:

| Release-Gruppe                      | Versionsregeln                                                                                                                                            |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Harness und Stream Protocol**     | Erscheinen gemeinsam mit derselben Version. `a13n-stream-protocol` bindet sich an genau diese Version von `a13n-harness`.                                 |
| **Envd und `a13n-envd-client`**     | Rust-Binärdateien, Container-Images und Python-Client erscheinen gemeinsam mit derselben Version.                                                         |
| **Service, Harness UI und Logging** | Erscheinen unabhängig voneinander. Die Paketmetadaten legen geprüfte Versionen der Harness-Gruppe und kompatible Versionsgrenzen für Abhängigkeiten fest. |

Wenn du Code beitragen oder die Zuständigkeiten im Repository nachvollziehen möchtest, lies den [Leitfaden für Beiträge](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) und die [Spezifikation des Repository-Modells](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
