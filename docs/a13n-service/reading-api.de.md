---
title: Große API-Ergebnisse gezielt abrufen
description: Rufe kompakte Zusammenfassungen, einzelne Markdown-Abschnitte und größenbegrenzte Fragmente aus Service-Ressourcen ab, ohne das Kontextfenster auszuschöpfen.
---

Die [HTTP-Konventionen](http.md) erklären die Authentifizierung. Die Anleitung [Eine Anwendung anbinden](connect-application.md) führt dich bei deiner ersten Integration durch eine Unterhaltung.

## Zusammenfassungen und ausgewählte Details abrufen

Suche in umfangreichen Verläufen zuerst den Datensatz und rufe dann das benötigte Feld ab. Beispiel:

```http
GET /api/v1/runs?status=failed&limit=10
GET /api/v1/runs/{run_id}?section=failure
GET /api/v1/runs/{run_id}/items?view=compact&kind=tool_call&state=failed
GET /api/v1/runs/{run_id}/items/{item_id}/content?ordinal={ordinal}&field=result&offset=0
```

Setze die zurückgegebene Run-ID, die ID des Eintrags und dessen tatsächlichen `ordinal`-Wert ein. Kompakte Abfragen beginnen beim ältesten Eintrag, sofern du weder `before` noch `after` angibst. Verwende `next_before` oder `next_after` auch dann weiter, wenn eine gefilterte Seite leer ist. Ungefilterte Detailabfragen liefern die neuesten Einträge samt vollständigem Ende des Verlaufs.

Run-Listen und Abfragen der Run-Abstammung liefern Metadaten und `input_preview: {text, truncated}` mit bis zu 200 Unicode-Codepoints (ohne Angabe von `view`; die vollständigen Details stehen unter `/runs/{run_id}`). Die Run-Liste eines Threads akzeptiert außerdem `anchor=<run_id>` als Ausgangspunkt und enthält `total` sowie die chronologische `number` jedes Eintrags (ab eins). Cursor führen zu älteren (`next_cursor`) und neueren (`previous_cursor`) Runs. Verbrauchsübersichten enthalten die `run_number` bereits.

Revisionen, Modelle, Inbox-Einträge, Anzeigeelemente, Spans und die Detailansicht eines einzelnen Runs unterstützen `view=compact`. Ohne diese Angabe gilt `view=detailed`. Kompakte Listen enthalten standardmäßig zehn Datensätze. Kompakte Listen und Run-Suchen können beim gemeinsamen Antwortlimit von 10.000 Zeichen vorzeitig enden. Nutze den zurückgegebenen Cursor, bis du alle Ergebnisse abgerufen hast.

Prüfe anhand der Antwortmetadaten, ob die Vorschau vollständig ist:

- `truncated` kennzeichnet eine gekürzte Vorschau. `omitted_sections` nennt Felder, die du separat abrufen kannst.
- `source_truncated` kennzeichnet Inhalte, die bereits vor dem Speichern gekürzt wurden. Der verworfene Teil ist nicht mehr abrufbar.
- `representation: fragment` liefert `text`, eine Inhaltsversion `version`, `next_offset` und `has_more`. Sende den zurückgegebenen Offset und die Version bei der nächsten Anfrage mit. Offsets zählen Unicode-Codepoints. Beginne bei `409 conflict` mit dem Grund `content_changed` von vorn. Setze JSON-Fragmente vor dem Parsen wieder zum vollständigen Wert zusammen.
- Eine Suche nach der exakten Zeichenfolge in `query` liefert passende Textausschnitte mit Kontext. Suche ab `next_offset` nach weiteren Treffern.

Wähle den Detailendpunkt passend zur Aufgabe:

| Aufgabe                  | Abfrage                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Konfiguration bearbeiten | Rufe eine Revision mit `section=all` oder ein Feld wie `instructions` ab. `/agent` für einen Run akzeptiert `original`, `effective` oder `overrides` als Abschnitt und für `original` und `effective` optional `part`. `/compare` für eine Revision akzeptiert `base_revision_id` und optional einen Abschnitt. Hole vor dem Bearbeiten die vollständige Originalkonfiguration und das ETag der aktuellen Revision. Lasse unbeteiligte Felder unverändert. |
| Tool-Definitionen prüfen | Suche unter `/toolsets/index`, `/connections/{connection_id}/tools/index` oder `/connector-providers/{provider_id}/apps/{app}/actions/index`. Rufe den zugehörigen Endpunkt `/definitions` mit bis zu fünf exakten `name`-Werten als wiederholten Parametern auf. Prüfe `missing` und `oversized`. Rufe eine zu große Definition über einen einzelnen Namen in versionierten Fragmenten ab.                                                                |
| Ein Modell prüfen        | Nutze die kompakte Katalogsuche mit Funktionsfiltern und Paginierung. Wähle anschließend den genauen Anbieter und das Modell aus, um Eigenschaften oder Preise zu sehen.                                                                                                                                                                                                                                                                                   |
| Einen Trace-Span prüfen  | Filtere Trace-Listen nach `status`, `kind` oder `tool_name`. Rufe `/traces/{trace_id}/spans/{span_id}/content?section=input` oder `section=output` ab und setze fragmentierte Abrufe mit Version und Offset fort.                                                                                                                                                                                                                                          |

Eine Abfrage der Span-Inhalte liefert nur den ausgewählten Span. Ist `items` leer, fehlt er im Trace. Überschreitet ein Span das Antwortlimit des Backends von 8 MiB, liefert die API `413 payload_too_large`. Welche Trace-Daten verfügbar sind, hängt von der Erreichbarkeit des Backends und der Aufbewahrungsdauer ab. Rufe die vollständige Originalkonfiguration oder Definition ab, bevor du Änderungen schreibst.
