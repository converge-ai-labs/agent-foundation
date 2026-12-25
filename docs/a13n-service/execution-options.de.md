---
title: Erweiterte Ausführungsoptionen
description: Initialisiere neue Service-Threads mit einem importierten Nachrichtenverlauf, übergib MCP-Header pro Verbindung und passe die Tool-Ausführung und Steuerung laufender Runs an.
---

Nutze diese Optionen, wenn deine Anwendung einen importierten Verlauf, Header mit Geschäftskontext oder Kontrolle über Hintergrundausführung und Steuerung benötigt. Beginne mit einer funktionierenden [Anwendungsintegration](connect-application.md). Behalte die bei der Annahme gültige Richtlinie bei und prüfe Tool-Aufrufe mit ungewissem Ausgang, bevor du sie wiederholst.

## Festlegen, wie ein Run abschließt

Wenn eine regelmäßige Prüfung nur dann antworten soll, wenn es etwas zu melden gibt, füge der Run-Anfrage Folgendes hinzu:

```json
{
  "options": {
    "overrides": {
      "output_spec": {
        "alternatives": ["text", "builtin.finish_silently"]
      }
    }
  }
}
```

Das ersetzt die Ausgabevorgabe des Agenten nur für diesen Run. Wählt das Modell `finish_silently`, endet der Run erfolgreich (`status: "completed"`) mit `output: null` und ohne abschließende Chat-Antwort. Prüfe `status`, um einen still abgeschlossenen Run von `waiting` oder `failed` zu unterscheiden. Beschreibe in der Eingabe oder den Anweisungen, wann das Modell dieses Tool nutzen soll.

Wenn deine Anwendung den endgültigen Wert liefern soll, füge eine `client_tool`-Alternative mit `name`, optionaler `description` und einem Objektschema `schema` für die Parameter hinzu. Sobald `pending.calls` den Wert `terminal: true` enthält, sende das Aufrufergebnis über `POST /runs/{run}/resume`. Nutze die exakte `tool_call_id` als Schlüssel in `calls` und sende `"approvals": {}`. Ein Ergebnis mit `returned` schließt den Folge-Run mit dem angegebenen `value` ab; mit `failed` schlägt der Folge-Run fehl. Eine zweite Modellanfrage ist nicht nötig. Überschreitet der zurückgegebene Wert das konfigurierte Ausgabelimit, liefert der Aufruf `413 payload_too_large`. Setze denselben wartenden Run mit einem kleineren Wert fort. Weiteren Text sendest du als eigene Nachricht.

## Zugriff auf private Netzwerke

Setze für einen einzelnen Run `options.configuration.private_network_access` auf `deny` oder `allow_local`. Fehlt das Feld oder ist es `null`, verwendet Service die Session-Einstellung, die wirksame Agent-Einstellung oder den [Bereitstellungsstandard](configuration.md#outbound-requests), in dieser Reihenfolge. `providers.private_network_access` begrenzt alle Runs: Bei `deny` können neue Runs den Zugriff nicht freigeben.

Dieses Anfragefragment beschränkt den Run auf `vllm.internal` und übernimmt die geerbte Netzwerkrichtlinie. Ergänze `"private_network_access": "deny"` in `configuration`, um öffentliche Ziele zu erzwingen. Eine Steer-Nachricht mit eigener Konfiguration muss dieselben Host-Regeln und Erweiterungen wie der aktive Run verwenden. Ohne Netzwerkrichtlinie gilt dessen Wert.

```json
{"options": {"configuration": {"allowed_hosts": ["vllm.internal"]}}}
```

## Gesprächskontext importieren

Um eine externe Unterhaltung fortzusetzen, übergib den abgeschlossenen Gesprächsverlauf zusammen mit der neuen Nachricht an `POST /threads`. Ersetze den Platzhalter für den Agenten:

```json
{
  "agent_id": "ap_...",
  "message_history": [
    {"kind": "request", "parts": [{"part_kind": "user-prompt", "content": "We are planning a trip to Kyoto."}]},
    {"kind": "response", "parts": [{"part_kind": "text", "content": "How many days will you stay?"}]}
  ],
  "input": {"content": [{"type": "text", "text": "Three days. Suggest an itinerary."}]}
}
```

`message_history` nutzt das JSON-Nachrichtenformat von Pydantic AI. Die Grenzen liegen bei 256 Nachrichten und 256 KiB normalisiertem JSON. Zulässig sind Nutzereingaben, Modellantworten und abgeschlossene Tool-Aufrufe mit Ergebnis. Für jeden früheren Aufruf ist vor der nächsten Antwort, Nutzernachricht oder dem Ende des Imports ein Ergebnis mit passendem Namen und passender ID nötig. Frühere Tool-Aufrufe dienen nur als Kontext und werden nicht erneut ausgeführt.

Lege Systemanweisungen in der Agentenkonfiguration ab und sende aktuelle Medienanhänge in `input`. `message_history` ist abgeschlossenen früheren Nachrichtenwechseln vorbehalten. Metadaten und Run- oder Gesprächs-IDs der externen Anwendung bleiben im eingesendeten JSON lesbar und werden vor der Ausführung entfernt. Importierter Verbrauch fließt nicht in die Service-Abrechnung ein.

Der Import initialisiert nur den neuen Thread. Weitere Nachrichten und Abzweigungen setzen an seinem gespeicherten Checkpoint an. Der Import erzeugt keine historischen Service-Runs oder Anzeigeeinträge und kann bestehende Thread-Verläufe nicht ersetzen. Python-Anwendungen mit Pydantic AI können `ModelMessagesTypeAdapter.dump_json` zum Serialisieren verwenden. Andere Clients können das JSON direkt übergeben.

## Kontext-Header für Anfragen

Übergib fachliche Metadaten, die Modell- und MCP-Anfragen gemeinsam nutzen, im Nachrichtentext der API-Anfrage:

```json
{"options": {"context": {"headers": {"x-trace-id": "trace-123", "x-tenant-id": "acme"}}}}
```

Die Weiterleitung ist standardmäßig aktiv. Übergib nur Werte, die für die jeweiligen Anbieter und MCP-Server bestimmt sind. Die Werte sind als Run-Optionen lesbar. Speichere Geheimnisse in den Zugangsdaten des Anbieters oder der Verbindung. Service übernimmt eingehende HTTP-Header nicht automatisch. Die Zuordnung erlaubt 32 Namen, die sich unabhängig von Groß- und Kleinschreibung unterscheiden, Werte mit bis zu 4096 druckbaren ASCII-Zeichen und insgesamt 8 KiB. Header-Namen für Authentifizierung und Transport sind reserviert.

Der Kontext bleibt standardmäßig im Thread gespeichert. Weitere Nachrichten ohne expliziten Kontext übernehmen den zuletzt angenommenen Wert. Ein explizites Objekt ersetzt den gesamten Kontext. `{"options": {"context": {"headers": {}}}}` leert ihn. Neue Runs, die durch verspätete Tool-Ergebnisse oder Ergebnisse eines Sub-Agents ausgelöst werden, lesen den aktuellen Thread-Kontext. Ein aktiver Run und seine Wiederherstellungsversuche behalten den bei der Annahme erfassten Stand. Eine Steuerungsnachricht kann den Kontext weglassen oder unverändert wiederholen. Weicht der Wert ab, wartet die Nachricht auf einen späteren Run. Für Threads mit fixierter Ausführungskonfiguration gilt derselbe Kontextlebenszyklus.

Asynchrone Sub-Agenten übernehmen anfangs die Momentaufnahme des übergeordneten Runs und behalten dann ihren eigenen Thread-Kontext. Eine gewöhnliche Abzweigung beginnt ohne Kontext, wenn keiner angegeben ist. Eine Abzweigung mit fixiertem Snapshot übernimmt den Quellkontext. HTTP-Abfragen geben den Kontext aus, MCP-Abfragen filtern ihn heraus. Service kopiert ihn nicht automatisch in Prompts, Gesprächsverläufe oder die Umgebung von Befehlen.

Modellanfrage-Header und verbindungsspezifische `mcp_headers` überschreiben gleichnamige gemeinsame Header. Zugangsdaten und geschützte Protokoll-Header haben Vorrang. Für die Weiterleitung müssen sowohl der Schalter der jeweiligen Kategorie in der Instanz als auch `config.forward_context_headers` am Ziel aktiv sein. Fehlt die Zieleinstellung, gilt `A13N_HARNESS_FORWARD_CONTEXT_HEADERS` (standardmäßig `true`). Beim Speichern einer MCP-Verbindung wird der aufgelöste Wert gespeichert. Deaktiviere die Weiterleitung für eine Kategorie mit `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS=false` oder `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS=false`. Fetch-, Browser- und Shell-Aufrufe leiten diese Header nicht automatisch weiter.

## Aufrufer-Header

Nutze `mcp_headers` auf Thread-Ebene, wenn nur eine bestimmte MCP-Verbindung Kontext ohne Geheimnisse benötigt. Setze den Wert beim Erstellen des Threads oder mit `PATCH` und `If-Match`:

```json
{"mcp_headers": {"conn_...": {"x-tenant-id": "acme"}}}
```

Ersetze den Platzhalter durch die ID einer aktiven MCP-Verbindung im Workspace. Die Zuordnung ist auf 32 Verbindungen und insgesamt 16 KiB begrenzt. Service lehnt Authentifizierungs- und Protokoll-Header ab, einschließlich Namen, die die Verbindung für ihre eigenen Zugangsdaten nutzt. Jeder Run übernimmt den bei seiner Annahme festgelegten Stand. Abzweigungen und asynchrone Sub-Agenten erben ihn. Die Run-Ansichten lassen die Header-Werte aus.

## Ausführungsrichtlinie

Stelle die Hintergrundübergabe von Tools und die Steuerung laufender Runs getrennt ein:

- `tools.mode: inline` wartet, bis das Tool fertig ist. `auto` kann nach der Wartezeit im Vordergrund eine Referenz auf die weiterlaufende Ausführung zurückgeben.
- `steering: boundary` übernimmt Hinweise beim Übergang zur nächsten Modellanfrage. `immediate` kann das Warten im Vordergrund unterbrechen.

Service verwendet standardmäßig `auto`, fünf Sekunden Wartezeit im Vordergrund und `immediate`. Dieses Fragment für die Agentenkonfiguration legt dieselben Werte ausdrücklich fest:

```json
{"execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 5}, "steering": "immediate"}}
```

Für jedes einzelne Feld gilt **Run-Override → Thread-Override → ausgewählte Agentenrevision → Standard der Instanz**. Verwende `config.execution` am Agenten, `execution` beim Erstellen oder Ändern (`PATCH`) eines Threads und `options.execution` an einer Nachricht. Ein Thread-`PATCH` braucht `If-Match`. Ausgelassene Felder bleiben unverändert, einzelne `null`-Werte erben die nächstniedrigere Einstellung, und `{"execution":null}` entfernt den gesamten Override.

Service fixiert die wirksame Richtlinie bei der Annahme des Runs, auch wenn er zunächst wartet. Sie bleibt bei Wiederherstellung, Übergabe, Fortsetzung und automatischer Weiterführung gültig. Steuerungsnachrichten dürfen Einstellungen auslassen oder mit identischen Werten wiederholen. Eine Änderung liefert `execution_policy_immutable`. Sende für eine andere Richtlinie mit `delivery: next_run`. Frühere weiterlaufende Tool-Aufrufe bleiben zugänglich, auch wenn der neue Run den Modus `inline` verwendet.

In Console findest du **Execution policy** in der Agentenkonfiguration und die Standardwerte des Threads unter **Session actions**. **Options** beim Start einer Sitzung und die Richtlinieneinstellungen im Eingabefeld eines freien Threads gelten für einen Run. Unter **Details → Execution policy** findest du die fixierten Werte. Die Wartezeit im Vordergrund beträgt 0–300 Sekunden und begrenzt, wie lange der Tool-Aufruf synchron wartet, bevor die Beobachtung in den Hintergrund wechselt.

### Umgebungsvariablen für Befehle

Verwende `execution.environment` auf denselben drei Ebenen für Befehlsvorgaben ohne Geheimnisse:

```json
{"execution": {"environment": {"APP_MODE": "staging", "EMPTY": ""}}}
```

Pro Schlüssel gilt **Befehl → Run → Thread → Agent → fixiertes Umgebungsrezept**. Ein Thread-`PATCH` ersetzt die übergebene Zuordnung vollständig. `null` und `{}` leeren sie auf dieser Ebene. Ein leerer String setzt einen leeren Wert. Entfernst du einen Schlüssel, gilt wieder die Vorgabe der nächsten Ebene. Ob ein Befehl eine Variable ausdrücklich entfernen kann, hängt vom Anbieter ab. Schreibe Variablennamen unter Windows einheitlich.

Der Run fixiert die zusammengeführten Einstellungen von Agent, Thread und Run. Shell-Befehle, Hintergrundprozesse und ihre regulären Kindprozesse erhalten diese Einstellungen, ohne globale Variablen der Agent-Sandbox zu ändern. Inline-Sub-Agenten teilen sich die Einstellungen; asynchrone Sub-Agenten erben die fixierte Richtlinie. Abzweigungen mit fixiertem Snapshot behalten sie. Gewöhnliche Abzweigungen verwenden den ausgewählten Agenten und ihre eigenen Optionen. Lege Zugangsdaten im dafür vorgesehenen Secret-Speicher ab.

## Gespeicherte Tool-Ausführungen

Bei automatischer Hintergrundübergabe läuft ein unterstützter Aufruf weiter, nachdem das Modell die Referenz `exec-*` erhalten hat. Lies das Ergebnis dieser Referenz, um den Abschluss abzurufen. Ein weiterlaufender CodeAct-Aufruf umfasst auch seine verschachtelten Aufrufe.

Über Envd gestartete Shell-Ausführungen überstehen einen Worker-Wechsel, solange die ursprüngliche Daemon-Generation und die Envd-Session verfügbar sind. Der Ersatz-Worker beobachtet denselben Prozess unter der ursprünglichen Ausführungs-ID, auch wenn die Startantwort verloren ging. Er nutzt den beim ursprünglichen Run erfassten Mount und die aktuellen Berechtigungen, ohne einen weiteren Befehl oder Run zu starten. Bei einem vorübergehenden Verbindungsabbruch bleibt die Wiederherstellung offen. Geht die Daemon-Generation verloren, läuft die Envd-Session ab oder fehlen verwertbare native Statusdaten, erhält die Ausführung den Status `lost` mit ungewissen Auswirkungen. Andere im Worker-Prozess ausgeführte Aufrufe, darunter pausierte CodeAct-Fortsetzungen, erhalten bei Verlust ihres Workers ebenfalls `lost`.

Ein Thread verwendet kompatible Envd-Sessions in mehreren Runs und während Wartezeiten auf menschliche Eingaben erneut. Während der Arbeit hält Service sie offen. Nach der endgültigen Freigabe beginnt das Leerlaufzeitfenster der Session, standardmäßig eine Stunde. Geänderte Einbindungen oder Ausführungsrichtlinien verwenden getrennte Sessions. Runs bleiben auf dem Worker mit dem aktiven Ausführungskontext des Threads, bis dieser seine Zuständigkeit abgibt oder ein anderer Worker sie übernimmt.

Öffne **Tool executions** im Sitzungsmenü von Console oder in den Run-Details. Mit **Inspect** liest du Metadaten, mit **Read result** einen begrenzten Ergebnisausschnitt. Die API-Operationen liegen unter `/threads/{thread_id}`:

| Endpunkt                                       | Aktion                                                                   |
| ---------------------------------------------- | ------------------------------------------------------------------------ |
| `GET /tool-executions`                         | Aufrufe auflisten, optional nach `run_id`, `active` oder `kind` filtern. |
| `GET /tool-executions/{execution_id}`          | Status prüfen.                                                           |
| `GET /tool-executions/{execution_id}/result`   | Ergebnis mit `offset`, `limit` und `version` lesen.                      |
| `POST /tool-executions/{execution_id}/cancel`  | Abbruch anfordern.                                                       |
| `POST /tool-executions/{execution_id}/respond` | Ergebnis einer asynchronen Anfrage übermitteln.                          |

In Console kannst du asynchrone Fragen über dem Eingabefeld beantworten oder verwerfen. In deiner Anwendung findest du offene Anfragen mit `?active=true&kind=external`. Sende anschließend `{"status":"succeeded","value":…}` oder `{"status":"failed","error":"…"}`. Zum Antworten brauchst du die Ausführungsberechtigung im Workspace. Fragen erfordern ein menschliches Benutzerkonto. Verwende bei einer Wiederholung dieselbe Antwort. Abweichende Antworten und abgebrochene Anfragen liefern `409`. Durch Verwerfen startet kein neuer Run.

Referenzen gehören jeweils zu genau einem Thread. Wenn der Agent das Ergebnis abruft oder es erstmals in seinem Postfach ankommt, beginnt seine Aufbewahrungsfrist: standardmäßig eine Stunde und höchstens bis 24 Stunden nach Abschluss. Prüfungen in Console und über HTTP, einschließlich des Abrufens von Ergebnissen, ändern Zustellung und Aufbewahrungsfrist nicht. Wiederholte Lesezugriffe verlängern die Frist nicht. Abgelaufene Einträge liefern `404`.

Nach Annahme eines Abbruchs kann die Bereinigung noch laufen. Wenn du den ursprünglichen Run stoppst, fordert Service den Abbruch seiner weiterlaufenden Tool-Aufrufe an und verhindert, dass verspätete Ergebnisse weitere Arbeit auslösen. Das Stoppen eines Folge-Runs bricht nur die Tool-Aufrufe dieses Folge-Runs ab. Einbindungen bleiben in Benutzung, bis Tool-Arbeit und Bereinigung abgeschlossen sind.
