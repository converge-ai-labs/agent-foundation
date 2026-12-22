---
title: HTTP-Konventionen
description: Authentifizierungsheader, Workspace-Auswahl, Wiederholungen mit Idempotency-Key, bedingte Änderungen mit ETag, Cursor-Paginierung und strukturierte Fehler in der Service-HTTP-API.
---

Alle JSON-Endpunkte von Service liegen unter `/api/v1`. Das OpenAPI-Schema findest du unter `/api/v1/openapi.json`, die interaktive API-Dokumentation unter `/api/v1/docs`. Die API weist unbekannte Felder im Request-Body zurück. Zeitstempel entsprechen RFC 3339. Ressourcen-IDs haben ein Präfix für ihren Typ (`ws_`, `ap_`, `sk_`, `sess_`, `thread_`, `run_`). Modelle verwenden ihren `key`.

## Authentifizierung

Setze `A13N_SERVICE_URL` auf die Basis-URL deiner Instanz (zum Beispiel `https://service.example.com`) und `A13N_API_KEY` auf einen [Workspace-API-Schlüssel](identity.md#api-keys). Sende den Schlüssel im Authorization-Header als Bearer-Token:

```sh
curl -i "${A13N_SERVICE_URL%/}/api/v1/agents" -H "Authorization: Bearer $A13N_API_KEY"
```

Browser-Clients mit Login-Cookies (`/api/v1/auth/login`) müssen `X-CSRF-Token` bei allen Anfragen außer `GET`, `HEAD` und `OPTIONS` mitsenden. Der `Origin` muss zu `server.public_url` passen. Für die Kontoverwaltung, das Ausstellen von Schlüsseln und Einladungen brauchst du eine Anmeldesitzung.

### Workspace

- **API-Schlüssel:** Die API wählt den Workspace, an den der Schlüssel gebunden ist, automatisch aus.
- **Anmeldesitzung:** Sende für Workspace-Endpunkte (`/agents`, `/threads`, `/runs` usw.) den Header `X-Workspace-ID: ws_...`.

## Gleichzeitige Änderungen absichern

Verwende bei bedingten Schreibzugriffen `If-Match`, damit du Änderungen anderer Clients nicht überschreibst:

1. Rufe die Ressource per `GET` ab und kopiere den Antwortheader `ETag` samt Anführungszeichen.
2. Sende bei `PATCH`, `PUT` oder `DELETE` den Header `If-Match: "<id>:<version>"`. Ohne ihn erhältst du `428 precondition_required`. Ist der Wert veraltet, erhältst du `412 precondition_failed`. Rufe die Ressource vor einer Wiederholung erneut ab:

```sh
ETAG='"ap_example:1"'
curl -i -X PATCH "${A13N_SERVICE_URL%/}/api/v1/agents/ap_example" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $ETAG" \
  -d '{"description": "Answers billing questions"}'
```

Verwende das ETag des **Threads**, wenn du seine Inbox oder die eingebundenen Ausführungsumgebungen oder Speicher änderst. Bei Modellen enthält das ETag den Modellschlüssel statt der ID.

Die Ansichten für Speicher, Memory Spaces und die Organisationsrichtlinie eines eigenständigen Speichers liefern `Cache-Control: no-store`. Verwende das jeweilige `ETag` für Konfigurationsänderungen. Die Dateinutzung und der Fortschritt des Schedulers können sich bei unverändertem Tag ändern. Rufe die Ansicht erneut ab, wenn du diese Werte benötigst.

## Idempotente Anfragen

Sende einen eindeutigen `Idempotency-Key` mit 1–512 sichtbaren ASCII-Zeichen bei `POST` an `/threads`, `/threads/{id}/inbox`, `/runs/{id}/fork`, `/runs/{id}/resume`, `/schedules`, `/schedules/{id}/dispatch`, `/finding-analyses` und `/uploads`. Ist eine Antwort verloren gegangen, kannst du die Anfrage mit genau demselben Schlüssel und Body sicher wiederholen. Die Wiederholung liefert `200`. Sende denselben Schlüssel mit einer anderen Payload und die API antwortet mit `409` (`idempotency_key_reused`).

## Paginierung, Streams und Fehler

- **Cursor-Paginierung:** Setze `limit` (`1`–`100`, Standard `50`). Nutze `next_cursor` mit unveränderten Filtern, bis `next_cursor` den Wert `null` hat.
- **SSE-Streams:** Abonniere `GET /api/v1/sessions/{session_id}/stream` (siehe [Sitzungsstream verfolgen](stream-and-read-results.md#follow-a-session-stream)) oder rufe [große API-Ergebnisse in Ausschnitten](reading-api.md) ab.
- **Fehler:** Werte `error.code` aus (`invalid_argument` 400, `unauthenticated` 401, `forbidden` 403, `not_found` 404, `already_exists` / `conflict` 409, `precondition_failed` 412, `payload_too_large` 413, `disabled` 422, `precondition_required` 428, `rate_limited` 429 mit `Retry-After`, `internal` 500, `unavailable` 503). Bewahre `X-Request-Id` (`error.request_id`) für die Fehlersuche auf.
