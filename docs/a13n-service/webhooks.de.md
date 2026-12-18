---
title: Webhooks zu Statusänderungen empfangen
description: Richte Webhook-Endpunkte im Service-Workspace ein, prüfe HMAC-SHA256-Signaturen und verarbeite Ereignisse zu Runs und Zeitplänen idempotent.
---

Mit Webhooks empfängt dein Server Benachrichtigungen über Statusänderungen, ohne dafür einen Stream offen zu halten. Richte einen erreichbaren Empfänger ein, der Signaturen prüft und bereits verarbeitete Ereignisse dauerhaft erfasst. Anschließend kann ein Workspace-Administrator ein Abonnement erstellen und eine Testzustellung prüfen.

## Webhooks

Ein Abonnement sendet ausgewählte Ereignisse aus dem Workspace an den HTTPS-Endpunkt deiner Anwendung. Für die Verwaltung von Abonnements und die Prüfung der Zustellungen brauchst du im Workspace die Berechtigung `admin`. Der Endpunkt muss die [Richtlinie für ausgehende Anfragen](configuration.md#outbound-requests) der Instanz erfüllen. Service prüft dies beim Speichern und bei jeder Zustellung.

Teste die Integration in drei Schritten: Erstelle ein Abonnement, prüfe eine Benachrichtigung im Empfänger und suche den zugehörigen Zustelleintrag in Console. Richte vor dem Auslösen des Ereignisses im Empfänger die unten beschriebene Prüfung der unveränderten Anfragedaten ein.

### In Console verwalten

1. Öffne im Workspace **Settings → Webhooks** und wähle **Add Webhook**.
2. Gib einen Namen und die Endpunkt-URL des Empfängers ein. Wähle **Common outcomes** für `run.waiting`, `run.completed`, `run.failed` und `run.cancelled`.
3. Beschränke die Ereignisse bei Bedarf auf einen Agenten, eine Sitzung oder einen Thread. Alle angegebenen Bedingungen müssen erfüllt sein.
4. Wähle **Create Webhook**. Speichere das Signaturgeheimnis in deinem Empfänger, bevor du den Dialog schließt. Console zeigt es nur einmal an.
5. Sende eine Nachricht an einen Agenten, der die Bedingungen erfüllt, und warte, bis der Run einen der ausgewählten Zustände erreicht.
6. Öffne beim Webhook **Deliveries**, aktualisiere die Liste und prüfe Status und Payload der Zustellung. Kontrolliere im Empfänger, dass er dasselbe `webhook-id` geprüft und angenommen hat.

Unter **Configuration → Edit** änderst du Endpunkt, Ereignisse, Bedingungen oder Signaturgeheimnis. Lass das Feld für das Geheimnis leer, wenn du den bisherigen Wert behalten möchtest. Du kannst das Abonnement auch aktivieren, deaktivieren oder löschen. Änderungen gelten für künftige Benachrichtigungen. Für vorgemerkte Zustellungen bleiben URL, Payload und Geheimnis erhalten. Wenn du ein Abonnement löschst, verwirft Service seine ausstehenden Zustellungen. Bereits gesendete Anfragen können den Empfänger noch erreichen. Hat ein anderer Administrator das Abonnement bereits geändert, lade die aktuelle Version und prüfe deine beibehaltenen Änderungen vor dem Speichern.

### Über die API erstellen

Setze `AGENT` auf eine vorhandene Agent-ID und `WEBHOOK_URL` auf die HTTPS-URL deines Empfängers. Verwende für die Anfrage einen Admin-Schlüssel:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/subscriptions" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Run outcomes\", \"url\": \"$WEBHOOK_URL\", \
       \"kinds\": [\"run.completed\", \"run.failed\", \"run.waiting\"],
       \"filter\": {\"agent_id\": \"$AGENT\"}}"
```

Speichere die zurückgegebene ID des Abonnements und das Signaturgeheimnis. Wenn du `signing_secret` weglässt, erzeugt Service das Geheimnis aus 32 zufälligen Bytes. Bei einem selbst vergebenen Geheimnis muss auf `whsec_` die Standard-Base64-Kodierung von 24–64 Bytes folgen. Andere Formate führen zu `invalid_argument`. Die API gibt das Geheimnis nur beim Erstellen zurück.

Wähle unter `kinds` die Ereignisse aus, die deine Anwendung benötigt:

| Ereignisgruppe     | Typen                                                                                                                                                          |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Run                | `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`                                                                   |
| Ausführungsversuch | `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed`, `run_attempt.cancelled`                     |
| Zeitplan           | `schedule.enabled`, `schedule.paused`, `schedule.completed`, `schedule.archived`                                                                               |
| Zeitplantermin     | `schedule_occurrence.submitted`, `schedule_occurrence.skipped`, `schedule_occurrence.failed`, `schedule_occurrence.cancelled`, `schedule_occurrence.completed` |

`filter` unterstützt `agent_id`, `session_id`, `thread_id` und `schedule_id`. Jede angegebene ID muss im Ereignis vorkommen und übereinstimmen. Ein Zeitplanfilter erfasst auch Runs und Ausführungsversuche, die aus diesem Zeitplan stammen. Ereignisse, die nur einen Zeitplan betreffen, passen zu keinem Thread-Filter.

Unterscheide bei Zeitplänen zwischen [der Planung und dem Abschluss der Ausführung](schedules.md#read-the-result). Wenn du einen Zeitplan im pausierten Zustand erstellst, entsteht kein Ereignis. Ein beim Erstellen aktivierter Zeitplan löst `schedule.enabled` aus. Die unveränderte Wiederholung eines Zeitplanbefehls löst kein zweites Ereignis für denselben Übergang aus. Service liefert keine historischen Ereignisse nach.

Mit `PATCH /api/v1/subscriptions/{id}` änderst du Name, URL, Ereignistypen, Filter, `enabled` oder `signing_secret`. Mit `DELETE` entfernst du das Abonnement. Für beide Anfragen brauchst du das aktuelle `If-Match` des Abonnements. Das Limit pro Workspace steht in `control.subscriptions` und beträgt standardmäßig 32 Abonnements.

### Budgetwarnungen

Füge unter **Settings → Webhooks** die Ereignisse **Budget warning** (`budget.warning`) und **Budget exceeded** (`budget.exceeded`) je nach Bedarf einzeln oder gemeinsam hinzu. Wenn dieselbe Verbrauchsbuchung beide Schwellen auf einmal überschreitet, sendet Service nur das Ereignis zur Budgetüberschreitung. Die Payload nennt das Budget, das Abrechnungsintervall, den erfassten Betrag und die Anzahl der Anfragen ohne Preisangabe. Lass den Agentenfilter leer, um auch Warnungen für Workspaces und Dienstkonten zu erhalten. Die Einrichtung findest du unter [Wiederkehrendes Budget festlegen](monitoring.md#set-a-recurring-budget).

### Payload und Signatur

Jede Benachrichtigung ist ein JSON-`POST`. Ein Run-Ereignis hat die folgende Struktur. Die IDs sind Platzhalter:

```json
{
  "id": "obx_...",
  "type": "run.completed",
  "occurred_at": "2026-09-24T08:00:00+00:00",
  "workspace_id": "ws_...",
  "run": {"id": "run_...", "session_id": "sess_...", "thread_id": "thread_...", "agent_id": "ap_...",
          "agent_revision_id": "apr_...", "status": "completed", "trigger": "input", "wait_reason": null,
          "failure": null, "schedule_origin": null},
  "attempt": null
}
```

Das Ereignis zeigt den Zustandswechsel an. Wenn du den aktuellen Zustand, die bei der Annahme verwendeten Optionen oder das Ergebnis brauchst, rufe den Run über die API mit Leseberechtigung im Workspace ab. Ereignisse zu Ausführungsversuchen füllen `attempt` mit `id`, `number`, `status`, `start_reason`, `yield_reason` und `failure`. Wenn Service einen fehlgeschlagenen Versuch wiederholt, wechselt derselbe Run zurück zu `accepted`. Dabei entsteht eine neue `run.accepted`-Zustellung mit eigener ID und den Daten zum fehlgeschlagenen Versuch. Verwende zur Deduplizierung die Zustell-ID, damit du solche Ereignisse mit identischer Run-ID und identischem Typ getrennt verarbeitest.

Ein Run wird im Status `waiting` abgeschlossen und bleibt im Verlauf in diesem Zustand. Beim Fortsetzen entsteht ein neuer Run mit eigener ID. Rufe den aktuellen Thread und seinen neuesten Run ab, bevor du auf eine Benachrichtigung zu `waiting` reagierst.

Bei Ereignissen zu Zeitplänen steht `schedule` anstelle von `run` und `attempt`. Es enthält `id`, `session_id`, `agent_id`, `name`, `state`, `pause_reason` und `version`. Ereignisse zu Zeitplanterminen nutzen `occurrence`, einen kompakten Verlaufseintrag mit IDs, Status, Grund und Abschlussfeldern ohne Momentaufnahme der Eingabe. Beim Abschluss kommen `execution_outcome`, `completion_run_id` und `completed_at` hinzu. Alle Ereignisgruppen haben `id`, `type`, `occurred_at` und `workspace_id`. Runs aus einem Zeitplan enthalten `run.schedule_origin: {schedule_id, occurrence_id}`.

Prüfe Benachrichtigungen mit einer Bibliothek für [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks). Übergib der Prüffunktion den unveränderten Request-Body und diese Header:

| Header              | Bedeutung                                                                                                                                               |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `webhook-id`        | Zustell-ID; entspricht dem Feld `id` der Payload. Verwende sie zur Deduplizierung.                                                                      |
| `webhook-timestamp` | Zeitpunkt der Signatur in Unix-Sekunden.                                                                                                                |
| `webhook-signature` | `v1,` gefolgt vom Base64-kodierten HMAC-SHA256-Wert von `{webhook-id}.{webhook-timestamp}.{body}`. Als Schlüssel dient das Base64-dekodierte Geheimnis. |

Wenn du in einem Python-Empfänger das Paket `standardwebhooks` installiert hast, genügt für die Prüfung eine kurze Funktion:

```python
from standardwebhooks import Webhook


def verify_event(secret: str, headers: dict[str, str], body: bytes) -> dict:
    return Webhook(secret).verify(body, headers)
```

Rufe die Funktion auf, bevor du das Ereignis verarbeitest. Wandle `WebhookVerificationError` in deinem HTTP-Framework in eine `4xx`-Antwort um. Dedupliziere nach erfolgreicher Prüfung anhand von `webhook-id`, speichere das Ereignis dauerhaft zur Verarbeitung und antworte mit `2xx`. Übergib den Body direkt aus der Anfrage, ohne ihn vorher erneut zu serialisieren. Synchronisiere die Uhr des Empfängers: Die Prüfung weist Zeitstempel mit mehr als fünf Minuten Abweichung zurück.

### Zustellung und Wiederholungen

Service speichert passende Zustellungen dauerhaft zusammen mit dem Zustandswechsel und wiederholt fehlgeschlagene Anfragen begrenzt oft. Die Zustellreihenfolge ist offen, Duplikate sind möglich und eine Zustellung kann den Status `dead` erreichen, ohne den Empfänger erreicht zu haben. Jeder `2xx`-Status innerhalb von `control.webhook_timeout` (standardmäßig 10 Sekunden) gilt als erfolgreich. Service folgt keinen Weiterleitungen. Ein Timeout kann auch eintreten, nachdem dein Empfänger das Ereignis angenommen hat. Dedupliziere Wiederholungen daher auf demselben Weg wie die erste Zustellung.

Bei fehlgeschlagenen Anfragen wächst das Warteintervall exponentiell auf bis zu 2, 4, 8, … Sekunden, mit 20 % Zufallsschwankung und einer Obergrenze von einer Stunde. Die maximale Anzahl an Versuchen steht in `outbox.by_kind.webhook.max_attempts`; ersatzweise gilt `outbox.defaults.max_attempts` (standardmäßig 12). Wenn alle Versuche ausgeschöpft sind, erhält die Zustellung den Status `dead`.

Prüfe Zustellungen über `GET /api/v1/subscriptions/{subscription_id}/deliveries` oder unter **Deliveries** in Console. Die Liste beginnt mit dem neuesten Eintrag. Jeder Eintrag enthält Status (`pending`, `delivered`, `dead`), Zustellversuche, den letzten Fehler und die Payload. Hänge `/{delivery_id}` an den Listenpfad an, um eine einzelne Zustellung abzurufen.

Behebe das Problem im Empfänger. Wähle dann für eine zur Wiederholung zugelassene Zustellung im Status `dead` **Retry delivery** oder rufe `POST /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}/redeliver` auf. `202` bestätigt, dass Service die Wiederholung mit einem neuen Versuchskontingent und der ursprünglichen ID, URL, Payload und demselben Geheimnis eingeplant hat. Rufe die Zustellung erneut ab, um das Ergebnis zu prüfen.

Service bewahrt Zustelleinträge standardmäßig einen Tag nach erfolgreicher Zustellung und vierzehn Tage nach dem Wechsel zu `dead` auf. Die Outbox-Richtlinie für Webhooks legt diese Fristen fest.

Wenn du eine vorhandene Instanz aktualisierst, lies [Webhook-Signaturen](upgrade-notes.md#webhook-signatures).
