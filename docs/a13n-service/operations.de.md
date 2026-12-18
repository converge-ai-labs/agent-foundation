---
title: Service betreiben
description: Skaliere Control- und Worker-Prozesse, prüfe ihre Betriebsbereitschaft, beachte die Upgrade-Hinweise zum Release, sichere Daten und passe die Outbox-Zustellung an.
---

Setze `--config service.toml` **vor** jeden Unterbefehl von `a13n-service`, der auf die gemeinsamen Datenspeicher und Verschlüsselungsschlüssel der Instanz zugreift.

## Prozessrollen

| Rolle            | Aufgaben                                                                                                                       |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `all` (Standard) | API, Console, Hintergrundprüfungen, automatische Migrationen und Ausführung von Agenten                                        |
| `control`        | API, Console, SSE-Streams und Hintergrundprüfungen                                                                             |
| `worker`         | Übernimmt Ausführungsversuche für Agenten und führt sie über Harness aus. Stellt per HTTP nur `/healthz` und `/readyz` bereit. |

```sh
a13n-service --config service.toml run --role control
a13n-service --config service.toml run --role worker
```

Prüfe auf jeder Replik `/healthz` (`200 ok`) und `/readyz` (`200 ready`). `"degraded": ["redis"]` bedeutet, dass Redis nicht erreichbar ist. Lesezugriffe auf den dauerhaften PostgreSQL-Speicher laufen weiter. Plane für das Herunterfahren im Supervisor eine Frist von `worker.drain_seconds` + `tool_executions.shutdown_grace_seconds` + `finalization_seconds` ein.

## Datensicherung

Sichere vor einem Upgrade alle drei Komponenten auf demselben konsistenten Stand (siehe [Upgrade-Hinweise](upgrade-notes.md)):

1. **PostgreSQL:** Konten, Ressourcen, Run-Datensätze und Verweise auf Objekte.
2. **Objektspeicher:** Checkpoints, Gesprächsverläufe, Assets und Skill-Pakete.
3. **Verschlüsselungsschlüssel (`encryption.key_file` oder Schlüsselbund):** Nötig, um gespeicherte Zugangsdaten für Anbieter und Verbindungen zu entschlüsseln.

## Schema-Migrationen

`all` und `control` migrieren beim Start automatisch (`database.auto_migrate = true` mit PostgreSQL-Advisory-Lock). `worker` führt keine Migration aus. Wenn du einen eigenen Migrationsjob einsetzt, setze `database.auto_migrate = false` auf den Repliken, die Anfragen bedienen, und führe diese Befehle aus:

```sh
a13n-service --config service.toml migrate
a13n-service --config service.toml migrate --check
```

### Realtime bei getrennten Prozessrollen ausrollen

1. Führe `a13n-service --config service.toml migrate` mit dem Ziel-Image aus und warte, bis der Migrationsjob erfolgreich abgeschlossen ist.
2. Stelle alle `worker`-Repliken auf das Ziel-Image um. Prüfe ihre Betriebsbereitschaft und stelle vor dem nächsten Schritt sicher, dass kein alter Worker mehr Runs übernimmt.
3. Stelle die `control`-Repliken um. Öffne danach einen Testanruf und prüfe, ob er `ready` erreicht und regulär endet.

So vermeidest du, dass neue Control-Repliken Realtime-Runs annehmen, die alte Worker nicht ausführen können. Ein Anruf kann beim Herunterfahren seines Workers enden. Sobald der vorherige Run abgeschlossen ist, können Clients erneut eine Verbindung zum Thread aufbauen. Siehe [Realtime-Kapazität und Zustand](monitoring.md#realtime-capacity-and-health).

## Outbox-Aufbewahrung und Kapazität

Die dauerhafte Outbox stellt Webhooks und E-Mails mindestens einmal zu und führt asynchrone Bereinigungen mindestens einmal aus. Passe die Aufbewahrungsdauer und die Zahl paralleler Worker je Aufgabentyp in `service.toml` an:

```toml
[outbox.by_kind.webhook]
delivered_retention_seconds = 604800

[outbox.by_kind.checkpoint_cleanup]
delivered_retention_seconds = 3600
parallel = 2
```

Richte für die `all`- und `control`-Repliken Alarme für `a13n_outbox_backlog_alert == 1` und `a13n_outbox_dead == 1` ein. Wenn vmagent oder Alloy die Metriken abrufen, betreibe pro Collector genau eine Replik mit `writer = true` (siehe [Optionalen Collector einrichten](environment-collectors.md#bootstrap-an-optional-collector)).

## CLI-Referenz für den Betrieb

| Befehl (`a13n-service --config service.toml ...`)             | Zweck                                                                                                                                 |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- |
| `bootstrap --email EMAIL [--password-stdin]`                  | Erste Organisation, ersten Workspace und erstes Administratorkonto einrichten ([Schnellstart](get-started.md))                        |
| `user disable --email EMAIL` / `user enable --email EMAIL`    | Benutzerkonto sperren oder wieder freigeben ([Konten im Betrieb verwalten](identity.md#operator-account-control))                     |
| `user reset-password --email EMAIL [--password-stdin]`        | Passwort eines aktiven Kontos mit lokalem Passwort zurücksetzen ([Konten im Betrieb verwalten](identity.md#operator-account-control)) |
| `migrate [--check]`                                           | Datenbankschema aktualisieren oder prüfen                                                                                             |
| `migrate-run-objects [--apply --backup-dir PATH] [--limit N]` | Run-Objekte im alten Format konvertieren, während alle Repliken angehalten sind                                                       |
| `run [--role all\|control\|worker]`                           | Service-Prozess starten                                                                                                               |

<span id="convert-legacy-run-objects"></span>
