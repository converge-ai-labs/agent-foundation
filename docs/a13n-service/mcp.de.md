---
title: Service über MCP verwalten
description: Verbinde Claude Code, Cursor oder eigene MCP-Clients mit dem integrierten MCP-Endpunkt von Service, um Workspace-Ressourcen abzufragen, zu konfigurieren und Fehler zu untersuchen.
---

Verbinde einen MCP-fähigen Client mit Service, um Workspace-Ressourcen zu verwalten und Runs zu untersuchen. Liste zum Einstieg die Agents auf oder durchsuche die installierte Dokumentation. Über dieselbe Verbindung kannst du anschließend eine Ressource lesen und mit dem zurückgegebenen ETag aktualisieren.

## Mit einem Workspace-Schlüssel verbinden

Du brauchst einen Service-Prozess mit API (`control` oder `all`), eine erreichbare URL und einen [Workspace-API-Schlüssel](identity.md#api-keys) mit den nötigen Berechtigungen. Reine Worker-Prozesse stellen keinen MCP-Endpunkt bereit.

1. Füge im Client eine MCP-Verbindung vom Typ **Streamable HTTP** hinzu.
2. Hänge `/api/v1/mcp/` an die Origin deiner Service-Instanz an und verwende das Ergebnis als Verbindungs-URL.
3. Hinterlege den Workspace-Schlüssel im Secret-Speicher des Clients und sende ihn im `Authorization`-Header als Bearer-Token.
4. Stelle die Verbindung her und lass dir die verfügbaren Tools anzeigen. Rufe `search_documents` oder ein Tool zum Auflisten von Agents auf, um die Verbindung zu prüfen.

Die Verbindungsdaten sehen wie folgt aus. Übertrage sie in das Konfigurationsformat deines Clients und ersetze den Platzhalter durch deinen Schlüssel:

```json
{
  "url": "https://service.example.com/api/v1/mcp/",
  "headers": {"Authorization": "Bearer REPLACE_WITH_WORKSPACE_KEY"}
}
```

Für die Tool-Erkennung und Tool-Aufrufe akzeptiert Service ausschließlich einen Workspace-API-Schlüssel in den Verbindungsheadern. Browser-Cookies werden abgelehnt; Zugangsdaten gehören in die Verbindungsheader. Der Workspace-Geltungsbereich und die Berechtigungen des Schlüssels bleiben unverändert. Falls du `X-Workspace-ID` setzt, muss die ID denselben Workspace bezeichnen.

Wenn Service hinter einem Proxy läuft, setze `server.public_url` auf die von außen erreichbare Service-URL und leite den öffentlichen `Host`-Header unverändert weiter. MCP prüft `Host` und `Origin` anhand des konfigurierten Ingress. Die Anfragen sind zustandslos: Replikate benötigen weder Sticky Sessions für MCP noch eine zweite Service-Runtime.

## Was MCP bereitstellt

Wähle den Transport passend zur Aufgabe:

| Aufgabe                                                                                                                                                           | Transport                                                                           |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Agents, Revisionen, Modelle, Provider, Skills, Verbindungen, Ausführungsumgebungen, Speicher, Asset-Metadaten und Webhook-Abonnements verwalten                   | MCP                                                                                 |
| Zeitpläne konfigurieren, Ausführungszeiten als Vorschau anzeigen, Zeitpläne aktivieren, pausieren oder archivieren, manuell auslösen und den Auslöseverlauf lesen | MCP; siehe [Zeitpläne](schedules.md)                                                |
| Sitzungen, Threads, Inbox-Einträge, Runs, Ausführungsversuche, Anzeigeinhalte, Nutzungsdaten, Traces und Spans lesen                                              | MCP                                                                                 |
| Findings einreichen sowie Findings oder den Analyseverlauf lesen                                                                                                  | MCP; siehe [Ausführungsprobleme](inspect-runs.md#find-and-improve-execution-issues) |
| Mitgelieferte Dokumentation durchsuchen                                                                                                                           | MCP-Tool `search_documents`                                                         |
| Eingaben an Agents senden, Ausführungen fortsetzen, abbrechen oder auf ihren Abschluss warten, Live-Ausgaben per SSE verfolgen                                    | Direktes HTTP                                                                       |
| Dateien und binäre Rohdaten hoch- oder herunterladen                                                                                                              | Direktes HTTP                                                                       |
| Organisationen, Mitglieder oder Berechtigungen verwalten sowie Browseranmeldung und OAuth-Abläufe nutzen                                                          | Direktes HTTP                                                                       |
| Findings prüfen, den Finding Agent vorbereiten oder eine Analyse starten                                                                                          | Direktes HTTP                                                                       |

Rufe die genauen Tool-Namen und Schemas aus deinem Deployment ab. Service leitet sie aus den explizit für MCP freigegebenen Operationen der zusammengestellten OpenAPI-Spezifikation ab. Dazu zählen auch freigegebene Distribution-Erweiterungen. Die Namen ergeben sich aus den Operation-IDs. Neue HTTP-Routen erscheinen erst nach expliziter Freigabe. Für MCP gelten dieselben Berechtigungen und Freigaberegeln: Für die Verwaltung von Abonnements brauchst du beispielsweise weiterhin die Workspace-Berechtigung `admin`.

## Ressourcen lesen und aktualisieren

Probiere den Ablauf mit einem eigenständigen Speicher aus, den du bearbeiten darfst:

1. Ermittle die Tools zum Lesen und Aktualisieren von Speichern.
2. Lies den Speicher anhand seiner ID. Notiere `body.id` und den genauen Wert aus `headers.etag` einschließlich Anführungszeichen.
3. Rufe das Update-Tool mit der ID, dem ETag als `expected_version` und der Änderung unter `request_body` auf.
4. Lies den Speicher erneut und prüfe den gespeicherten Leitfaden.

Mit diesen Beispielargumenten übernimmt der Speicher wieder den Standardleitfaden des Deployments. Ersetze beide Platzhalter durch die Werte aus der Leseantwort:

```json
{
  "memory_id": "mem_REPLACE_WITH_RETURNED_ID",
  "expected_version": "mem_REPLACE_WITH_RETURNED_ID:1",
  "request_body": {"guide": null}
}
```

Pfad- und Query-Argumente behalten ihre HTTP-Namen. Für Header-Argumente gilt kleingeschriebenes `snake_case`: Aus `Idempotency-Key` wird `idempotency_key`. Die Vorbedingung `If-Match` setzt du mit `expected_version`. Akzeptiert wird `{id}:{version}` (bei einem Modell `{key}:{version}`), mit oder ohne Anführungszeichen. Die ursprünglichen HTTP-Headernamen sind als Tool-Argumente nicht mehr zulässig. Bei unbekannten Argumenten nennt die Fehlermeldung die akzeptierten Namen.

JSON-Bodys stehen unter `request_body`. Ein weggelassener Wert, ein leeres Objekt und ein explizites `null` behalten ihre jeweilige Bedeutung. Akzeptiert eine Operation ausschließlich ein leeres Objekt, wie beim Zeitplanbefehl `enable`, kannst du `request_body` weglassen. In diesem Fall wird `{}` gesendet.

API-Tool-Ergebnisse enthalten `status`, `headers` und den unveränderten JSON-`body`. Sind Header wie `etag`, `x-request-id` oder `retry-after` vorhanden, werden sie kleingeschrieben zurückgegeben. Bei einer leeren `204`-Antwort ist `body: null`. Angaben zur Paginierung bleiben in `body`. HTTP-Fehler erscheinen als Tool-Fehler im selben Service-Fehlerformat.

Fehlt `expected_version`, lautet der Status `428`. Ist der Wert veraltet, lautet er `412`. Lies die geänderte Ressource und gleiche deine Bearbeitung damit ab, bevor du es erneut versuchst. MCP wiederholt keine Schreibzugriffe und erzeugt keine Idempotenzschlüssel. Geht eine Antwort verloren, prüfe den Zustand der Ressource, um festzustellen, ob der Schreibzugriff erfolgreich war.

## Einen fehlgeschlagenen Run untersuchen

1. Ermittle die Abfrage-Tools für Ausführungen und lies den Run anhand seiner ID. Suche bei Bedarf zuerst über Sitzungs- oder Thread-Abfragen nach ihm.
2. Lies die Ausführungsversuche und Anzeigeinhalte, um den Abbruchpunkt zu finden. Prüfe auch den Status des Runs: Ein einzelner Versuch kann fehlschlagen, obwohl sich der Run danach erholt.
3. Rufe Trace und Spans des Runs für die Diagnose ab. Gib dem Betriebsteam bei Rückfragen die Run-ID und den relevanten Fehler mit.

Für diese Abfragen gelten dieselben Workspace-Berechtigungen, Mandantenfilter und Schwärzungen wie bei direkten HTTP-Aufrufen. Setze Abläufe per HTTP fort oder brich sie damit ab; verfolge Live-Ausgaben per SSE. Unter [Monitoring](monitoring.md#troubleshoot-a-request-or-run) findest du die Diagnosefelder.

## Installierte Dokumentation durchsuchen

Rufe `search_documents` mit Suchbegriffen, einem `limit` von 1 bis 10 und `language` auf (`en` als Standard oder `zh-CN`):

```json
{"query": "upload skill", "limit": 3, "language": "en"}
```

Prüfe im Ergebnis die installierte Version, das Quelldokument, den Überschriftenpfad, die Quellzeilen und den Textauszug. `truncated` zeigt an, dass Treffer oder Teile des Auszugs fehlen. Ein leeres `results`-Array bedeutet, dass nichts gefunden wurde. Präzisiere die Suchbegriffe, wenn die Ergebnisse zu breit ausfallen.

Die Suche durchsucht offline die Titel, Überschriften und Markdown-Inhalte des installierten Service-Releases. Sie benötigt weder ein Modell noch eine Websuche. Links außerhalb von `docs/a13n-service/` können auf eine andere Version führen. Das Paket enthält die Einstiegsseite der API-Referenz; die Website generiert die einzelnen Operationsseiten separat. Das vollständige HTTP-Schema deines Deployments findest du unter `/api/v1/openapi.json`.

## Dateien per HTTP hoch- und herunterladen

Übertrage für einen Skill-Import die ZIP-Datei per HTTP und führe danach die JSON-Ressourcenoperation per MCP aus. Dein Client braucht eine eigene HTTP- oder Shell-Funktion sowie einen Schlüssel mit den erforderlichen Berechtigungen.

Setze `A13N_SERVICE_URL` auf die Service-Origin, `A13N_API_KEY` auf den Workspace-Schlüssel und `UPLOAD_KEY` auf einen neuen Schlüssel für diesen Upload. Bewahre ihn für Wiederholungsversuche auf. Führe mit dem gültigen lokalen [Skill-Paket](skills.md#add-a-skill) `release-notes.zip` folgenden Befehl aus:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: $UPLOAD_KEY" -F file=@release-notes.zip
```

Übernimm `upload_id` aus der Antwort und übergib den Wert an das ermittelte MCP-Tool zum Anlegen von Skills:

```json
{"request_body": {"source": {"kind": "upload", "upload_id": "upl_REPLACE_WITH_UPLOAD_ID"}}}
```

Setze zum Download einer Revision `SKILL_ID` und `REVISION_ID` auf die zurückgegebenen IDs. Wähle einen Ausgabedateinamen, der die ursprüngliche ZIP-Datei nicht überschreibt:

```sh
curl --fail-with-body \
  "${A13N_SERVICE_URL%/}/api/v1/skills/$SKILL_ID/revisions/$REVISION_ID/content" \
  -H "Authorization: Bearer $A13N_API_KEY" -o downloaded-release-notes.zip
```

Upload-Limits und Nachrichtenanhänge sind unter [Uploads und Assets](files-and-webhooks.md#uploads) beschrieben.

## Einen Agenten per HTTP ausführen und das Ergebnis verfolgen

Wähle einen Agenten per MCP aus und sende seine Eingabe per HTTP. Setze `AGENT_ID` auf die Agent-ID und `MESSAGE_KEY` auf einen neuen Schlüssel für diese Nachricht. Der Workspace-Schlüssel muss die Ausführung erlauben. Verwende `MESSAGE_KEY` nur bei einem erneuten Versuch für dieselbe Eingabe wieder:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$AGENT_ID\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Summarize these notes.\"}]}}"
```

Speichere `thread.id` als `THREAD_ID` und `entry.id` als `ENTRY_ID`. Solange die Eingabe in der Warteschlange steht, kann `run` in der Antwort `null` sein. Frage den Eintrag ab, bis `assigned_run_id` den Run angibt. Setze dann `RUN_ID` und lies den Run:

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
```

`assigned_run_id` bezeichnet den Run, der den Inbox-Eintrag verarbeitet. Frage den Run regelmäßig ab, bis die Ausführung zur Ruhe kommt und der Eintrag `consumed` erreicht. Lies bei `completed` das Feld `output`. Hole bei `waiting` die angeforderte Antwort, Freigabe oder das Tool-Ergebnis ein und setze die Ausführung ausdrücklich fort. Behandle `failed` und `cancelled` getrennt. Folgenachrichten und Wiederaufnahmen können weitere Runs starten. Verfolge daher über das ganze Gespräch hinweg jeden Inbox-Eintrag und seinen zugewiesenen Run. Trennt sich der Client, läuft die Ausführung weiter.

Verfolge Live-Ausgaben im [Sitzungsstream](stream-and-read-results.md#follow-a-session-stream). Die [Anwendungsintegration](connect-application.md) beschreibt den vollständigen HTTP-Ablauf und die verfügbaren SDKs.

## Interne Agent-Tools

[Referenz der internen Plattform-Tools lesen](platform-tools.md#internal-agent-tools).

## Tool-Namen und Präfixe

Verwende im Verbindungsformular der Console **Tool prefix** (API: `config.tool_prefix`). Bei **Automatic** leitet die Console das Präfix beim Speichern aus dem Verbindungsnamen ab. Mit einem eigenen Präfix unterscheidest du Konten desselben Providers. Mit **None (raw names)** bleiben die ursprünglichen Namen erhalten. Neu an einen Agenten angehängte Verbindungen übernehmen standardmäßig die Verbindungseinstellung. Beim Veröffentlichen einer Agent-Revision wird ihr effektives Präfix festgeschrieben.

Ein direkt bereitgestelltes Tool oder ein Tool in der nativen Tool-Erkennung trägt einen Namen wie `openviking_write`. Bei automatischer Proxy-Suche über Tool Search ist `openviking` der Gruppenname und `write` der lokale Name. In einer manuell konfigurierten Gruppe ersetzt der Gruppenname ein geerbtes Präfix. Ein eigenes Präfix bleibt nur erhalten, wenn es vom Gruppennamen abweicht.

Verwende den ursprünglichen Servernamen `write` unter `tools` in der Verbindungsauswahl, in `config.object_ref_tools` sowie in der `permissions`-Map der Auswahl. Präfixe ändern die zugrunde liegende Berechtigungs-ID `mcp/<connection-id>/write` nicht.
