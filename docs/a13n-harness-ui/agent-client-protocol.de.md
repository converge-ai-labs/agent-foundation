---
title: Einen ACP-Client mit Harness UI verbinden
description: Nutze Harness UI als ACP-v1-Agent in Zed oder JetBrains oder starte es per stdio aus einem anderen Programm ohne interaktive Freigaben.
---

`a13n-harness-ui acp` stellt [Agent Client Protocol (ACP)](https://agentclientprotocol.com/) v1 über `stdin` und `stdout` auf macOS, Linux und Windows bereit. Es nutzt deine lokale Harness-UI-Konfiguration und dauerhaft in SQLite gespeicherte Threads. Diagnosemeldungen gehen an `stderr`.

## Deinen Editor verbinden

Ermittle den absoluten Pfad zur ausführbaren Datei. Verwende auf macOS oder Linux `command -v a13n-harness-ui` und unter Windows PowerShell `(Get-Command a13n-harness-ui).Source`. Ein absoluter Pfad funktioniert auch, wenn dein Editor einen anderen `PATH` nutzt.

Füge in den Zed-Einstellungen einen eigenen Agenten hinzu:

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Füge im JetBrains AI Assistant einen eigenen ACP-Agent hinzu, wenn der Client über `~/.jetbrains/acp.json` konfiguriert wird:

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Wähle im Client **Harness UI**. Gibt es dort den Eintrag **Set up Harness UI**, wähle ihn aus, um im Terminal ein Model zu verbinden und einen Agenten zu konfigurieren. Starte die Sitzung dann erneut. Alternativ kannst du `a13n-harness-ui acp --setup` ausführen oder der [Einrichtungsanleitung für Harness UI](setup.md) folgen. Sende danach einen kurzen Prompt. Im interaktiven Modus leitet Harness UI Anfragen zur Tool-Freigabe an den Editor weiter. Die Optionen **Allow once** und **Reject once** gelten jeweils nur einmal; gespeicherte Berechtigungsregeln bleiben unverändert.

Um eine andere Konfiguration zu laden, setze globale Optionen vor `acp`:

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

`acp` und `acp --setup` akzeptieren die globalen Optionen `--config`, `--data-root` und `--no-update-check`. Verwende im Editor und bei der Einrichtung dieselben Konfigurations- und Datenpfade. Setze `--agent`, `--environment-mode` und `--environment-profile` vor `acp`, um Vorgaben für neue Sitzungen festzulegen. Beim erneuten Öffnen gilt der gespeicherte Agent. Wähle den Thread über ACP; `--thread` und `--resume` sind nicht zulässig.

## Aus einem anderen Programm starten

Starte `a13n-harness-ui acp --unattended` mit Pipes für `stdin` und `stdout`, schließe daran einen ACP-v1-Client an und lies die Diagnosemeldungen aus `stderr`:

1. Rufe `initialize` auf.
2. Rufe `session/new` mit einem absoluten Workspace-Pfad als `cwd` auf oder verwende `session/resume` mit einer vorhandenen Sitzungs-ID und dem ersten gespeicherten lokalen Wurzelverzeichnis dieser Sitzung. Schlägt die Wiederaufnahme fehl, gibt der Aufruf einen Fehler zurück und legt keine neue Sitzung an.
3. Sende `session/prompt`. Verfolge bis zur Antwort die laufenden `session/update`-Meldungen und nutze `session/cancel`, um einen aktiven Gesprächsschritt abzubrechen. Warte auf das abschließende Prompt-Ergebnis, bevor du gestreamten Text als endgültige Antwort behandelst.

Prüfe lokale Anmeldedaten mit `auth/status`. `session/options` zeigt Optionen für Agent, Umgebung und Modell an, ohne einen externen Agent zu starten. Wähle in `configOptions` zuerst `agent` und bei Bedarf `environment`, dann die Modelloptionen. Externe ACP-Agents benötigen Full Control und eine eigene Anmeldung. `session/set_config_option` speichert Änderungen, wenn die Sitzung inaktiv ist.

Sende bei `session/new`, `session/load`, `session/resume` und `session/fork` die vollständige Liste `additionalDirectories` neben `cwd`. Ohne Liste gilt nur `cwd`. Ergänze Textanweisungen über `systemPrompt` mit `mode: "append"`. Sende die verbindungsspezifischen Verzeichnisse, Anweisungen und MCP-Server beim erneuten Öffnen wieder mit. Prompts unterstützen Bilder, Audio, eingebettete Ressourcen und Ressourcenlinks. Harness UI ruft Ressourcenlinks nicht ab.

`session/status` meldet `open` oder `saved`. `session/load` spielt Text und Werkzeugaufrufe erneut ab, `session/resume` überspringt die Wiedergabe. `session/fork` öffnet eine unabhängige Kopie unter demselben `cwd`. Ändere den Titel mit `session/set_title`. `session/close` stoppt den laufenden Turn und behält den Thread. `session/archive` blendet ihn zusätzlich aus der Standardliste aus. Nutze `session/list` mit `archived: "only"` und dann `session/unarchive` zur Wiederherstellung. `session/delete` löscht den Thread endgültig.

Der unbeaufsichtigte Modus blendet Tools mit Eingabeanforderungen oder mit der wirksamen Berechtigung `ask` oder `deny` aus. Er lehnt auch Freigabe- und Eingabeanfragen externer ACP-Agents ab. Nicht interaktive MCP-Tools und die Shell folgen den üblichen Berechtigungen; ein Shell-Aufruf, der eine Freigabe erfordert, schlägt fehl. Kläre gespeicherte Entscheidungen in einer interaktiven ACP-Sitzung, im TUI oder im WebUI. Für einen einzelnen unbeaufsichtigten Prompt verwende [`a13n-harness-ui run`](command-reference.md#run).

## Das a13n-Profil nutzen

Ein Standard-ACP-Client kann Tool-Fortschritt, Datei-Diffs mit Bezug zum lokalen Workspace, Sitzungstitel, verfügbare Befehle und erfasste Nutzung anzeigen. Clients mit Unterstützung für ACP-Hinweise, Kompaktierung und Sub-Agents können diese Funktionen bei `initialize` anfordern.

### Aktuelle Sitzung prüfen

Gib in einer interaktiven ACP-Sitzung `/status`, `/context`, `/usage`, `/tools`, `/work`, `/subagents`, `/executions` oder `/config` ein. Diese Befehle lesen den aktuellen Thread ohne Modellaufruf oder zusätzlichen Verlaufseintrag. `/usage root` beschränkt die Summen auf den Haupt-Agent, `/usage subagents` zeigt die untergeordneten Agents. In unbeaufsichtigten Sitzungen musst du Slash-Befehle explizit freischalten.

Für die programmatische Abfrage rufst du `_a13n/inspect` mit der zugelassenen `sessionId` auf. `sections: ["context", "usage", "inventory"]` liefert etwa die aktuelle Kontextbelegung, die erfasste kumulierte Thread-Nutzung und das Inventar. Dieselbe Anfrage unterstützt Lesezugriffe über `transcript`, `savedOutput` und `childOutput`. Verwende die Cursor und Ziele für gespeicherte Ausgaben aus der Serverantwort. Du kannst einen Thread auch bei laufendem Prompt prüfen.

### Strukturierte Updates aushandeln

Die Antwort auf `initialize` kündigt `dev.a13n.harness-ui` (`version: 2`) samt Funktionen an. Standard-ACP bleibt bei `protocolVersion: 1`. Clients, die das Profil unterstützen, können in `initialize` folgende `clientCapabilities` senden:

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

Das Feld `version` ist in Anfragen optional. Falls du es angibst, muss es `2` sein. `events` aktiviert `_a13n/event`, detaillierte Nutzungsberichte und Quellen-Patches. Ein Quellen-Patch ist ein leeres `agent_message_chunk` mit der nativen `messageId` des Texts, den es annotiert. `contextBreakdown` ergänzt die optionale Aufschlüsselung nach Textzeichen. `slashCommands` schaltet lokale Befehle in unbeaufsichtigten Sitzungen frei. Standard-ACP-Updates und Lesezugriffe per `_a13n/inspect` sind auch ohne diese Optionen verfügbar.

Zeige mit `usage_update` das aktuelle Kontextfenster und die bekannten kumulierten Kosten in USD an. Das Feld `usage` im Prompt-Ergebnis erfasst den aktuellen Gesprächsschritt. Die Thread-Summen in den Profilmetadaten trennen die Nutzung des Haupt-Agent von der seiner untergeordneten Agents und kennzeichnen unbekannte Modellkosten. Fragmente des Nutzungsberichts enthalten Änderungen. Nutze daher für Gesamtanzeigen die gemeldeten Thread-Summen.

Gib für Steering mit eindeutigen IDs im Namensraum des Profils innerhalb von `_meta` des Prompts eine neue `turnId` sowie `inputIds` pro Block an. `_a13n/input_accepted` bestätigt, dass eine Eingabe in die Hauptanfrage aufgenommen wurde. `_a13n/steer` adressiert den offenen Gesprächsschritt mit `sessionId`, `turnId`, `inputId` und `text`. Sende eine Steering-Eingabe nach einem Verbindungsabbruch oder `delivery: "unknown"` nicht erneut. Bei Erfolg nennen die Profilmetadaten des Prompt-Ergebnisses die festgeschriebene Antwort als `finalMessage`, sofern verfügbar.

### Sitzungsgebundene MCP-Server übergeben

Übergib beim Öffnen in `mcpServers` vertrauenswürdige Server für stdio, Streamable HTTP oder SSE. Verwende HTTPS für entfernte Server. Loopback unterstützt HTTP mit Autorisierungsheadern. Die Server starten bei Bedarf während eines Runs.

**Ohne `unattendedSafeMcpServers` dürfen bei `--unattended` alle übergebenen Server starten.** Mit `[]` sperrst du alle. Liste wie im Beispiel die Namen der erlaubten Server auf, um die Auswahl einzuschränken. Werkzeugberechtigungen bleiben wirksam, menschliche Eingaben sind deaktiviert. `omittedMcpServers` nennt die ausgelassenen Server:

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

Verwende für die Verwaltung von Projects, Threads und Inbox den separaten [MCP-Verwaltungsendpunkt der WebUI](http-api.md#manage-projects-threads-and-inbox-over-mcp).

> [!WARNING]
> Der ACP-Prozess läuft in der für Harness UI konfigurierten Ausführungsumgebung. Sandbox-Regeln des Editors greifen dort nicht. Gib nur vertrauenswürdige stdio-MCP-Befehle an, da sie direkt auf dem ACP-Host ausgeführt werden.
