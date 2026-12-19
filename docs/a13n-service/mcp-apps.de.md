---
title: MCP Apps einbetten
description: Binde interaktive MCP-App-Oberflächen aus Service-Unterhaltungen in deine Webanwendung ein. Nutze dafür isolierte Origins und auf die App beschränkte Berechtigungen.
---

Diese Anleitung zeigt dir, wie du interaktive Ergebnisse einer Remote-MCP-Verbindung in deiner Anwendung anzeigst. Du brauchst einen authentifizierten Service-Client, einen kompatiblen MCP-Server und eine isolierte iframe-Bridge. [Konfiguriere und teste zuerst die Verbindung](tools.md#connections). Öffne dann die gespeicherte App, ohne den ursprünglichen Tool-Aufruf zu wiederholen.

## MCP Apps in deine Anwendung einbetten

Deine Anwendung kann eine MCP App aus einem Tool-Ergebnis anzeigen. Service speichert die ursprünglichen Argumente, die Deklaration und das vollständige Ergebnis einschließlich `_meta`. Sobald deine Anwendung die App öffnet, ruft Service das HTML ab. Console zeigt keine Apps an.

So verarbeitest du Live-Ausgaben:

1. Abonniere `GET /api/v1/sessions/{session_id}/stream`.
2. Behandle ein Delta mit `a13n.mcp_apps` als Verweis auf eine App, die noch geladen wird. Auch `unavailable: false` ist zu diesem Zeitpunkt vorläufig.
3. Warte auf `app_ready`. Dieses Ereignis bestätigt, dass die Originaldaten und der Verweis dauerhaft gespeichert sind. Identifiziere jede App anhand von `(run_id, app_id)`. Nach einem Verbindungsaufbau können die Ereignisse erneut eintreffen.
4. Öffne die App mit `run_id` und `apps[].app_id` aus dem Ereignis.

Das Ereignis folgt auf die gespeicherten `items`, nachdem ein Checkpoint mit der App gesichert wurde. Der Run kann zu diesem Zeitpunkt noch laufen. Schlägt die Veröffentlichung fehl, entsteht ein Verweis auf eine nicht verfügbare App, und das Ereignis bleibt aus. Gespeicherte Verweise auf verfügbare Apps aus `GET /api/v1/runs/{run_id}/items` kannst du direkt öffnen, auch wenn der Run nach einem Verbindungsabbruch bereits beendet ist. Der Thread-Stream sendet kein `app_ready`.

| Anfrage                                                   | Body                                  | Ergebnis                                               |
| --------------------------------------------------------- | ------------------------------------- | ------------------------------------------------------ |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/open`           | Keiner                                | Gespeicherte Originaldaten und aktuelles HTML          |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/tools/call`     | `{"name":"increment","arguments":{}}` | Unverändertes MCP-Ergebnis unter `result`              |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/resources/read` | `{"uri":"ui://counter/app.html"}`     | Aktuelles HTML und Metadaten zur gespeicherten App-URI |

Jede Anfrage verwendet einen neuen MCP-Client und prüft die aktuellen Zugriffsrechte. Beim Öffnen wird das ursprüngliche Tool nicht erneut aufgerufen. Server, die die ursprüngliche MCP-Sitzung des Workers voraussetzen, werden nicht unterstützt. Tool-Aufrufe über Schaltflächen müssen zur Tool-Auswahl und den Berechtigungen des ursprünglichen Agenten sowie zur aktuellen Tool-Auswahl der Verbindung passen. Die App muss außerdem für den Aufrufenden sichtbar sein. Service lehnt Vorgänge ab, für die eine Freigabe oder eine Prüfung durch das Modell erforderlich ist. Deployments mit einer Zulassungsrichtlinie müssen die Zulassung von Apps ausdrücklich unterstützen.

Erstelle das iframe, setze die Content Security Policy (CSP) der Ressource und die Isolation durch und übergib die ursprünglichen Argumente und das Ergebnis über deine MCP-App-Bridge. Deine Anwendung verwaltet den Zustand der Ansicht und übermittelt Kontext oder Nachrichten über die bestehende Run-API. Die Ergebnisse nachfolgender Tool-Aufrufe bleiben beim Aufrufenden. Sie ersetzen das Originalergebnis nicht und landen nicht im Modellverlauf. Aufrufe werden nicht automatisch wiederholt: Prüfe bei `outcome_unknown` den Zustand des externen Systems, bevor du den Aufruf wiederholst. Service ruft das HTML jedes Mal neu ab; es kann von der Version abweichen, die ein früheres Ergebnis erzeugt hat. Aktualisiere beim Umstieg auf Checkpoint-Format 4 zuerst die Control-Prozesse und alle lesenden Komponenten, bevor du neue Worker startest.
