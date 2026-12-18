---
title: Agent-Speicher und ausfallsichere Ausführung
description: Verfolge, wie ein Worker nach einem Absturz am Checkpoint wieder ansetzt, stelle die Live-Ansicht wieder her und entscheide, was in den Kontext, die Sitzungsnotizen oder den gemeinsamen Speicher gehört.
date: '2026-12-18'
authors: [a13n team]
---

Ein Agent grenzt zwei Stunden lang einen Build-Fehler ein. Er legt ein Issue an, doch bevor er die Nummer speichern kann, stürzt der Worker ab. Als der nächste Worker übernimmt, steht im Gesprächsverlauf: „Ich lege das Issue an.“ Laut Tracker existiert es bereits. Wem soll der Agent glauben?

Maßgeblich ist hier der Tracker. Ein Checkpoint verrät dem Worker, wo er weitermachen kann. Im Agent-Speicher kann stehen, wie das Team Issues anlegt. Jede dieser Quellen beantwortet eine andere Frage und kann noch aktuell sein, wenn die anderen schon veraltet sind.

## Was der Checkpoint nach dem Absturz verrät

In [Service](/docs/a13n-service/) ist ein Run ein Auftrag, den Service für einen Thread angenommen hat. Ein Versuch ist der Zeitraum, in dem ein einzelner Worker diesen Run ausführt. Stell dir vor, der Worker hat eine verlängerbare Lease und Folgendes passiert:

1. Worker A schreibt einen Checkpoint mit den Belegen für den Fehler fest. Anschließend nimmt der Tracker die Anfrage von A an, ein Issue anzulegen.
2. A lädt ein weiteres Zustandsobjekt mit dem Ergebnis hoch, verliert aber seine Lease, bevor er den neuen Checkpoint-Verweis festschreiben kann.
3. Nach der Wiederherstellung des abgelaufenen Versuchs kann Worker B denselben Run übernehmen, sofern noch Versuche übrig sind und der Run nicht inzwischen abgebrochen wurde. B liest den letzten **festgeschriebenen** Checkpoint. Darin stehen die Belege, aber keine Issue-Nummer.
4. A ist wieder da und versucht, seinen neueren Stand zu veröffentlichen. Die Datenbank weist den Schreibzugriff zurück, weil die Lease von A abgelaufen ist.

Dieses Verfahren heißt [Lease Fencing](/docs/a13n-service/architecture/). Bei jedem Versuch lädt der Worker den Zustand unter einem neuen Objektschlüssel hoch. Eine kurze PostgreSQL-Transaktion prüft die aktive Lease, bevor sie den Verweis aktualisiert. So kann der alte Worker einen Upload abschließen, ohne den Stand von B zu überschreiben. Wer einfach die neueste Datei im Objektspeicher sucht, umgeht diesen Schutz.

Der Tracker ist an dieser Transaktion nicht beteiligt. Gib dem Vorgang zum Anlegen des Issues eine stabile Kennung, etwa die Kombination aus Repository, fehlerhaftem Commit und Testname. Unterstützt der nachgelagerte Dienst einen Idempotenzschlüssel, nutze ihn. Andernfalls nimm die Kennung ins Issue auf und suche vor einem erneuten Versuch danach. Wenn neue Einträge erst mit Verzögerung in der Suche erscheinen, lässt ein fehlender Treffer direkt nach einem Timeout den Ausgang offen. Gleiche den Stand mit dem Tracker ab oder bitte um eine Prüfung, bevor du erneut schreibst.

Bei der [Wiederherstellung von Tool-Aufrufen in Harness](/docs/a13n-harness/state-and-resume/) lassen sich unbeantwortete Aufrufe wiederholen, wenn sie laut gewählter Wiederherstellungsrichtlinie als sicher wiederholbar gelten und die Berechtigungen erneut geprüft wurden. Bevor du einen Aufruf so einstufst, simuliere einen Ausfall **nach** dem erfolgreichen Schreibvorgang im entfernten System und **vor** dem Speichern des Ergebnisses. Genau dann kann ein Duplikat entstehen.

## Die Anzeige separat wiederherstellen

Angenommen, nur der Browser hat die Verbindung verloren. Wer die ursprüngliche Nachricht erneut sendet, erteilt einen weiteren Auftrag. Ein beobachtender Client muss seine Ansicht wiederherstellen, während die Arbeit womöglich die ganze Zeit weiterlief.

| Was wurde unterbrochen?               | Was ist wiederherzustellen?                    | Was solltest du prüfen?                                |
| ------------------------------------- | ---------------------------------------------- | ------------------------------------------------------ |
| Browserverbindung                     | Aktuelle Ansicht und gespeicherte Einträge     | Sitzungsstream und Run-Status                          |
| Worker-Prozess                        | Ausführung ab dem festgeschriebenen Checkpoint | Versuche mit derselben Run-ID                          |
| Run, der auf eine Entscheidung wartet | Ein Folge-Run mit den Antworten                | Ausstehende Aufrufe und Bestätigung der Wiederaufnahme |

Eine Anwendung, die das [Stream Protocol](/docs/a13n-stream-protocol/) direkt nutzt, kann die Anzeigeelemente und den Parserzustand für die Fortsetzung an derselben Position speichern. [`DisplayFold.restore(snapshot)`](/docs/a13n-stream-protocol/replay/) stellt die Anzeige wieder her. Übergib danach exakt den Teil des Streams, der auf die gespeicherte Position folgt. Schon ein einziges doppelt verarbeitetes Textdelta kann einen Satzteil wiederholen. Fehlt eines, bleibt womöglich ein Tool-Argument unvollständig.

Der [Sitzungsstream von Service](/docs/a13n-service/stream-and-read-results/) geht beim Wiederverbinden anders vor. Jede Verbindung beginnt mit dem aktuellen Stand. Verwirf unvollständige Ansichten, ersetze beim Empfang von `items` den entsprechenden Bereich und schließe mit einem neuen `items`-Frame die durch `gap` gemeldete Lücke. Rufe für Runs, die während der Unterbrechung endeten, die gespeicherten Einträge ab. Suche die Issue-Nummer in der Ausgabe des Runs und im Tracker. Selbst eine lückenlos rekonstruierte Anzeige kann mit „Ich lege das Issue an“ enden.

## Was braucht das Modell bei der nächsten Anfrage?

In zwei Stunden Build-Logs gehen die wenigen entscheidenden Zeilen leicht unter. Für die nächste Modellanfrage reichen als Kontext womöglich der fehlerhafte Commit, ein minimales Beispiel zum Reproduzieren des Fehlers, ein Link zum Log und der Hinweis, dass noch unklar ist, ob das Issue angelegt wurde. Bewahre das Originallog dort auf, wo der nächste Worker es abrufen kann. Vielleicht arbeitet er in einer anderen [Ausführungsumgebung](/docs/environments/) und hat keinen Zugriff auf die lokale Festplatte von A.

Context Engineering umfasst hier zwei Aufgaben. Die **Projektion** wählt aus, was das Modell bei dieser Anfrage sieht. Die **Kontextverdichtung** ersetzt einen Teil des Gesprächsverlaufs durch eine kürzere Darstellung. Harness kann strukturierte Aufgaben und Notizen in `HarnessState` über die Kontextverdichtung hinweg erhalten. Lass „Issue-Nummer prüfen“ auf der Checkliste stehen, bis jemand die Nummer nennen kann.

### Was passiert, wenn die Zusammenfassung zu spät kommt?

Angenommen, ein Hintergrundprozess beginnt, die Nachrichten 1 bis 40 zusammenzufassen. Inzwischen ergänzt ein Entwickler mit Nachricht 41: „Auf dem Release-Branch lässt sich der Fehler anders reproduzieren.“ Würde die Zusammenfassung den gesamten Verlauf ersetzen, ginge diese Korrektur verloren.

Harness speichert die Länge und den Hashwert des Abschnitts am Anfang des Verlaufs, den es zusammenfassen soll. Passt das Ergebnis noch, ersetzt Harness nur diesen Abschnitt und behält spätere Nachrichten bei. Hat sich der Abschnitt geändert, verwirft Harness die veraltete Zusammenfassung. Der [Leitfaden zum Kontext](/docs/a13n-harness/context/) erklärt, wie der Host eine fertige Zusammenfassung zurückgibt. Werden Anleitungen erst bei einem bestimmten Tool-Aufruf relevant, kannst du [Agent Skills bei Bedarf laden](/blog/de/just-in-time-skill-injection/). So bleibt das Runbook aus allen früheren Anfragen heraus.

## Wer braucht das Ergebnis später noch?

„Build 82 ist fehlgeschlagen“ und „Für Release-Builds läuft die Kompatibilitätstestsuite“ sind für unterschiedliche Leser relevant. Die erste Information gehört zur laufenden Untersuchung. Die zweite kann dem nächsten Entwickler eine Stunde Arbeit ersparen, sofern jemand prüft, für welche Branches die Regel gilt.

### File Memory und Session Memory

[File Memory](/docs/a13n-harness/memory/) stellt einem Agenten einen benannten Verzeichnisbaum mit Textdateien bereit und prüft bei Änderungen die Dateiversion. Eine Anwendung kann denselben Baum in mehreren Threads einbinden. In Service lässt sich ein eigenständiger File Memory ausgewählten Threads zuordnen. Ändert jemand eine Datei, nachdem du sie gelesen hast, lies die neue Version und gleiche deine Änderung damit ab.

Mit der optionalen Einstellung **Session memory** legst du in Service fest, welche [Memory Spaces](/docs/a13n-service/memory/) eine Sitzung mit welchen Zugriffsrechten nutzt. Jeder Space basiert auf File Memory. Ein gewöhnlicher Run sieht `global/` und seinen eigenen Teilbaum `sessions/{session_id}/`. Ein Fork innerhalb derselben Sitzung kann auf diesen Sitzungsnotizen aufbauen. Eine andere Sitzung im selben Space sieht die gemeinsamen Hinweise und ihre eigenen Notizen.

Halte für diese Untersuchung die Schritte zum Reproduzieren des Fehlers und die bestätigte Issue-URL in den Sitzungsnotizen fest. Halte `global/MEMORY.md` kurz: Verlinke auf eine Anleitung für Release-Tests, die die Branch-Regel und ihre Quelle nennt. Ein Memory Organizer kann Notizen aus mehreren Sitzungen auswerten und Änderungen in einem separaten Verzeichnisbaum vorschlagen. Prüfe den Diff, bevor du die Änderungen übernimmst. Ein einzelner sporadischer Fehler ist eine schlechte Grundlage für eine dauerhafte Regel.

## Eine Entscheidung samt Belegen übergeben

Der [Koordinator (Coordinator) in Harness UI](/docs/a13n-harness-ui/webui/) kann eine längere Untersuchung auf unabhängige Worker-Threads verteilen. Diese Worker sind Agenten mit jeweils eigenem Gesprächsverlauf. Ein Worker in Service, der einen Versuch per Lease übernimmt, ist ein Ausführungsprozess. Der Unterschied zählt, wenn du festlegst, wer für das Issue verantwortlich ist.

Lass einen Agenten den Fehler reproduzieren und einen anderen die Branches vergleichen. Übertrage nur einem von ihnen die Aufgabe, das Issue anzulegen. Lass jeden Worker ein Ergebnis zurückgeben, das der Koordinator anhand einer Quelle prüfen kann:

> Auf dem Release-Branch schlägt `test_export` bei Commit c18 fehl. Bei c17 besteht derselbe Test. Das Fehlerprotokoll findest du in Build 82. Der Tracker hat eine Anfrage angenommen, aber ich konnte die Issue-Nummer nicht bestätigen. Prüfe vor dem Anlegen, ob das Issue bereits existiert.

Jetzt kann der Koordinator die eine offene Frage klären, ohne zwei Stunden Fehlersuche zu wiederholen. Der Beitrag [a13n mit a13n entwickeln, Teil 2](/blog/de/partitioning-attention-in-one-repository/) geht näher auf diese Arbeitsteilung ein.

Prüfe zum Abschluss einer Wiederherstellungsübung drei Dinge unabhängig voneinander: Im Tracker gibt es genau ein Issue, das gespeicherte Ergebnis des Runs verweist darauf und eine neue Sitzung kennt die Release-Regel, ohne die offenen Aufgaben aus dem früheren Vorfall zu übernehmen.
