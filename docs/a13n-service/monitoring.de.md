---
title: Monitoring und Fehlersuche
description: Exportiere Prometheus-Metriken und OpenTelemetry-Traces aus Service, ordne HTTP-Anfrage-IDs den Runs auf den Workern zu und frage Nutzung und Kosten pro Workspace ab.
---

| Frage                                                                      | Wo du nachsiehst                                                                |
| -------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Warum ist eine HTTP-Anfrage oder ein Run fehlgeschlagen?                   | [Fehler in einer Anfrage oder einem Run suchen](#troubleshoot-a-request-or-run) |
| Kommen Worker oder Warteschlangen mit der Arbeit hinterher?                | [Prometheus-Metriken](#metrics)                                                 |
| Was ist bei einem Ausführungsversuch des Agenten passiert?                 | [Traces](inspect-runs.md#traces) für den Ausführungsversuch                     |
| Wie viele Tokens wurden verbraucht oder wie viel hat die Nutzung gekostet? | [Workspace-Nutzung](#usage)                                                     |
| Fehlen einer Sandbox CPU, RAM oder Speicherplatz?                          | [Monitoring von Ausführungsumgebungen](environment-monitoring.md)               |

## Fehler in einer Anfrage oder einem Run suchen

1. Kopiere `X-Request-Id` (`error.request_id`) aus der Antwort und suche in den `control`-Logs nach `request_id` (`Request finished`, `Run accepted`).
2. Verfolge `run_id` in den `control`- und `worker`-Logs (`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`) und frage `GET /api/v1/runs/{run_id}` ab.
3. Wenn Tracing eingerichtet ist (siehe [Tracing-Einstellungen](configuration.md#logs-metrics-and-traces)), rufe den Trace mit `GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace` ab.
4. Suche bei verspäteten Webhooks oder E-Mails in den Logs nach `Outbox` (`outbox_id`, `kind`) und prüfe die [Outbox-Kapazität](operations.md#outbox-retention-and-capacity).

Konfiguriere in `service.toml` JSON-Logs auf der Standardausgabe (Standard) oder rotierende Logdateien (`telemetry.log_file`, `log_file_max_mb`, `log_file_backups`).

Im Tracing-Backend bezeichnet `a13n.observation.metadata.agent_id` den Agenten, zu dem der Service-Run gehört. `a13n.observation.metadata.agent_revision_id` bezeichnet die veröffentlichte Revision, die für den Run übernommen wurde. Eingebettete untergeordnete Spans behalten die Zuordnung zum Agenten dieses Runs. Separat angenommene untergeordnete Runs tragen jeweils ihren eigenen Quellagenten. Runs mit dynamischem Snapshot behalten die ID des Quellagenten und lassen das Feld für die veröffentlichte Revision weg. Bei älteren gespeicherten Traces können diese zusätzlichen Attribute fehlen. Die bisherigen Abfragepfade bleiben verfügbar.

## Metriken

Aktiviere einen privaten Prometheus-Endpunkt auf einem anderen Port als `server.port` und sammle Metriken von **jedem `control`- und `worker`-Replikat**. Grafana-Dashboards und Alerts findest du unter [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring):

```toml
[telemetry]
metrics_port = 9464
```

| Signal                                      | Wichtige Prometheus-Metriken                                                                               |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| HTTP-Latenz und Fehler                      | `http_server_request_duration_seconds` (`a13n_request_kind="api"`)                                         |
| Run-Durchsatz                               | `a13n_runs_accepted_total`, `a13n_runs_sealed_total`                                                       |
| Worker-Auslastung                           | `a13n_worker_slots` (`free`/`busy`), `a13n_attempt_queue_wait_seconds`, `a13n_attempt_duration_seconds`    |
| Rückstau in der Warteschlange               | `a13n_backlog_size`, `a13n_backlog_oldest_age_seconds` (Aktualität in `a13n_backlog_updated_seconds`)      |
| Outbox und regelmäßige Hintergrundprüfungen | `a13n_outbox_deliveries_total`, `a13n_outbox_backlog_alert`, `a13n_outbox_dead`, `a13n_sweep_passes_total` |

Installierte App-Plugins können am selben Endpunkt auch [eigene OpenTelemetry-Metriken bereitstellen](app-plugins.md#report-custom-metrics).

### Kapazität und Zustand von Echtzeitverbindungen

Setze `worker.realtime_slots` für jedes Worker-Replikat (Standard: 8). Der Pool ist von den Batch-Slots unabhängig. Halte bei Rolling Updates genug Slots für die erwarteten neuen Anrufe frei. In derselben `[worker]`-Konfiguration legst du auch die Obergrenzen für die Annahme pro Workspace fest:

| Obergrenze                | Standard | Was zählt                                                                         |
| ------------------------- | -------: | --------------------------------------------------------------------------------- |
| `realtime_call_limit`     |       32 | Angenommene und laufende Echtzeitanrufe über WebSocket und WebRTC                 |
| `realtime_pcm_limit`      |        8 | Angenommene und laufende WebSocket-Anrufe, die PCM über Service übertragen können |
| `realtime_accepted_limit` |       16 | Angenommene Echtzeit-Runs, die auf einen Worker warten                            |
| `realtime_ticket_limit`   |      128 | Ausstehende, noch gültige Verbindungstickets                                      |

Plane in Redis pro Service-Prozess einen separaten Pool für Echtzeit-Clients mit bis zu 128 Verbindungen ein. Sobald die Echtzeitverarbeitung startet, sind darin zwei gemeinsam genutzte Pub/Sub-Abonnements enthalten. Ist der Pool ausgelastet, warten Vorgänge bis zu `redis.timeout` auf eine Verbindung. Berücksichtige bei der Planung der Verbindungskapazität auch die regulären Redis-Clients und alle Replikate. Jeder Anruf nutzt bis zu zwei Redis-Streams für Steuernachrichten mit je 512 Einträgen. Schätze den Speicherbedarf anhand der maximalen Zahl gleichzeitiger Anrufe, der typischen und maximalen Größe der Steuerframes sowie der in den letzten 40 Sekunden beendeten Anrufe, deren Streams noch nicht abgelaufen sind. PCM läuft über Pub/Sub mit begrenzten prozesslokalen Puffern. WebRTC-Audio geht direkt zum Anbieter. Prüfe in einem Lasttest bei der erwarteten Parallelität sowohl die Redis-Verbindungszahl als auch den Speicherbedarf.

| Prometheus-Metrik                           | Verwendung                                                                                                                        |
| ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `a13n_worker_realtime_slots`                | Freie und belegte Echtzeit-Slots (`state`); über alle Worker summieren                                                            |
| `a13n_realtime_connections_active`          | Offene Signalisierungs-WebSockets nach `transport`, einschließlich WebRTC-Signalisierung                                          |
| `a13n_realtime_handshakes_duration_seconds` | Latenz von der Annahme bis `ready` und Handshake-Ergebnisse (`transport`, `result`); nutze `_count` für Fehler- und Timeout-Raten |
| `a13n_realtime_calls_ended_total`           | Beendete Signalisierungsverbindungen nach `transport` und `reason`                                                                |
| `a13n_realtime_pcm_discontinuities_total`   | Erkannte PCM-Lücken nach `direction` (`ingress` oder `egress`)                                                                    |
| `a13n_realtime_control_overflows_total`     | Lücken in der Reihenfolge der Steuernachrichten und Warteschlangenüberläufe nach `side` (`control` oder `worker`)                 |
| `a13n_realtime_orphan_hangups_total`        | Versuche, verwaiste WebRTC-Anrufe zu beenden, nach `result`                                                                       |

Nutze als Einstieg das Dashboard **Operations** und die optionalen Echtzeit-Alerts in den Voreinstellungen für Kapazität und Ausführung. Wenn mehr Handshakes fehlschlagen, vergleiche freie Slots, Handshake-Timeouts und Überläufe bei Steuernachrichten, bevor du die Kapazität erhöhst. Beobachte `abandoned` separat: Dazu zählen auch Clients, die den Socket schließen, sobald ihre eigene Frist für den Verbindungsaufbau abläuft. Wenn verwaiste Anrufe wiederholt nicht beendet werden können, prüfe die Verbindung zum Anbieter und die dafür verwendeten Zugangsdaten.

## Nutzung

Unter **Insights → Usage** zeigt dir Console den Tokenverbrauch, Cache-Raten und Kosten in USD. Workspace-Admins können nach Mitglied filtern. Alternativ fragst du die API für ein halboffenes RFC-3339-Zeitfenster `[start, end)` von bis zu 366 Tagen ab:

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

Seitenweise aufgeschlüsselte Daten findest du unter `/api/v1/usage/agents`, `/api/v1/usage/models` und `/api/v1/usage/members` (erfordert `admin`). Zusammenfassungen pro Run, Thread oder Sitzung liefert `GET /api/v1/usage` (siehe [Runs prüfen](inspect-runs.md#usage)).

### Wiederkehrendes Budget festlegen

Als Workspace-Admin kannst du unter **Insights → Usage → Budgets** auf **New budget** klicken, einen Workspace, einen Agenten oder ein Dienstkonto auswählen und ein Limit in USD oder Tokens festlegen. Wähle einen täglichen oder monatlichen Rhythmus, die Zeitzone und die Stunde für das Zurücksetzen. Bei monatlichem Rhythmus kannst du dafür einen Tag vom 1. bis zum 28. wählen.

Wähle **Notify only**, wenn Service auch beim Erreichen des Limits weiter neue Aufgaben annehmen soll. Mit **Block and notify** stoppt Service neue Ausführungen, sobald der erfasste Gesamtwert das Limit erreicht. Die Frühwarnschwelle ist optional. Mit [Budget-Webhooks](webhooks.md#budget-alerts) sendest du Benachrichtigungen an einen externen Endpunkt. Ein USD-Budget zählt bekannte Modellkosten. Anfragen ohne Preis können weiterhin ausgeführt werden und erscheinen separat in der Budgetansicht.

Die Budgetansicht zeigt dir den genauen Zeitpunkt der nächsten automatischen Rücksetzung in deiner lokalen Zeit. Um die Sperre sofort aufzuheben, erhöhe das Limit oder wähle **Reset current period**. Beim manuellen Zurücksetzen beginnt der Zähler wieder bei null. Der Nutzungsverlauf und der nächste Rücksetzzeitpunkt bleiben unverändert. Gleichzeitig angenommene Aufgaben können den Zähler über das Limit bringen. Den tatsächlichen Verbrauch siehst du in der Fortschrittsanzeige.

Die HTTP-API stellt Budgets unter `/api/v1/budgets` bereit. Lies den `ETag` des Budgets, bevor du es mit `If-Match` änderst, löschst oder zurücksetzt. Workspace-Admins können Budgets von Dienstkonten lesen und alle Budgetarten verwalten.

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
