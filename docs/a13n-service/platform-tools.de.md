---
title: Referenz für interne Plattform-Tools
description: So nutzen KI-Agenten in Service die Plattform-Tools zur Verwaltung mit delegierten Berechtigungen und versionierten Konfigurationsänderungen.
---

Nutze diese Referenz, wenn du [Agent Composer](agent-composer.md) oder eigene Plattform-Tools konfigurierst. Externe Clients bindest du über [Management-MCP](mcp.md) an.

## Interne Agent-Tools

Von Service verwaltete KI-Agenten nutzen einen eigenen Katalog interner Plattform-Tools. Für Aufrufe an `/api/v1/platform-tools/` stellt der Host die Zugangsdaten des Runs bereit. Externe Workspace-Schlüssel verwenden die unten beschriebene Management-Verbindung. Interne Tools nehmen aufgabenspezifische Felder und versionierte Änderungen entgegen und liefern fachliche Ergebnisse. Direkte API-Tools stehen dabei nicht als Fallback zur Verfügung. Um etwa das Modell eines KI-Agenten zu ändern, übergibst du `agent_id`, die zuvor gelesene `expected_version` und `model`. Service behält die restliche Konfiguration bei. Tools für Zeitpläne setzen den Aufruf aus den Aufgabenanweisungen und den gewählten Ausführungsoptionen zusammen. Geheimnisse für Verbindungen bleiben in vertrauenswürdiger Konfiguration oder in Autorisierungsabläufen. Interne Run-Zugangsdaten gewähren keinen Zugriff auf externes Management-MCP oder die direkten HTTP-Endpunkte des Produkts.

Befolge für ältere gespeicherte KI-Agenten vor dem Upgrade die Hinweise zur [Umstellung auf die internen Plattform-Tools](upgrade-notes.md#internal-platform-tools).

Wenn du bei einer Änderung an der Agent-Konfiguration `base_revision_id` angibst, musst du auch `make_default` explizit setzen. Ohne diese Angabe erhältst du `invalid_argument`. Fehlen erforderliche Versionsangaben, schlägt die Validierung fehl. Veraltete Versionsangaben führen zu `precondition_failed`. Lies bei einem Versionskonflikt die aktuelle Konfiguration erneut, prüfe die Änderung anhand dieses Stands und reiche sie dann erneut ein.

Externe Clients nutzen [Management-MCP](mcp.md) mit HTTP-Hüllen und `request_body`-Argumenten.

## Nutzung, Webhooks und Zugangsdaten für Ausführungsumgebungen

Das Toolset `usage` stellt neun bestehende Abfrageoperationen bereit. Sie erfordern Lesezugriff auf den Workspace; für die Zuordnung zu einzelnen Mitgliedern wird zusätzlich die Admin-Berechtigung geprüft. Das Toolset `subscriptions` stellt drei Leseoperationen und drei geprüfte Schreiboperationen bereit, die keine Geheimnisse verarbeiten. Alle setzen Admin-Rechte im Rahmen der für den Run geltenden Berechtigungen voraus. Das Toolset `egress_credentials` stellt ausschließlich vier Leseoperationen für Metadaten und Anwendungsstatus bereit. Für reguläre KI-Agenten musst du diese Toolsets eigens aktivieren; in der aktuellen Composer-Definition sind sie bereits aktiviert.

Die nativen Client-Tools `configure_webhook` und `configure_egress_credential` von Composer pausieren den Run, damit du private Formulare in der Console ausfüllen kannst. Der angemeldete Benutzer führt Schreibvorgänge über bestehende HTTP-APIs aus. Schlüssel und Tokens gelangen dabei nicht in Tool-Argumente oder -Ergebnisse. Schreibvorgänge für Zugangsdaten sind sowohl von internem als auch von externem MCP ausgenommen. Unter [Composer](agent-composer.md#configure-webhooks-and-credentials) findest du den Ablauf, den Umgang mit Versionskonflikten und Details zur asynchronen Übernahme.

## Unabhängige Unterhaltungen verwalten

Aktiviere `execution_control` für `create_thread`, `send_thread_message` und `interrupt_run`. Die Gruppe ist standardmäßig deaktiviert, auch in Composer. Ihre Schreibvorgänge erfordern standardmäßig eine Freigabe. Aktiviere `execution`, um Fortschritt und Ergebnisse abzufragen, und wähle den integrierten Skill `platform-operations` als Anleitung für den Ablauf. Für Aufrufe muss die Berechtigung `run` im Workspace aktuell vorliegen und durch die für den aufrufenden Run festgehaltenen Berechtigungen gedeckt sein.

```json
{
  "toolsets": {
    "execution": { "enabled": true },
    "execution_control": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Starte eine Aufgabe mit `create_thread(agent_id="agent_...", message="Investigate the failed deployment", idempotency_key="investigation-1")`. Mit `agent_revision_id` kannst du optional eine bestimmte Revision auswählen. Lass `session_id` weg, um eine neue Session mit optionalem `title` und `labels` zu erstellen. Gib `session_id` an, um einer vorhandenen Session einen Thread hinzuzufügen. Bei einer vorhandenen Session-ID kannst du keine Metadaten für eine neue Session übergeben. Über `environments` kannst du optional die üblichen anfänglichen Mounts angeben. Ohne diese Angabe gelten die Standardwerte des ausgewählten KI-Agenten für Ausführungsumgebungen.

Die Eingangsbestätigung enthält `session_id`, `thread_id`, `entry_id`, `entry_status`, `run_id` und `run_status`. Ist die Run-ID `null`, wartet der Eintrag noch in der Warteschlange. Verfolge den Eintrag mit `get_inbox_entry` und rufe mit `get_thread` die IDs des aktuellen und des neuesten Runs ab. Den Ausführungsfortschritt fragst du dann mit `get_run` und `list_run_items` ab. Rufe ausgewählte Ausgaben über ihre Referenzen mit `read_content` ab.

| Tool                  | Verhalten                                                                                                                                                                                                                           |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `create_thread`       | Erstellt einen unabhängigen Thread und reicht seine erste Textnachricht ein.                                                                                                                                                        |
| `send_thread_message` | Erwartet `thread_id`, KI-Agent/Revision, Text und einen Idempotenzschlüssel. `delivery="steer"` kann die Nachricht in einen kompatiblen aktiven Run einspeisen; `next_run` stellt sie zur späteren Ausführung in die Warteschlange. |
| `interrupt_run`       | Erwartet `run_id`. Bricht angenommene, noch nicht laufende Aufgaben sofort ab oder fordert bei laufenden Aufgaben einen Stopp am nächsten sicheren Haltepunkt an. Frage den Run ab, um den Abbruch zu bestätigen.                   |

Wenn du nach einem unklaren Ausgang das Anlegen eines Threads oder das Senden einer Nachricht wiederholst, verwende denselben Idempotenzschlüssel und dieselben Argumente. Eine geänderte Anfrage mit demselben Schlüssel liefert `idempotency_key_reused`. Eine identische Wiederholung liefert denselben Eintrag mit seiner aktuellen Zuordnung und seinem aktuellen Status, sofern deine Berechtigung noch gilt. Eine Unterbrechungsanfrage kannst du wiederholen. Bei abgeschlossenen, fehlgeschlagenen oder wartenden Runs entsteht ein Konflikt.

Unabhängige Threads haben keinen übergeordneten Agenten und liefern ihre Ergebnisse nicht automatisch zurück. Sie übernehmen weder den Verlauf noch MCP-Header oder die Bot-Identität des Aufrufers. Nutze konfigurierte Sub-Agenten für die Delegation an untergeordnete Agenten. Eine Nachricht setzt einen wartenden Run nicht fort. Nach einem Abbruch wird die Warteschlange erst wieder automatisch abgearbeitet, wenn eine explizite Aktion den Thread fortsetzt. Eine Unterbrechung archiviert den Thread nicht und versetzt den Bot nicht dauerhaft in den Pausenmodus. Die Session-Zuordnung und die Pausensteuerung des Bots bleiben beim Bot.

## Eine bestehende Ausführungsumgebung verbinden

Aktiviere das Toolset `environments`, um `list_connectable_environments` und `connect_environment` bereitzustellen. Die Tools nutzen die delegierten Berechtigungen des aktuellen Runs und geben keine Zugangsdaten preis. Die Suche listet vorhandene nutzbare Instanzen und konfigurierte Operationen auf. Sie startet die Instanzen nicht und prüft auch nicht, ob sie bereits betriebsbereit sind.

Gib zum Verbinden die ID der Ausführungsumgebung und einen neuen Alias an, zum Beispiel `connect_environment(environment_id="env_...", alias="dev")`. Damit fügst du dem aktuellen Run einen benannten Mount hinzu. Wenn er auch für spätere reguläre Runs verfügbar sein soll, setze `persist_to_thread=true` und übergib die mit `get_thread` gelesene `expected_version` des Threads. Bei einer veralteten Version oder einem Alias-Konflikt werden beide Schreibvorgänge abgelehnt. Vorhandene Mounts und die Standard-Ausführungsumgebung bleiben erhalten.

Der neue Alias steht erst beim nächsten Aufruf des Hauptmodells zur Verfügung, nachdem der aktuelle Tool-Batch abgeschlossen ist. Verwende ihn auch bei sequenzieller Orchestrierung nicht im selben Batch. Prüfe im nächsten Modell-Turn den aktuellen Umgebungskontext, bevor du Tools aus Shell, Files oder Computer mit diesem Alias aufrufst. Eine weitere Benutzernachricht ist dafür nicht nötig. Beim ersten Zugriff kann die Ausführungsumgebung noch vorbereitet oder das Ziel als nicht verfügbar gemeldet werden. Die Tool-Einstellungen des KI-Agenten und die Berechtigungen der Ausführungsumgebung gelten weiter.

Lies die Standard-Mounts des Threads über `get_thread.environment_mounts`; sie entsprechen der mitgelieferten Thread-`version`. Die für einen Run übernommenen Mounts liest du über `get_run` und dann mit `read_content` auf `content.environment_mounts`. Mounts, die nur für den Run hinzugefügt wurden, fehlen in den Thread-Standardwerten. Beide Abfragen prüfen keine Live-Verbindung. Bei der Wiederherstellung bleiben übernommene Mounts erhalten. Bereits gestartete Hintergrundoperationen behalten ihren ursprünglichen Umgebungskontext.

Aktualisiere alle Control- und Worker-Instanzen und spiele die Datenbankmigration mit den nötigen Schutzmechanismen ein, bevor du dieses Toolset aktivierst. Ältere Worker können die Mount-Datensätze lesen, aber keine Mounts im laufenden Run hinzufügen.
