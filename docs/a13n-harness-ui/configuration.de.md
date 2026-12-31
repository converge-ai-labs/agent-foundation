---
title: Konfigurationsreferenz
description: Referenz für die Hauptdatei a13n-harness-ui.yaml, Ressourcenverzeichnisse, Vorrangregeln, integrierte Tools, Speicher und WebUI-Servereinstellungen.
---

Harness UI liest eine Hauptdatei (`a13n-harness-ui.yaml`) und die danebenliegenden Ressourcenverzeichnisse (`models/`, `agents/`, `projects/`, `devices/`, `mcp_servers/`, `subagents/`, `web_providers/`).

## Dateien finden und prüfen

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

Der Standardpfad lautet `~/.a13n-harness-ui/a13n-harness-ui.yaml`. Setze `--config /path/to/a13n-harness-ui.yaml` vor den Unterbefehl, um eine andere Verzeichnisstruktur zu verwenden.

`config path` ermittelt die Pfade, ohne YAML zu lesen. `config validate` prüft die ausgewählten Dateien und installierten Erweiterungen. Beide Befehle lassen die App geschlossen, importieren keine Anmeldedaten und verändern das Datenverzeichnis nicht. `config show` und `config subagents` starten die App und lesen die akzeptierte Konfiguration.

| Ressourcenverzeichnis oder Datei | Inhalt                                                                                                             |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `models/*.yaml`                  | [Anbieterverbindungen, Zugangsdaten und Anfrageeinstellungen](models-and-authentication.md#model-file-reference)   |
| `agents/*.yaml`                  | [Anweisungen, Model-Auswahl, Capabilities und untergeordnete Agents](agents-and-subagents.md#agent-file-reference) |
| `web_providers/*.yaml`           | [Wiederverwendbare Konten für Suche und Scraping auf dem Host](native-and-web-tools.md#web-provider-accounts)      |
| `subscription_groups/*.yaml`     | [Geordnete Abonnement-Kontogruppen](models-and-authentication.md#account-store-locations)                          |
| `projects/*.yaml`                | [Arbeitsverzeichnisse, Geräteanbindungen und Vorgaben](environments-and-projects.md#project-file-reference)        |
| `devices/*.yaml`                 | [Verbindungen zu entfernten Envd-Geräten](environments-and-projects.md#add-device-bindings)                        |
| `mcp/*.yaml`                     | [MCP-Serverdefinitionen](mcp.md#mcp-field-reference)                                                               |
| `subagents/*.md`                 | [Schlanke Sub-Agents in Markdown](agents-and-subagents.md#write-a-markdown-subagent)                               |
| `AGENTS.md`                      | [Globale Anweisungen für Agents](agents-and-subagents.md#instructions-and-guidance)                                |

## Vorrang und Wirksamkeit von Änderungen

Für neue Gespräche gilt diese Reihenfolge: **explizite CLI- oder UI-Auswahl → Project-Vorgaben → Agent-Vorgaben → `defaults` der Hauptdatei**. Aktive Runs behalten ihre beim Start erfasste Konfiguration. Änderungen gelten für nachfolgende Runs.

Harness UI verwendet standardmäßig `run_configuration.private_network_access: allow_local`, damit native Chats lokale Modelle und Tools erreichen. Mit `deny` beschränkst du direkte Verbindungen auf öffentliche Adressen. In der YAML-Ressource eines Agents kannst du `private_network_access` auf oberster Ebene setzen. Der gleichnamige Wert in der Thread-Konfiguration hat Vorrang; `null` übernimmt die Einstellung der übergeordneten Ebene. Änderungen gelten für spätere Runs.

## Minimale Hauptdatei

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## Integrierte Tools und Sub-Agents

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact`: Globale Schalter für die automatische und die explizite Auswahl durch Agents.
- `tools.ask_user_question_mode`: Mit `async` (Standard) arbeiten interaktive Agents weiter, während du in der [WebUI](webui.md#pending-questions-approvals-and-external-results) oder [im Terminal](everyday-use.md#approvals-and-questions) antwortest. Wähle `sync`, wenn Fragen den Run anhalten sollen. In der WebUI änderst du den Modus unter **Settings → Chats**.
- `tools.execution`: Mit `mode: auto` (Standard) laufen geeignete Host-Tools wie CodeAct und nachgelagerte MCP-Aufrufe nach fünf Sekunden im Hintergrund weiter. Das gilt für native Agents und ACP-Agents. Mit `mode: inline` wartet der Agent weiter; prozessbasierte Shell-Aufrufe wechseln weiterhin nach `foreground_wait_seconds` in den Hintergrund.
- `input.steering_mode`: `immediate` (Standard) unterbricht die Modellgenerierung oder löst unterstützte Tool-Wartevorgänge. `queued` übergibt die Eingabe am nächsten sicheren Übergang.
- `agent_creation`: Legt zulässige Agents und Models sowie die Vorgaben fest, wenn ein Agent die Erstellung anstößt. Die älteren Schlüssel `subagents.dynamic.{allowed_models, default_model}` werden beim Laden weiterhin mit Konfliktprüfung nach `agent_creation` übernommen. Beim Speichern in der WebUI werden sie automatisch migriert.

Die YAML-Dateien für Models, native Agents und ACP-Agents akzeptieren jeweils eine optionale `description` mit bis zu 2048 Zeichen. Beschreibe dort, für welche Aufgaben sich die Ressource eignet. Ausführungsanweisungen gehören in das Feld `instructions` des Agenten.

## Kurzkonfiguration für die Shell-Prüfung

Aktiviere die automatische LLM-Prüfung von `environment.shell_exec`-Aufrufen in Haupt-Runs und untergeordneten Runs:

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

Siehe [Shell-Prüfung konfigurieren](configuration-recipes.md#configure-shell-review) für Freigabeschwellen und die Anbindung von Codex Guardian.

## Kontext wiederherstellen

Die automatische Kontextwiederherstellung ist standardmäßig aktiv. Sie greift, wenn das Kontextfenster des Anbieters überläuft, und arbeitet unabhängig von der proaktiven Kompaktierung.

## Anzeigeeinstellungen

Stelle Anzeigepräferenzen und Benachrichtigungstöne für die Instanz in `a13n-harness-ui.yaml` oder unter **Settings → General** ein.

Die instanzweiten Inbox-Optionen (`inbox.enabled` und `inbox.auto_mark_read`, beide standardmäßig `true`) findest du in `a13n-harness-ui.yaml` oder unter **Settings → Chats → Inbox**. Unter [Inbox lesen](webui.md#read-your-inbox) erfährst du, was die beiden Schalter bewirken.

## Vorschläge für Anschlussnachrichten

Öffne **Settings → Chats → Context & follow-ups** und aktiviere **Suggest follow-ups**. Nach einer Antwort kann im leeren Eingabefeld ein Vorschlag erscheinen. Mit Tab übernimmst du ihn, mit Escape blendest du ihn aus. Ob du ihn sendest, entscheidest du selbst.

Native Chats verwenden das Modell und den Kontext der letzten Antwort. Wähle für ACP-Chats ein **ACP follow-up model**. Harness UI sendet dem Modell einen kurzen Gesprächsausschnitt, eine Übersicht zum Thread und seinen Aufgaben sowie ausgewählte Auszüge aus dem aktivierten Speicher. Enthält das Gespräch keinen von der Person geschriebenen Text, erhält das Modell zur Sprachwahl zusätzlich einen kurzen Auszug aus den globalen Anweisungen. Aktiviere **Suggest follow-ups in Coordinator workers**, wenn du auch in Worker-Chats Vorschläge möchtest. Die Einstellungen entsprechen `input_prediction.enabled`, `input_prediction.model` und `input_prediction.include_workers` in `a13n-harness-ui.yaml`.

## Chat-Titel

Unter **Settings → Chats → Chat titles** wählst du das Modell für Titel oder gibst ihm Anweisungen wie „Verwende Deutsch und höchstens vier Wörter.“ Dieselben Anweisungen (`chat_title_instructions` in `a13n-harness-ui.yaml`) gelten für neue Chats und **Rename chat → Generate title**. **Generate title** bleibt verfügbar, wenn du automatische Titel abschaltest.

Bei Titelanfragen erhält das Titelmodell als Referenz bis zu 4.000 Zeichen deiner globalen `AGENTS.md`. Ohne eigene Anweisungen folgt der Titel der Sprache deiner Nachrichten. Ist keine Sprache erkennbar, etwa bei einem einzelnen Bild, greift die globale Sprachpräferenz.

URL-Hinweise für Chat-Titel nutzen nur öffentliche Ziele und beachten die Host-Regeln des Runs, auch wenn der Run private Netzwerke zulässt.

## Chat-Aufbewahrung

Harness UI archiviert geeignete Chats nach 30 Tagen ohne Aktivität und löscht geeignete archivierte Chats nach 7 Tagen endgültig. Die Fristen lassen sich unter **Settings → Chats → Chat retention** oder in der YAML-Hauptdatei über `thread_retention.archive_after_days` und `thread_retention.delete_after_archive_days` ändern. Für jede Einstellung ist eine positive ganze Tageszahl oder `never` zulässig. Die übernommene Richtlinie greift bei der nächsten Wartung.

Angeheftete oder mit einem Stern markierte Chats, offene **Needs you**-Einträge, aktive Direktfreigaben, nicht gesendete Entwürfe, Chats mit Zeitplan und laufende Arbeit sind geschützt. Unter **Archived chats** sehen Sie die verbleibende Frist. Beim Wiederherstellen beginnt die Inaktivitätsfrist erneut.

## Dateibasierter Speicher

Aktiviere den dauerhaften globalen und Project-bezogenen Markdown-Speicher unter `memory/`:

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

In der WebUI findest du die Speicherdateien und den Verlauf ihrer Organisation unter **Memory**.

## Medienverarbeitung und Spracheingabe

- `media_understanding` (`image`, `audio`, `video`): Hinterlegte Model-IDs als Ausweichoption, falls das aktive Model den Medientyp nicht nativ lesen kann. Siehe [Vorgaben für die Medienverarbeitung](models-and-authentication.md#media-understanding-defaults).
- `dictation`: Konfiguriere das Diktat über ein Codex-Abonnement oder ein Model mit Audioeingabe unter **Settings → Chats → Dictation**. Siehe [Spracheingabe](webui.md#voice-input).

## Lokale Envd-Laufzeit

Unter `envd:` in `a13n-harness-ui.yaml` konfigurierst du die verwaltete oder eigene ausführbare Datei `a13n-envd`, lokales Computer Use (`computer_use: true`) und das Intervall zur Ressourcenüberwachung (`monitoring_interval_seconds: 60`, Bereich 10–60). Siehe [Lokales Envd verwalten](environments-and-projects.md#manage-local-envd).

## Host-Browser

Überschreibe unter `browser:` in `a13n-harness-ui.yaml` den Pfad zur ausführbaren Chromium-Datei oder die Sandbox-Optionen. Siehe [Host-Browser](host-browser.md).

## Zulässige Origins der WebUI

Begrenze beim Betrieb hinter einem Reverse-Proxy die akzeptierten Adressen für `Host` und `Origin`:

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

Der Standard `[]` erlaubt nur die Listener-Adresse; `["*"]` erlaubt jede Origin. Siehe [Reverse-Proxys](running-webui.md#reverse-proxies-and-public-addresses).

## WebUI-Bot

Konfiguriere den optionalen, dauerhaft aktiven Bot unter `webui.bot:` in `a13n-harness-ui.yaml`. Siehe [Bot](bot.md).

## MCP-Clients im Host-Prozess

- `mcp.host_owned_servers`: Liste von MCP-Server-IDs, deren Clients über mehrere Runs hinweg aktiv bleiben.
- `mcp.protocol_overrides`: Ordnet Server-IDs `auto`, `legacy` oder `2026-07-28` zu.

## Objektspeicher

Harness UI hält automatisch einen lokalen Objektspeicher pro Thread vor (`ObjectStoreSettings` in `HarnessUiSettings` bei der Einbettung). So können Tools Medien und große Ausgaben über `object_ref_tools` in späteren Tool-Aufrufen wiederverwenden, ohne Base64-Nutzdaten im Modellverlauf zu wiederholen.

## Aufbewahrung von Subagenten-Details

Harness UI bewahrt den detaillierten Verlauf und den Checkpoint zum Fortsetzen eines abgeschlossenen Subagenten standardmäßig sieben Tage auf. Danach bleiben Status, Fehlerinformationen und die gespeicherte Abschlussantwort einsehbar. Wenn Sie die Arbeit fortsetzen möchten, beauftragen Sie einen neuen Subagenten und geben Sie ihm die gespeicherte Antwort als Kontext.

Setzen Sie in der YAML-Hauptdatei eine positive Anzahl von Tagen oder `"never"`, um den automatischen Ablauf zu deaktivieren. Starten Sie Harness UI danach neu.

```yaml
process:
  subagent_detail_retention_days: "never"
```
