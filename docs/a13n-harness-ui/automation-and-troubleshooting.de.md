---
title: Automatisierung und Fehlerbehebung
description: Führe einmalige Agent-Aufgaben ohne Oberfläche aus, lies Diagnose-Logs, aktualisiere Installationen und setze unterbrochene Threads fort.
---

Nutze `a13n-harness-ui run` für einmalige Aufgaben in Skripten und CI-Jobs ohne interaktive Oberfläche. Prüfe vor dem Wiederholen unterbrochener Arbeit den Zustand der Operationen und die gespeicherten Checkpoints.

## Automatisierung und Diagnose

Führe nach der [Einrichtung](setup.md) nicht interaktive Aufgaben aus dem Verzeichnis des gewünschten Project aus. Globale Optionen stehen vor dem Unterbefehl:

```console
# Print final text answer
a13n-harness-ui run "Review the current diff"

# Emit structured JSON operation receipt (exit 0 = completed, nonzero = failed/suspended)
a13n-harness-ui run "Review the current diff" --format json

# Continue a saved Thread or force Sandbox mode
a13n-harness-ui run "Summarize the next step" --resume thread-id --format json
a13n-harness-ui --environment-mode sandbox run "Inspect the repository"
```

Einmalige Runs laufen unbeaufsichtigt. Tools, die externe Eingaben oder eine statische Freigabe erfordern, werden ausgeblendet. Die Shell-Prüfung und andere von den Argumenten abhängige Prüfungen bleiben aktiv. Aufrufe, die eine Freigabe erfordern, schlagen fehl, ohne den Run anzuhalten. `run --resume` behält das gespeicherte Project und die Wurzeln des Threads bei. Blockiert eine gespeicherte Entscheidung den Start, beantworte sie per `a13n-harness-ui --resume thread-id` in einem interaktiven Terminal.

| Symptom                                                 | Lösung                                                                                                                                                           |
| ------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Eine Konfigurationsänderung scheint ignoriert zu werden | Führe `a13n-harness-ui config validate` und `config show` aus. Bei ungültigen Änderungen bleibt die bisherige Konfiguration aktiv.                               |
| Agent startet nicht                                     | Prüfe Model-IDs, Capability-Schlüssel, IDs in der Auswahlliste und Namenskonflikte zwischen eigenen und integrierten Sub-Agents.                                 |
| Sandbox ist nicht einsatzbereit                         | Führe `a13n-harness-ui doctor` aus und erfülle die gemeldeten Voraussetzungen.                                                                                   |
| Nachricht abgewiesen oder Entwurf geschlossen           | Stelle die gepufferte Eingabe mit `/recover` wieder her, behebe das gemeldete Problem und sende sie erneut.                                                      |
| `[System] Retrying model request…`                      | Vorübergehende Unterbrechung beim Anbieter. Pro Gesprächsschritt sind bis zu fünf Versuche möglich. Bereits abgeschlossene Tools werden nicht erneut aufgerufen. |
| Importfehler im Quellcode-Checkout                      | Führe nach dem Branch-Wechsel `make sync` oder `make a13n-harness-ui` aus.                                                                                       |

Mit [ACP](agent-client-protocol.md) steuerst du eine Sitzung aus einem Editor oder einem anderen Programm.

Siehe [Tracing](observation.md) für OTLP-Telemetrie, [WebUI](webui.md) für die Wiederaufnahme nach einem Serverneustart und die [Befehlsreferenz](command-reference.md) für die vollständige CLI-Syntax.

## Logs, Updates und Beenden

### Diagnoseberichte und Wiederaufnahme per Checkpoint

1. **Logs und Absturzberichte:** Bei unerwarteten Fehlern wird `a13n-harness-ui-error-*.json` im temporären Verzeichnis des Systems abgelegt. Prüfe den Inhalt vor dem Teilen; es erfolgt kein automatischer Upload. Interaktive Logs rotieren unter `<data-root>/logs/terminal.log` (5 MiB, drei Sicherungen). Die Run-ID verbindet die Einträge.
2. **Nach Beenden oder Absturz fortsetzen:** Öffne den Thread mit dem ausgegebenen Befehl `a13n-harness-ui --resume <thread-id>` erneut und prüfe `/status` sowie `/history`. Abgeschlossene Tool-Ergebnisse bleiben erhalten. Wiederholbare Aufrufe ohne Antwort folgen [`tool_recovery="declared"`](../a13n-harness/state-and-resume.md#resume-unanswered-tool-calls) und durchlaufen die Berechtigungsprüfung erneut.

### Harness UI und die Envd-Laufzeit aktualisieren

Schließe aktive TUI- und WebUI-Sitzungen vor dem Update einer `uv tool`-Installation:

```console
a13n-harness-ui update
```

Meldet uv beim Update eines Tool-Verzeichnisses auf ZFS unter Linux `Failed to clone`, nutze den Kopiermodus. `a13n-harness-ui update` wählt ihn automatisch, sofern `UV_LINK_MODE` nicht auf einen nichtleeren Wert gesetzt ist. Für Skripte oder ältere Versionen mit diesem Fehler kannst du uv direkt im Kopiermodus aufrufen:

```bash
UV_LINK_MODE=copy uv tool upgrade a13n-harness-ui
```

Unter **Settings → Diagnostics → About** zeigt die WebUI die installierte Version, verfügbare Releases und einschlägige Sicherheitshinweise. Im Terminal erscheinen verfügbare Releases als Systemmeldung. Verwende zum Aktualisieren den Paketmanager, mit dem du Harness UI installiert hast.

Für einen Start ohne Update-Prüfung gib beim Terminalstart oder vor dem Unterbefehl `webui` die Option `--no-update-check` an. Um die Prüfung für beide Oberflächen abzuschalten, setze Folgendes in `a13n-harness-ui.yaml`:

```yaml title="a13n-harness-ui.yaml"
process:
  update_check: false
```

Mit `process.terminal_update_check: false` schaltest du nur den Hinweis im Terminal ab.

Beende zuerst alle laufenden Instanzen mit demselben Datenverzeichnis, bevor du die passende Binärdatei `a13n-envd` für den Sandbox-Modus prüfst oder beziehst oder einen eigenständigen Daemon aktualisierst:

```console
a13n-harness-ui envd update --check
a13n-harness-ui envd update
a13n-harness-ui envd update --executable /absolute/path/to/a13n-envd
```

Musst du unter macOS nach dem Austausch der Binärdatei die Berechtigungen für Bildschirmaufnahme oder Bedienungshilfen erneut erteilen, folge [macOS-Berechtigungen wiederherstellen](../a13n-envd/computer-use.md#restore-macos-permissions-after-an-upgrade).
