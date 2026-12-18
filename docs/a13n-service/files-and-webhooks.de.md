---
title: Dateien hochladen und abrufen
description: Lade Anhänge für Service-Threads hoch, rufe von Agenten veröffentlichte Workspace-Dateien ab und empfange signierte Webhooks zu Statusänderungen.
---

Mit Assets hängst du Dateien an eine Nachricht an oder rufst Dateien ab, die ein Agent erstellt hat. Benachrichtigungen zu Statusänderungen richtest du separat nach der [Webhook-Anleitung](webhooks.md) ein.

## Uploads

Um eine lokale Datei anzuhängen, lädst du sie zuerst hoch und erstellst dann aus der zurückgegebenen Upload-ID ein Asset. Du brauchst einen Workspace-API-Schlüssel mit `write`-Berechtigung. Setze `A13N_SERVICE_URL` auf den Origin deiner Service-Instanz und `A13N_API_KEY` auf diesen Schlüssel.

1. Wähle eine lokale Datei, etwa `report.pdf`. Die Standardgrenze für die Dateigröße beträgt 8 MiB (`objects.upload_bytes`).
2. Wähle einen Idempotenzschlüssel für den Upload. Verwende für Wiederholungen derselben Anfrage denselben Schlüssel.
3. Sende Multipart-Formulardaten mit einem Teil namens `file`:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: report-upload-1" \
  -F 'file=@report.pdf;type=application/pdf'
```

Speichere die `upload_id` aus der Antwort für den nächsten Schritt. Die Antwort enthält außerdem Dateiname, Content-Type, Größe und den SHA-256-Hash `digest`. Ein Upload stellt die Dateidaten im Workspace bereit. Daraus kannst du ein Asset oder ein [Skill-Paket](skills.md#add-a-skill) erstellen.

Ein neuer Upload liefert `201`. Stimmen Aufrufer, Workspace, Schlüssel, Dateidaten, Dateiname und Content-Type überein, liefert eine Wiederholung `200` mit demselben Upload. Änderst du bei gleichem Schlüssel die Datei oder ihre Metadaten, antwortet Service mit `409 conflict` und dem Grund `idempotency_key_reused`. Uploads zählen außerdem zum Limit pro Identität: `objects.upload_limit` Anfragen pro `objects.upload_window_seconds` Sekunden.

## Assets

Erstelle mit der Upload-ID ein unveränderliches Asset mit einem Namen. Setze `UPLOAD` auf die oben zurückgegebene `upload_id`:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/assets" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"upload_id\": \"$UPLOAD\", \"name\": \"report.pdf\"}"
```

Beim ersten Erstellen erhältst du `201` und die `id` des Assets. Wiederholst du die Anfrage mit demselben Upload und Namen, erhältst du `200` und dasselbe Asset. Pro Upload entsteht höchstens ein Asset. Ein anderer Name bei einer wiederholten Anfrage führt zu einem Konflikt.

Füge die Asset-ID zusammen mit deiner Frage zum [Inhalt der Nachricht](agents-and-runs.md#submit-a-message) hinzu:

```json
[
  {"type": "text", "text": "Summarize the attached report."},
  {"type": "asset", "asset_id": "ast_..."}
]
```

Sende die Nachricht mit einer Identität, die den Agenten ausführen darf. Beim Run gelten für den Anhang die Zugriffsrechte dieser Identität. Je nach [Anhangstyp](agents-and-runs.md#attached-files) erhält der Agent den Inhalt als Medium, als Text oder als Datei in der Ausführungsumgebung.

So rufst du Assets ab oder legst sie still:

| Aufgabe                        | Anfrage                                                                |
| ------------------------------ | ---------------------------------------------------------------------- |
| Assets auflisten               | `GET /api/v1/assets`                                                   |
| Metadaten und ETag lesen       | `GET /api/v1/assets/{asset_id}`                                        |
| Datei als Anhang herunterladen | `GET /api/v1/assets/{asset_id}/content`                                |
| Asset stilllegen               | `POST /api/v1/assets/{asset_id}/retire` mit dem zugehörigen `If-Match` |

Die Stilllegung liefert `200` mit dem stillgelegten Asset und seinem neuen `ETag`. In vorhandenen Gesprächsverläufen bleibt der Inhalt lesbar. Neue Nachrichten können das Asset nicht mehr anhängen.

Wenn ein Agent Dateien veröffentlichen soll, aktiviere das Toolset `assets` und gib ihm eine Ausführungsumgebung mit Zugriff auf die Datei. Der Agent ruft `publish_asset` auf. Das zurückgegebene Asset hält unter `source` fest, bei welchem Run, Ausführungsversuch und Tool-Aufruf es entstanden ist. Für veröffentlichte Dateien gilt die Größenbegrenzung `objects.max_bytes`.

In Console lädst du eine vom Agenten veröffentlichte Datei über den Anhang im Chat herunter, auch nachdem du den Run erneut geöffnet hast. Der Chat kennzeichnet stillgelegte Dateien und deaktiviert ihre Download-Funktion.

## Webhooks

<span id="manage-in-console"></span> <span id="create-through-the-api"></span> <span id="payload-and-signature"></span> <span id="delivery-and-retries"></span>

Mit `GET /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}` prüfst du eine einzelne Zustellung. Hänge `/redeliver` an und sende ein `POST`, um eine endgültig fehlgeschlagene und zur Wiederholung zugelassene Zustellung erneut zu versuchen. `202` bedeutet, dass Service den neuen Versuch eingeplant hat. Einrichtung und Wiederholungsverhalten beschreibt die Anleitung [Webhooks zu Statusänderungen empfangen](webhooks.md#delivery-and-retries).
