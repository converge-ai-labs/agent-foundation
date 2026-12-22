---
title: Runs untersuchen und KI-Agenten verbessern
description: Analysiere Tokenverbrauch, Latenz und Ausführungs-Traces in Console. Halte Befunde strukturiert fest, um Agent-Konfigurationen gezielt zu verbessern.
---

Öffne die Unterhaltung in Console und wechsle zu **Debug**. Dort siehst du den Status des Runs, die gespeicherte Konfiguration, die Ausführungsversuche und die Verbrauchsdaten. Diese Daten stehen auch ohne Trace-Backend zur Verfügung. Für Modell- und Tool-Spans oder Analysen durch den Finding Agent muss der Betreiber separat ein [Trace-Backend](configuration.md#logs-metrics-and-traces) konfigurieren. Prüfe zuerst die verfügbaren Daten zum Run und leite daraus mögliche Änderungen ab.

## Verbrauch

Rufe mit `GET /usage?session_id=...` die vollständigen Summen pro Modell ab. Mit `GET /usage/runs?session_id=...&limit=50` bekommst du eine paginierte Aufschlüsselung nach Run. Die Summen berücksichtigen alle passenden Datensätze, unabhängig davon, welche Runs die Oberfläche bereits geladen hat. Beide Endpunkte lassen sich zusätzlich nach Run, Thread und Erfassungszeitpunkt filtern.

`/usage` liefert `{models:[...]}`. `/usage/runs` liefert `{items:[{run_id,thread_id,run_number,models}],next_cursor}`. Rufe mit dem Cursor und unveränderten Filtern weitere Seiten ab, bis der Cursor den Wert null hat. Die ältesten Runs stehen zuerst. Alle Modellgruppen eines Runs bleiben zusammen. `run_number` zählt alle Runs im Thread, auch solche ohne Verbrauchsdaten.

Die Summen pro Modell enthalten die Anzahl der Anfragen, die Anzahl der Token und die anhand der gespeicherten Preise berechneten Kosten. Die Eingabetoken enthalten auch zwischengespeicherte Eingaben. Der Modellschlüssel ist null, wenn kein Modell zugeordnet wurde. Die Kosten sind null, wenn für keine Anfrage Preisdaten vorliegen. `average_time_to_first_chunk_seconds` mittelt die Zeit bis zum ersten Chunk über die abgeschlossenen Streaming-Anfragen, die in die Berechnung einfließen. `output_tokens_per_second` teilt die gesamte Anzahl der Ausgabetoken durch die Summe der vollständigen Anfragedauern aller abgeschlossenen Anfragen mit positiver Dauer. Dazu zählen auch Anfragen ohne Streaming und die Zeit vor dem ersten Chunk. Ohne geeignete Messwerte ist die jeweilige Kennzahl null.

`usage_at_seal` hält den Verbrauch beim Abschluss eines Runs fest. Verspätet gemeldete Daten fließen weiterhin in `/usage` ein. Zeitfilter richten sich danach, wann Service die Daten erfasst hat.

## Traces

Konfiguriere ein [Trace-Backend](configuration.md#logs-metrics-and-traces) und öffne in Console **Traces**, um langsame, teure oder fehlgeschlagene Ausführungen zu untersuchen. Jeder Ausführungsversuch exportiert Harness-Spans, einschließlich der eingebetteten untergeordneten Spans. Ohne Backend liefern Trace-Abfragen `503 unavailable`.

1. Wähle einen Zeitraum aus.
2. Filtere nach Run, Thread, Session oder Attributen des Root-Spans. Unter **Agent und Skills** kannst du die Ergebnisse nach der erfassten Agent-ID und den exakten Namen verfügbarer oder aufgerufener Skills eingrenzen. Alle Bedingungen gelten auch für sortierte Suchen und Folgeseiten. Gib unter **Metadaten** den Namen eines Attributs des Root-Spans wie `run.label.order_id` ein oder wähle einen Vorschlag von der aktuellen Seite. Du kannst auch nach Schlüsseln suchen, die auf dieser Seite nicht vorkommen.
3. Lege Grenzen für die Dauer in Sekunden oder die Kosten in US-Dollar fest und sortiere nach **Dauer**, **Kosten** oder **Gestartet**.
4. Öffne einen Trace und prüfe die relevanten Spans und Belege.

Mit einer Mindestdauer von `60` und Mindestkosten von `0.01`, sortiert nach absteigenden Kosten, findest du beispielsweise erfasste Traces, die mindestens eine Minute dauern und mindestens 0,01 US-Dollar kosten. Die Grenzwerte zählen mit. Die Trace-Kosten ergeben sich aus den gemeldeten Span-Kosten. Fehlende Kosten sind unbekannt; Trace-Summen werden getrennt von der Abrechnung der Service-Runs ermittelt.

Rufe `/traces/search` mit expliziten Werten für `started_after`, `started_before`, `order_by` und `direction` auf. Behalte bei der Pagination mit dem Keyset-Cursor dieselben Filter bei. Die Suche begrenzt die erfasste Datenmenge und hat eine Frist von 30 Sekunden. Wenn du an diese Grenzen stößt, verkleinere den Zeitraum oder ergänze einen ID-Filter. Die Ergebnisse hängen von Sampling, Datenerfassung und Aufbewahrungsdauer im Backend ab. Daten können sich beim Blättern ändern. Die [API-Referenz](api-reference/index.md) listet die Endpunkte für Traces, Spans und Ausführungsversuche auf.

Sowohl `/traces` als auch `/traces/search` unterstützen den optionalen Filter `agent_id` über die API und die zugehörigen MCP- und Plattform-Tools. Der Filter bezieht sich auf den KI-Agenten, der im zugehörigen Service-Run erfasst ist, und lässt sich mit anderen Filtern kombinieren. Ohne Agent-Zuordnung erscheinen Traces bei gesetztem Filter nicht in den Ergebnissen. Das betrifft auch ältere Datensätze. Wenn du historische Traces untersuchst, lass den Filter weg und filtere nach Run, Thread oder Session. Für die Analyse von Befunden gelten die separaten Auswahlregeln weiter unten.

Um erfasste Skill-Aktivität zu finden, übergib `skill_accessed=<name>` an `/traces` oder `/traces/search`. Für die Verfügbarkeit verwende `skill_available=<name>`. Wenn du beide Filter angibst, müssen beide zutreffen. `skill_accessed=review` findet beispielsweise Root-Spans, die einen Lesezugriff auf den exakten Namen `review` erfasst haben. HTTP MCP und die nativen Tools `list_traces` und `search_traces` akzeptieren dieselben Felder. Verwende den erfassten Namen einschließlich eines etwaigen Namensraums; die ID eines verwalteten Skills ist hier nicht der Suchschlüssel. Die Suche unterscheidet Groß- und Kleinschreibung. Namen dürfen bis zu 256 UTF-8-Bytes lang sein.

Die Filter werten die Telemetrie des Root-Spans aus, die höchstens 16 Namen pro Liste speichert. Ein erfasster Lesezugriff zeigt, dass der Skill gelesen wurde. Wie der KI-Agent ihn eingesetzt hat, erkennst du am weiteren Ablauf. Fehlende, gekürzte oder ältere Telemetrie kann passende Traces ausblenden. Aktivität in untergeordneten Spans zählt für die Auswahl des Root-Spans nicht. Langfuse benötigt außerdem die Metadaten-Aliasse für Harness-Skills. Behalte die Skill-Filter bei, wenn du mit Cursorn weitere Seiten abrufst.

Um Traces anhand einer fachlichen ID zu finden, setze `options.labels` beim Senden der ersten Nachricht oder einer späteren Eingabe in einem Thread. Sende beispielsweise `{"options":{"labels":{"order_id":"order:123"}}}` und filtere `/traces` oder `/traces/search` mit `attribute=run.label.order_id:order:123`. Der Wert muss exakt übereinstimmen. In **Findings** kannst du denselben Selektor verwenden.

- Bei jedem neuen Ausführungsversuch übernimmt der Root-Span die zulässigen Labels, die bei der Annahme des Runs gespeichert wurden, als `run.label.<key>`. Session- und Thread-Labels werden getrennt geführt.
- Service exportiert bis zu 32 Labels. Schlüssel dürfen nicht leer sein. Der vollständige Attributname darf höchstens 128 Zeichen lang sein und keine Doppelpunkte enthalten. Werte dürfen bis zu 256 UTF-8-Bytes lang sein. Labels mit ASCII-Steuerzeichen in Schlüsseln oder Werten, ungültigem UTF-8 oder Einträgen, die wie Zugangsdaten aussehen, werden übersprungen.
- Der Export umfasst die Labels auch bei deaktivierten Trace-Inhalten. Vorhandene Traces behalten die Attribute vom ersten Export.

## Ausführungsprobleme erkennen und beheben

Unter **Insights → Findings** kannst du einen Zeitraum untersuchen, Belege in den Traces prüfen und wiederkehrende Probleme verfolgen. Die Analyse benötigt ein Backend, das Trace-Abfragen unterstützt.

1. Wähle **Analyze traces** und dann einen Workspace, einen KI-Agenten oder eine Gruppe von Sessions aus. Lege Zeitraum und Prüfkriterien fest. Ergänze bei Bedarf Trace-Attribute, die exakten erfassten Namen verfügbarer oder aufgerufener Skills oder Anweisungen für die Untersuchung. Die Skill-Bedingungen wirken zusammen mit den übrigen Selektoren und erscheinen im Analyseverlauf. Bei einem abgeschlossenen Trace kannst du ihn über **Analyze trace** direkt untersuchen.
2. Öffne unter **Analysis history** die Analysedetails. Dort siehst du den gewählten Umfang, die tatsächlich gelesenen und zitierten Traces, neue Befunde und wiederkehrende Probleme. Öffne den Run für die Schlussfolgerungen und die Grenzen des untersuchten Umfangs.
3. Öffne einen Befund und prüfe die zitierten Spans, bevor du seine Bewertung bearbeitest. **Recurrences** listet spätere Belege für dasselbe Problem auf. Die ursprüngliche Diagnose und die Prüfnotiz bleiben dabei unverändert.
4. Wenn du eine mögliche Lösung untersuchen willst, wähle **Review with Composer**, sende die vorgeschlagene Nachricht und prüfe jede Konfigurationsänderung vor der Freigabe.

Für regelmäßige Analysen öffnest du **Automatic analysis → Configure**. Aktiviere die Analyse, wähle das Intervall und grenze den Umfang bei Bedarf auf einen KI-Agenten ein. **Run now** verwendet die gespeicherten Einstellungen und deine Workspace-Berechtigungen. Gibt es im Zeitraum keine Aktivität, überspringt die Analyse ihn, ohne einen Run zu starten. Öffne den Link zur neuesten Analyse, um das Ergebnis zu sehen. **Last covered** zeigt den Zeitpunkt an, ab dem die nächste Prüfung fortsetzt. Ist das automatische Wiederöffnen aktiviert, können neu verifizierte Belege aus der Zeit nach dem Schließen einen bestätigten Befund wieder öffnen. Bewertungen und Notizen bleiben unverändert.

Übergib bis zu acht `attribute`-Selektoren an die API. Jeder Selektor muss exakt mit einem Attribut im Root-Span übereinstimmen. Verwende `run.label.<key>` für fachliche Labels aus `options.labels`. Du kannst auch nach benutzerdefinierten Attributen des Root-Spans wie `deployment` filtern, sofern sie außerhalb des reservierten Namensraums `a13n.` liegen.

```sh
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["run.label.order_id:order:123","deployment:production"]}'
```

Für eine manuelle API-Analyse mit Skill-Filter ergänze den Anfragebody um `"skill_accessed":"review"`, `"skill_available":"review"` oder beide Angaben. Bei Analysen über mehrere Traces gelten die exakten erfassten Namen gemeinsam mit den übrigen Selektoren für den Root-Span. Bei der Analyse eines einzelnen Traces per `trace_id` kannst du die Filter nicht angeben. `scope` in der Antwort und die Eingabe des Analyse-Runs halten die angenommenen Bedingungen fest. Als Referenz kommen nur frühere erfolgreiche Analysen mit denselben Skill-Bedingungen infrage. Für eine Analyse ohne Skill-Filter lässt du die Felder weg oder setzt sie auf null. Unter [Trace-Filter](#traces) findest du die Regeln für erfasste Namen und die Grenzen der Erfassung. Ein Lesezugriff allein sagt noch nichts darüber aus, ob der Skill erfolgreich eingesetzt wurde.

Der Finding Agent fragt während der Untersuchung aktuelle Runs, Traces und Bewertungen ab. Eine manuelle Anfrage kann auch dann eine Analyse starten, wenn keine Traces zum gewählten Zeitraum passen. Wenn du nicht weißt, ob die Anfrage angenommen wurde, wiederhole sie mit demselben Anfrageschlüssel und unverändertem Body. Externe Systeme können Befunde per `POST /findings` einreichen. Nutze dabei einen stabilen `source_key` und Belege aus der angegebenen Agent-Revision.
