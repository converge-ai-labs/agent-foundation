---
title: Skills und Content Plugins
description: Erweitere deinen Agenten um wiederverwendbare Anleitungen als Skills und verteile Sub-Agent-Teams und Workflows als Content Plugins über Git.
---

Ein **Skill** bündelt eine wiederverwendbare Anleitung in einem Verzeichnis mit einer Datei namens `SKILL.md`. Skills werden bei Bedarf geladen. Das Model sieht zuerst kurze Katalogbeschreibungen und liest die vollständige `SKILL.md` erst, wenn eine passende Aufgabe ansteht.

Ein **Content Plugin** bündelt mehrere Skills und spezialisierte Sub-Agent-Rollen in einem versionierten Git-Repository. Jedes Teammitglied kann es mit einem Befehl installieren.

## Skills aktivieren

Achte darauf, dass in der YAML-Konfiguration deines aktiven Agenten unter `agents/` die Capability `skills` eingetragen ist:

```yaml title="agents/default.yaml"
capabilities:
  - capability: dynamic_environment
  - capability: skills
    configuration:
      roots: []  # Automatically discover from project and user directories
```

Prüfe die Konfiguration:

```bash
a13n-harness-ui config validate
```

Starte die TUI (`a13n-harness-ui`). Gib im Eingabefeld `$` ein, um die interaktive Skill-Auswahl zu öffnen, oder rufe einen Skill direkt beim Namen auf:

```text
Use $harness-ui-configuration to review how Model configuration files are structured.
```

Zu Beginn der Ausführung prüft der Agent den ausgewählten Skill-Katalog, liest mit seinen Datei-Tools die vollständige `SKILL.md` und folgt der dort beschriebenen Anleitung.

### Deinen ersten Skill schreiben

Für einen eigenen Skill brauchst du nur einen Ordner und eine Markdown-Datei. Lege auf dem Host `~/.agents/skills/change-summary/SKILL.md` an:

```markdown title="~/.agents/skills/change-summary/SKILL.md"
---
name: change-summary
description: Summarize code changes and git commits cleanly for pull request reviews.
---

When asked to summarize code changes, structure your output into three distinct sections:

1. **Architectural Intent**: High-level summary of what changed and why.
2. **Key Modifications**: Grouped bullet points covering altered modules and interfaces.
3. **Validation & Risks**: List of tests executed, edge cases considered, and potential regressions.

Ask clarifying questions if git diff context is incomplete rather than assuming behavior.
```

Starte einen neuen Run in der TUI, gib `$change-summary` ein und füge einen Git-Diff hinzu. Der Agent verwendet deine Anleitung direkt zur Gliederung seiner Antwort.

Soll ein Skill nur in einem bestimmten Repository gelten, lege ihn unter `<project-root>/.agents/skills/change-summary/SKILL.md` ab.

## Ein Content Plugin installieren

Content Plugins bündeln Skills und in Markdown definierte Sub-Agents in einem Git-Repository.

1. Suche ein Git-Repository mit einem gültigen Plugin-Manifest.
2. Installiere das Plugin über die CLI:

```bash
a13n-harness-ui plugin install https://github.com/example-org/team-agent-plugins.git
```

Wenn du ein Plugin während der Entwicklung aus einem lokalen Verzeichnis installieren willst, übergib stattdessen dessen Dateisystempfad:

```bash
a13n-harness-ui plugin install /path/to/my-plugin-repo
```

Prüfe die Installation:

```bash
a13n-harness-ui plugin list --format json
```

Die Skills des Plugins erscheinen sofort in der `$`-Autovervollständigung der TUI und WebUI.

## Mitgelieferte Sub-Agents nutzen

Content Plugins können auch spezialisierte Markdown-Sub-Agents bereitstellen, etwa für Sicherheitsaudits, Dokumentation oder Code-Reviews. Um einen solchen Sub-Agent deinem Haupt-Agent zuzuordnen, verweise in dessen YAML auf seine ID:

```yaml title="agents/default.yaml"
subagents:
  - markdown: subagent-security-reviewer
```

Prüfe die Konfiguration mit `a13n-harness-ui config validate`. Dein Haupt-Agent kann nun spezialisierte Aufgaben an diese Sub-Agent-Rolle delegieren.

## Ein Content Plugin entfernen

Deinstalliere ein Plugin und entferne seine installierten Dateien aus der lokalen Umgebung:

```bash
a13n-harness-ui plugin uninstall plugin-review
```

Prüfe, ob das Plugin nicht mehr in `a13n-harness-ui plugin list` erscheint.

## Ein Repository für ein Content Plugin anlegen

Für ein verteilbares Content Plugin legst du folgende Struktur an:

1. Erstelle `.agents/plugins/marketplace.yaml` im Wurzelverzeichnis deines Git-Repositorys:

```yaml title=".agents/plugins/marketplace.yaml"
schema_version: "1"
name: Team Workflows
plugins:
  - path: ./plugins/engineering
```

2. Erstelle das Plugin-Manifest unter `plugins/engineering/.a13n-plugin/plugin.yaml`:

```yaml title="plugins/engineering/.a13n-plugin/plugin.yaml"
schema_version: "1"
kind: content_plugin
id: plugin-engineering-tools
name: Engineering Workflows
version: "1.0.0"
description: Standardized engineering review skills and specialized auditor subagents.
skills: ./skills
subagents: ./subagents
```

3. Lege die Skill-Verzeichnisse unter `plugins/engineering/skills/` ab (zum Beispiel `skills/change-summary/SKILL.md`) und die Markdown-Dateien der Sub-Agents unter `plugins/engineering/subagents/`.

Committe die Dateien in Git und gib die Repository-URL an dein Team weiter.

### Marketplace-Felder

| Feld             | Beschreibung                                     | Anforderung                |
| :--------------- | :----------------------------------------------- | :------------------------- |
| `schema_version` | Version des Manifestformats                      | Muss `"1"` sein            |
| `name`           | Lesbarer Name der Marketplace-Sammlung           | 1–256 Zeichen              |
| `plugins`        | Liste relativer Pfade zu den angebotenen Plugins | Mindestens ein Plugin-Pfad |

### Manifestfelder

| Feld             | Beschreibung                                               | Anforderung                                       |
| :--------------- | :--------------------------------------------------------- | :------------------------------------------------ |
| `schema_version` | Version des Plugin-Manifestformats                         | Muss `"1"` sein                                   |
| `kind`           | Plugin-Typ                                                 | Muss `content_plugin` sein                        |
| `id`             | Eindeutige alphanumerische Kennung mit Bindestrichen       | Kleinschreibung, z. B. `plugin-engineering-tools` |
| `name`           | Anzeigename in den Menüs                                   | 1–256 Zeichen                                     |
| `version`        | Semantische Version                                        | z. B. `"1.0.0"`                                   |
| `description`    | Kurzbeschreibung der bereitgestellten Funktionen           | 1–4096 Zeichen                                    |
| `skills`         | Relatives Verzeichnis mit Skill-Unterverzeichnissen        | Optional, wenn Sub-Agents vorhanden sind          |
| `subagents`      | Relatives Verzeichnis mit Sub-Agent-Definitionen als `.md` | Optional, wenn Skills vorhanden sind              |

## Automatische Quellen und Vorrang

Bei mehreren Skills mit demselben Namen verwendet Harness UI eine feste Reihenfolge:

1. Ausdrückliche Pfade in `capabilities.skills.configuration.roots` (höchster Vorrang).
2. Arbeitsverzeichnisse des Projects: `<project-root>/.agents/skills/`.
3. Installierte Content Plugins in der Reihenfolge ihrer Registrierung.
4. Globale Skills des Nutzers: `~/.agents/skills/`.
5. Integrierte Konfigurations-Skills des Systems (niedrigster Vorrang).

So haben bei der Arbeit in einem Project die Regeln des Repositorys Vorrang vor den Nutzer- und Systemvorgaben.

## Eigene Skill-Wurzelverzeichnisse

Wenn du ein Skill-Verzeichnis außerhalb der Standardpfade einbinden willst, gib seinen absoluten Pfad in der Capability-Konfiguration deines Agenten an:

```yaml
capabilities:
  - capability: skills
    configuration:
      roots:
        - /shared/enterprise/team-skills
```

Harness UI indiziert das Verzeichnis zur Laufzeit und nimmt seine Skills in den Katalog auf.

## Integrierter Konfigurations-Skill

Harness UI liefert den integrierten Skill `harness-ui-configuration` mit. Er stellt dem Agenten Dokumentation und Konfigurationsindizes offline zur Verfügung.

Mit `$harness-ui-configuration` kann der Agent die Anleitung zur installierten Version nachschlagen, etwa um einen Modellanbieter einzurichten, YAML-Parameter zu bearbeiten oder Ausführungsrichtlinien anzupassen.

## Datei-Mounts für Nutzer-Skills und Plugins

Bei aktivierten Skills stellt Harness UI `~/.agents/skills` über einen eigenen schreibgeschützten Datei-Mount bereit. Der Agent kann deine Anleitungen lesen, ohne allgemeinen Zugriff auf dein Home-Verzeichnis zu erhalten. Installierte Content Plugins werden ebenfalls in separaten schreibgeschützten Mounts eingebunden.

## Fehler bei der Skill-Erkennung beheben

Wenn ein eigener Skill nicht in der Autovervollständigung erscheint:

1. **Capability prüfen:** Prüfe, ob die YAML-Datei deines aktiven Agenten `capability: skills` enthält.
2. **YAML validieren:** Führe `a13n-harness-ui config validate` aus, um Syntaxfehler zu finden.
3. **Verzeichnisstruktur prüfen:** Achte auf die Großschreibung von `SKILL.md` und darauf, dass die Datei in einem benannten Ordner liegt, etwa `my-skill/SKILL.md`.
4. **Vorrang prüfen:** Wird ein anderer Skill mit demselben Namen ausgewählt, prüfe anhand der obigen Reihenfolge, welches Verzeichnis Vorrang hat.
