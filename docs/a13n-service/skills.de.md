---
title: Skills
description: Importiere wiederverwendbare SKILL.md-Pakete aus Archiven oder GitHub-Repositories in Service-Workspaces, lege Skill-Revisionen für Agents fest und wähle den Bereitstellungsmodus.
---

Mit einem Skill bekommt ein Agent wiederverwendbare Anleitungen und Begleitdateien. Der Agent sieht einen kurzen Katalogeintrag und liest bei Bedarf die passende `SKILL.md`. Hier erstellst du einen Skill für Release Notes aus einer lokalen Datei und setzt ihn in einem Run ein.

Für den Import brauchst du die Workspace-Berechtigung `write`. Um einen importierten Workspace-Skill zu laden, braucht der Agent eine [primäre Ausführungsumgebung](environments.md). Konfiguriere die für den Ablauf nötigen [Tools](tools.md) separat. Wie der Katalog und das Lesen bei Bedarf funktionieren, beschreibt [Skills in Harness](../a13n-harness/skills.md).

## Integrierte Skills

Damit ein Agent Service-Betriebsabläufe kennt, wähle im Abschnitt **Skills** des Agents **platform-operations** aus und speichere eine Revision. Das zugehörige Fragment der Agent-Konfiguration lautet:

```json
{"builtin_skills": ["platform-operations"]}
```

Aktiviere zusätzlich zum Skill die passenden [Plattform-Tools](tools.md#platform-tools). Der Skill liefert die Anleitung; über die Toolsets erhält der Agent die Berechtigungen zur Ausführung.

`GET /api/v1/builtin-skills` listet die zum Release gehörenden Skills auf. Öffne einen Skill in der Console, um `SKILL.md`, Referenzen und den Deployment-Katalog zu durchsuchen, den Quelltext in der Vorschau zu lesen oder das ZIP-Archiv herunterzuladen. Integrierte Skills werden mit dem Deployment aktualisiert. Sie haben weder eine Workspace-ID noch einen eigenen Revisionsverlauf. Das Plattformpaket enthält `schemas/agent-config.json` und `instance/catalog.json`.

Alle Agents, auch angepasste Kopien und dynamisch erzeugte Sub-Agents, lesen ausgewählte integrierte Skills mit autorisierten Datei-Tools aus den schreibgeschützten Host-Mounts unter `/platform-skills` und `/platform-instance`. Eine primäre Ausführungsumgebung ist dafür nicht erforderlich. Importierte Workspace-Skills werden über `skill_sync` in die primäre Ausführungsumgebung synchronisiert. Ausgewählte integrierte und importierte Skills müssen unterschiedliche deklarierte Namen haben.

## Paketformat

Lege ein Verzeichnis für das Paket an und speichere dort diese Datei als `SKILL.md`:

```markdown title="SKILL.md"
---
name: release-notes
description: Write release notes from a supplied list of merged pull requests.
---

# Release notes

1. Read the supplied pull-request titles and descriptions.
2. Group changes under Features, Fixes, and Maintenance; omit empty groups.
3. Write one concise bullet per change and include its supplied PR number.
4. Ask for missing source details instead of inventing changes or PR numbers.
```

Erstelle das ZIP-Archiv in diesem Verzeichnis mit Python 3:

```sh
python -m zipfile -c release-notes.zip SKILL.md
```

Du kannst Begleitdateien ins Paket aufnehmen und sie aus `SKILL.md` über relative Pfade referenzieren. Lege `SKILL.md` im Stamm des Archivs oder in seinem einzigen Verzeichnis auf oberster Ebene ab. Die Datei muss UTF-8-kodiert sein und YAML-Frontmatter mit `name` und `description` enthalten.

Der deklarierte Name dient zugleich als Name für das Modell und als Verzeichnisname. Verwende einen portablen Namen wie `release-notes`: maximal 255 UTF-8-Bytes, keine Pfadtrennzeichen, weder `.` noch `..`, keine reservierten Gerätenamen und keine reservierten Zeichen für Dateinamen.

| Paketlimit       | Maximalwert |
| ---------------- | ----------- |
| Dateien          | 1000        |
| Einzelne Datei   | 8 MiB       |
| Entpacktes Paket | 32 MiB      |
| `SKILL.md`       | 256 KiB     |
| Relativer Pfad   | 1024 Bytes  |

Archivdateien müssen relative Pfade verwenden und entweder unkomprimiert oder mit Deflate komprimiert sein. Links und verschlüsselte Einträge werden abgelehnt. Für den Upload-Endpunkt gilt ein separates Größenlimit: `objects.upload_bytes` (standardmäßig 8 MiB).

## Einen Skill hinzufügen

1. Öffne in der Console **Skills → Import skill** und wähle `release-notes.zip`. Alternativ kannst du ein Verzeichnis aus einem öffentlichen GitHub-Repository importieren.
2. Öffne den Agenten, wähle den importierten Skill aus und speichere eine Revision. Beim Speichern wird die genaue Skill-Revision festgeschrieben.
3. Starte ein Gespräch mit einer [primären Ausführungsumgebung](environments.md). Gib dem Agenten einige Beschreibungen zusammengeführter PRs und bitte ihn, `release-notes` zu verwenden.
4. Prüfe den Run: Der Agent sollte `SKILL.md` lesen und aus deiner Eingabe gruppierte Release Notes erstellen.

Für eine HTTP-Integration [lade zuerst das ZIP-Archiv hoch](files-and-webhooks.md#uploads) und speichere die zurückgegebene `upload_id`. Sende folgenden Body an `POST /api/v1/skills` und ersetze `upl_...` durch diese ID:

```json
{"source": {"kind": "upload", "upload_id": "upl_..."}}
```

Alternativ kannst du in `source` dein öffentliches Repository, die gewünschte Ref und das Verzeichnis angeben:

```json
{"source": {"kind": "github", "repository": "owner/repo", "ref": "main", "path": "skills/release-notes"}}
```

Service greift anonym auf GitHub zu und hält den aufgelösten Commit fest. Lässt du `ref` weg, verwendet Service den Standardbranch; ohne `path` verwendet er das Stammverzeichnis des Repositories. Gibst du optional `commit` an, muss der aufgelöste Commit exakt übereinstimmen. Andernfalls erhältst du `409 conflict` mit dem Grund `commit_mismatch`. Für jede Anfrage an GitHub gilt das Zeitlimit `control.import_timeout`.

Um eine Quelle vor dem Anlegen des Skills zu prüfen, sende denselben Body an `POST /api/v1/skills/validate`. Der Endpunkt gibt das validierte Manifest zurück: Name, Beschreibung, Dateien, Größen, Digest und aufgelöste Quelle. Er speichert das Paket nicht. Die GitHub-Validierung wird weiterhin auf das Upload-Budget des Aufrufers angerechnet.

Bewahre die `id` des erstellten Skills (`sk_...`) für URLs und die Agent-Konfiguration auf. Name und Beschreibung der Ressource stammen standardmäßig aus dem Frontmatter des Pakets. Für die Anzeige kannst du beide überschreiben. Der für das Modell sichtbare Name stammt immer aus der festgeschriebenen `SKILL.md`. Eine Änderung des Anzeigenamens ändert den Namen im Modellkatalog nicht.

## Revisionen

So aktualisierst du den Ablauf:

1. Bearbeite das Paket und importiere es über `POST /api/v1/skills/{skill_id}/revisions` mit `{source, note?, make_default?}` und dem aktuellen `If-Match`-Wert des Skills.
2. Belasse `make_default: true` (Standard), damit neue Auswahlen diese Revision verwenden. Mit `false` legst du die Revision an und behältst den bisherigen Standard bei.
3. Speichere eine neue Agent-Revision mit der gewünschten Skill-Revision. Bestehende Agent-Revisionen behalten die bisherigen Zuordnungen.
4. Wiederhole dieselbe kleine Aufgabe und prüfe die neuen Anleitungen und das Ergebnis.

In der Agent-Konfiguration wählst du eine Revision mit `{"skill_id": "sk_...", "revision_id": "rev_..."}` unter `skills` aus. Lässt du `revision_id` weg, schreibt Service beim Speichern die aktuelle Standardrevision des Skills fest. Ist ein Paket identisch mit der aktuellen Standardrevision, gibt die API diese Revision erneut mit `201` zurück. Unabhängig von `make_default` wird keine neue Revision angelegt.

| Aufgabe                                                  | API                                                                                          |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| Revisionen auflisten, neueste zuerst                     | `GET /api/v1/skills/{skill_id}/revisions`                                                    |
| Standardrevision ändern                                  | `POST /api/v1/skills/{skill_id}/revisions/{revision_id}/set-default`                         |
| ZIP-Archiv herunterladen                                 | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/content`                              |
| Einzelne Datei aus dem Paket lesen                       | `GET /api/v1/skills/{skill_id}/revisions/{revision_id}/files/{path}`                         |
| Anzeigename, Beschreibung oder Labels bearbeiten         | `PATCH /api/v1/skills/{skill_id}`                                                            |
| Agenten mit festgeschriebener Revision des Skills finden | `GET /api/v1/agents?skill_id=sk_...`; für eine konkrete Revision ergänze `skill_revision_id` |

Skill-Listen lassen sich mit `label`, `q`, `archived` und `source` filtern. `source` beschreibt die Standardrevision. Archiviere einen Skill, um ihn für neue Agent-Revisionen von der Auswahl auszuschließen. Bestehende Zuordnungen funktionieren weiter. Hebe die Archivierung auf, um den Skill wieder bearbeiten und auswählen zu können. Verschiedene Workspace-Skills dürfen denselben Namen deklarieren. Die für einen Agenten ausgewählten Skill-Revisionen müssen unterschiedliche Namen deklarieren.

## Katalogsichtbarkeit und Prüfung konfigurieren

Wenn ein Agent viele spezialisierte Skills verwendet, blende Tool- oder CLI-gebundene Skills im Startprompt aus und halte bei einem passenden Aufruf zur Prüfung an.

### In der Console konfigurieren

Öffne beim Agenten den Abschnitt **Skills**. Dort kannst du Richtlinien für den gesamten Agenten und Trigger für einzelne Skills konfigurieren, ohne rohe Tool-IDs einzugeben:

1. Klappe **Prompt visibility & review** auf. Wähle aus, welche Katalogeinträge der Prompt enthält (`Follow each skill`, `Show all skills`, `Hide triggered skills` oder `Hide all skills`) und wie die Prüfung erfolgt (`Pause and link SKILL.md`, `Pause and inline short SKILL.md` mit Größenlimit oder `Off`).
2. Klicke in der Zeile eines Workspace-Skills oder integrierten Skills auf **Configure**, um die Sichtbarkeit im Prompt und die Trigger-Regeln zu überschreiben (`Use skill defaults`, `Disable triggers`, `Add to skill defaults` oder `Replace skill defaults`).
3. Füge Regeln nach **Tool** (ein Tool, Toolset, eine Verbindung oder eine unter **Tool Search groups** konfigurierte Proxy-Gruppe), **Command** (Programmdatei mit optional wörtlich passenden Unterbefehlen) oder **File path** (`docs/**`) hinzu.

### Skills mit CLI-Programmen und MCP-Verbindungen verknüpfen

[Ergänze `expose-in-instructions` und `triggers` in `SKILL.md`](../a13n-harness/skills.md#show-skills-on-demand), um portable Standards festzulegen, etwa für CLI-Befehle (`- shell: [site-cli, publish]`, `- shell: [site-cli, build]`) oder Repository-Pfade (`- path: docs/**`). Beim Import speichert Service diese Standards im unveränderlichen Manifest der Skill-Revision.

In Service identifizieren angehängte MCP-Verbindungen ihre Tools über die `connection_id` des Workspace (`mcp/<connection_id>/*` für MCP-Server, `tool/<connection_id>/*` für Konnektoren). Anzeigepräfixe und der Proxy-Modus von Tool Search ändern diese Kennung nicht. Halte gemeinsam genutzte `SKILL.md`-Pakete unabhängig von konkreten Verbindungen und binde die Workspace-Verbindung mit `trigger_override` an den `skills`-Eintrag des Agents:

```json
{
  "connection_tools": [
    {"connection_id": "conn_01JLINEAR"}
  ],
  "skill_policy": {
    "instruction_catalog": "untriggered",
    "gate_mode": "reject_and_inline",
    "max_inline_bytes": 12000
  },
  "skills": [
    {
      "skill_id": "sk_01JRELEASE",
      "expose_in_instructions": false,
      "trigger_override": {
        "mode": "append",
        "rules": [
          {"kind": "tool", "tool_id": "mcp/conn_01JLINEAR/*"}
        ]
      }
    }
  ]
}
```

Bei `"mode": "append"` bleiben die im Paket deklarierten CLI- und Pfad-Trigger aktiv; die Linear-MCP-Verbindung des Workspace kommt hinzu. Mit `"inherit"` übernimmst du die Paketstandards, mit `"none"` deaktivierst du die Trigger für diesen Agent und mit `"replace"` gibst du eine eigene Regelliste vor.

Um mehrere verwandte Tools in einer Regel zu erfassen, lege eine eigene Proxy-Gruppe für Tool Search an und verwende `{"kind": "tool_group", "group": "site-release"}`. Nutzt du denselben Gruppennamen in mehreren Installationen, ergänze im Paket `- tool_group: site-release` neben den `shell`-Regeln. Eine eng zugeschnittene Gruppe trifft pro Aufruf meist auf einen oder zwei Skills zu. Bei einem einzigen kurzen Treffer kann die Prüfung `SKILL.md` direkt einblenden, ohne dass der Agent die Datei zusätzlich lesen muss. Ordnet man derselben Gruppe Dutzende Skills zu, braucht die Prüfung mehr Runden und kann das Limit der zu lesenden Dateien am Prüfpunkt überschreiten.

Pro Skill sind bis zu 128 effektive Trigger möglich. Passe die Prüfung mit `skill_policy.max_blocks_per_skill` (Standard 4) oder `skill_policy.max_skills_per_checkpoint` (Standard 8) an. Beide akzeptieren ganze Zahlen von 1 bis 32. Lege für integrierte Skills `expose_in_instructions` und `trigger_override` unter `skill_policy.builtin_overrides` mit dem Namen des ausgewählten Skills als Schlüssel ab. Für einen einzelnen Run lässt sich `skill_policy` über `options.overrides` ersetzen. Prüfpunkte liefern vor Tool-Freigabe und Ausführung `skill_review_required` mit `executed: false`. Der Agent kann dann die Anleitung prüfen und entscheiden, ob er den Aufruf wiederholt oder anpasst.

## Synchronisierung zur Laufzeit

<span id="shared-directories"></span> <span id="isolated-packages"></span> <span id="override-one-run"></span> <span id="publication-and-cleanup"></span>

Service erlaubt standardmäßig insgesamt bis zu 2.048 Workspace-Skills und integrierte Skills je Agent. Erhöhe das Limit mit `A13N_CONTROL__MAX_AGENT_SKILLS` auf bis zu 10.000. Mit `instruction_catalog: "untriggered"` oder `"none"` hältst du den Startprompt klein.

Ist der Katalog groß und ändert sich selten, integriere die Pakete in das Image der primären Ausführungsumgebung oder binde ein vorbereitetes Volume am gemeinsamen Skill-Stammverzeichnis ein. Setze `skill_sync` auf `{"mode": "shared", "overwrite": false, "cleanup": false}`, damit Service die Verzeichnisse gebündelt prüft und Archive nur für fehlende Skills abruft. Wenn Agents bestimmte Revisionen parallel benötigen, verwende ein persistentes Volume mit `{"mode": "isolated"}`. Sind die ausgewählten Pakete bereits im Cache, werden sie wiederverwendet. Unter [Skill-Bereitstellung](skill-publication.md) findest du Pfade und Cache-Einstellungen.

Vor der Modellinferenz baut Service den Katalog der Hauptkonversation aus den Revisionsmanifesten auf. Mit `environment_preparation: "warmup"` kann Service die Instanz der Ausführungsumgebung parallel zur Modellinferenz starten. Die erste Operation, die auf die Instanz angewiesen ist, öffnet die Verbindung zur Instanz und wartet auf die Bereitstellung der Skills. Vorinstallierte Pakete oder ein vorab gefüllter Paketcache verkürzen die Wartezeit beim ersten Zugriff.
