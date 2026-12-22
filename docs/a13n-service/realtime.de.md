---
title: Realtime API (Alpha)
description: Führe in Service native Sprachdialoge mit OpenAI, Azure OpenAI, Gemini Live oder xAI über WebRTC oder WebSocket mit PCM.
---

Mit Service Realtime verbindest du einen Client mit einem Agenten, dessen Modell Echtzeitdialoge nativ unterstützt. Audio und Text laufen in derselben Unterhaltung und teilen sich Tools und Verlauf des Agenten. Die API ist **Alpha**. Clients sollten zusätzliche Felder und neue Ereignistypen tolerieren.

## Eine Unterhaltung starten

Wähle als Primärmodell des Agenten ein [Modell](models.md) mit einer API für Echtzeitanrufe. Verwende im Backend einen [Workspace-API-Schlüssel](connect-application.md) mit der Berechtigung `run`. Rufe zuerst die verfügbaren Funktionen ab und fordere dann ein einmalig einlösbares Ticket an:

```bash
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime?agent_id=$AGENT_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"

curl -fsS "${A13N_SERVICE_URL%/}/api/v1/realtime/sessions" \
  -H "Authorization: Bearer $A13N_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"agent_id\":\"$AGENT_ID\",\"transport\":\"websocket\"}"
```

Prüfe vor dem Erstellen des Tickets `can_start` und `transports`. Die Verfügbarkeitsabfrage nennt außerdem die PCM-Abtastraten, die konfigurierte Höchstdauer und ob sich das Modell manuell unterbrechen lässt. Ob und welche Bildanhänge das ausgewählte Modell unterstützt, zeigen `accepts_images`, `supported_image_types` und `max_images_per_input`.

Übergib dem Medienclient nur die Ticketantwort. Löse das Ticket innerhalb von `expires_in` (30 Sekunden) ein, indem du dich mit `websocket_path` am Origin von Service verbindest. Biete zuerst das Protokoll und dann das Ticket an:

```js
const endpoint = new URL(ticket.websocket_path, serviceOrigin);
endpoint.protocol = endpoint.protocol === "https:" ? "wss:" : "ws:";
const socket = new WebSocket(endpoint, [ticket.subprotocol, ticket.ticket]);
socket.binaryType = "arraybuffer";
socket.onmessage = ({ data }) => {
  if (typeof data !== "string") return; // Play PCM at audio_output_hz.
  const event = JSON.parse(data);
  if (event.type === "ready") {
    socket.send(JSON.stringify({ type: "text", text: "What can you do?" }));
  }
};
```

Die Ticketantwort enthält `session_id`, `thread_id` und `run_id`. Der Frame `accepted` bestätigt, dass Service den Run erstellt hat. Warte auf `ready`, bevor du Text oder Medien sendest. Für die Verbindung mit dem Ticket ist kein separater Start-Frame nötig. Sende zum Auflegen `{"type":"stop"}` und beende die lokale Medienaufnahme und -wiedergabe sofort. `sealed` bestätigt den endgültigen Run-Status. Bricht die Verbindung vorher ab, rufe vor dem erneuten Verbindungsaufbau `GET /api/v1/runs/{run_id}` ab.

## Eine Unterhaltung fortsetzen oder abzweigen

Sende `agent_id` bei der Ticketanforderung und wähle aus, wo der Anruf beginnen soll:

| Ziel                               | Felder der Ticketanforderung                                                                                                                                                                                                                           |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Neue Unterhaltung starten          | Lass `thread_id` und `fork_run_id` weg. Verwende `draft` für den Einstiegstext, `memory` für die Speichereinstellungen der Sitzung sowie `memories` und `environments` für die anfänglichen Einbindungen des Threads.                                  |
| Unterhaltung fortsetzen            | Übergib die bestehende `thread_id`, um an den gespeicherten Verlauf anzuknüpfen, sobald der Thread geöffnet und frei ist. Verwende dieselbe ID bei der Verfügbarkeitsabfrage.                                                                          |
| Von einem früheren Anruf abzweigen | Übergib die ID des abgeschlossenen Realtime-Runs als `fork_run_id` und seine ursprüngliche `agent_id`. Die Abzweigung erstellt in derselben Sitzung einen neuen Thread und übernimmt Verlauf, Agentenrevision und Run-Optionen vom ursprünglichen Run. |

In einem freien Thread kannst du zwischen normalen Text-Runs und Echtzeitanrufen wechseln. Wähle für den Anruf eine Revision mit Realtime-Primärmodell oder setze `options.overrides.model` bei der Ticketanforderung auf den zugehörigen Modellschlüssel. Wenn du das Modell überschreibst, übergib denselben Schlüssel bei der Verfügbarkeitsabfrage als `model`. Wähle für die Rückkehr zu einem [normalen Text-Run](agents-and-runs.md#submit-a-message) wieder ein Modell ohne Realtime. Setze bei WebSocket `audio: false`, wenn du Text oder unterstützte Bilder als Eingabe und Sprache als Ausgabe möchtest. WebRTC benötigt Audio als Eingabe.

## Bilder an einen Sprachanruf anhängen

Du kannst vor oder während eines Anrufs Bilder mit oder ohne Text anhängen. Console bietet Anhänge an, wenn sie das gewählte Modell unterstützt:

- OpenAI Realtime und Azure OpenAI Realtime: bis zu vier JPEG- oder PNG-Bilder pro Nachricht.
- Gemini Live: ein JPEG pro Nachricht. Ein Texteingabeschritt kann nur das zuletzt empfangene Bild verwenden.
- NexusHub Live — ein JPEG-Bild pro Nachricht.
- OpenAI GPT-Live und Grok Voice: keine Anhänge. Der GPT-Live-Adapter sendet eingegebene Fragen und Bilder nicht zusammen an das visuelle Backend.

Ein Bild darf höchstens 4 MiB groß sein. Zusätzlich gelten die Upload-Limits der Instanz.

API-Clients lesen `accepts_images`, `supported_image_types` und `max_images_per_input` aus `GET /api/v1/realtime`. Lade jede Datei mit `POST /api/v1/uploads` hoch und erstelle daraus mit `POST /api/v1/assets` ein Asset. Für den Einstiegsentwurf übergibst du die Asset-IDs im Ticketfeld `draft_asset_ids`. Sende während des Anrufs `{"type":"input","text":"What do you see?","asset_ids":["ast_…"],"respond":true}` über WebSocket. Lass `text` weg, um nur ein Bild zu senden. `respond` ist standardmäßig `true`. Setze es auf `false`, wenn du eine Eingabe ohne Antwortwunsch hinzufügen willst. Textfelder akzeptieren bis zu 8.192 Zeichen. Ein Frame mit `invalid_argument` und `recoverable: true` bedeutet, dass Service die Eingabe abgelehnt hat. Du kannst sie korrigieren, ohne die Verbindung neu aufzubauen.

## Anbieter und Transport auswählen

| Modell-API        | Anbieter              | Sprachtransport       | PCM-Ein- und -Ausgabe | Prüfung in Service                              |
| ----------------- | --------------------- | --------------------- | --------------------- | ----------------------------------------------- |
| `openai.realtime` | OpenAI Realtime       | WebRTC, WebSocket PCM | 24 / 24 kHz           | Anbieteradapter und deterministische Tests      |
| `openai.live`     | OpenAI GPT-Live       | WebRTC, WebSocket PCM | 24 / 24 kHz           | Anbieteradapter und deterministische Tests      |
| `nexushub.live`   | NexusHub GPT-Live 1.2 | WebSocket PCM         | 24 / 24 kHz           | Lokaler WebRTC-Loopback mit simuliertem Gateway |
| `azure.realtime`  | Azure OpenAI Realtime | WebRTC, WebSocket PCM | 24 / 24 kHz           | Anbieteradapter und deterministische Tests      |
| `google.realtime` | Google Gemini Live    | WebSocket PCM         | 16 / 24 kHz           | Anbieteradapter und deterministische Tests      |
| `xai.realtime`    | xAI Grok Voice        | WebSocket PCM         | 24 / 24 kHz           | Anbieteradapter und deterministische Tests      |

Die Tabelle beschreibt Tests mit simulierten Transporten und Adaptern. Prüfe die für deine Instanz vorgesehenen Modelle und Transporte mit deinen eigenen Anbieterzugangsdaten gegen die echten Endpunkte.

- **WebSocket PCM:** Sende und empfange Mono-PCM mit vorzeichenbehafteten 16-Bit-Samples in Little-Endian-Reihenfolge als Binärframes. Jeder Eingabeframe darf nur vollständige Samples enthalten und höchstens 16 KiB groß sein. Passe die Abtastrate der Aufnahme an `ready.audio_input_hz` an und spiele Ausgaben mit `ready.audio_output_hz` ab. Der alte Alias `ready.audio_hz` bezieht sich immer auf die Ausgabe. Nutze `ready.supports_interruption`, um zu entscheiden, ob du eine manuelle Unterbrechung anbietest.
- **WebRTC:** Erstelle eine `RTCPeerConnection` nur für Audio. Das Ticket kann über `ice_servers` STUN- oder TURN-Einstellungen liefern. Lass beim Erstellen der Browser-Konfiguration die optionalen Felder für Benutzername und Zugangsdaten weg, wenn keine Werte vorliegen. Sende innerhalb von zehn Sekunden nach Annahme der WebSocket-Verbindung das lokale SDP als `{"type":"offer","sdp":"…"}` (bis zu 32.768 Zeichen) und übernimm `answer.sdp`. Warte mit Audio auf `ready` und die aufgebaute Peer-Verbindung. Der Browser handelt sein Medienformat unabhängig von den durch Service gemeldeten PCM-Abtastraten aus.

Die folgenden Vorgaben gelten für direkte Verbindungen. Für NexusHub Live gilt die separate Konfiguration unten. Die Zugangsdaten des Anbieters bleiben in Service. Verwende die offiziellen Endpunkte: `api.openai.com`, `api.x.ai`, `generativelanguage.googleapis.com` oder den Azure OpenAI `resource_endpoint` auf `*.openai.azure.com`. Nutze den API-Schlüssel des Anbieters; bei OpenAI erfolgt die Authentifizierung standardmäßig per Bearer-Token. Echtzeitanrufe unterstützen keine eigenen Gateways, zusätzlichen Header oder Header für Sitzungsaffinität. Setze `base_url` weder für Azure (mit `resource_endpoint`) noch für Gemini (mit Standardendpunkt).

### NexusHub Live

Die NexusHub-Installation muss `POST /v1/live/tasks` mit `gpt-live.v1` und `POST /v1/chat/completions` unterstützen. Dasselbe Token braucht beide Berechtigungen. Setze auf Control und Worker `providers.nexushub_live_base_url = "https://gateway.example.com/v1"` mit dem tatsächlichen Hostnamen. Ohne diesen Eintrag bleibt die Integration deaktiviert. Erlaube dem Worker den Zugriff auf das HTTPS-Gateway und den WSS-Signalisierungsdienst aus dem Ticket sowie UDP zum WebRTC-Gegenüber.

Wähle unter **Modelle → Modell hinzufügen** einen kompatiblen Anbieter vom Typ `openai` mit genau dieser Basis-URL. Nutze die Bearer-Authentifizierung mit dem NexusHub-Token im API-Schlüsselfeld, ohne zusätzliche Header oder Sitzungsaffinität. Wähle **NexusHub GPT-Live 1.2** (`nexushub.live`). Gib den Live-Fähigkeitsschlüssel, `+` und den Namen eines Chat-Completions-Modells mit Bildverarbeitung und Funktionsaufrufen ein, etwa `live-ability+vision-planner`. Wähle das gespeicherte Modell für den Agenten. Prüfe vor der Ticketausstellung `can_start` und das Zeitlimit. Ein Gespräch dauert höchstens 270 Sekunden, bei einem niedrigeren Bereitstellungslimit entsprechend kürzer.

WebSocket PCM ermöglicht gleichzeitige Aufnahme und Wiedergabe. Sende für die Bildschirmfreigabe mehrere Nachrichten im Format `{"type":"input","asset_ids":["ast_…"],"respond":false}` mit je einem vorhandenen JPEG-Asset. Der Worker überträgt das neueste Bild über eine reine WebRTC-Sendespur. Jedes hochgeladene Bild erhöht Speicherbedarf und Latenz. Bei verbundenem Computer-Desktop kann der Worker Bilder direkt senden, ohne eine Antwort auszulösen. Client und Service handeln keine Rohvideospur aus.

GPT-Live kennzeichnet delegierte Aufgaben mit einer ID. Der Worker sendet die letzten Transkripte, das neueste JPEG, sofern vorhanden, die Agentenanweisungen und die angebotenen Werkzeugdefinitionen an ein zweites Modell am selben Gateway. Es kann pro Aufgabe einen Werkzeugaufruf vorschlagen. Der Agent prüft die Argumente, holt erforderliche Freigaben ein und führt das Werkzeug aus. Das Textergebnis geht zurück an die Sprachsitzung. Beide Modelle können Kosten verursachen. Prüfe, ob deine Datenrichtlinie die Freigabe von Bildschirm und Gespräch für beide erlaubt.

## Untertitel, Freigaben und Unterbrechungen verarbeiten

- **Untertitel:** Aktualisiere Untertitel mit `transcript`-Frames anhand von `message_id` und `role` (`user` oder `assistant`). Ersetze den aktuellen Text mit `text`. `final: true` kennzeichnet eine fertige Transkription. Nach dem Anruf kannst du den gespeicherten Text aus den [Anzeigeeinträgen des Runs](stream-and-read-results.md#results) abrufen.
- **Tool-Freigaben:** Zeige `name` und `arguments` (einen String) aus `approval_required` an. Sende `{"type":"approval","call_id":"…","approve":true}` oder setze `approve` auf `false`. Schließe den Dialog, sobald du die Entscheidung gesendet oder `approval_expired` für diese `call_id` erhalten hast. Entferne beim Verbindungsende alle offenen Dialoge. Prüfe am gespeicherten Tool-Ergebnis, was ausgeführt wurde.
- **PCM-Sprachausgabe unterbrechen:** Verfolge ab null den Byte-Offset jedes ausgegebenen Binärframes, auch für lokal verworfene Frames. Nach einer Ausgabelücke legt `playback_position.offset` den Startoffset des nächsten Frames fest. Stoppe bei einer Unterbrechung die Wiedergabe, verwirf vorgemerktes Audio und sende dann `{"type":"interrupt","played_bytes":6000}` (wenn das Gerät beispielsweise vom Frame mit Startoffset 4.800 bereits 1.200 Bytes abgespielt hat). Warte auf `interrupted`, bevor du neues Audio abspielst. Modelle mit Unterstützung für gekürzte Ausgaben behalten anhand dieser Position den bereits abgespielten Teil.
- **WebRTC-Sprachausgabe unterbrechen:** Schalte die lokale Wiedergabe stumm und sende `{"type":"interrupt"}`. Hebe die Stummschaltung bei `playback_start` für neue Sprache auf oder bei `playback_end`, falls der Anbieter die unterbrochene Antwort fortsetzt (etwa GPT-Live). `interrupted` bestätigt, dass Service die Unterbrechung verarbeitet hat. Der Client kann auf `barge_in` reagieren, wenn der Server einen Spracheinsatz erkennt oder eine Unterbrechung vom Anbieter erhält. `ready.supports_interruption` zeigt an, ob du eine Schaltfläche zum manuellen Unterbrechen anbieten kannst.

## Limits und Fehler behandeln

Die Ticketantwort enthält die effektive `max_duration_seconds`. Lass das Anfragefeld weg, um das Servermaximum zu verwenden (standardmäßig 30 Minuten), oder fordere mindestens 30 Sekunden und höchstens das Servermaximum an. Die Zeit läuft ab dem Aufbau der Anbieterverbindung. Liegt die Grenze über 60 Sekunden, sendet Service einmal `limit_warning` mit `remaining_seconds: 60`. Standardmäßig endet ein Gespräch nach fünf Minuten Inaktivität. Sprache, Text, Tool-Arbeit und Freigabeentscheidungen zählen als Aktivität. Laufende Tool-Aufrufe im Vordergrund und offene Freigabedialoge setzen das Inaktivitätslimit aus. Betreiber können es mit `worker.realtime_idle_seconds = 0` deaktivieren. Wo anwendbar, begrenze Modellanfragen mit `options.max_usage.requests`.

`ending` weist den Client an, Aufnahme und Wiedergabe anzuhalten, während Service den Run speichert. Prüfe `sealed.status`, gegebenenfalls `sealed.reason` und bei Fehlerframes `code`. Achte beim Ausrollen auch auf einen `draining`-Frame mit `code: "worker_draining"`:

| Code oder Grund                                | Aktion des Clients                                                                                                         |
| ---------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `duration_limit`, `idle_timeout`               | Der Run endete mit `completed`. Starte im selben Thread einen neuen Anruf, um fortzufahren.                                |
| `usage_limit_exceeded`, `authority_revoked`    | Warte, bis sich Budget oder Zugriff ändern, bevor du erneut startest.                                                      |
| `invalid_argument`                             | Korrigiere die Anfrage oder den Frame. Bei `recoverable: true` kannst du die Eingabe auf derselben Verbindung korrigieren. |
| `realtime_transport_failed`, `worker_draining` | Prüfe Run und Thread und fordere mit wachsender Wartezeit ein neues Ticket an.                                             |
| `realtime_unavailable`                         | Prüfe erneut die Verfügbarkeit und Betriebsbereitschaft von Service oder des Anbieters.                                    |
