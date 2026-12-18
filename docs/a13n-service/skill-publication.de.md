---
title: Bereitstellung von Skills
description: Vergleiche die gemeinsame und die isolierte Bereitstellung von Workspace-Skills für Agenten-Runs in Service.
---

Nutze diese Referenz, nachdem du [einen Workspace-Skill importiert und getestet](skills.md#add-a-skill) hast. Wähle die gemeinsame Bereitstellung für herkömmliche Skill-Pfade oder die isolierte Bereitstellung für Agenten, die gleichzeitig unterschiedliche Paketversionen nutzen. Die Modi gelten für importierte Workspace-Skills. Integrierte Host-Skills sind unter `/platform-skills` schreibgeschützt eingebunden.

## Synchronisierung zur Laufzeit

Wähle den Bereitstellungsmodus in den erweiterten JSON-Einstellungen des Agenten. Der Modus legt fest, wo die Skill-Dateien in der primären Ausführungsumgebung liegen:

| Ziel                                                             | Modus               |
| ---------------------------------------------------------------- | ------------------- |
| Übliche gemeinsame Skill-Pfade nutzen                            | `shared` (Standard) |
| Unterschiedliche Versionen mit gleichem Namen parallel verwenden | `isolated`          |

Für die Auswahl importierter Workspace-Skills und die Bereinigung gemeinsamer Verzeichnisse brauchst du eine primäre Ausführungsumgebung. Jeder Sub-Agent verwendet seine eigene Richtlinie.

### Gemeinsame Verzeichnisse

Dieses Konfigurationsbeispiel wählt einen Skill aus und zeigt die Standardwerte. Ersetze `sk_...` durch die ID des importierten Skills:

```json
{
  "skills": [{"skill_id": "sk_..."}],
  "skill_sync": {"mode": "shared", "overwrite": true, "cleanup": false}
}
```

Beim Verbindungsaufbau zur primären Ausführungsumgebung stellt Service jedes ausgewählte Paket unter `/workspace/.agents/skills/<name>` bereit. Mit `overwrite: true` ersetzt Service das gesamte Verzeichnis und entfernt veraltete Dateien. Mit `overwrite: false` prüft Service Verzeichnisse gesammelt und behält vorhandene Verzeichnisse, ohne ihre Archive abzurufen. Das gilt auch, wenn ihr Inhalt von der ausgewählten Revision abweicht.

Lass `cleanup: false` gesetzt, wenn sich unabhängige Agenten die Umgebung teilen. Bei aktivierter Bereinigung entfernt Service nicht ausgewählte Einträge aus dem gemeinsamen Stammverzeichnis. Ist die Auswahl leer, leert Service das Verzeichnis vollständig, auch wenn ein anderer Agent daraus noch Skills nutzt. Im Modus `shared` gibt es keinen Paketcache.

Wenn mehrere Agenten einen Skill unter demselben Namen bereitstellen, gilt die zuletzt veröffentlichte Version. Ein Agent kann daher beim Lesen auf die Version eines anderen Runs stoßen. Da Service jedes Skill-Verzeichnis einzeln bereitstellt, können mehrere Lesevorgänge unterschiedliche Versionen erfassen. Wähle `isolated`, wenn jeder Agent durchgehend sein ausgewähltes Paket lesen soll.

### Isolierte Pakete

Mit dieser Konfiguration bleiben unterschiedliche Paketversionen nebeneinander verfügbar:

```json
{"skill_sync": {"mode": "isolated", "cache_count": 128}}
```

Der Katalog verweist auf `/workspace/.agents/skill-cache/<package-digest>/<name>`. Identische Archive nutzen dasselbe Verzeichnis, unterschiedliche Versionen getrennte Pfade. `cache_count` ist ein Richtwert für die Anzahl vorgehaltener Pakete. Jeder Agent entfernt ungenutzte Pakete, bis die Anzahl wieder innerhalb des Richtwerts liegt. Dabei ist seine aktuelle Paketauswahl die Untergrenze. Da aktive Pakete geschützt bleiben, kann der Cache den Richtwert überschreiten. Mit `0` deaktivierst du die Bereinigung.

Die gemeinsame Bereinigung lässt diesen Cache unangetastet. Service überschreibt bereits bereitgestellte isolierte Pakete nicht. Berechtigte Datei- und Shell-Operationen können sie weiterhin verändern. Die isolierte Bereitstellung trennt Paketversionen, ohne die Dateien schreibgeschützt einzubinden.

### Einstellung für einen Run überschreiben

Damit eine einzelne Nachricht den isolierten Modus verwendet, füge beim Senden dieses Fragment hinzu:

```json
{"options": {"overrides": {"skill_sync": {"mode": "isolated"}}}}
```

Die Einstellung ersetzt den gesamten Block. Für ausgelassene Felder gelten die Standardwerte des gewählten Modus. `overwrite` und `cleanup` gehören zu `shared`, `cache_count` zu `isolated`. Sub-Agenten behalten ihre eigenen Richtlinien.

### Bereitstellung und Bereinigung

Service stellt das vollständige Paket zunächst in einem temporären Verzeichnis zusammen und veröffentlicht dann das Verzeichnis. Auf unterstützten Linux- und macOS-Dateisystemen erfolgt der Austausch atomar: Schlägt die Bereitstellung fehl, bleibt das alte Verzeichnis erhalten. Unter Windows entfernt Service das alte Verzeichnis und benennt das neue um. Beim Lesen kann zwischen diesen Schritten eine Lücke entstehen. Im Fehlerfall kann das Ziel fehlen oder nur teilweise entfernt sein. Bei anderen nicht unterstützten atomaren Ersetzungen bleibt bei einem Fehler das alte Verzeichnis erhalten.

Prüfe nach einem Abbruch oder einem unklaren Anbieterergebnis die Ausführungsumgebung, bevor du die Aktion wiederholst oder aufräumst. Das neue Verzeichnis kann bereits veröffentlicht sein; auch temporäre Dateien oder Schutzmechanismen des Caches können noch bestehen. Stoppe alle Clients, bevor du verwaiste temporäre Verzeichnisse und Cache-Sicherungen (`pins` und Sperren für die Verdrängung) manuell entfernst. Diese Schutzmechanismen laufen nicht zeitgesteuert ab. Die Cache-Koordination setzt voraus, dass alle Clients konsistent auf das gemeinsame Dateisystem zugreifen. Service liest oder migriert das frühere Verzeichnislayout `.a13n/skills` nicht.
