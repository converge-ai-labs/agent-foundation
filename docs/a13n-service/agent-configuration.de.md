---
title: Einen Agenten konfigurieren
description: Verwalte unveränderliche Agentenrevisionen, konfiguriere Tool-Berechtigungen und LLM-gestützte Risikoprüfungen, binde Sub-Agenten und Plugins ein und aktiviere die Kontextkomprimierung in Service.
---

Konfiguriere die Funktionen in einem Agentenentwurf in Console oder im [Agent Composer](agent-composer.md). Validiere und veröffentliche eine nummerierte Revision (`POST /api/v1/agents/{agent_id}/revisions`) und teste sie, bevor du sie als Standard festlegst.

## Agentenkonfiguration

<span id="configuration-fields"></span>

| Funktion                                   | Felder in `config` des Agenten                                                          | Anleitung                                                                |
| ------------------------------------------ | --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| Modell und Anweisungen                     | `model`, `instructions`, `model_settings`, `model_characteristics`                      | [Modelle](models.md)                                                     |
| Tools und Verbindungen                     | `toolsets`, `connection_tools`, `tool_search`                                           | [Tools und Verbindungen](tools.md)                                       |
| Skills                                     | `skills: [{skill_id, revision_id}]`                                                     | [Skills](skills.md)                                                      |
| Client-Tools und Fragen                    | `client_tools`, `user_questions`                                                        | [Client-Tools und Fragen](#client-tools-and-questions)                   |
| Delegation                                 | `subagents`                                                                             | [Sub-Agenten](#subagents)                                                |
| Risikoprüfung und Ersatzmodelle für Medien | `reviewer`, `media_understanding`                                                       | [Medienanalyse](models.md#media-understanding)                           |
| Ausgabeformat und Wiederholungsversuche    | `output_spec` (JSON Schema, `variants` oder `alternatives`), `retries: {tools, output}` | [Ausführungsoptionen](execution-options.md)                              |
| Standardumgebung                           | `default_environment_template_id` oder `default_environment_id`, `lazy_environment`     | [Ausführungsumgebungen](environments.md)                                 |
| Agent-Speicher und Kontextkomprimierung    | `memory`, `memory_mounts`, `background_compaction`                                      | [Agent-Speicher](memory.md), [Kontextkomprimierung](#context-compaction) |
| Laufzeit-Plugins                           | `plugins`                                                                               | [Plugins konfigurieren](#configure-plugins-in-console)                   |

Setze ein [Echtzeitmodell](realtime.md) als Hauptmodell für einen Sprachagenten ein. Wähle für Sub-Agenten, `reviewer` und `media_understanding` Modelle ohne Echtzeitmodus. Nutze Sub-Agenten im Modus `async` mit Textmodellen für Aufgaben, die während eines Anrufs im Hintergrund weiterlaufen können. Wenn das dynamische Starten von Sub-Agenten aktiviert ist, setze `subagents.dynamic.default_model` auf den Schlüssel eines Modells ohne Echtzeitmodus aus `allowed_models`.

## Tool-Berechtigungen

<span id="set-approvals-and-automatic-review"></span>

Setze `toolsets.<toolset>.tools.<tool>.permission` und `connection_tools[].permission` auf `allow`, `ask`, `review`, `deny` oder `inherit`. Über `permissions` kannst du den Wert für einzelne Tools überschreiben:

- **`ask`:** Pausiert den Run im Status `waiting` (`pending.approvals`).
- **`review`:** Das konfigurierte `reviewer`-Modell stuft das Risiko auf einer Skala von `low` bis `extra_high` ein. Service wendet dann deine Schwellenwerte an: Der Aufruf wird abgelehnt oder einer Person zur Freigabe vorgelegt. Standardmäßig lehnt Service `extra_high` ab und fragt bei einem Prüffehler nach.

Setze in der JSON-Konfiguration des Agenten `respect_mcp_annotations: true`, um bei Tools mit der Berechtigung `inherit` die Hinweise des MCP-Servers zu berücksichtigen. Tools mit `readOnlyHint: true` laufen ohne Freigabe. Andere Tools mit `destructiveHint: true` benötigen eine Freigabe. Liegt keiner der beiden Hinweise vor, gelten die Standardeinstellungen der jeweiligen Quelle. Die Option steht standardmäßig auf `false`. Explizite Berechtigungen haben immer Vorrang.

## Client-Tools und Fragen

Deklariere Tools, die deine Anwendung ausführt, in `client_tools`. Aktiviere `ask_user_question` mit `user_questions: true`:

```json
{
  "user_questions": true,
  "client_tools": [{
    "name": "open_ticket",
    "description": "Open a support ticket in the customer's CRM.",
    "parameters_json_schema": {
      "type": "object",
      "properties": {"title": {"type": "string"}},
      "required": ["title"]
    }
  }]
}
```

Beide Arten von Aufrufen pausieren den Run in `pending.calls`. Führe sie in deiner App aus oder beantworte dort die Fragen und [setze den wartenden Run fort](agents-and-runs.md#resume-a-waiting-run).

Setze `async_user_questions: true`, um `ask_user_question_async` bereitzustellen. Console zeigt offene Fragen über dem Eingabefeld an, während der Run weiterläuft. Setze für ein Tool deiner Anwendung `"mode": "async"` im zugehörigen `client_tools`-Eintrag. Sende die Ergebnisse an den [Endpunkt für Antworten auf Tool-Ausführungen](execution-options.md#retained-tool-executions). Beide Funktionen musst du ausdrücklich aktivieren. Der Standardmodus für Client-Tools und der abschließende Ausgabetyp `output.kind: "client_tool"` sind blockierend.

## Sub-Agenten

Binde Agenten aus dem Workspace als Sub-Agenten im Modus `async` oder `inline` ein. Standardmäßig gilt `async`: Mit [asynchronen Delegationstools](../a13n-harness/delegation-and-codeact.md#asynchronous-children) entstehen eigene Threads in derselben Sitzung. Optional kannst du mit `spawn_subagent` weitere Sub-Agenten bei Bedarf starten:

```json
{
  "subagents": {
    "mode": "async",
    "named": {
      "researcher": {
        "agent_id": "ap_...",
        "description": "Finds and summarizes sources.",
        "usage_limits": {"request_limit": 20},
        "environment": {"mode": "shared"}
      }
    },
    "dynamic": {"enabled": true}
  }
}
```

Setze `environment.mode` für asynchrone Delegationsbeziehungen auf `"shared"`, `"dedicated"` (mit `template_id`) oder `"none"`.

## Kontextkomprimierung

Die synchrone Kontextkomprimierung und die automatische Wiederherstellung bei einem Kontextüberlauf sind standardmäßig aktiv. Aktiviere unter **Advanced → Context compaction** die nicht blockierende Zusammenfassung im Hintergrund:

```json
{"background_compaction": {"enabled": true, "blocking_threshold": 0.95}}
```

## Plugins in Console konfigurieren

Wähle unter **Capabilities → Plugins → Add plugin** eine Plugin-Factory aus, die der Betreiber in `plugins.keys` aktiviert hat (`GET /api/v1/plugins`). Gib der Instanz einen eindeutigen Namen, konfiguriere die Einstellungen und speichere die Revision.

## Medien zwischen Tools weitergeben

Aktiviere die private Objektbibliothek für den Thread (`{"toolsets": {"object_store": {"enabled": true}}}`). Screenshots und binäre Tool-Ausgaben erhalten so `a13n-object://obj_...`-Referenzen (`asset_ref`, `asset_store`, `asset_list`, `asset_info`, `asset_delete`). Über den [Transport per Objektreferenz](../a13n-harness/capabilities.md#object-reference-transport) gelangen sie direkt zu Base64-fähigen MCP-Tools, die du dafür freigeschaltet hast (`config.object_ref_tools`). Die Base64-Daten müssen dafür nicht über die Modell-Tokens laufen.
