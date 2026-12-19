---
title: Tools und Erweiterungstypen
description: Vergleiche Skills, Content Plugins, MCP-Server, Connectors und Python-Harness-Plugins und wähle die passende Erweiterung für deine Arbeitsoberfläche.
---

Kläre zuerst, wer das neue Tool bereitstellt, das du einem Agenten geben willst. Die meisten integrierten Funktionen sind **Capabilities**, die du in der Agent-YAML auswählst. Externe Server bindest du per **MCP** an. Die Ausführungsumgebung bestimmt, wo Datei- und Shell-Operationen laufen.

| Ziel                                                | Konfiguration                      | Anleitung                                                   |
| --------------------------------------------------- | ---------------------------------- | ----------------------------------------------------------- |
| Dateien lesen oder Befehle ausführen                | `dynamic_environment` am Agent     | [Dateien und Shell](#files-and-shell)                       |
| Über den Modellanbieter suchen oder Bilder erzeugen | Native Tool-Capabilities           | [Native Tools](native-and-web-tools.md)                     |
| Einen externen Tool-Server verbinden                | MCP-Ressource und deren Auswahl    | [MCP einrichten](mcp.md)                                    |
| Wiederverwendbare Anweisungen ergänzen              | Skills oder Markdown-Sub-Agents    | [Skills und Content Plugins](skills-and-content-plugins.md) |
| Ausführungsrechner oder Isolation ändern            | Profil für die Ausführungsumgebung | [Ausführungsumgebungen](environments-and-projects.md)       |
| Installierte Python-Middleware hinzufügen           | Harness-Plugin-Ressource           | [Plugin-Dateien](#harness-plugin-and-run-extension-files)   |

Nutze [Connectors](connectors.md) für instanzweite WebUI-Konten. Konkrete Dienstintegrationen wie GitHub haben eine private Kontoeinrichtung und werden neuen Haupt-Runs der WebUI automatisch hinzugefügt. Die Unterstützung für Remote-MCP im Connector-SDK ist eine Entwicklerbibliothek. Beliebige MCP-Server gehören in die separate MCP-Konfiguration. Per Datei definierte MCP-Server bleiben Ressourcen, die du für den Agenten explizit auswählst, auch im Terminal.

## Agent-Capabilities

Verwende einen bestehenden [Agent](agents-and-subagents.md#create-an-agent-from-files). Finde mit `a13n-harness-ui config path` seine Konfiguration. Bearbeite die passende Datei unter `agents/`, das neben der als `configuration_path` ausgegebenen Haupt-YAML liegt.

1. Ergänze den benötigten Eintrag in der `capabilities`-Liste des Agenten. Lass andere Einträge unverändert und bearbeite einen bestehenden Eintrag derselben Capability an Ort und Stelle.
2. Hinterlege die Einstellungen unter `configuration` der jeweiligen Capability.
3. Führe `a13n-harness-ui config validate` aus. Prüfe neben `valid` auch `capability_warnings`. Eine gewöhnliche Capability, die nicht verfügbar oder ungültig ist, kann übersprungen werden, während die übrige Konfiguration nutzbar bleibt.
4. Starte ein neues Gespräch und bitte den Agenten, die Funktion zu verwenden. Prüfe das tatsächliche Tool-Ergebnis. Mit einem Test-Prompt, der das Tool aufruft, prüfst du nach der Validierung auch die Verbindung und die Model-Unterstützung.

Die installierte Capability gibt ihr Einstellungsschema vor. Die YAML-Datei wählt die Implementierung über ihren Katalogschlüssel aus. Sie installiert keinen Python-Code und importiert keine beliebigen Module. Berechtigungs- und Prüf-Capabilities stehen in der gewöhnlichen Auswahl nicht zur Verfügung. Konfiguriere die Shell-Prüfung stattdessen wie unten beschrieben in der Hauptdatei. Explizit verfasste Berechtigungsrichtlinien bleiben gültig.

### Dateien und Shell

Ergänze die Agent-Datei um diesen Ausschnitt:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

Wähle eine [Ausführungsumgebung](environments-and-projects.md) mit den erforderlichen Datei- oder Shell-Operationen. Bitte dann den Agenten, das Arbeitsverzeichnis aufzulisten, bevor du Änderungen beauftragst. Tools benötigen die Capability und eine Ausführungsumgebung, die den Vorgang unterstützt. Globale Tool-Schalter in der Hauptdatei können sie instanzweit abschalten.

Die Liste `tools` am Agent filtert sichtbare Tools zusätzlich nach exaktem Namen. Verwende das [Beispiel für einen schreibgeschützten Helfer](agents-and-subagents.md#write-a-markdown-subagent), um nur `glob`, `grep`, `ls` und `view` freizugeben.

### Shell-Prüfung

Um Shell-Anfragen zu prüfen, ergänze die **Hauptdatei** `a13n-harness-ui.yaml` um diesen Ausschnitt. `model-review` muss auf ein vorhandenes Model verweisen:

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

Validiere die Einstellungen und teste die Richtlinie in einem neuen Run. Die Prüffelder in der Hauptdatei überschreiben die entsprechenden Einstellungen zur Shell-Prüfung; andere Agent-Regeln bleiben erhalten. `enable: false` lässt explizit formulierte Agent-Richtlinien unverändert. Die Shell-Prüfung bewertet Anfragen, die Ausführungsumgebung sorgt für die Isolation. Das [Rezept zur Shell-Prüfung](configuration-recipes.md#configure-shell-review) erläutert Freigaben, Fehlerregeln und die Anbindung von Guardian.

### Kontextverwaltung

Füge diese Einträge hinzu, wenn der Agent den Kontext überwachen, für eine Übergabe zusammenfassen und lange Verläufe kompakt halten soll:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

Lege das Kontextbudget einmal unter `model_characteristics` des Models fest; siehe [Model-Budgets](models-and-authentication.md). Mit `runtime_context.configuration.context_window_tokens` überschreibst du das Budget, das dem Agenten gemeldet wird. Mit `compaction.configuration.trigger_tokens` überschreibst du den Auslöser für die Kompaktierung des Verlaufs.

Für Übergaben gibt es unter `handoff.configuration` zwei Einstellungen für Erinnerungen. `summary_reminder_tokens` legt die Token-Zahl für Erinnerungen nach Tool-Ergebnissen fest (`0` für jeden Stapel, `null` zum Abschalten). `new_task_summary_reminder_threshold` überschreibt den [instanzweiten Schwellenwert für neue Aufgaben](webui.md#organize-projects-and-work-in-a-conversation) als Bruchteil, etwa `0.75`. `null` schaltet Erinnerungen an neue Aufgaben für diesen Agent ab. Mit `include_summary_reminder: false` deaktivierst du beide Erinnerungen, während das Tool `summarize` verfügbar bleibt.

### Schleifen aus wiederholten Aktionen

Die Schleifenerkennung ist optional. Ergänze die Agent-Datei um die native Capability:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge` bittet das Model nach wiederholten Aufrufen, identischen Ergebnissen, abwechselnden Aufrufen oder wiederholtem Text, anders vorzugehen. Mit `action: error` schlägt der Run bei Erkennung fehl. Bei erwarteten Polling-Aufrufen erhöhe die Schwellenwerte oder das Beobachtungsfenster oder setze `repeated_call_threshold: null` und `repeated_result_threshold: null`. Die Erkennung beobachtet Aufrufe auf Model-Ebene; interne Host-Aufrufe von CodeAct liegen außerhalb ihres Bereichs. Die Zählung beginnt bei jedem nativen Modellversuch neu, auch bei Fortsetzung und Wiederherstellung. Nutze für ein hartes Budget weiterhin Nutzungslimits. Vorgaben und Python-Komposition findest du unter [Harness-Schleifenerkennung](../a13n-harness/capabilities.md#detect-repeated-action-loops).

### Aufgaben, Fragen und CodeAct

Harness UI ergänzt standardmäßig `file_context` und `working_state`. Wenn die globalen Schalter aktiv sind, kommen `user_interaction` und `codeact` hinzu. Weitere Funktionen wie Skills, Webzugriff, Übergabe und proaktive Kompaktierung müssen für den Agenten ausgewählt werden. Die [Kontextwiederherstellung](configuration.md#context-recovery) ist unabhängig von der proaktiven Kompaktierung standardmäßig aktiviert.

| Funktion             | Konfiguration                                                                                         | Prüfung                                                                                |
| -------------------- | ----------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| Aufgaben und Notizen | Standardmäßig `working_state`; explizites `configuration: {notes_enabled: false}` schaltet Notizen ab | Frage nach einer Aufgabenliste. F2 zeigt gespeicherte Aufgabendaten.                   |
| Strukturierte Fragen | `tools.enable_ask_user_question` in der Hauptdatei                                                    | Eine Frage kann die Ausführung bis zu deiner Antwort anhalten.                         |
| CodeAct              | `tools.enable_codeact` in der Hauptdatei                                                              | Der Agent kann zugelassene Tool-Aufrufe mit `run_code` oder `run_program` kombinieren. |

Die Schalter für Fragen und CodeAct gelten auch für explizite Agent-Auswahlen. CodeAct führt eingeschränktes Python aus und nutzt für Seiteneffekte die Tools mit ihren bestehenden Berechtigungen. `store`, `load` und `forget` verwalten expliziten JSON-Zustand; gespeicherte Schlüsselnamen erscheinen im Kontext. Wenn du andere Zustandsgrenzen benötigst, konfiguriere `max_state_bytes` und `max_state_entries` in der Capability `codeact`. Siehe [globale Tool-Einstellungen](configuration.md#built-in-tools-and-subagents) und [Fragen beantworten](everyday-use.md#approvals-and-questions).

## Native Suche und Bildgenerierung

Nutze das [Rezept für native Suche und Bildgenerierung](native-and-web-tools.md#native-search-and-image-generation), wenn der Modellanbieter das Tool bereitstellt. Diese Agent-Auswahlen sind von den Anbietern für Websuche und Scraping auf dem Host getrennt.

## MCP-Server

Folge [MCP einrichten](mcp.md), um eine Serverressource anzulegen, ihre ID auszuwählen und einen Tool-Aufruf zu testen. Lege zuerst die Datei an und wähle dann den Server aus.

### MCP-Feldreferenz

Die [MCP-Feldreferenz](mcp.md#mcp-field-reference) beschreibt Befehle, HTTP, Authentifizierung und Verbindungsdauer.

## Skills

Unter [Skills und Content Plugins](skills-and-content-plugins.md) erfährst du, wie du eine wiederverwendbare Anleitung oder Referenz hinzufügst. Wähle die Capability `skills` und stelle die Quelle über die Ausführungsumgebung bereit. Die Skill-Erkennung stellt dem Agenten Lesematerial zur Verfügung. Für die Ausführung gelten seine konfigurierten Tools und Berechtigungen.

## Content Plugins

Content Plugins bündeln bearbeitbare Skills und Markdown-Sub-Agents. [Installiere ein Paket](skills-and-content-plugins.md#install-a-content-plugin), wähle den benötigten Inhalt aus und probiere ihn in einem neuen Run aus. Die [Deinstallation](skills-and-content-plugins.md#remove-a-content-plugin) entfernt das installierte Verzeichnis einschließlich lokaler Änderungen. Für ein eigenes Paket nutze das [Repository-Format](skills-and-content-plugins.md#author-a-content-plugin-repository).

## Dateien für Harness Plugins und Run Extensions

Mit diesen Ressourcen wählst du installierte Python-Integrationen aus. Installiere die Integration zuerst in derselben Python-Umgebung wie Harness UI. Entnimm ihren Factory-Schlüssel und das Konfigurationsschema der Integrationsdokumentation.

1. Lege neben der ausgewählten Haupt-YAML unter `extensions/` eine Ressourcendatei an.
2. Wähle die Ressourcen-ID in den passenden Agent-, Project- oder globalen Vorgaben aus.
3. Führe `a13n-harness-ui config validate` aus und behebe Fehler durch fehlende Factorys oder ungültige Konfiguration.
4. Starte einen neuen Thread mit dieser Auswahl und teste das dokumentierte Verhalten der Integration.

Nutze die folgende Vorlage. Ersetze `vendor.memory` und `configuration` durch Factory-Schlüssel und Einstellungen deiner installierten Integration:

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

Ergänze für diese Ressource den Agenten um `harness_plugins: [plugin-memory]` und erhalte andere ausgewählte IDs. Bestehende Threads behalten ihre gespeicherte Plugin-Auswahl. Eine neue Vorgabe für die Erstellung ändert nur künftige Threads.

| Ressourcen-`kind`           | ID-Präfix      | Pflichtschlüssel der Implementierung | Einstellungen                                                                 | Auswahl                                                                                |
| --------------------------- | -------------- | ------------------------------------ | ----------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`      | `plugin_key`                         | `configuration`, Standard `{}`                                                | Agent oder `defaults.harness_plugins` in der Hauptdatei                                |
| `environment_run_extension` | `extension-`   | `extension_key`                      | `configuration`, Standard `{}`                                                | Project oder `defaults.environment_run_extensions` in der Hauptdatei, für neue Threads |
| `environment_profile`       | `environment-` | `provider_key`, `adapter_key`        | `provider_configuration`, `adapter_configuration`, jeweils standardmäßig `{}` | Auswahl der Ausführungsumgebung                                                        |

Alle drei benötigen außerdem `schema_version: "1"`, `kind`, `id` und `name`. Verwende die Zugangsdaten-Referenzen der Integration, damit keine Schlüssel im Klartext in YAML-Dateien landen. Siehe [eigene Profile für Ausführungsumgebungen](environments-and-projects.md#custom-environment-profiles) zur Anbieterkonfiguration.
