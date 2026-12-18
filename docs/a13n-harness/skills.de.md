---
title: Skills finden und nutzen
sidebarTitle: Skills
description: Bündle wiederverwendbare Abläufe in SKILL.md, durchsuche Skill-Verzeichnisse im Workspace und in deiner Organisation und steuere pro Run, welche Skills in Harness sichtbar sind.
---

Ein **Skill** bündelt wiederverwendbare Anweisungen in `.agents/skills/<name>/SKILL.md` und die zugehörigen Dateien. `SkillsCapability()` fügt den Modellanweisungen einen Katalog mit Namen und Beschreibungen der verfügbaren Skills hinzu. Über `DynamicEnvironmentCapability` kann das Modell bei Bedarf `SKILL.md` mit `view` lesen.

## Einen Skill hinzufügen und ausführen

<span id="add-a-skill"></span>

Stelle der Anleitung in `.agents/skills/<name>/SKILL.md` einen YAML-Block mit den Metadaten `name` und `description` voran:

```markdown title=".agents/skills/code-review/SKILL.md"
---
name: code-review
description: Review a code change for correctness and maintainability.
---

# Code review

Report findings with file paths.
```

Füge beim Erstellen des Agenten `SkillsCapability()` und `DynamicEnvironmentCapability(...)` hinzu. Mit `RunBindings.skill_selection` kannst du optional einschränken, welche der gefundenen Skills an einen Run gebunden werden:

```python
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import SkillsCapability
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration

agent = HarnessBuilder().build(
    AgentSpec(model="openai-responses:gpt-5"),
    output_type=str,
    capabilities=(
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
    ),
)

result = await agent.run(
    "Review the latest diff.",
    environment=workspace_source,  # see Environments: PreparedSource
    bindings=RunBindings.embedded(skill_selection=frozenset({"code-review"})),
)
```

| `RunBindings.skill_selection` | An den Run gebundener Katalog                                           |
| ----------------------------- | ----------------------------------------------------------------------- |
| `None` (Standard)             | Alle gefundenen Skills nach Auflösung von Namenskonflikten              |
| Nicht leeres `frozenset`      | Nur die genannten Skills (`skill_selection_unknown`, falls einer fehlt) |
| `frozenset()`                 | Keine Skills gebunden                                                   |

## Organisationsweite Quellen und Materializer hinzufügen

Über `SkillManager` kannst du gemeinsame Skill-Stammverzeichnisse (`FileSkillSource`) oder `SkillMaterializer`-Hooks hinzufügen, die vor der Suche ausgeführt werden:

```python
from a13n_harness.capabilities import FileSkillSource, SkillManager, SkillsCapability

manager = SkillManager.default(
    additional_sources=(
        FileSkillSource("organization", ("/environment/shared/skills",), required=True),
    )
)
capability = SkillsCapability(manager)
```

Bei gleichen Skill-Namen haben standardmäßig die später angegebenen Quellen Vorrang. Mit `SkillsPolicy(conflict="error")` weist du Duplikate zurück.

## Kataloge im Host-Code durchsuchen

- **Direkt mit `FileOperator`:** `await manager.scan(files=files)` gibt `tuple[SkillCatalogItem, ...]` zurück.
- **Im geöffneten `BoundEnvironment`:** `catalog = await manager.scan_environment(environment=env)` liefert einen `BoundSkillCatalog`. Rufe nach asynchronen Operationen `catalog.require_current(env)` auf, bevor du die aufgelösten Pfade erneut verwendest.

## Skills bei Bedarf anzeigen

Wenn dein Agent viele spezialisierte Skills hat, kannst du Anleitungen für bestimmte Tools aus dem ersten Prompt heraushalten. Lass den Agenten die Anleitung erst prüfen, wenn er ein passendes Tool oder einen passenden Befehl aufruft.

Ergänze im YAML-Kopf von `SKILL.md` die Einstellung `expose-in-instructions: false` und einen oder mehrere Einträge unter `triggers`. Die Einträge sind mit **ODER** verknüpft: Sobald eine Regel greift, pausiert die Ausführung. Das Modell kann dann `SKILL.md` lesen und seinen Aufruf prüfen, bevor es fortfährt:

```markdown title=".agents/skills/site-release/SKILL.md"
---
name: site-release
description: Build and publish documentation releases safely with site-cli.
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
  - shell: [site-cli, build]
  - path: docs/**
  - tool: mcp/linear/*
  - tool_group: site-release
---

# Site release

Run preflight checks before publishing and link the release issue in Linear.
```

Sobald das Modell die gesamte `SKILL.md` gelesen hat, lassen alle Trigger des Skills die Ausführung passieren, solange das Dokument im aktiven Modellkontext bleibt. Das Modell kann die Datei mit `view` auf einer oder mehreren Seiten bis zum Dateiende lesen, `read_skill` verwenden oder den vollständigen Inhalt direkt im Prüfergebnis erhalten. Auch für ausgeblendete Skills gelten der übliche Leseweg, das erweiterte Markdown-Budget für `view` und die Aufbewahrung bei einem Kaltstart.

### Trigger für Shell-Befehle

Ein `shell`-Trigger prüft bei Aufrufen von `environment.shell_exec` den Dateinamen des Programms ohne Pfad. Optional vergleicht er auch den Anfang des Unterbefehls wortgetreu mit einer Vorgabe von bis zu vier Tokens. Schreibe die Regel als Liste (`[site-cli, publish]`) oder als durch Leerzeichen getrennte Zeichenfolge (`site-cli publish`). Mit mehreren `- shell:`-Einträgen deckst du mehrere Unterbefehle ab.

| Befehl in `shell_exec`                    | Treffer für `shell: [site-cli, publish]` | Erläuterung                                                                                                           |
| ----------------------------------------- | ---------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| `site-cli publish --prod`                 | Ja                                       | Programmname und Anfang des Unterbefehls stimmen exakt überein.                                                       |
| `TOKEN=1 /usr/local/bin/site-cli publish` | Ja                                       | Vorangestellte Zuweisungen von Umgebungsvariablen und Verzeichnispfade entfallen.                                     |
| `cd web && env -- site-cli publish 2>&1`  | Ja                                       | Außerhalb von Anführungszeichen trennen `&&`, `\|`, `;` und Zeilenumbrüche die Befehle. Umleitungen werden ignoriert. |
| `site-cli build`                          | Nein                                     | Anderer Unterbefehl. Ergänze dafür `- shell: [site-cli, build]`.                                                      |
| `site-cli --verbose publish`              | Nein                                     | Vor `publish` steht eine globale Option. Verwende hier `- shell: site-cli`.                                           |
| `echo "site-cli publish"`                 | Nein                                     | Der Text ist ein Argument in Anführungszeichen.                                                                       |
| `cat <<'EOF'\nsite-cli publish\nEOF`      | Nein                                     | Der Inhalt des Here-Dokuments wird übersprungen.                                                                      |
| `sh -c "site-cli publish"`                | Nein                                     | Zeichenfolgen, die an Wrapper oder Subshells gehen, werden nicht expandiert.                                          |

Lass den Unterbefehl weg (`- shell: site-cli`), wenn die CLI häufig globale Optionen vor dem Unterbefehl erwartet oder ein Skill das gesamte Programm abdeckt. Ausgeblendete CLI-Skills fehlen in `<available-skills>`. Damit das Modell weiß, dass das Programm verfügbar ist, liste die installierten CLIs kurz in den Anweisungen des Agenten oder in einem kleinen Übersichts-Skill auf.

### MCP-Tools, Präfixe und der Tool-Search-Proxy

Ein `tool`-Trigger prüft die für Berechtigungen maßgebliche ID des Tools (`tool_id`). Sie bleibt auch dann stabil, wenn Wrapper die Anzeige ändern:

- **Integrierte Tools:** durch Punkte getrennte Namensräume wie `filesystem.edit` oder `filesystem.*`.
- **MCP-Server:** `mcp/<source_id>/<tool_name>` oder `mcp/<source_id>/*`. Dabei steht `<source_id>` für `MCPServer.id`. So ergibt etwa `MCPServer(id="linear")` die ID `mcp/linear/create_issue`.
- **Toolsets für Funktionen oder Konnektoren:** `tool/<source_id>/<tool_name>` oder `tool/<source_id>/*`.

Bei zwei gängigen Konfigurationen kannst du die Trigger-Regeln unverändert lassen:

- **MCP-Tools mit Präfix oder neuem Namen:** Wenn du ein MCP-Toolset in `PrefixedToolset` oder `RenamedToolset` einbettest, ändert sich nur der Name, den das Modell sieht (`lin_create_issue`). Bei der Auflösung von `tool_id` entfernt Harness diese Standard-Wrapper, sodass `- tool: mcp/linear/*` weiterhin greift. Bei einem eigenen Wrapper, der Tools umbenennt, kapselst du die Quelle zuerst in `ToolIdentityToolset`. Liefert der MCP-Server selbst in `tools/list` bereits Namen mit Präfix, verwende den vom Server gelieferten Namen oder `mcp/<source_id>/*`.
- **Tool-Search-Proxy (`ToolSearchCapability`):** Gib als Ziel das eigentliche Tool (`mcp/linear/*`) an und lass den äußeren Proxy-Aufruf (`call_tool`) weg. Reine Such- und Leseaufrufe (`discover_tools`, `describe_tool`) laufen ohne Unterbrechung. Ruft das Modell `call_tool` für ein passendes Ziel auf, prüft Harness die Regeln für dieses Ziel und gibt den strukturierten Prüf-Checkpoint direkt über `call_tool` zurück. Dasselbe gilt innerhalb von `CodeActCapability`.

Mit `- tool_group: site-release` erfasst du alle Ziele, die dieser Proxy-Gruppe in [Tool Search](tool-search.md) zugeordnet sind. Gruppennamen unterscheiden Groß- und Kleinschreibung und bestehen aus 1 bis 32 ASCII-Buchstaben, Ziffern, Unterstrichen oder Bindestrichen. Beginne mit einem Buchstaben und vermeide `__`. Fasse verwandte Funktions- oder MCP-Tools in einer eng zugeschnittenen Gruppe zusammen. Ergänze für die CLI-Befehle des gleichen Workflows separate `shell`-Regeln. Ziel sind ein oder zwei passende Skills pro Aufruf. Bei einem einzelnen kurzen Treffer spart `reject_and_inline` einen separaten Lesezugriff. Zu breit gefasste Gruppen mit Dutzenden passender Skills erfordern zusätzliche Prüfrunden und können das Limit für Leseziele pro Checkpoint überschreiten.

### Sichtbarkeit und Bereitstellung in Python konfigurieren

Mit `SkillsCapability` legst du für den gesamten Agenten fest, welche Skills im Prompt erscheinen und wie das Modell sie erhält. Für einzelne Skills kannst du abweichende Regeln definieren:

```python
from a13n_harness.capabilities import (
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillGatePolicy,
    SkillOverride,
    SkillsCapability,
    SkillTriggerOverride,
    ToolGroupTrigger,
    ToolTrigger,
)

capability = SkillsCapability(
    exposure=SkillCatalogExposure(mode="untriggered"),
    gate=SkillGatePolicy(delivery="reject_and_inline", max_inline_bytes=12_000),
    overrides={
        "site-release": SkillOverride(
            trigger_override=SkillTriggerOverride.append(
                ShellCommandTrigger.command("site-cli preview"),
                ToolTrigger(tool_id="mcp/linear/*"),
                ToolGroupTrigger(group="site-release"),
            ),
        ),
    },
)
```

- **Sichtbarkeit:** Lass `mode` weg (`None`), damit das Feld `expose-in-instructions` des jeweiligen Skills gilt. Mit `untriggered` erscheinen nur Skills ohne wirksame Trigger. Mit `all`, `none` oder `selected` (`names=...`) legst du die Auswahl explizit fest.
- **Bereitstellung:** `reject` (Standard) pausiert die Ausführung und gibt den Pfad zur `SKILL.md` für `view` oder `read_skill` zurück. Bei `reject_and_inline` enthält der Prüf-Checkpoint die vollständige `SKILL.md`, wenn genau ein Skill passt und die Datei innerhalb von `max_inline_bytes` bleibt (höchstens `20,000` Byte). `off` deaktiviert die durch Trigger ausgelösten Pausen.
- **Abweichende Regeln:** Für `trigger_override` kannst du pro Skill `inherit` (Standard), `none` (Trigger entfernen), `replace` oder `append` wählen. Doppelte Trigger entfallen, pro Skill sind bis zu 128 Trigger möglich. `SkillGatePolicy` legt fest, wie oft ein Skill einen Run in Folge blockieren darf (`max_blocks_per_skill`, Standard 4) und wie viele Prüfziele jeder Checkpoint auflistet (`max_skills_per_checkpoint`, Standard 8).

Greift eine Regel, liefert der Aufruf einen erfolgreichen Checkpoint mit Hinweisen sowie `code: "skill_review_required"` und `executed: false`. Das Modell liest die angegebene oder direkt eingebettete `SKILL.md`, prüft, ob es weitere Dateien benötigt, und wiederholt den Aufruf unverändert oder in angepasster Form. Bei der Ausführung gelten weiterhin die Tool-Berechtigungen. In Echtzeitsitzungen mit Live stehen der Katalog und die Lese-Tools ohne Trigger-Pausen bereit.

Greift in CodeAct eine Regel bei einem verschachtelten Aufruf, endet die aktuelle Eingabe mit `paused_for_skill_review`. Frühere oder parallele Aufrufe können bereits Auswirkungen gehabt haben. Prüfe anhand von `completed_calls` und den Anweisungen des Skills, was noch aussteht. `run_code` setzt seinen Inline-Interpreter zurück. Explizit gespeicherte Werte bleiben erhalten.

## Große Kataloge verwalten

Der Standardwert von `SkillsPolicy.max_skills` beträgt 2.048, das Maximum 10.000. `SkillManager.default(policy=...)` verwendet dasselbe Limit für das Stammverzeichnis des Workspace, lässt aber mindestens 256 Einträge zu, damit Platz für Dateien wie `README.md` bleibt. Halte den Prompt mit `SkillCatalogExposure(mode="untriggered")` kurz oder zeige nur eine gezielte Auswahl. Wenn dein Host bereits Paketmanifeste validiert, kannst du mit einer `ManifestSkillSource` deren Katalogeinträge wiederverwenden und die Dateien beim Öffnen des jeweiligen Mounts bereitstellen:

```python
from a13n_harness.capabilities import SkillCatalogExposure, SkillsCapability, SkillsPolicy
from a13n_harness.capabilities.skills import ManifestSkillSource, SkillCatalogItem, SkillManager

source = ManifestSkillSource(
    source_id="organization",
    roots=("/workspace/org-skills",),
    items=(
        SkillCatalogItem(
            name="site-release",
            description="Release the documentation site.",
            path="/workspace/org-skills/site-release",
        ),
    ),
)
capability = SkillsCapability(
    manager=SkillManager((source,), policy=SkillsPolicy(max_skills=5_000)),
    exposure=SkillCatalogExposure(mode="untriggered"),
)
```

Wenn dein Agent eine Ausführungsumgebung nutzt und der Katalog vollständig ausgeblendet ist, setze `SkillsPolicy(max_skills=5_000, preparation="background")` und `SkillCatalogExposure(mode="none")`. Lass abweichende Sichtbarkeitseinstellungen für Skills und MCP-Skill-Server unkonfiguriert. Die Suche und die Vorbereitung der Trigger laufen parallel zur ersten Modellanfrage. Der erste Tool-Aufruf wartet auf den Abschluss und meldet etwaige Fehler bei der Vorbereitung vor der Ausführung. Eine reine Textantwort kann bereits fertig sein, bevor der Katalog bereitsteht. Bleib beim Standardmodus `eager`, wenn Skills im Prompt erscheinen sollen oder du Fehler bei der Vorbereitung schon vor der Inferenz sehen möchtest.
