---
title: Agenten und Sub-Agenten
description: Definiere eigene Agenten in YAML und kompakte Sub-Agent-Rollen in Markdown, mit passenden Anweisungen, geerbten oder eigenen Models und gezielten Tool-Freigaben.
---

Ein **Agent** (`agents/*.yaml`) kombiniert ein Model mit Anweisungen, Capabilities und optionalen Sub-Agenten. Beginne mit einem Hauptagenten und ergänze integrierte, dynamische oder eigene Sub-Agenten, um klar umrissene Aufgaben zu delegieren.

## Einen Agenten aus Dateien erstellen

Führe `a13n-harness-ui config path` aus, um dein Konfigurationsverzeichnis zu finden (in der Regel `~/.a13n-harness-ui/`).

1. **Ein Model anlegen** (oder eine vorhandene Model-ID aus der [Einrichtung](setup.md) verwenden):

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. **Den Hauptagenten anlegen** unter `agents/coder.yaml`:

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **Konfiguration validieren und Agent starten:**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

Um ihn als Standard-Agenten zu verwenden, setze `defaults: {agent: agent-coder}` in `a13n-harness-ui.yaml`.

## Einen externen ACP-Agenten hinzufügen

Öffne im Einrichtungsassistenten der WebUI **External CLI agents (ACP)** und wähle Antigravity, Claude Code, Codex oder eine andere Vorlage aus. Du kannst einen ACP-Agenten auch über **Settings → Agents** hinzufügen oder im Terminal `a13n-harness-ui setup` ausführen. Installiere die [Antigravity CLI](https://antigravity.google/docs/getting-started?tab=cli) auf dem Harness-UI-Host, um `agy acp` zu verwenden.

Wenn für Claude Code oder Codex bereits ein Adapter im `PATH` des Hosts installiert ist, hat dieser Vorrang. Wenn **Can run with npx** angezeigt wird, starte den Adapter über **Check connection**. Bei der ersten Prüfung kann ein Paket heruntergeladen werden; das kann einige Minuten dauern. Beide Adapter enthalten die jeweilige CLI. Der Claude-Code-Adapter benötigt Node.js 22 oder neuer.

| Vorlage                                                                | Adapter auf dem Harness-UI-Host installieren           | ACP-Programm       |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

Falls du einen älteren Adapter von `@zed-industries` installiert hast, ersetze ihn durch das entsprechende Paket oben. Die neuen Pakete behalten die Programmnamen bei; ein alter Adapter im `PATH` hat daher weiterhin Vorrang vor `npx`. Falls die Ressource einen eigenen Befehl für das alte Paket vorgibt, aktualisiere ihn. Alternativ kannst du ihn entfernen, um die automatische Erkennung der Vorlage zu nutzen. Folge den Anmeldehinweisen der Verbindungsprüfung. Dauert die Prüfung oder Anmeldung zu lange, wähle **Cancel** und dann **Check again**, um den aktuellen Status der CLI zu sehen. Führe Anmeldebefehle im Terminal auf dem Harness-UI-Host aus, unter Windows in PowerShell. Braucht die Terminalanmeldung zusätzliche Umgebungsvariablen, folge den Anmeldeanweisungen des Adapters.

Der aktuelle Claude-Code-Adapter folgt den Einstellungen, die Claude für Project-Anweisungen verwendet. Wenn beide Dateien vorhanden sind und Claude zusätzlich zu `CLAUDE.md` auch `AGENTS.md` lesen soll, füge `@AGENTS.md` in `CLAUDE.md` ein.

## Standardwerte für einen externen ACP-Agenten festlegen

Öffne in der WebUI **Settings → Agents**, wähle den gespeicherten ACP-Agenten aus und klicke unter **Default options** auf **Load options**. Der Katalog verwendet den Workspace des Standard-Projects. Der Workspace kann eigene Zugangsdaten bereitstellen, auch wenn dich die Prüfung auf Host-Ebene zur Anmeldung auffordert. Wenn du das Modell wechselst, werden davon abhängige Optionen wie die Thinking-Stufe neu geladen. Wähle **Agent default**, um eine Einstellung zu entfernen, und speichere die Änderungen.

Du kannst `default_options` auch direkt in der Ressource unter `acp_agents/` bearbeiten. Verwende die IDs und Werte, die dein Agent meldet, zum Beispiel:

```yaml
default_options:
  mode: plan
```

Die Standardwerte gelten beim Start neuer ACP-Sitzungen in der WebUI und im Terminal, auch bei Sitzungen für Worker. Chatspezifische Einstellungen haben Vorrang. Chats, in denen bereits ein Prompt gesendet wurde, behalten ihre gespeicherten Einstellungen. Wenn der Agent einen konfigurierten Standardwert nicht mehr anbietet, verwendet eine neue Sitzung den aktuellen Wert des ACP-Gegenübers für diese Option.

## Integrierte Sub-Agenten

Harness UI liefert drei integrierte Hilfsrollen mit, die du in der **YAML-Hauptdatei** (`a13n-harness-ui.yaml`) konfigurierst:

| Name            | Rolle                                                             |
| --------------- | ----------------------------------------------------------------- |
| `explorer`      | Implementierungen finden und auf die relevanten Dateien verweisen |
| `code-reviewer` | Änderungen prüfen und konkrete, wesentliche Mängel melden         |
| `executor`      | Eine klar abgegrenzte Aufgabe mit definiertem Ergebnis erledigen  |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

Integrierte Hilfsrollen übernehmen das Model, die Capabilities und die sichtbaren Tools des übergeordneten Agenten. Mit `a13n-harness-ui config subagents` kannst du sie einsehen. Wenn du eine einzelne integrierte Rolle nur einem bestimmten Agenten zuordnen willst, ergänze `- markdown: subagent-builtin-explorer` in dessen `subagents`-Liste.

## Dynamische Sub-Agenten und ihre Ergebnisse

Aktiviere `spawn_subagent`, damit Hauptgespräche bei Bedarf aufgabenspezifische Sub-Agenten ohne weitere Unterebene mit dem Model des aktuellen Gesprächs erstellen können:

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- Deklarierte und dynamische Sub-Agenten können das effektiv verwendete Model des übergeordneten Agenten nutzen, selbst wenn `agent_creation.allowed_models` leer ist. Füge Model-IDs zu `allowed_models` hinzu, um weitere Models verfügbar zu machen. Wenn `spawn_subagent` ohne `model` ein anderes Model verwenden soll, setze `agent_creation.default_model` auf eine dieser IDs.
- Beschreibe unter **When to use** die Aufgaben, für die sich das Model oder der Agent eignet. Der übergeordnete Agent sieht diesen Hinweis bei der Model-Auswahl für einen dynamischen Sub-Agenten oder bei der Delegation an einen deklarierten Agenten.
- Dynamische Sub-Agenten übernehmen die Tools und die Ausführungsumgebung des übergeordneten Agenten. Sie starten ohne Gesprächsverlauf und melden ihr Endergebnis automatisch zurück.
- Agenten verwalten laufende Sub-Agenten mit `subagent_info`, `wait_subagent`, `steer_subagent` und `resume_subagent`.

## Einen Sub-Agenten in Markdown definieren

Lege unter `subagents/` eine Markdown-Datei an, wenn ein Sub-Agent das Model und die Capabilities des übergeordneten Agenten übernehmen, aber eigene, auf die Aufgabe zugeschnittene Anweisungen oder eine eingeschränkte Tool-Liste erhalten soll:

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

Referenziere die Datei in `agents/coder.yaml`:

```yaml
subagents:
  - markdown: subagent-investigator
```

## Einen vorhandenen Agenten als Sub-Agenten referenzieren

Wenn ein Sub-Agent ein eigenes Model, eigene Capabilities oder eigene MCP-Server braucht, definiere ihn wie gewohnt unter `agents/*.yaml` und referenziere ihn über seine ID. `name` und `instructions` stammen aus dieser Agent-Datei:

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## Anweisungen und Hinweise

- **`instructions`:** Stehen in der YAML-Datei des Agenten.
- **Globale `AGENTS.md`:** Liegt im Konfigurationsverzeichnis von Harness UI. Sie fließt in Hauptgespräche und untergeordnete Gespräche ein.
- **`AGENTS.md` des Projects:** Wird automatisch im aktiven Workspace-Basisverzeichnis gefunden.

## Tool-Search-Gruppen

Wenn ein Agent viele Tools hat, etwa durch große MCP-Server, kannst du bei ihm `tool_search`-Gruppen konfigurieren. Die Tool-Schemas werden dann erst geladen, wenn der Agent nach den Tools sucht. Das spart Prompt-Tokens und lässt die Tool-Berechtigungen unverändert.

Wähle unter **Host-Tools** die Option **Browser** oder **Zeitpläne**. Jede Host-Domäne braucht eine eigene Gruppe ohne weitere Quellen. Die Gruppe ist nur in Root-Runs verfügbar, denen diese Tools zur Verfügung stehen. Beispiel: `tool_search.groups.web: {description: Browser automation, host: browser}` gruppiert Browser-Tools unter `web`. Eine explizite `tools`-Liste verwendet dann Namen wie `web__browser_observe`.

## Referenz für Agent-Dateien

| Feld                             | Standard | Zweck                                                                         |
| -------------------------------- | -------- | ----------------------------------------------------------------------------- |
| `id`, `name`                     | Pflicht  | Eindeutige `agent-`-ID und Anzeigename                                        |
| `model`                          | Pflicht  | ID eines gespeicherten Models                                                 |
| `instructions`                   | `""`     | Rollenprompt für den Agenten                                                  |
| `capabilities`                   | `[]`     | Aktivierte Capabilities (`dynamic_environment`, `web`, `skills` usw.)         |
| `tools`                          | `null`   | Optionale Freigabeliste, die sichtbare Tools nach exaktem Namen filtert       |
| `subagents`                      | `[]`     | Liste von Sub-Agent-Einträgen mit `markdown:` oder `agent:`                   |
| `mcp_servers`, `harness_plugins` | `null`   | IDs der gewählten MCP-Server (`null` übernimmt die Standardwerte) und Plugins |
| `tool_search`                    | `null`   | Optionale Konfiguration für die gruppierte Suche nach Tools                   |
