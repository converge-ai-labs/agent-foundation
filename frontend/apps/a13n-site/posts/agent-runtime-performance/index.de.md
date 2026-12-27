---
title: Die Performance lang laufender Agenten
description: Wie wir in Agent Foundation den Aufwand für lange Gesprächsverläufe begrenzen, Datenbank- und Netzwerkverbindungen unter mehreren Aufgaben aufteilen und beim Warten auf Tools den Kontext verdichten.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Bei jedem Schritt fügt ein Agent meist nur ein paar Einträge am Ende des Gesprächs hinzu. Am einfachsten lassen sie sich speichern, indem man jedes Mal den gesamten Verlauf neu schreibt. Kommt pro Schritt ungefähr die gleiche Datenmenge hinzu, schreibt der Agent bei doppelt so vielen Schritten insgesamt fast viermal so viele Daten.

In Agent Foundation können wir den Anfang eines Gesprächs zusammenfassen, um Platz für die nächste Modellanfrage zu schaffen. Wer mit dem Agenten arbeitet, möchte aber auch später noch die ursprünglichen Tool-Ausgaben nachlesen können. Und um die Ausführung fortzusetzen, müssen wir wissen, welche Aufrufe schon ein Ergebnis geliefert haben und welche noch auf eine Bestätigung warten. Das Kontextfenster des Modells hat eine feste Obergrenze. Der Verlauf, den die Laufzeitumgebung aufbewahren muss, kann wesentlich länger werden.

In letzter Zeit haben wir viel Arbeit darauf verwendet, den Anteil des Verlaufs zu begrenzen, den wir bei jedem Schritt verarbeiten müssen. Laufen mehrere Aufgaben gleichzeitig, kommt es auch darauf an, wie sie sich gegenseitig beeinflussen. Einen Checkpoint zu speichern, belegt nur kurz eine Datenbankverbindung. Speichern aber Dutzende Aufgaben gleichzeitig, kommt eine andere womöglich nicht rechtzeitig dazu, ihre Lease zu verlängern. Auch die Wartezeit einer kleinen Steuernachricht hängt davon ab, wie viele Dateiübertragungen sich eine Verbindung teilen.

## Lange Gespräche speichern und lesen

Ein [Checkpoint](/blog/de/agent-memory-and-durable-execution/) hält fest, an welcher Stelle der Agent seine Arbeit fortsetzen kann. In der lokalen Harness UI verweist derselbe Checkpoint getrennt auf den Ausführungszustand und auf den Verlauf für die Anzeige. Beim Öffnen eines Gesprächs liest die Oberfläche direkt den Anzeigeverlauf. Die Modellnachrichten und den Zustand der Tools, die zum Fortsetzen der Ausführung nötig sind, muss sie dafür nicht laden.

Der Anzeigeverlauf lässt sich gut in Seiten aufteilen. Abgeschlossene Gesprächsrunden ändern sich selten. Wir können sie deshalb auf unveränderlichen Seiten ablegen. In der laufenden Runde treffen noch Tool-Ergebnisse ein. Auch die Antwort, die eben noch am Ende stand, kann sich im weiteren Verlauf ändern. Diesen Teil halten wir separat und teilen ihn bei jedem Speichern neu in Seiten auf. Lange Tool-Ausgaben speichern wir gesondert. Auf der Seite bleiben eine Vorschau und ein Verweis. Erst wenn jemand die Ausgabe aufklappt, lesen wir das Original.

Nachdem wir den Inhalt in Seiten aufgeteilt hatten, verglichen wir an zwei Gesprächen, wie lange das Lesen der letzten 64 Einträge dauerte. Beide hatten jeweils 50.000 Einträge mit exakt demselben Text an jeder Position. Auch die letzte Runde bestand in beiden Fällen aus nur zwei Einträgen. Wir änderten lediglich, welche Einträge als Nutzereingaben zählten. So kam ein Gespräch auf 250 Runden und das andere auf 25.000.

In beiden Fällen lasen wir nur zwei Seiten Inhalt, zusammen etwa 64 KB. Beim ersten Gespräch dauerte das 17 Millisekunden, beim zweiten 3,8 Sekunden.

Der Unterschied lag im Verzeichnis. Damit die Oberfläche gezielt zu einer Gesprächsrunde springen kann, halten wir für jede Runde Anfang und Ende fest und speichern eine Vorschau von Eingabe und Antwort. So können wir eine Übersicht des Gesprächs anzeigen, ohne den gesamten Inhalt durchzugehen. Bei wenigen Runden ist es praktisch, das Verzeichnis in einem einzigen Objekt abzulegen. Bei 25.000 Runden belegten allein das Manifest und das Verzeichnis nach dem Entpacken 22,4 MB.

Bei jedem Öffnen mussten wir das ganze Verzeichnis lesen und bei jedem Speichern zusammen mit der letzten Runde neu schreiben. Das Entpacken allein dauerte in zwei separaten Messungen 6 und 15 Millisekunden. Der Großteil der Lesezeit entfiel darauf, dieselben JSON-Daten zweimal kanonisch zu kodieren: einmal zum Abgleich mit dem gespeicherten Format und einmal zur Berechnung des Inhaltshashs. Selbst wenn wir nur die letzten vier Zeichen der letzten Antwort ersetzten, mussten wir die Vorschauen von mehr als zwanzigtausend früheren Runden erneut verarbeiten.

![Bei beiden Gesprächen mit je 50.000 Einträgen werden rund 64 KB Inhalt gelesen. Manifest und Verzeichnis wachsen mit der Zahl der Runden](display-v2-results.svg "Abbildung 1. Beim Lesen der letzten 64 Einträge blieb die Menge an Inhalt fast gleich. Als die Zahl der Runden von 250 auf 25.000 stieg, wuchsen Manifest und Verzeichnis im ursprünglichen Format von 0,31 MB auf 22,40 MB.")

Also haben wir das Verzeichnis genauso in Seiten aufgeteilt wie den Inhalt. Das Wurzelobjekt des Anzeigeverlaufs muss jetzt nur noch festhalten, welche Bereiche die einzelnen Verzeichnisseiten abdecken und welcher Teil am Ende noch veränderlich ist. Eine Verzeichnisseite umfasst höchstens 128 Runden und ist kodiert maximal 256 KiB groß. Beim Lesen finden wir anhand der Bereiche zuerst die passenden Verzeichnisseiten und holen dann den Inhalt. Beim Speichern übernehmen wir die abgeschlossenen Runden mitsamt ihren Verzeichnisseiten unverändert.

![Ausführungszustand und Anzeigeverlauf werden getrennt gespeichert. Der Anzeigeverlauf verweist über das Verzeichnis auf die abgeschlossenen Seiten und direkt auf die noch veränderliche letzte Seite](display-layers.svg "Abbildung 2. Im Gespräch mit 25.000 Runden verteilen sich die letzten 64 Einträge auf eine abgeschlossene und eine noch veränderliche Seite. Um sie zu finden, müssen wir nur eine Verzeichnisseite lesen.")

Bei demselben Gespräch mit 25.000 Runden sank die beim Lesen entpackte Datenmenge von 22,46 MB auf 0,27 MB. Wir nahmen ein weiteres Gespräch mit nur einer Nutzereingabe und 5.000 anschließenden Ausgaben hinzu. Die Tabelle zeigt die Medianzeiten vor und nach der Aufteilung des Verzeichnisses in Seiten.

| Gesprächsverlauf                   | Letzte 64 Einträge lesen | Checkpoint speichern |
| ---------------------------------- | -----------------------: | -------------------: |
| 50,000 Einträge, 250 Runden        |         16.85 → 12.06 ms |      38.78 → 5.60 ms |
| 50,000 Einträge, 25,000 Runden     |      3,811.83 → 11.06 ms |  2,951.29 → 21.11 ms |
| 5,001 Einträge, eine einzige Runde |           9.78 → 7.91 ms |   310.98 → 331.82 ms |

Mit dem aufgeteilten Verzeichnis dauerte das Speichern ausgerechnet bei dem Gespräch mit den wenigsten Einträgen am längsten. Die ganze Runde kann sich noch ändern. Beim Speichern müssen wir deshalb weiterhin alle 5.001 Einträge durchgehen und neu auf Seiten verteilen. Auch wenn wir am Ende die meisten Seiten wiederverwenden können, kostet es Zeit festzustellen, welche unverändert geblieben sind.

## Seiten zwischen Checkpoints wiederverwenden und freigeben

Mit der Aufteilung in Seiten hat sich auch geändert, wie wir Checkpoints speichern. Von einem Speichervorgang zum nächsten bleibt fast der gesamte Inhalt gleich. Wenn sich ein Gespräch in zwei Zweige aufteilt, haben diese ebenfalls einen langen gemeinsamen Verlauf. Würde jeder Checkpoint eine eigene Kopie vorhalten, müssten wir selbst für ein paar zusätzliche Zeilen große Mengen alter Daten kopieren.

Als Dateinamen für eine Seite verwenden wir den Hash ihres Inhalts. So braucht eine Seite, die in zwei Checkpoints vorkommt, nur einmal auf der Platte zu liegen. Das Speichern erfolgt in zwei Schritten. Zuerst schreiben wir die neuen Objekte. Dann verschieben wir in einer kurzen SQLite-Transaktion den Verweis auf den Wiederaufnahmepunkt des Gesprächs vom alten auf den neuen Checkpoint. Beim Commit prüfen wir, ob der Verweis noch an der erwarteten Stelle steht. So überschreiben wir keinen Fortschritt, den gerade ein anderer Prozess gespeichert hat.

Zwischen diesen beiden Schritten liegt ein Zeitraum, in dem die Datei schon auf der Platte liegt, der neue Verweis aber in der Datenbank noch nicht sichtbar ist. Beim Aufräumen alter Dateien im Hintergrund übersieht man dabei besonders leicht **eine alte Seite, die gerade wiederverwendet wurde**.

Nehmen wir an, kein Checkpoint verweist mehr auf eine Seite. Die Speicherbereinigung setzt die Seite auf die Liste der Löschkandidaten. Ein anderer Prozess erzeugt zufällig genau denselben Inhalt, findet die Datei noch vor und spart sich das Schreiben. Selbst eine erneute Abfrage der Datenbank unmittelbar vor dem Löschen würde weiter keinen Verweis zeigen, solange der neue Checkpoint noch nicht festgeschrieben ist.

Wir könnten das Veröffentlichen und das Aufräumen mit derselben Sperre schützen. Das Problem dabei: Die Speicherbereinigung muss von den Wiederaufnahmepunkten aller Gespräche ausgehen und den Verweisen Ebene für Ebene folgen, um die noch verwendeten Objekte zu finden. Wer nur ein paar geänderte Seiten speichern will, müsste womöglich warten, bis das gesamte Datenverzeichnis durchsucht ist.

Wir haben die Sperre auf zwei Vorgänge beschränkt. Wenn der schreibende Prozess eine alte Datei wiederverwendet, aktualisiert er ihren Änderungszeitpunkt. Der aufräumende Prozess prüft den Änderungszeitpunkt unmittelbar vor dem Löschen und löscht die Datei unter derselben Sperre. Kommt die Wiederverwendung zuerst, erkennt die Bereinigung den neuen Zeitstempel und überspringt die Datei. Kommt das Löschen zuerst, stellt der schreibende Prozess fest, dass die Datei fehlt, und legt sie neu an.

So kann die Suche nach ungenutzten Dateien außerhalb der Sperre stattfinden. Zum Löschen müssen zwei Bedingungen erfüllt sein. Seit dem letzten Schreiben oder Wiederverwenden der Datei müssen mindestens 24 Stunden vergangen sein. Außerdem dürfen zwei Durchläufe im Abstand von mindestens einer Stunde keinen Verweis auf die Datei gefunden haben, und ihr Änderungszeitpunkt muss gleich geblieben sein. Vor jeder Gruppe von Löschkandidaten prüft die Bereinigung zusätzlich, ob sich die Wiederaufnahmepunkte in der Datenbank geändert haben. Dadurch wird ein Teil des Speicherplatzes später frei. Dafür können wir während der Suche weiter im Verlauf lesen und neue Seiten schreiben.

![Nach zwei Durchläufen verwendet der Schreibprozess eine Seite erneut. Die Speicherbereinigung erkennt den neuen Zeitstempel und lässt die Seite bestehen.](gc-aba-and-contention.svg "Abbildung 3. Jeder Durchlauf liefert eine Liste von Kandidaten. Die Bereinigung verarbeitet bis zu 64 Dateien pro Gruppe und prüft vor dem Löschen unter der Sperre noch einmal den Änderungszeitpunkt.")

Wir haben diesen Ablauf mit zwei Prozessen getestet. Einer arbeitete eine Liste von 4.096 Löschkandidaten ab. Der andere speicherte 320 Mal hintereinander und verwendete bei jedem vierten Speichervorgang eine Seite von der Liste wieder. Wir ließen die Bereinigung zweimal laufen. Sie dauerte jeweils rund drei Sekunden, und beide Male waren alle 320 Speichervorgänge vor ihrem Ende abgeschlossen. In jedem Durchlauf blieben die 80 wiederverwendeten Seiten erhalten, die übrigen 4.016 wurden gelöscht. Über beide Durchläufe hinweg stieg das 99. Perzentil der Speicherdauer von 10,21 Millisekunden bei inaktiver Bereinigung auf 14,11 Millisekunden während der Bereinigung.

## Die Schreibwarteschlange von SQLite

Seit wir die Dateien außerhalb der Transaktion schreiben, hat SQLite viel weniger zu tun. Ein Commit ändert womöglich nur einen Verweis auf einen Checkpoint oder aktualisiert einen einzelnen Eintrag zur Nutzung. Wenn mehrere Aufgaben gleichzeitig laufen, treffen solche kleinen Transaktionen in kurzer Folge ein.

In SQLite kann immer nur ein Vorgang zur selben Zeit schreiben. Holt sich jede Coroutine zuerst eine Verbindung und wartet dann in der Datenbank auf die Schreibsperre, halten auch die weiter hinten in der Schlange ihre Verbindungen besetzt. Selbst wenn SQLite paralleles Lesen zulässt, bekommt die Oberfläche dann womöglich keine Verbindung zum Lesen.

In der lokalen Harness UI übernimmt ein eigener Thread diese kurzen Schreibvorgänge. Die Anfragen warten zunächst in der Anwendung. Erst wenn sie an der Reihe sind, wird über die Schreibverbindung eine Transaktion eröffnet. Normale Lesezugriffe nutzen einen anderen Verbindungspool. Solange der Schreibthread beschäftigt ist, sammeln sich in der Warteschlange von selbst ein paar Anfragen an. Das gibt uns die Gelegenheit, mehrere Schreibvorgänge gemeinsam zu bestätigen.

Wir haben keinen Timer eingebaut, um auf den nächsten Schreibvorgang zu warten. Ist der Schreibthread frei, führt er eine einzelne Anfrage sofort aus. Wenn er fertig ist und schon mehrere Anfragen warten, die sich zusammenfassen lassen, nimmt er bis zu 32 davon in eine Transaktion auf.

Gemeinsam ist den Anfragen der Commit. Ihr Ergebnis bekommen sie einzeln. Verletzt etwa die zweite von drei Einfügungen eine Eindeutigkeitsbedingung, können wir bis zum Savepoint vor der zweiten Einfügung zurückgehen und die erste und die dritte zusammen festschreiben. Die Aufrufer erfahren das Ergebnis, sobald die äußere Transaktion beendet ist. Damit ist auch klar, wann sich eine Anfrage zurückziehen lässt. Solange sie in der Warteschlange steht, kann man sie entfernen. Hat der Schreibthread sie übernommen, wartet der Aufruf bis zum Ausgang der Transaktion, bevor er zurückkehrt.

![Drei Schreibvorgänge teilen sich eine Transaktion. Nur der zweite wird bis zu seinem Savepoint zurückgesetzt, der erste und dritte werden gemeinsam festgeschrieben](sqlite-group-commit.svg "Abbildung 4. Savepoints begrenzen die Folgen eines einzelnen Fehlers auf den betroffenen Schreibvorgang. Erst nach dem Commit der äußeren Transaktion bestätigt der Schreibthread den Aufrufern die Ergebnisse.")

Im Test aktualisierten 32 Coroutinen jeweils eine andere Zeile, während eine weitere Coroutine fortlaufend las. Mit gemeinsamen Commits genügten für dieselben 3.072 Aktualisierungen nur noch 155 Commits. Die Schreibvorgänge wurden schneller, die gleichzeitigen Lesezugriffe dagegen langsamer.

| 32 schreibende Coroutinen             | Einzelne Commits | Gemeinsame Commits |
| ------------------------------------- | ---------------: | -----------------: |
| Aktualisierungen pro Sekunde          |            1,498 |              2,848 |
| Zeit bis zur Schreibbestätigung (P95) |         29.47 ms |           18.19 ms |
| Lesezeit (P95)                        |         3.365 ms |           7.443 ms |

Als wir die Schreibzeit aufschlüsselten, sahen wir, dass die Wartezeit pro Gruppe in der Schlange von rund 20 auf 5 Millisekunden sank. Dafür stieg die Zeit für die Verarbeitung einer Gruppe nach dem Erwerb der Schreibsperre von rund 0,3 auf 5,8 Millisekunden. Die Warteschlange wurde kürzer, die einzelne Transaktion länger. Wenn wir für eine interaktive Anwendung die Gruppengröße wählen, berücksichtigen wir deshalb auch die Latenz der gleichzeitigen Lesezugriffe.

## Aufgaben in PostgreSQL übernehmen und Leases verlängern

In [a13n Service](/blog/de/self-hosted-ai-agent-platform/), wo wir die gehosteten Ausführungen verwalten, können mehrere Worker gleichzeitig Aufgaben aus PostgreSQL übernehmen. Würden sie sich auch hier in eine einzige Schlange einreihen, müssten alle anderen Worker warten, sobald die erste Aufgabe gesperrt ist. Dabei könnten direkt dahinter viele Aufgaben liegen, die sich sofort ausführen lassen.

Bei der Übernahme überspringen wir mit `FOR UPDATE SKIP LOCKED` die Zeilen, die andere Transaktionen schon gesperrt haben. Der Worker hält in der Transaktion fest, wer die Ausführung übernimmt und wann die Lease abläuft. Nach dem Commit gibt er die Verbindung zurück. Auf die Antwort des Modells warten, Befehle ausführen und Checkpoints hochladen kann er anschließend außerhalb der Transaktion.

Die Zeilensperre schützt nur die Übernahme. Die Ausführung kann mehrere Stunden dauern. In dieser Zeit sendet der Worker regelmäßig einen Heartbeat, prüft dabei Abbruchanfragen und aktuelle Berechtigungen und verlängert bei Bedarf die Lease. Fällt der Worker aus, kann nach Ablauf der Lease ein anderer übernehmen. Selbst wenn der ursprüngliche Worker später noch ein Tool-Ergebnis erhält, kann er mit der abgelaufenen Lease keinen Fortschritt mehr festschreiben.

Dabei gibt es eine leicht zu übersehende Abhängigkeit. Je stärker das System ausgelastet ist, desto eher speichern viele Aufgaben gleichzeitig ihre Ergebnisse. Belegen sie alle Datenbankverbindungen, kann der Heartbeat nicht einmal seine erste Abfrage abschicken. Die Aufgaben laufen ganz normal weiter, während die Anfrage, die genau das bestätigen soll, am Ende der Schlange steht.

Ein Heartbeat kann mehrere Aufgaben auf einmal prüfen. Wir haben das mit 1, 64 und 128 aktiven Aufgaben getestet. Für die Prüfung und die Verlängerung der Leases einer ganzen Gruppe brauchten wir jedes Mal 6 SQL-Anweisungen. Das Zusammenfassen spart Wege zur Datenbank und zurück, aber nicht das Warten auf eine Verbindung. Deshalb reservieren wir für die Überwachung pro Worker zwei eigene PostgreSQL-Verbindungen, getrennt von den 32 Verbindungen für gewöhnliche Anfragen.

![Alle 32 Verbindungen im Hauptpool sind belegt. Für Heartbeats stehen zwei eigene Verbindungen zu PostgreSQL bereit.](postgres-pools-and-locks.svg "Abbildung 5. Eine kurze Transaktion schützt die Übernahme der Aufgabe, die Lease schützt spätere Commits. Mit einem eigenen Pool kann die Verlängerung auch dann beginnen, wenn der Hauptpool ausgelastet ist.")

Wir ließen 48 Aufgaben um die Verbindungen im Hauptpool konkurrieren und jede Verbindung jeweils 200 Millisekunden lang belegen. Gleichzeitig verlängerten wir die Leases von 128 Ausführungen. Im gemeinsamen Pool dauerten 8 von 25 Verlängerungen länger als 200 Millisekunden. Mit einem eigenen Pool dauerte die langsamste 105 Millisekunden. Noch deutlicher wurde der Unterschied, als wir alle 32 Verbindungen im Hauptpool durchgehend belegt hielten. Bei einer Frist von 500 Millisekunden liefen alle 5 Versuche im gemeinsamen Pool in ein Timeout. Im eigenen Pool wurden alle 10 rechtzeitig fertig.

## Den Kontext während der Ausführung verdichten

Bei langen Aufgaben verbringt der Agent viel Zeit damit, auf Tools zu warten. Die Datenbankverbindungen kann er in dieser Zeit anderen Aufgaben überlassen. Auch der Agent selbst kann manche Arbeit vorziehen, etwa das Erstellen einer Zusammenfassung des Kontexts.

Wann eine synchrone Verdichtung ansteht, liegt auf der Hand: Braucht die nächste Modellanfrage mehr Platz, fassen wir zuerst die älteren Nachrichten zusammen und schicken dann die Anfrage ab. So wartet die Aufgabe jedes Mal, bis die gesamte Zusammenfassung fertig ist. Wenn das Kontextfenster fast voll ist, hat sich der Teil des Verlaufs, den wir zusammenfassen wollen, allerdings oft schon lange nicht mehr geändert.

Mit der Verdichtung im Hintergrund trennen wir den Zeitpunkt, an dem wir mit der Zusammenfassung beginnen, von dem Zeitpunkt, an dem wir Platz schaffen müssen. Mit den voreingestellten Schwellen kann die Laufzeitumgebung ab 90 % Auslastung des Kontextfensters einen abgeschlossenen Abschnitt am Anfang des Verlaufs auswählen und im Hintergrund zusammenfassen lassen. Die Arbeit im Vordergrund läuft weiter. Bei 95 % wartet die Ausführung auf eine passende Zusammenfassung, falls schon eine in Arbeit ist. Gibt es keine nutzbare Hintergrundaufgabe, verdichtet sie den Kontext synchron.

Sobald beide Vorgänge parallel laufen, müssen unterschiedliche Aufgaben die Zusammenfassung erstellen und den Verlauf ändern. Während die Zusammenfassung entsteht, kommen im Vordergrund weitere Nachrichten hinzu. Die aktuelle Ausführung kann in der Zwischenzeit sogar schon beendet sein. Würde die Hintergrundaufgabe einfach den Verlauf zurückschreiben, mit dem sie begonnen hat, würde sie die späteren Ergänzungen überschreiben.

Die Hintergrundaufgabe speichert die Zusammenfassung zusammen mit der Position der letzten erfassten Nachricht und einem Fingerabdruck des betreffenden Abschnitts. Erst vor der nächsten Modellanfrage oder beim Fortsetzen ab einem Checkpoint entscheidet die Laufzeitumgebung, ob sie die Zusammenfassung verwendet. Stimmt der Fingerabdruck überein, ersetzt die Zusammenfassung diesen Abschnitt. Später hinzugekommene Nachrichten bleiben unverändert. Hat sich in diesem Abschnitt eine Nutzereingabe oder ein Tool-Ergebnis geändert, überspringt die Laufzeitumgebung die Zusammenfassung. Den Systemprompt lassen wir bei der Berechnung des Fingerabdrucks bewusst aus. So kann die nächste Ausführung ihre Anweisungen aktualisieren und trotzdem die vorherige Zusammenfassung nutzen.

Wer für das Erstellen der Zusammenfassung zuständig ist, zeigt lokal eine Dateisperre an. In Service übernimmt eine eigene Lease diese Aufgabe. Fällt der zuständige Prozess unterwegs aus, schickt sein Nachfolger dieselbe Modellanfrage nicht automatisch erneut ab. Die Verwendung einer fertigen Zusammenfassung wird zusammen mit dem Checkpoint bestätigt. Hat beim Speichern schon ein anderer Prozess den Wiederaufnahmepunkt verschoben, wird die Transaktion zurückgesetzt. Beim nächsten Versuch, den Fortschritt zu speichern, lässt sich die Zusammenfassung wiederverwenden, sofern der Anfang des Verlaufs noch übereinstimmt.

![Während die Zusammenfassung entsteht, kommen im Vordergrund Nachrichten hinzu. Beim Anwenden wird nur der ursprüngliche Anfang des Verlaufs ersetzt](compaction-overlap.svg "Abbildung 6. Zu Beginn steht fest, welchen Abschnitt die Zusammenfassung abdeckt. Später hinzugekommene Tool-Ergebnisse bleiben hinter der Zusammenfassung erhalten.")

Wir haben die Dauer für das Erstellen der Zusammenfassung auf eine Sekunde festgelegt und die Arbeit im Vordergrund eine halbe, eine und anderthalb Sekunden laufen lassen. Zieht man die Dauer der eigentlichen Arbeit im Vordergrund ab, kamen durch die Verdichtung jeweils 492, 28 und 18 Millisekunden Wartezeit hinzu. Umgekehrt kann ein einziges umfangreiches Tool-Ergebnis die Auslastung des Kontextfensters von unter 90 % auf über 95 % springen lassen. Dann bleibt keine Zeit für parallele Arbeit. In beiden Betriebsarten wartet die Aufgabe rund eine Sekunde.

## Steuernachrichten während großer Dateiübertragungen

Eine [entfernte Ausführungsumgebung](/blog/de/how-an-execution-environment-runs-a-command/) kann über einen Reverse WebSocket eine Verbindung zurück zum Host aufbauen. Mehrere Dateiströme teilen sich diese Verbindung. Die Antworten auf Statusabfragen und auf Anfragen zum Stoppen eines Prozesses laufen in dieselbe Richtung.

Mit einer höheren Priorität kann eine Steuernachricht noch nicht gesendete Dateiblöcke überholen. Sobald die Dateidaten aber an TCP übergeben sind, muss sich eine spätere Antwort hinter diesen Bytes einreihen. Damit die Priorisierung überhaupt greifen kann, muss der Sender einen Teil der Daten zurückhalten, bis er das nächste Mal über die Sendereihenfolge entscheidet.

Das Übertragungsprotokoll begrenzt bereits für jeden einzelnen Datenstrom, wie viele Blöcke noch unbestätigt sein dürfen: höchstens 8 Blöcke zu je 64 KiB. Das begrenzt den Platzbedarf eines einzelnen Stroms, aber vier Ströme zusammen können 2 MiB Daten in die Warteschlange stellen. Auf einer Verbindung, die 4 MiB pro Sekunde überträgt, dauert es allein eine halbe Sekunde, diese Daten zu senden.

Deshalb haben wir zusätzlich eine Grenze für die gesamte Verbindung eingeführt. Nach jeweils rund 64 KiB Daten schob der Daemon einen `Ping` ein und wartete auf den `Pong` der Gegenstelle, bevor er die nächste Gruppe von Daten sendete. Die Antwort zeigte, dass der WebSocket der Gegenstelle bis zu diesem Punkt gelesen hatte. In der Zwischenzeit konnten Steuernachrichten gesendet werden.

Bei sehr kurzen Umlaufzeiten funktionierte das gut. Auf einer Verbindung mit 50 Millisekunden Umlaufzeit dauerte es nur etwa 16 Millisekunden, eine Gruppe von Daten zu senden. Anschließend mussten wir allerdings rund 50 Millisekunden warten, bis wir die nächste senden konnten. Weitere Dateiströme halfen nicht, denn sie warteten alle auf denselben `Pong`.

Wir haben die Bestätigung pro Gruppe beibehalten, lassen aber mehrere Gruppen gleichzeitig unterwegs sein. Zu Beginn kann der Sender zwei direkt nacheinander senden. Selbst wenn die Gegenstelle nur auf den zweiten `Ping` antwortet, bestätigt sie damit den Empfang beider Gruppen. Der Sender schätzt die Wartezeit in der Schlange anhand der Zeit, die dieser Umlauf länger gedauert hat als üblich. Ist das Sendefenster voll und beträgt die geschätzte Wartezeit höchstens 20 Millisekunden, lässt er eine Gruppe mehr zu. Bei über 35 Millisekunden lässt er eine weniger zu. Der Abstand zwischen den beiden Schwellen verhindert, dass sich die Fenstergröße ständig hin und her bewegt. Alle Dateiströme teilen sich dieses Fenster, dessen Größe zwischen 1 und 16 Gruppen variiert. Steuernachrichten können weiterhin zwischen den Datenframes gesendet werden.

![Vergleich zwischen dem Warten nach jeder Gruppe und dem Senden per Pipelining. Der zweite Pong kann beide ersten Gruppen bestätigen](websocket-backpressure.svg "Abbildung 7. Beim Pipelining kann der Sender die zweite Gruppe schon vor dem ersten Pong abschicken. Zwischen den Gruppen ist weiterhin Platz für Steuernachrichten.")

Wir begrenzten die Bandbreite auf 4 MiB/s und ließen vier Datenströme fortlaufend Dateien lesen. Gleichzeitig fragten wir wiederholt ab, ob die Umgebung bereit war. Die Tabelle vergleicht den Gesamtdurchsatz der vier Ströme und die mediane Dauer der Bereitschaftsabfrage, erst mit einer Wartezeit nach jeder Gruppe und dann mit Pipelining.

| Umlaufzeit |    Dateidurchsatz | Dauer der Bereitschaftsabfrage |
| ---------- | ----------------: | -----------------------------: |
| 2 ms       | 2.93 → 3.36 MiB/s |               11.51 → 45.71 ms |
| 50 ms      | 0.86 → 2.30 MiB/s |               53.33 → 77.17 ms |

Am meisten profitierten Übertragungen über große Entfernungen. In der Zeit, die der Sender vorher auf Bestätigungen wartete, kann er jetzt weitere Daten übertragen. Bei nur 2 Millisekunden Umlaufzeit nahm der Durchsatz weniger stark zu und die Abfrage musste rund 34 Millisekunden länger warten. Wer nur die Kopiergeschwindigkeit misst, übersieht diesen Preis leicht.

## Wie wir lange Aufgaben heute messen

Als wir anfingen, den Anzeigeverlauf in Seiten aufzuteilen, interessierte uns vor allem, wie viele Seiten wir beim Öffnen lesen mussten. Bei den beiden Gesprächen, die uns später zur Änderung der Verzeichnisstruktur bewegten, waren es ausgerechnet jeweils zwei Seiten. Wenn wir ein Gespräch von fünftausend auf fünfzigtausend Einträge verlängern, messen wir etwas anderes, als wenn wir dieselben fünfzigtausend Einträge auf mehr Gesprächsrunden verteilen.

Das hat auch verändert, wie wir Testfälle für lange Aufgaben auswählen. Wenn wir das Speichern messen, geben wir gleichzeitig in einem anderen Prozess alte Seiten frei. Beim Messen des lokalen Schreibdurchsatzes lassen wir eine Coroutine fortlaufend lesen. Für den Test der Lease-Verlängerung gehosteter Aufgaben belegen wir zunächst den Hauptpool mit gewöhnlichen Anfragen. Beim Zusammenfassen testen wir sowohl den Fall, dass dafür reichlich Zeit bleibt, als auch den, dass ein einziger Tool-Aufruf den gesamten restlichen Platz verbraucht.

Eine lange Aufgabe kann Stunden dauern. Auch in diesen Stunden öffnen Nutzer das Gespräch, Worker müssen ihre Leases verlängern und ein laufender Befehl muss sich jederzeit stoppen lassen. Heute messen wir diese kurzen Vorgänge mitten in der langen Aufgabe, während sie läuft.

<details><summary>Messverfahren und Umstellung des Speicherformats</summary>

Die Tests liefen getrennt auf demselben Linux-Host. Wir verwendeten synthetische Gespräche. Die Lesezeit umfasst den Speicherzugriff, die Prüfung und die JSON-Kodierung der Antwort. Nach zwei Aufwärmdurchläufen haben wir das Lesen und Speichern der Gespräche jeweils 11 Mal gemessen und den Median genommen. Die Zeitmessung beim Speichern reicht von der Veröffentlichung der Objekte bis zum Commit des Wiederaufnahmepunkts. Für die Speicherbereinigung verwendeten wir das Anzeigeformat v2 und erfassten je 640 Speichervorgänge bei inaktiver und bei laufender Bereinigung. SQLite lief im WAL-Modus. Für die Lease-Tests verwendeten wir PostgreSQL 17. Ein skriptgesteuertes Modell erzeugte die Zusammenfassungen in einer fest vorgegebenen Zeit. Bei der Dateiübertragung setzten wir den echten Daemon und den Client der Ausführungsumgebung ein. Ein Proxy dazwischen regelte Bandbreite und Latenz. Die Bereitschaft fragten wir mit `environment.readiness` ab.

Bei der Umstellung des lokalen Anzeigeverlaufs von v2 auf v3 lassen sich die bisherigen Inhaltsseiten wiederverwenden. Teilen sich mehrere Instanzen von Harness UI ein Datenverzeichnis, müssen alle Instanzen gestoppt und aktualisiert werden, bevor eine von ihnen Checkpoints im Format v3 schreibt.

</details>
