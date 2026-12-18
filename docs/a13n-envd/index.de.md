---
title: Envd
sidebarTitle: Überblick
description: Nativer Ausführungsdaemon in Rust, der das Environment Interaction Protocol (EIP) implementiert und Betriebssystem-Sandboxes, Filterung ausgehender Verbindungen, Computer Use und Telemetrie bietet.
---

Envd führt Dateioperationen und Befehle auf einem lokalen Rechner, einem entfernten Rechner oder in einer Sandbox aus. Der Daemon kann außerdem Richtlinien für Betriebssystem-Sandboxes und ausgehenden Netzwerkzugriff durchsetzen, einen gemeinsam genutzten Desktop steuern und Metriken des Devices erfassen. Clients nutzen das **Environment Interaction Protocol (EIP)** über stdio, HTTP(S) oder eine ausgehend aufgebaute Reverse-WebSocket-Verbindung.

Für einen Agenten stellst du die Verbindung über [Harness-Provider für Ausführungsumgebungen](../environments/index.md) her. Wenn deine Anwendung EIP direkt aufruft, nutze den [Python-Client](python-client.md). Der Host legt Berechtigungen und Bereitstellungsgrenzen fest; Envd setzt die gewählte Ausführungsrichtlinie durch. Provider für Ausführungsumgebungen verwalten die Ressourcen der Anbieter und bereiten die Verbindung vor.

## Den passenden Einstieg wählen

| Vorhaben                                                          | Einstieg                                                                                   |
| ----------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Harness UI nutzen                                                 | [Ausführungsberechtigungen in Harness UI](../a13n-harness-ui/environments-and-projects.md) |
| Eine lokale EIP-Ausführungsumgebung ohne Modell ausprobieren      | [Beispiel mit Local Envd](#try-local-envd)                                                 |
| Eine passende native Binärdatei installieren                      | [Installation](installation.md)                                                            |
| Einen Entwicklungscontainer für Agenten ausführen                 | [Sandbox-Image](sandbox.md)                                                                |
| Einen eigenen Daemon oder EIP-Transport betreiben                 | [Konfiguration und Transporte](configuration.md)                                           |
| Einen gemeinsam genutzten Desktop ansehen und steuern             | [Computer Use (Desktop-Steuerung)](computer-use.md)                                        |
| Netzwerkziele von Befehlen einschränken und Zugangsdaten einfügen | [Ausgehender Netzwerkzugriff pro Session](egress.md)                                       |
| Zugriffsprobleme oder fehlende Methoden untersuchen               | [Ausführungsgrenzen und Fehlerbehebung](isolation.md)                                      |
| Eine Verbindung über einen Provider herstellen                    | [Remote Envd](../environments/remote-envd.md)                                              |
| Einen EIP-Client oder Provider implementieren                     | [Python-EIP-Client](python-client.md)                                                      |
| Sessions, gespeicherte Ausgaben und unklare Ergebnisse handhaben  | [Sessions und Ausgabe](operations.md)                                                      |

Wie du Ressourcenmesswerte eines Devices erfasst, ihre Aktualität prüfst und sie per Prometheus oder OTLP exportierst, steht unter [Monitoring und Metriken](monitoring.md).

## Funktionen

Anhand der von der Session gemeldeten Methoden erkennst du, welche Operationen auf ihrer Plattform und mit der wirksamen Konfiguration verfügbar sind:

- Dateien lesen, schreiben, durchsuchen und übertragen.
- Befehle ausführen, Eingaben senden, Ausgaben erfassen und Prozesse stoppen.
- Ports prüfen und warten, bis sie geöffnet sind.
- Einen freigegebenen [gemeinsam genutzten Desktop](computer-use.md) beobachten und steuern.
- Ergebnisse und Fehler von Operationen prüfen oder laufende Arbeit abbrechen.

```mermaid
flowchart TB
    Host["Host oder Provider der Ausführungsumgebung"] --> Client["EIP-Client"]
    Client --> Carrier["stdio / HTTP / Reverse-WebSocket"]
    Carrier --> Daemon["Eine Device-Generation"]
    Daemon --> SessionA["Session A: festes Arbeitsverzeichnis"]
    Daemon --> SessionB["Session B: festes Arbeitsverzeichnis"]
    SessionA --> Files["Dateisystem des Devices"]
    SessionB --> Files

    class Host app
    class Client,Daemon a13n
    class Files store
```

Ein Daemon stellt ein Device mit mehreren Sessions bereit. Jede Session hat ein festes Arbeitsverzeichnis und verwaltet ihre eigenen Operationen, Prozesse, Ausgaben, Übertragungen und Ausführungsnachweise. Die Sessions teilen sich das Dateisystem des Devices. Das Arbeitsverzeichnis dient als Standardpfad und schränkt den Dateizugriff nicht ein. Führe Workloads, die einander nicht vertrauen, in getrennten, vom Host durchgesetzten Isolationsgrenzen aus.

## Local Envd ausprobieren

Mit dem [Provider-Beispiel aus dem Repository](../environments/examples.md#local-envd) schreibst und liest du eine Datei über ein privates Envd-Device. Du brauchst Rust und `uv` mit Python 3.13. Das Beispiel kommt ohne Modell und Cloud-Konto aus.

1. Baue Envd im Stammverzeichnis desselben Checkouts, aus dem auch der Python-Client stammt.
2. Wechsle in das Beispielprojekt und installiere die im Lockfile fixierten Abhängigkeiten.
3. Führe das Local-Envd-Beispiel mit der soeben gebauten Binärdatei aus.

```bash
cargo build --locked --package a13n-envd
cd examples/environment-provider
uv sync --locked
uv run environment-provider-example local_envd \
  --executable ../../target/debug/a13n-envd
```

Das Beispiel startet einen privaten Daemon über stdio und öffnet eine Session. Es schreibt und liest `provider-example.txt` und meldet dann, ob der Workspace nach dem Schließen der Ausführung noch vorhanden ist. `LocalEnvdProviderRuntime` beendet den Daemon am Ende des Beispiels.

Für denselben Ablauf mit einem Agenten gibst du von einer `EnvironmentSource` einen Local-Envd-Konnektor zurück und aktivierst `DynamicEnvironmentCapability`. Die Schritte dazu findest du unter [Harness-Integration](../a13n-harness/environments.md). Identität, Sandbox-Freigaben, ausgehenden Netzwerkzugriff, Stammverzeichnisse für ausführbare Dateien, Shell-Profile und Grenzwerte konfigurierst du über `LocalEnvdLaunchConfiguration` der Runtime. Siehe [Ausführungsgrenzen](isolation.md) und [Zugangsdatenreferenzen für Sessions](../environments/remote-envd.md#session-egress-and-credential-references).

## Lebenszyklus und Zuständigkeit

Ein Host kann eine `LocalEnvdProviderRuntime` für mehrere Ausführungen wiederverwenden. Jede Ausführung öffnet eine eigene Session und prüft ihr Arbeitsverzeichnis, die benötigten Methoden und ihre Einsatzbereitschaft. Bei der reinen Ermittlung verfügbarer Funktionen wird noch keine Session geöffnet. Wird eine Ausführung geschlossen oder abgebrochen, bleibt ein funktionsfähiges gemeinsam genutztes Device für die anderen Ausführungen verfügbar. Der Eigentümer der Runtime schließt das Device. Siehe [Lebenszyklus des Daemons](configuration.md#lifecycle-and-ownership).

## Referenzthemen

| Thema                                                                                                  | Anleitung                                                                                                |
| ------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| <span id="build-the-matching-binary"></span>Passende Binärdatei bauen                                  | [Passende Binärdatei bauen](installation.md#build-the-matching-binary)                                   |
| <span id="install-a-published-binary"></span>Veröffentlichte Binärdatei installieren                   | [Veröffentlichte Binärdatei installieren](installation.md#install-a-published-binary)                    |
| <span id="isolation-behavior"></span>Isolationsverhalten                                               | [Isolationsverhalten](isolation.md#isolation-behavior)                                                   |
| <span id="minimal-standalone-configuration"></span>Minimalkonfiguration für den eigenständigen Betrieb | [Minimalkonfiguration für den eigenständigen Betrieb](configuration.md#minimal-standalone-configuration) |
| <span id="enable-commands"></span>Befehle aktivieren                                                   | [Befehle aktivieren](configuration.md#enable-commands)                                                   |
| <span id="carrier-profiles"></span>Transportprofile                                                    | [Transportprofile](configuration.md#carrier-profiles)                                                    |
| <span id="validate-from-this-repository"></span>Mit diesem Repository prüfen                           | [Mit diesem Repository prüfen](isolation.md#validate-from-this-repository)                               |
| <span id="troubleshooting"></span>Fehlerbehebung                                                       | [Fehlerbehebung](isolation.md#troubleshooting)                                                           |
| <span id="references"></span>Referenzen                                                                | [Referenzen](isolation.md#references)                                                                    |
