---
title: Installation und Updates
description: Installiere Harness UI mit uv tool install für das Terminal und den Browser, prüfe die Installation und aktualisiere sie bei Bedarf.
---

Für den Alltag reicht das veröffentlichte Paket. Es enthält die Terminaloberfläche und die vorgefertigten Browser-Assets der WebUI. Installiere zuerst [uv](https://docs.astral.sh/uv/getting-started/installation/).

## Harness UI installieren

1. Installiere Harness UI in einer eigenen Tool-Umgebung:

   ```console
   uv tool install a13n-harness-ui
   ```

2. Prüfe, ob deine Shell den Befehl findet:

   ```console
   a13n-harness-ui --help
   ```

   Der Befehl zeigt seine Verwendung und die verfügbaren Unterbefehle an. Findet die Shell den Befehl nicht, führe `uv tool update-shell` aus, starte die Shell neu und versuche es erneut.

3. Wechsle in das Verzeichnis, in dem der Agent arbeiten soll, und starte Harness UI:

   ```console
   cd your-repository
   a13n-harness-ui
   ```

   Ersetze `your-repository` durch dein Verzeichnis. Folge beim ersten Start der Anleitung [Deinen ersten Agenten einrichten](setup.md). Mit der Testnachricht am Ende prüfst du die Modellverbindung unabhängig von den Datei- und Shell-Tools.

## WebUI

Mit diesem Befehl nutzt du dieselbe Installation im Browser:

```console
a13n-harness-ui webui
```

Öffne den ausgegebenen Anmeldelink und lass den Server im Vordergrund laufen. Die WebUI führt dich durch die Einrichtung. Die Freigabe nativer Dateien und Terminals des Hosts ist standardmäßig aktiv. Starte mit `a13n-harness-ui webui --no-share-computer`, um sie abzuschalten. Lies [WebUI](webui.md), bevor du anderen Zugriff gewährst.

### Voraussetzungen für Browser Use

Der optionale Host-Browser läuft auf dem Linux- oder macOS-Host der WebUI, getrennt vom Browser, in dem du die WebUI geöffnet hast. Er benötigt passende Browsersoftware und je nach Plattform Berechtigungen für Display oder Desktop. Unter [Host-Browser einrichten](host-browser.md#first-time-setup) findest du die Voraussetzungen, die Installation und einen ersten Navigationsschritt. `--no-share-computer` deaktiviert sowohl den Host-Browser als auch die native Datei- und Terminalfreigabe.

## Aktualisieren

Aktualisiere alle Installationen mit demselben Datenverzeichnis gemeinsam:

1. Beende ihre TUI- und WebUI-Prozesse.

2. Bei einer Installation über `uv tool` führst du folgenden Befehl aus:

   ```console
   a13n-harness-ui update
   ```

   Dazu muss `uv` in `PATH` liegen. Eine weitere Bestätigung ist nicht nötig. Unter Windows öffnet der Befehl ein Update-Fenster und beendet sich, damit seine Programmdatei ersetzt werden kann. Warte in diesem Fenster auf die Erfolgsmeldung und schließe es mit Enter. Unter macOS und Linux wartest du, bis der Befehl fertig ist.

   Liegt das Tool-Verzeichnis von uv unter Linux auf ZFS, nutzt der Befehl standardmäßig `UV_LINK_MODE=copy`, um Fehler beim Klonen von Dateien zu vermeiden. Mit `UV_LINK_MODE` überschreibst du die Vorgabe.

   Wenn ein Skript den Exitstatus des Installers braucht, rufe `uv tool upgrade a13n-harness-ui` direkt auf. Hinweise für direkte Updates auf ZFS findest du in der [Update-Fehlerbehebung](automation-and-troubleshooting.md#update-harness-ui-and-the-envd-runtime). Unter Windows bestätigt Exitstatus null nur die Übergabe an das Update-Fenster. Verwende bei anderen Installationsmethoden den ursprünglichen Paketmanager.

3. Starte die Anwendungen nach dem Update aller Installationen neu und lade offene WebUI-Seiten neu.

Aktualisiere sämtliche Installationen, die dasselbe Datenverzeichnis nutzen, bevor du die neue Version startest. Aktuelle Checkpoints verwenden Payload-Codec `2`. Ältere Anwendungen, die nur Codec `1` unterstützen, können neu geschriebene Checkpoints nicht lesen. Prüfe bei größeren Formatwechseln die Release Notes und aktualisiere alle Prozesse mit gemeinsamem Datenverzeichnis zusammen. Ziehe die Release Notes auch vor einem Mischbetrieb oder Downgrade heran und bewahre ein Backup aus der Zeit vor einem inkompatiblen Formatwechsel auf.

Harness UI zeigt verfügbare Releases im Terminal und in der WebUI unter **Settings → Diagnostics → About** an. Mit `--no-update-check` überspringst du die Prüfung für einen Aufruf. Für künftige Starts setzt du `process.update_check: false` in der Haupt-YAML. Siehe [Updates und Logs](automation-and-troubleshooting.md#logs-updates-and-exit).

### Kompatibilität der Abhängigkeiten

Lass den Paketmanager Harness UI und die kompatiblen Versionen seiner Abhängigkeiten (Harness, Stream Protocol, Envd Client und Logging) gemeinsam auflösen. Scheitert die Auflösung, prüfe eigene Versions-Pins in deiner Umgebung und lockere sie gegebenenfalls.

### Sandbox-Laufzeit

Full Control benötigt keinen Envd-Download. Die Sandbox bezieht bei Bedarf den Daemon in der Version des installierten `a13n-envd-client`, auch nach einem Update. Gib bei einem Build aus dem Quellcode mit der Version `0.0.0` explizit eine geprüfte ausführbare Datei `a13n-envd` an. Siehe [Envd installieren](../a13n-envd/installation.md).

## Aus dem Quellcode starten

Nutze diesen Weg, wenn du an Harness UI entwickelst oder die Dokumentation mit `main` abgleichen willst. Installiere zuerst die Entwicklungsvoraussetzungen aus [CONTRIBUTING.md](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) und führe dann Folgendes aus:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
make a13n-harness-ui
```

Das Make-Target synchronisiert die festgeschriebenen Abhängigkeiten, baut den [integrierten Konfigurations-Skill](skills-and-content-plugins.md#built-in-configuration-skill) neu und startet ohne Update-Prüfung. Führe es nach einem Branch-Wechsel erneut aus. Möchtest du nach einer Dokumentationsänderung nur den Skill neu bauen, nutze `make a13n-harness-ui-skills`.

Diese Dokumentation folgt `main`. Weicht ein veröffentlichtes Release davon ab, findest du die unterstützten Einstellungen in seiner Dokumentation und seinen Metadaten.

## Nächster Schritt

[Richte deinen ersten Agenten ein](setup.md), verbinde dein Modellkonto und prüfe, ob du eine Antwort erhältst.
