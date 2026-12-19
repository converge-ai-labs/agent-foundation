---
title: Bewährte Konfigurationsrezepte
sidebarTitle: Konfigurationsrezepte
description: Gebrauchsfertige YAML-Beispiele für Harness UI mit Standard-Agent, Reasoning- und Kontextbudgets, eigenen Gateways, Sub-Agents, Shell-Prüfung, MCP und Skills.
---

Ermittle mit `a13n-harness-ui config path` den Pfad deiner Hauptkonfiguration (standardmäßig `~/.a13n-harness-ui/a13n-harness-ui.yaml`). Wende die folgenden Rezepte relativ zu diesem Verzeichnis an und prüfe die Konfiguration mit `a13n-harness-ui config validate`.

## Standard-Agent, Model oder Kontextbudget ändern

Lege in `a13n-harness-ui.yaml` den Standard-Agent für neue Gespräche fest (`defaults: {agent: agent-coder}`). Speichere einen API-Schlüssel (`a13n-harness-ui auth key set key-primary`) und lege unter `models/` eine Datei für das Model ab:

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  credential_ref: key-primary # or env: OPENAI_API_KEY
settings:
  thinking: high
model_characteristics:
  context_window_tokens: 128000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

Setze in der Agent-YAML (`agents/coder.yaml`) `model: model-primary`. Falls für das Project ein anderes Model gespeichert ist, setze es in der TUI mit `/model default` zurück.

## Ein OpenAI-kompatibles Gateway verbinden

Verwende `openai-chat:` oder, wenn das Gateway es unterstützt, `openai-responses:` und hinterlege die Endpunkt-URL unter `model_configuration.base_url`:

```yaml title="models/compatible.yaml"
schema_version: "1"
kind: model
id: model-compatible
name: Compatible API
route: openai-chat:your-model-id
authentication:
  kind: api_key
  credential_ref: key-compatible
model_configuration:
  base_url: https://api.example.com/v1
settings: {}
```

## Shell-Prüfung konfigurieren

Lass ein separates Model oder TypeSafe Jev Aufrufe von `environment.shell_exec` sowohl im Haupt-Run als auch in untergeordneten Runs vor der Ausführung bewerten. Siehe [Kurzkonfiguration für die Shell-Prüfung](configuration.md#shell-review-shortcut):

```yaml title="a13n-harness-ui.yaml — merge into security"
security:
  shell_review:
    enable: true
    risk_threshold: extra_high
    model: model-review
    on_flagged: approval_required
    on_error: allow
```

Wenn du TypeSafe Jev als `model-review` einsetzen willst, speichere ein Model mit `route: typesafe:jev-latest` und `authentication: {kind: api_key, env: TYPESAFE_API_KEY}`.

## MCP-Tool-Annotationen für Freigaben nutzen

Füge dem Agenten die Berechtigungs-Capability hinzu, damit er vor Aufrufen von Tools nachfragt, die der MCP-Server als destruktiv kennzeichnet. Hat der Agent bereits eine `ToolPermissionsCapability`, ergänze sie um diese Einstellung:

```yaml
capabilities:
  - capability: ToolPermissionsCapability
    configuration:
      respect_mcp_annotations: true
```

Die Einstellung steht standardmäßig auf `false`. Ist sie aktiv, erlauben die geerbten Berechtigungen Tools mit `readOnlyHint: true` und fragen vor Tools mit `destructiveHint: true` nach, sofern diese nicht auch als schreibgeschützt markiert sind. Andere Tools behalten die Vorgaben ihrer Quelle. Server-Annotationen sind Hinweise; setze deine Richtlinien mit expliziten Regeln durch.

## Integrierte Sub-Agents, MCP-Server und Skills aktivieren

- **Integrierte Sub-Agents (`explorer`, `code-reviewer`, `executor`):** Ergänze `a13n-harness-ui.yaml` um `subagents: {include: [explorer, code-reviewer]}`. `[]` deaktiviert die automatische Aufnahme. Prüfe die Auswahl mit `a13n-harness-ui config subagents --format json`.
- **MCP-Server und Skills für einen Agenten:** Registriere `mcp/docs.yaml` (siehe [MCP-Anleitung](mcp.md)) und ergänze `mcp_servers` sowie `skills` in der Agent-YAML. Lege `SKILL.md` unter `.agents/skills/<name>/` ab (siehe [Skills](skills-and-content-plugins.md)):

```yaml title="agents/coder.yaml — merge into existing Agent"
mcp_servers: [mcp-docs]
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: true}
  - capability: skills
    configuration: {}
```

## Anzeige, Tool-Timeouts und Projects mit mehreren Wurzeln anpassen

```yaml title="a13n-harness-ui.yaml — merge into display and tools"
display:
  theme: dark
  mode: detailed
  show_status: true
  max_tool_result_lines: 15
  max_tool_argument_chars: 8192
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 300
  enable_codeact: true
```

Für Workspaces mit mehreren Repositories legst du die Wurzelverzeichnisse in der gewünschten Reihenfolge unter `projects/*.yaml` fest (siehe [Projects](environments-and-projects.md#project-file-reference)). Greift eine Änderung nicht, prüfe `config path`, führe `config validate` aus, suche mit `/status` nach Überschreibungen und starte einen neuen Run. Bei ungültigen Änderungen bleibt die bisher gültige Konfiguration aktiv; lass das Datenverzeichnis unverändert.
