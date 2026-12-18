---
title: Deine Anwendung anbinden
description: Integriere verwaltete KI-Agenten von Service über die offiziellen SDKs oder die HTTP-API in dein Backend. Nutze Workspace-API-Schlüssel und Idempotenzschlüssel und setze Runs nach einer manuellen Freigabe fort.
---

Um dein Backend mit einem bereits getesteten Agenten in Service zu verbinden, brauchst du die **Service URL**, die **Agent ID** und einen **API key** für den Workspace (Rolle `runner` oder höher). Verwende für Produktivanwendungen ein [Dienstkonto](identity.md#service-accounts) und bewahre die Schlüssel ausschließlich auf dem Server auf.

## Zugangsdaten einrichten

Öffne in Console das Menü des Agenten und klicke auf **Connect to app**. Setze `A13N_SERVICE_URL` auf die Basis-URL des Deployments und `A13N_AGENT` auf die ID des Agenten. Erstelle einen API-Schlüssel für den Workspace oder wähle einen vorhandenen aus. Stelle ihn deinem Backend als `A13N_API_KEY` zur Verfügung.

Für den Live-Sprachmodus verwendest du die [Realtime API (Alpha)](realtime.md). Dein Backend tauscht seinen Workspace-API-Schlüssel gegen ein einmalig gültiges Ticket ein und gibt das Ticket an den Client weiter.

## Mit einem SDK einsteigen

Speichere das Beispiel als `call_agent.py` und führe `uv run --python 3.13 --with 'a13n==0.9.0' call_agent.py` aus. Beispiele für TypeScript, Go und Rust findest du im [Schnellstart für die SDKs](sdks.md#choose-a-client).

```python title="call_agent.py"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Name two colors.")
        print(run.output if run.status == "completed" else run.status)

asyncio.run(main())
```

Speichere `run.thread_id`, um die Unterhaltung in Console unter **Sessions** wiederzufinden. Übergib beim nächsten Aufruf von `agent.run(...)` den Parameter `thread=run.thread_id`, um dieselbe Unterhaltung fortzusetzen.

## Einen wartenden Run fortsetzen

Prüfe bei `run.status == "waiting"` in Python die Felder `run.pending_approvals` und `run.pending_calls`. Hole die Entscheidungen des Nutzers oder die Ergebnisse der Client-Tools ein. Übergib alle Antworten in einer Map mit `tool_call_id` als Schlüssel an `await client.runs(run.id).resume(answers)`. Rufe anschließend auf dem zurückgegebenen Handle `await successor.result()` auf.

Wenn du HTTP direkt verwendest, sende die Maps `approvals` und `calls` mit einem neuen `Idempotency-Key` an den [Endpunkt zum Fortsetzen](agents-and-runs.md#resume-a-waiting-run).

## Direkte HTTP-Integration

Setze die oben genannten Umgebungsvariablen und sende mit `curl`, `jq` und `uuidgen` eine Nachricht. Geht die Antwort verloren, wiederhole die Anfrage mit exakt demselben `Idempotency-Key` und unverändertem Request-Body.

```sh
MESSAGE_KEY=$(uuidgen)

curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$A13N_AGENT\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Name two colors.\"}]}}" \
  > submitted.json

THREAD_ID=$(jq -r '.thread.id' submitted.json)
SESSION_ID=$(jq -r '.thread.session_id' submitted.json)
ENTRY_ID=$(jq -r '.entry.id' submitted.json)
```

Frage den Eintrag im Posteingang regelmäßig ab, bis er den Status `consumed` erreicht. Bei `failed` oder `withdrawn` beendest du die Abfragen und prüfst den Eintrag.

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

Sobald der Eintrag den Status `consumed` hat, setze `RUN_ID` auf den Wert von `assigned_run_id`. Frage den Run regelmäßig ab, solange sein Status `accepted` oder `running` ist:

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

Sende weitere Nachrichten mit jeweils einem neuen `Idempotency-Key` an `POST /api/v1/threads/$THREAD_ID/inbox`. Um den Fortschritt live zu verfolgen, abonniere die [SSE-Streams der Sitzung](stream-and-read-results.md#follow-a-session-stream) (`$SESSION_ID`) oder [Webhooks](webhooks.md).

Über die integrierten [Konnektorereignisse](connector-events.md) kannst du Ereignisse aus Composio-Konten empfangen und direkt Unterhaltungen mit Agenten starten.
