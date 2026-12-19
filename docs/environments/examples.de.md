---
title: Beispiele für integrierte Provider
sidebarTitle: Integrierte Beispiele
description: Ausführbare Python-Skripte zeigen Direct Local, Local Envd mit Betriebssystem-Sandbox sowie Docker-Zielverwaltung und Datei- und Shell-Ausführung.
---

Führe [`examples/environment-provider`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) aus, um zu sehen, wer ein Ziel erstellt, wer eine Ausführung öffnet und was nach ihrem Schließen erhalten bleibt. Starte mit Direct Local, um offline eine Datei zu schreiben und wieder zu lesen. Die weiteren Beispiele ergänzen einen lokalen Daemon, einen verwalteten Docker-Container oder eine Remote-Verbindung. Sie nutzen Harness für Ausführung und Service für Docker-Verwaltung, ohne Agent und ohne Modellzugangsdaten. Cloud-Backends stehen unter [Cloud-Provider](cloud-providers.md#cloud-providers).

## Installation

Installiere aus einem Repository-Checkout mit Python 3.13 oder neuer und `uv` das eigenständige Beispielprojekt:

```bash
cd examples/environment-provider
uv sync --locked
```

Führe die folgenden Befehle aus diesem Verzeichnis aus, sofern nichts anderes angegeben ist. Das Projekt installiert `a13n-harness` für die Ausführung und `a13n-service` zum Erstellen und Löschen von Docker-Zielen. Übernimm beim Kopieren der vollständigen Anwendung beide Pakete; für die reine Ausführung genügt Harness.

## Direct Local

Wähle ein Workspace-Verzeichnis für das Beispiel. Bei Bedarf legt es das Verzeichnis an. Anschließend schreibt es `provider-example.txt` und ersetzt eine gegebenenfalls vorhandene Datei mit diesem Namen:

```bash
uv run environment-provider-example direct_local --workspace /absolute/path/to/workspace
```

Die Ausgabe sollte `read: hello from direct_local`, `state: none` und `workspace preserved: True` enthalten. Prüfe nach Ende des Befehls `provider-example.txt` in deinem Workspace.

Das Programm erstellt einen Connector, öffnet eine Ausführung, schreibt und liest `/provider-example.txt` und schließt die Ausführung. Datei und Verzeichnis bleiben beim Host. Direct Local läuft unter dem Host-Konto ohne Isolation durch das Betriebssystem.

## Local Envd

Installiere oder baue die native Binärdatei wie unter [Envd betreiben](../a13n-envd/index.md) beschrieben. Übergib anschließend ihren absoluten Pfad:

```bash
uv run environment-provider-example local_envd --executable /absolute/path/to/a13n-envd
```

Die Ausgabe sollte `read: hello from local_envd` enthalten, und der Workspace bleibt erhalten. Wähle das Verzeichnis mit `--workspace /absolute/path/to/workspace`. Standard ist `.environment-provider-example/local-envd-workspace` unter dem aktuellen Verzeichnis. Ohne `--executable` prüft die Auflösung zuerst `A13N_ENVD_EXECUTABLE` und dann `PATH`.

Das Beispiel zeigt zwei ineinanderliegende Lebenszyklen: `LocalEnvdProviderRuntime` verwaltet das lokale Device, während jeder geöffnete Connector eine unabhängige Session mit festem Arbeitsverzeichnis verwaltet. Beim Schließen gibt die Ausführung ihre Session frei. Danach schließt das Beispiel die Host-Laufzeit. Der Workspace bleibt erhalten.

## Docker

Starte einen Docker-Daemon, den dein Konto erreichen kann. Baue aus dem Repository-Stammverzeichnis das Standard-Image des Beispiels und führe den Docker-Pfad aus:

```bash
make image-sandbox
cd examples/environment-provider
uv run environment-provider-example docker
```

Das Image heißt `a13n-sandbox:local`. Mit `--image IMAGE` wählst du ein anderes kompatibles Image. Die Werte `first read` und `re-entry read` sollten übereinstimmen, gefolgt von `target destroyed: True`.

Verfolge den Lebenszyklus im Beispiel:

1. Erstelle über den Verwaltungsprovider einen Container und speichere den zurückgegebenen Zustand.
2. Erstelle aus diesem Zustand einen Connector. Öffne eine Ausführung zum Schreiben der Datei und eine weitere zum Lesen.
3. Schließe jede Ausführung und lass den Container bestehen.
4. Rufe ausdrücklich `destroy()` des Verwaltungsproviders auf, um das Ziel zu entfernen.

Veröffentliche in einem Produktions-Host den Verwaltungszustand vor dem Öffnen der Ausführung. Wenn die Zuteilung scheitert oder abgebrochen wird, hole die beobachtete Referenz mit `observed_environment_state(error, fallback)` und veröffentliche sie. Die Ausführung schreibt keinen Verwaltungszustand zurück, startet keine gestoppten Ziele und ersetzt keine fehlenden Ziele. Der Veröffentlichungsablauf im Host steht unter [Lebenszyklus](lifecycle.md).

## Mit Harness verwenden

Sobald dein Host einen Connector vorbereitet und ein Harness-Executable gebaut hat, kapsle den Connector in die `PreparedSource`-Implementierung aus der [Harness-Anleitung zu Ausführungsumgebungen](../a13n-harness/environments.md#supply-a-source). Die folgende Integration setzt diese Objekte voraus:

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Harness öffnet und schließt für jeden tatsächlich verwendeten Mount eine neue Ausführung. Mit `DynamicEnvironmentCapability` erhält das Modell Tools für die Ausführungsumgebung. Einen vollständigen Offline-Agent-Workflow zeigt die [Beispielanwendung](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app).

## Envd über HTTP und WebSocket

Stelle eine native Binärdatei bereit und führe eine der Transport-Demos im Beispielverzeichnis aus. Passe den Pfad an, falls deine Binärdatei woanders liegt:

```bash
uv run environment-provider-example remote_envd_demo \
  --transport http --executable ../../target/debug/a13n-envd
uv run environment-provider-example remote_envd_demo \
  --transport websocket --executable ../../target/debug/a13n-envd
```

Jede Demo startet einen eigenen temporären Daemon, schreibt und liest über getrennte Sessions desselben Connectors und meldet `independent Sessions: True`. Beim Schließen der Ausführung bleibt der Daemon bestehen. Danach stoppt der Betreiberteil der Demo ihn und entfernt den temporären Workspace.

Unter [Remote Envd](remote-envd.md) findest du die Anbindung eines vorhandenen Daemons und die Implementierung eines eigenen Host-WebSocket-Handlers.

## Prüfen

Prüfe den Offline-Pfad mit dem Direct-Local-Befehl oben. Die Envd- und Docker-Beispiele benötigen ihre jeweilige Laufzeit. Wenn du die eigenständigen Beispielprojekte änderst, führe im Repository-Stammverzeichnis `make examples-check-all` für Linting, Typprüfung, Tests und Builds aus.
