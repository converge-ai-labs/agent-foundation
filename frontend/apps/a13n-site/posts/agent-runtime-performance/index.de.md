---
title: Speicher, Sperren, Kontextverdichtung und Backpressure in einer Agent-Runtime
description: Benchmarks in Agent Foundation vergleichen paginierte Verlaufsindizes, Lease-Verlängerungen unter Last und den Kompromiss zwischen WebSocket-Durchsatz und Steuerungslatenz.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Du öffnest einen Thread, in dem seit drei Wochen gearbeitet wird. Vor der letzten Antwort liegen zehntausende Nachrichten und Tool-Protokolle. Du suchst einen einzelnen fehlgeschlagenen Build. Parallel schreiben andere Runs Checkpoints in dieselbe lokale SQLite-Datei, und der Agent, der den Build repariert, hat bereits 90% seines Kontextfensters belegt. Gerade als du nach oben scrollst, trifft das nächste Tool-Ergebnis ein.

In einer gehosteten Umgebung betreut ein einzelner Service-Worker womöglich 128 Runs über einen Hauptpool mit 32 Datenbankverbindungen. Eine Sandbox schickt über ein Reverse-WebSocket mehrere Megabyte Ausgabe zurück. Du klickst auf Stopp. Die Anfrage selbst ist nur wenige hundert Byte groß. Wie viel Build-Log muss erst abfließen, bevor die Antwort ankommt?

In beiden Fällen gerät eine kleine Operation hinter eine Warteschlange fremder Arbeit. Wo sich diese Schlange bildet, ist oft schwer zu erkennen. Bei einem unserer Verlaufstests las der Reader lediglich zwei Seiten mit Nachrichten und brauchte dafür fast vier Sekunden. Die übrigen 99.7% der dekomprimierten Bytes steckten in den Metadaten.

Unsere Ausgangsbasis war [Agent Foundation bei `74eebcdb9`](https://github.com/converge-ai-labs/agent-foundation/tree/74eebcdb9). Die Speicher- und Bereinigungstests haben wir mit den Änderungen aus [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) (gemergt als `05f1d7a92`) wiederholt, die Transporttests mit [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) (gemergt als `491cae7d1`). Gemessen wurde unter Linux auf einem i5-12450H mit Python 3.13.7, synthetischen Verläufen und Lastprofilen, temporären lokalen Stores auf ZFS sowie einer lokalen PostgreSQL-Instanz. Wo es auf reproduzierbare Antwortzeiten ankam, lieferte ein Skript die Modellantworten. Der eingangs erwähnte frühere Checkpoint-Benchmark nutzt seine damalige Ausgangsbasis.

## Zwei Seiten Nachrichten und ein 22 MB großes Verzeichnis

Im [ursprünglichen Checkpoint-Benchmark](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/dev/harness-ui/README.md#long-history-performance-benchmark) dauerte das Kodieren und Veröffentlichen eines Checkpoints mit 50,000 Anzeigeeinträgen 4.46 ms. Bei 5,001 Einträgen dauerte derselbe Vorgang 826 ms. Das kleinere Gespräch bestand aus einer einzigen langen, noch nicht abgeschlossenen Runde.

Das erste Anzeigearchiv aus [#1019](https://github.com/converge-ai-labs/agent-foundation/pull/1019) versiegelte abgeschlossene Runden in unveränderliche Segmente. Der größere Testfall investierte einmalig 12.08 Sekunden in das Versiegeln seines Verlaufs. Im aktiven Ende blieben nur zwei Einträge übrig. Beim Veröffentlichen dieser Einträge und der übrigen heißen Objekte fielen noch 20,000 Byte unkomprimiertes JSON an, statt 66.21 MB bei einem Komplettspeichern. Im Ein-Runden-Fall gab es keine abgeschlossene Runde zum Versiegeln, sodass bei jedem Speichern weiterhin 5.98 MB kodiert werden mussten.

### Was sichtbar bleibt, nachdem das Modell verdichtet hat

Ein Agent kann die Arbeit vom Vortag zusammenfassen und mit der Zusammenfassung weiterarbeiten. Wer als Entwickler die fehlgeschlagene Assertion von gestern sucht, braucht trotzdem das ursprüngliche Tool-Ergebnis. [Agent-Speicher und ausfallsichere Ausführung](/blog/de/agent-memory-and-durable-execution/) beschreibt diese beiden Verläufe. Lokal verbindet ein Checkpoint-Manifest den nativen Ausführungszustand und einen getrennten Anzeigeverlauf mit demselben Wiederherstellungspunkt. Die Anzeige lässt sich lesen, ohne den Modellkontext neu aufzubauen.

In [Display v2](https://github.com/converge-ai-labs/agent-foundation/pull/2451) erhält jeder Eintrag eine fortlaufende `ordinal`-Nummer. Selbst das noch veränderliche Ende wird [in Seiten aufgeteilt](https://github.com/converge-ai-labs/agent-foundation/pull/2453), die jeweils bis zu 128 Einträge und 256 KiB kodierte Nutzdaten fassen. Ein unbeantworteter Tool-Aufruf kann tausende spätere Einträge im offenen Ende halten. Ein Reader springt direkt auf die Seite mit diesem Aufruf. Ein Writer durchläuft das Ende weiterhin, schneidet die Seiten neu zu und verwendet Objekte mit identischem Inhalt wieder.

Überschreitet ein geeignetes Feld 16 KiB, verbleiben auf der Seite eine Vorschau und ein `ContentRef`. Harness UI bewahrt den vollständigen Wert innerhalb seines Standardlimits von 256 MiB pro unkomprimiertem Objekt auf. Ein zu großes Objekt bricht die Veröffentlichung ab und lässt den bisherigen Checkpoint ausgewählt. Service lagert öffentliche Anzeigefelder über 32 KiB aus und behält jeweils höchstens 16 MiB bis zur letzten vollständigen UTF-8-Zeichengrenze. Ein gekürzter JSON-Wert wird als Text mit `truncated=true` geliefert; beim Aufklappen wird das gespeicherte Präfix geladen. In beiden Hosts setzt der Agent seine Ausführung aus dem nativen Zustand fort.

### Gleicher Text, andere Rundenaufteilung

Wir hielten den nativen Zustand bei rund 14 KiB und maßen das Öffnen eines `raw`-Fensters über die letzten 64 Einträge mit Eigentümerrechten bis einschließlich JSON-Kodierung. Ein Speichervorgang änderte die letzten vier Zeichen der letzten Antwort, veröffentlichte die Objekte und wählte den neuen Checkpoint per Bedingung in SQLite aus. Das versiegelte Präfix wurde vor der Messung vorbereitet. Jeder Median umfasst 11 Läufe nach zwei Aufwärmrunden. Ein separater Durchlauf zählte die vom Objektleser zurückgegebenen dekomprimierten Bytes.

Bei 250 Runden stieg der v2-Median fürs Öffnen beim Sprung von 5,000 auf 50,000 Einträge nur von 15.31 auf 16.85 ms. Danach ließen wir den Text aller 50,000 Einträge unverändert und änderten nur, welche Einträge als Benutzereingaben galten: Jeder zweite Eintrag begann nun eine neue Runde. Im aktiven Ende lagen weiterhin zwei Einträge, und beide Lesevorgänge lasen zwei Inhaltsseiten mit zusammen rund 64 KB. Dennoch dauerte das Öffnen des Verlaufs mit 25,000 Runden 3,811.83 ms, und das Speichern der Vier-Zeichen-Änderung brauchte 2,951.29 ms.

Um diese beiden Seiten zu finden, musste das gesamte Verzeichnis dekodiert werden. Der Reader dekomprimierte 22.46 MB, wovon 22,399,622 Byte auf Manifest und Verzeichnis entfielen. Die Antwort selbst war nur 66,072 Byte groß. Allein das `turns`-Array samt Vorschauen belegte 21.93 MB. In einem separaten Profil entfielen 92–97% der Laufzeit auf zwei Durchläufe über dieses große Objekt in [`objects.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/a13n_harness_ui/storage/objects.py#L787-L822): einer prüfte das kanonische JSON gegen die gespeicherten Bytes, der zweite berechnete den Inhalts-Digest neu.

In [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) haben wir das Verzeichnis selbst paginiert. Die v3-Wurzel `ContinuationDisplay` enthält Bereichsverweise auf eine Schicht unveränderlicher `display_directory`-Seiten mit jeweils bis zu 128 Runden und 256 KiB kodierten Daten. Der Reader schlägt nur die Bereiche nach, die das Fenster schneiden. Ändert sich nur das Ende, übernimmt der Writer die Verzeichnisseiten versiegelter Runden unverändert. Die bestehenden v2-Inhaltsseiten, Feldverweise und der OpenAPI-Vertrag der WebUI bleiben gleich.

![Der Checkpoint trennt den nativen Zustand von einer v3-Anzeigewurzel, die über Verzeichnisseiten auf Inhaltsseiten und ausgelagerte Felder verweist](display-layers.svg "Abbildung 1. Ein Fenster liest nur die benötigten Verzeichnisbereiche. Das Aufklappen eines Tool-Ergebnisses folgt einem weiteren Verweis auf das Feldobjekt.")

| Einträge | Runden | Endeinträge | Öffnen P50 (ms), v2 → v3 | Speichern P50 (ms), v2 → v3 | Dekomprimierte Bytes beim Öffnen, v2 → v3 |
| -------: | -----: | ----------: | -----------------------: | --------------------------: | ----------------------------------------: |
|    5,000 |    250 |           2 |            15.31 → 12.48 |                24.06 → 7.68 |                         341,413 → 225,675 |
|   50,000 |    250 |           2 |            16.85 → 12.06 |                38.78 → 5.60 |                         378,557 → 221,577 |
|    5,000 |  2,500 |           2 |           679.13 → 11.75 |               192.73 → 8.33 |                       2,342,112 → 188,291 |
|   50,000 | 25,000 |           2 |         3,811.83 → 11.06 |            2,951.29 → 21.11 |                      22,463,620 → 270,192 |
|    5,001 |      1 |       5,001 |              9.78 → 7.91 |             310.98 → 331.82 |                         150,703 → 150,809 |

Bei 25,000 Runden las v3 eine Verzeichnisseite und zwei Inhaltsseiten. Das adaptive `conversation`-Fenster der Oberfläche lieferte in beiden Versionen acht Einträge; sein Median sank von 3,043.43 auf 11.11 ms. Im Ein-Runden-Fall blieben alle 5,001 Einträge revidierbar. Der Writer musste das gesamte Ende neu paginieren, und der Speichermedian stieg von 310.98 auf 331.82 ms.

![Mediane für Öffnen und Speichern derselben Verläufe mit eingebettetem v2-Verzeichnis und paginiertem v3-Verzeichnis](display-v2-results.svg "Abbildung 2. Bei 25,000 Runden sank das Öffnen der letzten 64 Einträge von 3,811.83 auf 11.06 ms. Eine einzelne offene Runde erfordert beim Speichern weiterhin einen kompletten Durchlauf über das Ende.")

Zusätzlich legten wir ein 150 KiB großes Tool-Ergebnis auf den drittletzten Eintrag eines Verlaufs mit 5,000 Einträgen. Beim Öffnen des Fensters las keine der beiden Versionen das Feldobjekt. Das separate Aufklappen kam mit einem Feldlesevorgang aus und lieferte Byte für Byte den Originalwert; der Median sank bei 250 Runden von 12.39 auf 9.87 ms und bei 2,500 Runden von 320.57 auf 8.77 ms.

<details><summary>Upgrade bestehender Archive und Einordnung der Messwerte</summary>

Auf dem Datensatz mit 50,000 Einträgen und 25,000 Runden erzeugte der Hintergrund-Worker 196 Verzeichnisseiten und verkleinerte die Nutzlast der Anzeigewurzel von 22,398,327 auf 169,080 Byte. Alle 392 Verweise auf Inhaltsseiten sowie die Änderungszeitpunkte der Dateien blieben unverändert. Inklusive Start und Auswahl des Sidecars für dieselbe Quelle benötigte der Worker 7.51 Sekunden. Der erste dauerhafte Checkpoint, der das Sidecar übernahm, verbrachte 2.65 Sekunden mit der Prüfung des Referenzgraphen. Beides sind Einzelbeobachtungen außerhalb der Speichermediane. Frühe v2-Enden ohne gespeicherte Zeilenanzahl erfordern bei der Umwandlung einen Lesevorgang, um die Zählung nachzuholen.

Der Host wurde gemeinsam genutzt, die Dateisystem-Caches blieben warm. Zwei unabhängige Läufe des Layouts mit 5,000 Einträgen und 2,500 Runden ergaben beim Öffnen auf v2 Mediane von 679.13 und 313.93 ms, auf v3 dann 11.75 und 11.14 ms. Beide Läufe dekomprimierten exakt 2,342,112 Byte auf v2 und 188,291 Byte auf v3. Diese Zahlen messen die Dekodierarbeit unabhängig vom physischen Plattenverkehr.

</details>

Ein Fenster muss außerdem angeben, wo das nächste Lesen ansetzt. Blendet ein Filter beim Durchsuchen der Einträge 81–100 die Einträge 81–85 aus, würde ein Zurückblättern ab dem ersten sichtbaren Eintrag 86 diese fünf Einträge erneut prüfen. Der Cursor kombiniert daher `source_id` mit der tatsächlich geprüften Grenze `ordinal`, hier 81. Im Browser hält die Oberfläche die Position eines sichtbaren Eintrags fest, wenn oberhalb ältere Zeilen eingefügt werden. Neue Ausgaben unterhalb verändern zwar die Dokumenthöhe, verschieben diesen Eintrag aber nicht. Wechselt die ausgewählte Quelle, sucht die Oberfläche den Eintrag zuerst in der neuen Quelle wieder auf, bevor sie weiterblättert.

## Wenn die Bereinigung eine gerade wiederverwendete Seite löschen will

Seite A war gestern noch erreichbar. Nachdem ein neuer Checkpoint ausgewählt wurde, stufte ein Suchlauf A als nicht erreichbar ein. Nun erzeugt ein Writer beim Vorbereiten eines neuen Checkpoints exakt dieselben Bytes wie A, findet die vorhandene Datei und verwendet sie wieder. Bevor der Writer seinen neuen Verweis festschreibt, prüft die Bereinigung erneut die Datenbank. Dort ist A nach wie vor nicht erreichbar. Löscht die Bereinigung die Datei jetzt, zeigt der nächste erfolgreiche Commit ins Leere.

Das ist das ABA-Problem in einem inhaltsadressierten Speicher: Der Name bleibt gleich, aber die Datei hat einen neuen Nutzer erhalten, den der Wurzelscan noch nicht sieht. In [#2446](https://github.com/converge-ai-labs/agent-foundation/pull/2446) hatten wir eine SQLite-Schranke zwischen Veröffentlichung und Bereinigung, dateigesperrte Pins für Quellen und einen SQLite-Cache für Objektverweise eingebaut — und alle drei im selben PR wieder entfernt. Einigen müssen sich bei A nur zwei Vorgänge: das Wiederverwenden einer alten Datei und ihr Löschen.

### Erst die Bytes veröffentlichen, dann den Kopfzeiger wählen

Der lokale Writer berechnet einen SHA-256-Digest über den kanonischen Inhalt. `ContinuationState` liest Nachrichtenverlauf und Umgebungszustand mit `json.loads` ein und spart sich den Neuaufbau samt erneuter Validierung typisierter Modellnachrichten. Kleine JSON-Fragmente bündelt der Encoder zu Blöcken von rund 1 MiB, bevor er sie an Hash oder Kompressor übergibt.

Da der Umschlag eines neuen Objekts seinen Digest enthält, wird die Nutzlast nach dem Hashen ein zweites Mal benötigt. Vier Replay-Slots pro Prozess halten jeweils bis zu 16 MiB aus dem ersten Durchlauf bereit. Wächst die Nutzlast über einen Slot hinaus, verwirft der Writer den Teilpuffer und kodiert erneut; sind alle Slots belegt, streamt er ohne zu warten. Vor dem Verlinken an den Zielpfad prüft der Writer die komprimierte temporäre Datei.

Sobald das Manifest bereitsteht, vergleicht eine kurze SQLite-Transaktion den aktuellen Kopfzeiger mit dem Ausgangswert des Writers. Nur bei Übereinstimmung rückt der Zeiger vor. Ein fehlgeschlagenes Compare-and-Swap (CAS) hinterlässt gültige Dateien ohne neue Wurzel. Selbst nach einem erfolgreichen Speichern kann ein Fork weiterhin Seiten eines abgelösten Manifests referenzieren.

In Service fügt der reguläre Pfad `RunState.to_json_bytes()` bereits validierte Verlaufsbytes direkt in das äußere JSON ein. Seit [#1357](https://github.com/converge-ai-labs/agent-foundation/pull/1357) merkt sich ein Ausführungsversuch die kodierten Bytes des zuletzt festgeschriebenen Anzeigeendes. Stimmen die neuen Bytes überein und kamen weder Seiten noch Felder hinzu, genügt ein einziger Object-Store-PUT für den Ausführungszustand. Ein zurückgerollter Upload wird nie zur Vergleichsbasis, und ein neuer Versuch schreibt sein erstes Ende erneut.

### Zwei Zeitfenster für zwei verschiedene Lücken

Die Bereinigung betrachtet nur Dateien, die mindestens 24 Stunden alt sind. Sie liest in einer kurzen Transaktion die dauerhaften Wurzeln einschließlich aufbewahrter Neustartpunkte aus und verfolgt die Verweise außerhalb der Transaktion. Nicht erreichbare Kandidaten vermerkt sie auf der Platte. Gelöscht werden darf eine Datei erst nach einer zweiten vollständigen Beobachtung mindestens eine Stunde später, sofern ihre Änderungszeit unverändert geblieben ist.

Vor jedem Löschstapel von bis zu 64 Dateien prüft die Bereinigung, ob sich Wurzeln geändert haben. Auf derselben SQLite-Verbindung erkennt `pragma_data_version` Commits anderer Verbindungen, während `total_changes()` eigene Schreibzugriffe abdeckt. Bei einer Änderung oder einer noch unbekannten Verbindung wird ein frischer Wurzelschnappschuss gelesen. Neue Wurzeln schützen ihre Abhängigkeiten für den Rest des Durchlaufs; fehlt unter einer noch ausgewählten Wurzel eine Abhängigkeit, stoppt das Löschen.

Damit ist eine bereits festgeschriebene Wiederverwendung abgedeckt. Für die Lücke vor dem Commit aktualisiert ein Publisher, der eine mehr als 12 Stunden alte Datei wiederverwendet, deren Änderungszeit unter `objects.gc.lock`. Dieselbe schmale Sperre nutzt die Bereinigung, um Alter und Änderungszeit unmittelbar vor `unlink` gegenzuprüfen. Gewinnt die Wiederverwendung, gilt die Datei wieder als jung; gewinnt `unlink`, schreibt der Writer eine neue Kopie. Neue Dateien und gewöhnliche Lesevorgänge berühren diese Sperre nicht.

![Ein Writer aktualisiert vor der Auswahl die Änderungszeit einer alten Seite, während ein zweiter Prozess Löschkandidaten prüft](gc-aba-and-contention.svg "Abbildung 3. Das Aktualisieren der Änderungszeit schützt eine wiederverwendete alte Seite, noch bevor die neue Wurzel sichtbar ist. Ein paralleler Bereinigungslauf erhöht dennoch die Schreiblatenz.")

Für die v2-Ausgangsmessung erzeugten wir 384 Threads mit 768 Wurzeln und 6,402 Dateien. In sieben paarweisen Durchläufen innerhalb der Schonfrist sank der Median vom ersten zum zweiten Lauf von 530.41 auf 300.80 ms. Der prozesslokale Kantencache glich Dateikennung und Metadaten für 1,154 Elternobjekte ab und senkte deren Lese- und Prüfvorgänge von 1,154 auf null. Beide Läufe erfassten weiterhin den Dateibestand, prüften Blattdateien und protokollierten 4,096 Kandidaten, ohne Dateien zu löschen.

Für den Löschtest setzten wir Dateialter und Erstbeobachtung zurück und starteten den regulären zweiten Durchlauf in einem zweiten Prozess. Auf Kopien des Stores wechselten wir zwischen Leerlauf, Bereinigung, Bereinigung und Leerlauf. Jeder Lauf führte 320 Checkpoint-Speicherungen aus, wobei jede vierte einen gealterten Kandidaten wiederverwendete.

| Zweiter Prozess   | Speicherungen | Veröffentlichen + Auswählen P50 (ms) | P95 (ms) | P99 (ms) |
| ----------------- | ------------: | -----------------------------------: | -------: | -------: |
| Leerlauf          |           640 |                                 6.53 |     8.91 |    10.21 |
| Bereinigung aktiv |           640 |                                 7.81 |    11.09 |    14.11 |

In beiden aktiven Läufen lagen alle 320 Speicherungen vollständig innerhalb des Bereinigungsfensters. Die Bereinigung entfernte 4,016 Dateien und ließ alle 80 wiederverwendeten Seiten mit unveränderten Inodes bestehen. Beim anschließenden Öffnen der Endwurzeln wurden 2,306 von 2,306 erreichbaren Objekten gelesen und verifiziert. Der Writer konnte durchgehend festschreiben; sein P99 stieg um 3.90 ms.

Unter v3 folgt `CheckpointPruner` zusätzlich den unveränderlichen `display_directory`-Seiten bis zu den `display_page`-Objekten und deren Feldverweisen — mit derselben 24-Stunden-Regel, dem Einstundenintervall und derselben schmalen Sperre. In beiden Wiederholungsläufen mit 6,403 Objekten wurden alle 2,307 erreichbaren Objekte verifiziert, alle 80 wiederverwendeten Seiten geschützt und 4,016 verwaiste Dateien entfernt.

## Zweiunddreißig Writer auf einer SQLite-Datei

Angenommen, 32 Gespräche beenden gleichzeitig einen Tool-Aufruf und wollen jeweils ihren Verbrauch verbuchen. Würden 32 Transaktionen geöffnet, die direkt um den einzigen Writer von SQLite konkurrieren, blieben Verbindungen während des Wartens blockiert — auch für jemanden, der nur einen Thread öffnen möchte.

Der asynchrone Pool von Harness UI umfasst fünf Verbindungen plus zehn Overflow-Plätze. Gewöhnliche kurze Lesevorgänge dürfen davon höchstens 14 Plätze belegen, sodass einer für asynchrone Schreibvorgänge frei bleibt. Häufige kurze, synchrone Schreibvorgänge laufen über einen eigenen Pool mit einer Verbindung ohne Overflow und einem dedizierten Writer-Thread. Aufrufer reihen eine Funktion in die Warteschlange ein; der Thread holt die Verbindung erst, wenn er die Funktion ausführen kann, sichert sich mit `BEGIN IMMEDIATE` das Schreibrecht, liest den aktuellen Stand, schreibt die Änderungen und führt Commit oder Rollback aus.

Eine Verbrauchsabrechnung kann ihre Datensätze zum Beispiel anhand eines Kontoschnappschusses vorbereiten, bevor sie sich einreiht. Innerhalb der Transaktion prüft der Writer den Schnappschuss erneut; hat inzwischen jemand weitergebucht, bereitet der Aufrufer seine Daten auf Basis der neuen Version neu vor. So bleibt teure Vorarbeit außerhalb der Schreibsperre, ohne dass veraltete Berechnungen neuere Buchungen überschreiben.

### Drei Inserts und zwei Abbrüche

Standardmäßig wird jeder Schreibauftrag einzeln festgeschrieben. Aufrufer wie das Verbrauchskonto können `group=True` wählen. Der erste Auftrag plant den Stapel sofort ein; weitere kompatible Aufträge schließen sich an, solange der Thread den Stapel noch nicht übernommen hat, kein Einzelauftrag dazwischenkommt und das Limit von 32 Aufträgen nicht erreicht ist. Einen Timer, der künstlich auf weitere Aufträge wartet, gibt es nicht.

In den [Writer-Tests](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/tests/test_sqlite_writer.py) teilen sich drei Inserts eine Transaktion. Jeder läuft unter seinem eigenen `SAVEPOINT`, einschließlich des Flushs, der einen Constraint-Fehler auslösen kann. Insert 2 schlägt fehl; der Writer rollt nur diesen Savepoint zurück und führt Insert 3 aus. Hält man kurz vor dem äußeren Commit inne, sieht eine zweite Verbindung eine leere Tabelle, während alle drei Aufrufer noch warten. Lässt man den Writer weiterlaufen, erscheinen die Zeilen 1 und 3, und Aufrufer 2 erhält seinen Fehler. Bricht ein Fehler wie ein kollidierendes `INSERT OR ROLLBACK` die äußere Transaktion selbst ab, schlägt der gesamte Stapel fehl.

Nun brechen wir zwei Aufrufer ab. Ein Auftrag wartet noch in der Schlange und lässt sich direkt zurückziehen. Den anderen hat der Writer bereits übernommen; sein Aufrufer wartet den Ausgang ab, bevor er die Zuständigkeit freigibt. Beide Aufrufer erhalten den Abbruch, doch das bereits übernommene Insert wird festgeschrieben und seine Zeile bleibt bestehen. Ein Nachfolger muss in der Datenbank nachsehen, wo er aufsetzen kann.

![Getrennte Lese- und Writer-Pools bündeln drei Savepoints zu einem Commit und vergleichen Commits, Schreib-P95 und Lese-P95 bei 1, 8 und 32 Writern](sqlite-group-commit.svg "Abbildung 4. Savepoints isolieren gewöhnliche Fehler. Wann erfolgreiche Schreibvorgänge sichtbar werden, entscheidet der äußere Commit.")

### Auch Lesevorgänge zahlen einen Teil der Bündelung

Wir betrieben SQLite 3.50.4 im WAL-Modus mit `synchronous=NORMAL` — einer Einstellung, bei der jüngste Commits bei Stromausfall verloren gehen können. Jede Schreib-Coroutine erhöhte ihre eigene Zeile und wartete auf die Bestätigung, bevor sie den nächsten Auftrag einreichte. Eine Lese-Coroutine fragte fortlaufend Zeile null ab. Nach 256 Aufwärm-Updates pro Fall fassten wir drei Runden zu je 1,024 Updates zusammen.

| Writer | Gruppierung | Commits | Mittlerer Stapel | Schreiben P95 (ms) | Lesen P95 (ms) | Updates/s |
| -----: | ----------- | ------: | ---------------: | -----------------: | -------------: | --------: |
|      1 | Off         |   3,072 |             1.00 |               1.24 |          2.434 |     1,309 |
|      1 | On          |   3,072 |             1.00 |               1.33 |          2.546 |     1,220 |
|      8 | Off         |   3,072 |             1.00 |               7.46 |          3.263 |     1,630 |
|      8 | On          |     661 |             4.65 |               6.12 |          5.419 |     2,195 |
|     32 | Off         |   3,072 |             1.00 |              29.47 |          3.365 |     1,498 |
|     32 | On          |     155 |            19.82 |              18.19 |          7.443 |     2,848 |

Bei einem einzelnen Produzenten gibt es nichts zu bündeln. Bei 32 Produzenten kam der Writer mit 155 Commits für 3,072 Updates aus. Die P95-Wartezeit vom Einreihen des ersten Auftrags eines Stapels bis zum Verarbeitungsbeginn fiel von 28.50 auf 11.45 ms. Die Verweildauer auf dem Writer nach Erhalt der Sperre einschließlich Commit und Rückmeldung stieg im P95 hingegen von 0.80 auf 13.89 ms. Kurze Lesevorgänge liefen weiterhin über eigene Verbindungen, ihr P95 hat sich jedoch mehr als verdoppelt. Auf einer abfragereichen Seite macht sich das bemerkbar, auch wenn der Schreibdurchsatz gut aussieht.

Hintergrundwartung kann zurücktreten. Ein als `advisory` gekennzeichneter Auftrag kehrt sofort zurück, wenn die lokale Warteschlange beschäftigt ist; wird er angenommen, senkt der Writer `busy_timeout` vorübergehend auf 25 ms. Als ein zweiter Prozess fünfmal für rund 180 ms `BEGIN IMMEDIATE` hielt, trafen alle fünf Wartungsschreibvorgänge auf die Datenbanksperre und gaben nach — im Median nach 27.11 ms. Die 1,689 Lesevorgänge, die vollständig innerhalb dieser Sperrintervalle lagen, erreichten ein P95 von 0.914 ms. Der nächste reguläre Schreibvorgang sah wieder das ursprüngliche Timeout von 30,000 ms. Das kurze Timeout begrenzt nur das Warten auf die Sperre; die Arbeit innerhalb der Sperre braucht weiterhin ein eigenes Größenlimit.

## Zwei PostgreSQL-Verbindungen für Arbeit, die nicht warten kann

Ein Worker eines [selbst gehosteten Service](/blog/de/self-hosted-ai-agent-platform/) kann bis zu 128 Runs über einen Hauptpool mit 32 Verbindungen ohne Overflow betreuen. Die meisten Runs warten überwiegend auf Modelle oder Tools und halten dabei keine Datenbanksitzung offen. Eng wird es, wenn viele gleichzeitig fertig werden: Der Worker braucht Verbindungen, um Ergebnisse zu speichern, und zugleich eine Verbindung, um zu prüfen, ob er die Runs überhaupt weiter ausführen darf.

Schon ein Berechtigungs-Cache von wenigen Sekunden verändert die Bedeutung eines Widerrufs. Entzieht ein Administrator Rechte oder archiviert einen Workspace, könnte ein Cache-Treffer die Ausführung über den nächsten Heartbeat hinaus am Leben halten. Deshalb prüfen wir die aktuelle Berechtigung bei jedem Heartbeat. In [#2033](https://github.com/converge-ai-labs/agent-foundation/pull/2033) erhielt die Überwachung einen eigenen Pool `supervisor_storage` mit zwei Verbindungen ohne Overflow. Im selben Zug hatten wir testweise seltener Redis-`EXPIRE`-Befehle auf Live-Ausgabestapeln gesendet, sind aber wieder dazu zurückgekehrt, das Ablaufdatum bei jedem Stream-Stapel zu erneuern.

### Wer bekommt den nächsten Run?

Redis weckt einen Worker, PostgreSQL entscheidet über die Zuständigkeit. Ein `thread` hält das Gespräch, ein `run` steht für eine Ausführung, und ein `attempt` ist der per Lease vergebene Ausführungsversuch eines Workers. Operationen über alle drei Ebenen sperren in der Reihenfolge `thread → run → attempt`. Die Übernahme (`claim`) nutzt das Suffix `run → attempt`, wählt fällige Runs in Reihenfolge ihrer Verfügbarkeit mit `FOR UPDATE OF runs SKIP LOCKED` aus und überlässt eine gesperrte Kopfzeile demjenigen, der sie gerade hält.

Eine einzige Transaktion liest frühere Versuche gesammelt ein, legt neue Versuche an, setzt den Run-Status weiter und trägt Folgearbeit in eine Outbox ein. Bei einer Wiederherstellung kommt das Aufräumen des alten Versuchs hinzu, bei aktiven Abonnenten außerdem Lebenszyklus-Benachrichtigungen. So erklärt sich, warum die Übernahme eines einzelnen Runs zehn SQL-Anweisungen brauchen kann, während 128 Runs mit neun auskommen.

Gemessen wurde gegen PostgreSQL 17.12 über Loopback mit aktiviertem `fsync` und `synchronous_commit` auf dem Einzel-Worker-Pfad, der sich die Zusatzabfrage zum Aufteilen eines Rückstands unter mehreren Workern spart. Nach fünf Aufwärmabfragen zählten wir die SQL-Anweisungen im aufrufenden Task ohne Transaktionssteuerung; mehrzeilige Anweisungen zählen einfach, `executemany` pro Parametersatz.

| Übernahme                            | Läufe | SQL | P50 (ms) | P95 (ms) |
| ------------------------------------ | ----: | --: | -------: | -------: |
| Leere Warteschlange                  |    30 |   2 |     9.41 |    15.69 |
| 1, ohne Abonnent                     |    20 |   8 |    37.04 |    42.70 |
| 1, ohne Abonnent, Wiederherstellung  |    20 |  10 |    41.06 |    50.94 |
| 1, erster Kandidat gesperrt          |    20 |   8 |    39.15 |    50.18 |
| 128, mit Abonnent                    |    15 |   9 |   281.29 |   764.08 |
| 128, mit Abonnent, Wiederherstellung |    15 |  11 |   312.18 |   372.16 |

War der erste Kandidat gesperrt, übernahm ein zweiter Worker den nächsten; der Median lag nur 2.11 ms über dem ungesperrten Fall. Für alle nichtleeren Stapel folgte die Anweisungszahl `8 + int(recovery) + ceil(outbox_rows / 256)`. Die beiden großen Stapel erzeugten 256 beziehungsweise 384 Outbox-Zeilen; größere Nutzlasten können vor dem Zeilenlimit das Einfügebudget von 1 MiB ausschöpfen. Umgerechnet auf einen Run entsprechen die Mediane 2.20 und 2.44 ms, doch jeder Run im ersten Stapel musste auf dieselbe Transaktion mit 281.29 ms Median warten.

### Auch ein Heartbeat braucht erst eine freie Verbindung

Der Supervisor prüft Abbruchsignale und aktuelle Berechtigungen für die gesamte Gruppe und versucht anschließend, nur die zur Verlängerung anstehenden Versuche zu sperren. Zeilen, die gerade durch einen Checkpoint belegt sind, überspringt er; sie bleiben für den nächsten Takt fällig. Beim Verlängern wird gegen die Datenbankuhr geprüft, ob der Versuch noch aktuell und nicht abgelaufen ist. Bleibt die Bestätigung einer fälligen Verlängerung aus, startet der Worker keine neue Arbeit mehr.

| Versuche | Prüfen SQL | Prüfen P50 (ms) | Prüfen + Verlängern SQL | Prüfen + Verlängern P50 (ms) |
| -------: | ---------: | --------------: | ----------------------: | ---------------------------: |
|        1 |          4 |            8.11 |                       6 |                        14.35 |
|       64 |          4 |           12.87 |                       6 |                        37.29 |
|      128 |          4 |           17.58 |                       6 |                        64.09 |

Jede Zelle fasst 30 Aufrufe zusammen. Die Zahl der SQL-Anweisungen blieb konstant, doch das Verarbeiten und Aktualisieren vieler Zeilen kostet Zeit. Um den Aufschlag beim Verbindungs-Checkout zu messen, ließen wir 48 Tasks wiederholt 200 ms lange Transaktionen auf den 32 Hauptverbindungen halten, während jeweils 128 Leases gleichzeitig verlängert wurden.

| Pool für die Verlängerung | P50 (ms) | P95 (ms) | Über 200 ms | Hauptpool dauerhaft belegt, 500 ms Frist |
| ------------------------- | -------: | -------: | ----------: | ---------------------------------------- |
| Dediziert 2 + 0           |    70.24 |   100.49 |   0/25 (0%) | 10/10 abgeschlossen                      |
| Geteilt 32 + 0            |   186.44 |   296.69 |  8/25 (32%) | 5/5 Timeout                              |

Für die letzte Spalte hielten wir alle 32 Verbindungen des Hauptpools bis zum Testende fest. Auf dem geteilten Pool lief die Frist ab, noch bevor die erste Abfrage rausging. Zwei reservierte Verbindungen genügen, damit der Supervisor gegen dieselbe Datenbank arbeitsfähig bleibt.

![Run-Übernahmen überspringen gesperrte Zeilen, und Lease-Prüfungen nutzen einen vom Checkpoint-Commit getrennten Verbindungspool](postgres-pools-and-locks.svg "Abbildung 5. Zeilensperren klären die Zuständigkeit. Ein eigener Pool erlaubt dem Supervisor diese Prüfung auch dann, wenn der Hauptpool voll belegt ist.")

Das trägt nur, wenn Verbindungen sofort wieder freigegeben werden. Ein Worker lädt Checkpoint-Objekte außerhalb der Transaktion hoch, sperrt erst danach die Zeilen in fester Reihenfolge, weist Lease-Token, Ablaufzeit und aktuellen Versuch nach und prüft den bisherigen Zeiger, bevor er den neuen festschreibt. Ein verspäteter Upload eines abgelösten Workers wird zu Müll und kann den Kopfzeiger nicht mehr verschieben.

Auch ein langsamer Browser darf keine Transaktion festhalten. Erreicht ein Sitzungsstream 1,024 gepufferte Signale oder 4 MiB, nimmt er keine Live-Ausgaben mehr an, leert die Warteschlange und schließt. Mit [#2263](https://github.com/converge-ai-labs/agent-foundation/pull/2263) kam eine Frist pro Netzwerksendung hinzu: Blockiert ein Sendevorgang 15 Sekunden lang, wird die Antwort beendet. Der Client verbindet sich anhand des festgeschriebenen Anzeigezustands neu, ohne dass der Worker seine Checkpoint-Transaktion offenhalten muss.

## Wie viel Arbeit passt zwischen 90% und 95%?

Bei 91% Kontextbelegung meldet ein Tool einen Fehlschlag. Der Agent kann noch einen gezielteren Test starten und dessen Ausgabe prüfen. Beginnt die Zusammenfassung älterer Nachrichten schon jetzt, deckt das Warten auf den Test den Großteil der Zusammenfassungszeit ab. Schreibt das Tool hingegen so viel Ausgabe, dass die Belegung direkt auf 96% springt, entfällt dieses Zeitfenster.

Es ist dieselbe Planungsfrage wie in [Die Inferenz starten, bevor die Sandbox aufwacht](/blog/de/starting-inference-before-the-sandbox-wakes/), ergänzt um eine Nebenbedingung: Der Verlauf, der gerade zusammengefasst wird, kann sich ändern, bevor das Ergebnis vorliegt.

Bei aktivierter Hintergrundverdichtung kann Harness ab der 90%-Schwelle ein abgeschlossenes Präfix einfrieren. Die ausgehende Anfrage sowie jede Tool-Gruppe, die über die Schnittstelle ragt, verbleiben im Suffix. Ein endliches Anfragebudget muss mindestens zwei verbleibende Anfragen zulassen. Unterhalb von 95% arbeitet der Vordergrund nach der Annahme weiter. An der Blockierschwelle wartet er auf einen passenden laufenden Vorgang oder fällt auf synchrone Verdichtung zurück, falls kein brauchbares Ergebnis unterwegs ist.

### Eine Sekunde Zusammenfassung ohne Versteck

Wir legten 20 Runden und ein Kontextfenster von 10,000 Token an. Ein geskriptetes Modell benötigte `G = 1,000 ms` für eine Zusammenfassung. Die geplante Vordergrundarbeit `W` teilten wir auf einen Tool- und einen Modellschritt auf; im Fall ohne Überlappung lag die Belegung schon bei der ersten Prüfung bei 96%. Gemessen wurde mit der echten Harness-Schleife und dem lokalen SQLite-Hintergrundoperator, jeweils mit einem Aufwärmlauf und fünf Messrunden pro Modus und Messpunkt.

Die zusätzliche Wartezeit ist die Rundendauer abzüglich des Medians derselben Vordergrundsequenz ohne Verdichtung. `max(0, G − W)` schätzt den Teil der Generierungszeit, der für den Vordergrund sichtbar bleibt.

| W (ms) | Sichtbare Generierung (ms) | Basisrunde P50 (ms) | Synchron zusätzlich P50 (ms) | Hintergrund zusätzlich P50 (ms) |
| -----: | -------------------------: | ------------------: | ---------------------------: | ------------------------------: |
|      0 |                      1,000 |               31.65 |                     1,018.27 |                        1,033.67 |
|    500 |                        500 |              582.22 |                     1,038.11 |                          492.00 |
|  1,000 |                          0 |            1,069.51 |                     1,020.89 |                           28.30 |
|  1,500 |                          0 |            1,640.77 |                       997.94 |                           18.01 |

Ohne Überlappung prüfte der Hintergrundpfad erst den gespeicherten Stand und fiel dann auf synchrone Arbeit zurück, was 15.40 ms mehr kostete. Bei 1,500 ms nützlicher Vordergrundarbeit sank die Zusatzwartezeit auf 18.01 ms. Dafür künstlich eine halbe Sekunde zu schlafen wäre ein schlechtes Geschäft: Die gesamte Runde dauerte 1,658.78 ms statt 1,097.81 ms bei `W = 1,000`.

![Vordergrund-Toolarbeit überlappt sich bis zur Blockierschwelle mit der Erstellung der Zusammenfassung](compaction-overlap.svg "Abbildung 6. Nützliche Arbeit verdeckt die Generierungszeit. Ein Sprung über beide Schwellen legt die gesamte Zusammenfassung auf den kritischen Pfad.")

Die festen Teilschritte haben wir in 30 Läufen separat gemessen. Präfix einfrieren, OS-Dateisperre holen und Annahme protokollieren lagen im Median bei 11.68 ms; Abschluss vorbereiten und Checkpoint auswählen nach der Objektveröffentlichung bei 7.43 ms. Zusammen ergibt das 19.11 ms als Größenordnung für den verbleibenden Verwaltungsaufwand. Da die Rundenmessungen Scheduling- und Basisschwankungen enthalten, kann die Differenz zweier Mediane leicht unter den modellierten 500 ms liegen.

### Eine Zusammenfassung kann den Run überdauern, der sie angefordert hat

In der Kernrichtlinie von Harness und in den Agent-Revisionen von Service ist Hintergrundverdichtung standardmäßig deaktiviert. Harness UI schaltet sie für neue native Wurzel-Threads mit aktivierter Verdichtung ein. Beide Hosts erlauben höchstens einen offenen Vorgang pro Thread. Seine Kennung umfasst Präfixlänge und Digest, sodass der nächste Run entscheiden kann, ob eine fertige Zusammenfassung noch passt.

Aktualisiert ein neuer Run seine Systemanweisungen, nachdem der vorherige eine Zusammenfassung angestoßen hat, entfernt die Digest-Berechnung ausschließlich typisierte `SystemPromptPart`-Einträge und lässt Nachrichtenplätze sowie die Reihenfolge aller übrigen Teile unangetastet. Zitiert ein Nutzer alte Anweisungen im Nachrichtentext, fließt das weiterhin ein; auch das Ändern eines früheren Tool-Ergebnisses ändert den Digest. Ein weiteres Testergebnis hinter der Schnittgrenze lässt das Präfix unberührt.

Bei einem Treffer ersetzt die verlustbehaftete Zusammenfassung das Präfix, gefolgt von den neueren Nachrichten. Deren Inhalt bleibt erhalten, doch eine alte `provider_response_id` könnte die nächste Anfrage wieder an eine entfernte Unterhaltung anhängen, die das verworfene Präfix noch enthält. Harness löscht daher solche Antwort-IDs, Konversations-IDs und alte Provider-Verdichtungsmarker, behält aber lesbaren Text aus früheren Zusammenfassungen bei.

Lokal hält der Generator eine [OS-Dateisperre pro Vorgang](https://github.com/converge-ai-labs/agent-foundation/pull/2408). Eine `running`-Zeile mit freier Sperre zeigt eine Unterbrechung an. Nicht abgeholte Ergebnisse verfallen sieben Tage nach `created_at`, sobald weder Verbraucher noch Generator auf dem Thread aktiv sind. Service vergibt für die Zeile in `compactions` eine eigene verlängerbare Lease unabhängig vom auslösenden Run; auf einem ruhenden Thread verfällt ein ungenutztes Ergebnis sieben Tage nach `completed_at`. Keiner der beiden Hosts wiederholt die Modellanfrage eines ausgefallenen Generators automatisch.

Verbraucht wird ein Ergebnis erst mit dem Gewinn des zugehörigen Checkpoints. Service verbucht dies im lease-geprüften Commit. Lokal änderten wir zwischen zwei Runs die Systemanweisungen, wandten das fertige Ergebnis an und erzwangen dann einen CAS-Konflikt am Kopfzeiger: Die Transaktion rollte zurück, das Ergebnis blieb `ready`, und der nächste Auswahlversuch kam mit insgesamt einem einzigen Zusammenfassungsaufruf zum Ziel. Ein [separater Verlaufstest](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness/tests/test_background_compaction.py) wechselt typisierte System-Prompts über Zwischenarbeit hinweg und prüft, dass der aktuelle Prompt und jede Zwischeneingabe genau einmal erhalten bleiben.

## Stopp wartet hinter dem Build-Log

Die Sandbox kann `process.kill` längst empfangen und umgesetzt haben, während die Person, die auf Stopp geklickt hat, noch auf Rückmeldung wartet. Die Anfrage läuft zur Sandbox hin, die Antwort muss jedoch auf derselben Seite der TCP-Verbindung zurückkehren wie die Ausgabe. Eine Prioritätswarteschlange im Daemon kann die Antwort zwar vor den nächsten Datenblock setzen, aber nicht vor zwei Megabyte, die der Kernel bereits angenommen hat.

[Wie eine Ausführungsumgebung einen Befehl ausführt](/blog/de/how-an-execution-environment-runs-a-command/) verfolgt den Weg eines Befehls über diese Verbindung. Um zu sehen, wo sich der Rückstau aufbaut, betrachte eine Übertragung mit acht Blöcken Kredit zu je 64 KiB. Bei 4 MiB/s dauert das Leeren eines vollen Fensters 125 ms. Vier parallele Streams können 2 MiB vor die nächste Antwort legen — rund eine halbe Sekunde Sendezeit.

### Vier Bestätigungen, vier verschiedene Zusagen

Der Rust-Daemon zählt Binärdaten über alle Streams auf dem Reverse-WebSocket hinweg, einschließlich Frame-Headern und Selektoren. Der ursprüngliche Writer sandte ein Ping, sobald ein Frame den Stapel auf mindestens 64 KiB brachte, und wartete bis zum passenden Pong mit weiteren Daten. Während eines laufenden Schreibvorgangs nimmt der Reader weiter Anfragen entgegen, und Steuerantworten dürfen passieren, solange Daten pausieren. Sobald wieder Daten gesendet werden dürfen, gibt `MAX_CONTROL_BURST = 8` nach acht aufeinanderfolgenden Steuernachrichten den Daten den Vortritt.

| Signal                             | Was der Sender daraus schließen kann                                                                                                           |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| WebSocket Pong                     | Der Transport der Gegenseite hat das Ping hinter den vorherigen Bytes erreicht. Die Anwendung verarbeitet diese Bytes womöglich noch.          |
| EIP `CREDIT`                       | Die Empfängerseite hat auf diesem Stream einen Block verarbeitet und den kumulativen Offset weitergeschoben. Einer von acht Plätzen wird frei. |
| `END_ACK` beim Upload              | Der Empfänger hat den Staging-Upload versiegelt. Leser am Zielpfad sehen weiterhin die bisherige Datei.                                        |
| Erfolgreiches `file.commit_writer` | Der Daemon hat Byteanzahl, Digest und Zielrichtlinie geprüft und die vollständige Kandidatendatei atomar veröffentlicht.                       |

Bei einem Verbindungsabbruch entscheidet dieser Unterschied über das Aufräumen. Gewinnt die Sitzungsbereinigung vor der Annahme des Commits, darf sie die Staging-Datei löschen; gewinnt der Commit, muss die Bereinigung sie unangetastet lassen. Geht danach die Antwort verloren, muss der Ausgang abgefragt werden. Ein Pong könnte niemals beantworten, welche Datei am Zielpfad sichtbar ist.

### Was ein Roundtrip auf einer langsamen Verbindung kostet

Wir schalteten auf Loopback einen Shaping-Proxy mit 4.0 MiB/s dazwischen und variierten die Umlaufzeit (RTT). Der echte Python-Client las parallel einen oder vier `file.open_reader`-Streams und schickte nacheinander im Abstand von 30 ms `environment.readiness`-Probes. Diese Probes nutzen die Klasse `reconcile`, `process.kill` nutzt `control`; beide Antworten teilen sich denselben ausgehenden Socket. Gemessen wurde über vier Verbindungen pro Punkt mit versetztem Start der ersten Probe; Probes aus den letzten 100 ms einer Übertragung wurden verworfen, sofern frühere Messwerte vorlagen.

Beim ursprünglichen Daemon dauerte das Senden eines 64-KiB-Stapels rund 16 ms. Bei 50 ms RTT wartete der Writer anschließend etwa weitere 50 ms auf das Pong. Ein Stream erreichte 0.840 MiB/s; vier Streams teilten sich denselben Stop-and-Wait-Takt und kamen zusammen auf 0.856 MiB/s.

In [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) ersetzten wir den einzelnen Ping-Platz durch eine FIFO-Warteschlange (`VecDeque`). Der Writer startet mit Platz für zwei Stapel und darf den zweiten senden, bevor das erste Pong eintrifft. Das Fenster bewegt sich zwischen 1 und 16 Stapeln zu je 64 KiB. Gezählt werden sowohl ausstehende Pings als auch unbestätigte Datenbytes: Spätestens bei 1 MiB nimmt der Writer keine weiteren Daten an; nur ein bereits im Versand befindlicher Frame darf diese Grenze überschreiten.

Die Warteschlangenverzögerung schätzt der Writer über `sample_rtt − min_rtt`. Ist das Fenster ausgeschöpft und liegt die Verzögerung bei höchstens 20 ms, wächst es um einen Platz; über 35 ms schrumpft es um einen. Eine niedrigere RTT senkt die Basislinie sofort. Um sich auch einer langsameren Route anzupassen, kann `MinRtt` die Basislinie anhand des kleinsten Messwerts aus Pings anheben, die innerhalb eines 10-Sekunden-Fensters ohne vorheriges offenes Ping gesendet wurden. Ein stehender Rückstau aus gepipelineten Stapeln hebt sie nicht von selbst an.

Laut [RFC 6455 §5.5.3](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5.3) darf eine Gegenseite mehrere ausstehende Pings mit einem einzigen Pong auf das jüngste Ping beantworten. Ein passendes Pong bestätigt daher dieses Ping samt allen älteren; das Timeout von 20 Sekunden richtet sich nach dem ältesten offenen Ping.

![Vier Abschlussgrenzen von WebSocket Pong bis file.commit_writer sowie Readiness-Probe-Latenz und Durchsatz für vier Streams bei 2 ms und 50 ms RTT](websocket-backpressure.svg "Abbildung 7. Vier Signale trennen das Leeren des Sockets von der atomaren Veröffentlichung. Bei 50 ms RTT steigert das Pipelining von 64-KiB-Stapeln den Vier-Stream-Durchsatz um den Faktor 2.69×, während der Readiness-Probe-P50 bei 77.17 ms bleibt.")

Auf derselben 4.0-MiB/s-Strecke verglichen wir Release-Builds von `a13n-envd` sowie zwei synthetische Gegenstellen ohne verbindungsweites Limit: eine hielt nur das Acht-Block-Kreditfenster pro Stream ein, die andere sendete durchgehend. Bei 2 ms RTT übertrugen wir 4 MiB über einen Stream oder je 2 MiB über vier Streams; bei 50 ms halbierten wir die Mengen. Angegeben ist der Median des Gesamtdurchsatzes neben der Readiness-Probe unter Last.

|   RTT | Streams | Durchsatz vorher → nachher (MiB/s) | Probe P50 vorher → nachher (ms) | Probe P50, nur Kredit / Dauer-Push (ms) |
| ----: | ------: | ---------------------------------: | ------------------------------: | --------------------------------------: |
|  2 ms |       1 |                      2.970 → 3.373 |                   11.34 → 33.06 |                       129.47 / 1,053.45 |
|  2 ms |       4 |                      2.934 → 3.359 |                   11.51 → 45.71 |                       552.66 / 2,117.26 |
| 50 ms |       1 |                      0.840 → 2.063 |                   53.25 → 73.49 |                         131.88 / 565.62 |
| 50 ms |       4 |                      0.856 → 2.302 |                   53.33 → 77.17 |                       548.00 / 1,136.69 |

Bei 50 ms RTT steigerte das Pipelining den Durchsatz auf einem Stream um 2.46× und auf vier Streams um 2.69×. Der Preis zeigt sich auf der kurzen Strecke: Mit vier Streams stieg der Probe-Median von 11.51 auf 45.71 ms, blieb damit aber weit unter 552.66 ms bei reinem Stream-Kredit und 2,117.26 ms bei Dauer-Push. Da die Probes nacheinander liefen, verzögerte eine langsame Antwort jeweils die nächste Messung; die letzten beiden Mediane beruhen daher auf 16 beziehungsweise fünf Probes.

Bei 20.0 MiB/s und 50 ms RTT beträgt das Bandbreiten-Verzögerungs-Produkt 1 MiB. Ein einzelner Stapel ist in 3.125 ms übertragen; wer danach jedes Mal 50 ms wartet, erreicht theoretisch höchstens `0.0625 MiB / 0.053125 s ≈ 1.176 MiB/s`. Auf dieser Strecke erzielte der gepipelinete Writer folgende Werte:

| Streams | Übertragung pro Stream | Ein-Stapel-Obergrenze (MiB/s) | Durchsatz mit Pipelining (MiB/s) | Probe P50 (ms) |
| ------: | ---------------------: | ----------------------------: | -------------------------------: | -------------: |
|       1 |                  8 MiB |                         1.176 |                            6.643 |          54.66 |
|       4 |                  4 MiB |                         1.176 |                           10.017 |          76.48 |

### Auf jedem Hop Platz für die Antwort lassen

Service leitet Binärframes zwischen Worker und Control über ein Paar von Redis Streams weiter. Jede Richtung besaß ursprünglich acht Plätze — genau das Kreditfenster für EIP-Datenblöcke. Über dieselbe Strecke laufen jedoch auch Verbindungs- und Abschlussframes. Traf ein neunter Frame ein, bevor der Leser einen Platz freigab, legte sich der Sender für 20 ms schlafen.

[#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) erhöhte die Kapazität von `StreamPair` von 8 auf 10 Frames pro Richtung (`EIP_TRANSFER_WINDOW_CHUNKS + 2`). Damit passen `ATTACH` plus acht `CHUNK`s oder acht `CHUNK`s plus `END` ohne zusätzliche Pause hinein. Pufferbudget und Protokoll bleiben getrennt: Vor `END` wartet der Sender weiterhin auf ausstehenden Kredit.

Zuvor kostete selbst ein bereits gepufferter Frame drei Redis-Roundtrips: Zuständigkeit prüfen, lesen, bestätigen. Das Lua-Skript `_TAKE` prüft nun Eigentümer und beide Stream-Schlüssel, verlängert deren Ablaufzeit, liest den nächsten Frame hinter dem Cursor, prüft seine Größe und löscht ihn atomar in einem einzigen Roundtrip. Nur ein leerer Stream nutzt weiterhin ein blockierendes `XREAD` mit anschließender Bestätigung. Wir haben die Weiterleitung separat gegen eine reale Redis-7-Instanz mit vier Uploads pro Fall gemessen.

| Redis-Strecke                           | Upload | Durchsatz vorher → nachher (MiB/s) | Faktor |
| --------------------------------------- | -----: | ---------------------------------: | -----: |
| Loopback, rund 0.15 ms RTT              |  8 MiB |                      46.26 → 59.23 |  1.28× |
| Simulierte Cross-Zone-Strecke, 2 ms RTT |  4 MiB |                        3.84 → 5.90 |  1.54× |

Bevor eine Anfrage überhaupt den Socket erreicht, braucht sie einen freien Annahmeplatz. Client, Service-Router und Rust-Daemon verwenden dieselben vier `AdmissionClass`-Klassen: `ordinary` für reguläre Arbeit wie das Starten von Befehlen, `keepalive` und `control` mit reservierter Kapazität für Sitzungserhalt und Abbruch sowie `reconcile`, das reguläre Plätze nutzt und bei Bedarf auf eine Reserve für Statusprüfungen ausweicht. Das Service-Routing reserviert zwei, acht und vier Plätze für diese drei Klassen; die Python-Sitzung hält eigene Lebenszyklusplätze, vier Steuerplätze und zwei Plätze zur Statusprüfung vor. Würde auch nur ein Hop alles in eine volle Standardwarteschlange pressen, wären die Reserven der übrigen Hops wirkungslos.

Dasselbe gilt für die kodierte Nachrichtengröße. In Service steht `client_environments.message_bytes` standardmäßig auf `M = 4 MiB`. Unterwegs ändert eine geroutete Anfrage ihre Größe, weil Control die JSON-RPC-ID umschreibt und ein Timeout ergänzen kann; auf dem Rückweg ändert sich auch die Antwort.

| Hop                     | Budget in Bytes                         | Grund für den Unterschied                                                                                                       |
| ----------------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Worker-Anfrage          | `min(M, native limit) − 64`             | 64 Byte Spielraum fürs Weiterleiten; im Normalfall `M − 64`.                                                                    |
| Redis-Umschlag          | `M + 8,192`                             | Trägt Routing-Metadaten um dieselbe innere Nachricht.                                                                           |
| Weitergeleitete Antwort | `max(4,096, B − 32)`                    | `B` ist das kleinere aus lokalem und angefordertem Antwortlimit. Nach dem Wiederherstellen der Aufrufer-ID wird erneut geprüft. |
| Service-Binärframe      | `min(1 MiB, native frame limit)`        | Zählt neben den Nutzdaten auch den 24-Byte-Header, Sitzung und Handle.                                                          |
| Inline-Textschreiben    | `min(1 MiB, max_request_bytes) − 4,096` | Lässt Platz für den Steuerumschlag und berücksichtigt UTF-8 sowie JSON-Escaping.                                                |

Steht `file.open_writer` zur Verfügung, wechseln größere Textschreibvorgänge automatisch auf 64 KiB große Binärblöcke. `append` bleibt bewusst auf der Textmethode, weil diese das vorhandene Dateipräfix validiert; ein stiller Wechsel auf binäres Anhängen würde ändern, was als gültige Textdatei gilt.

## Was muss fertig sein, bevor der nächste Schritt beginnt?

| Vorgang                                 | Wo sich Arbeit staut                                                      | Was übereinstimmen muss                                                                 | Preis, den wir akzeptieren                                                         |
| --------------------------------------- | ------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| Verlauf öffnen und speichern            | Rundenindex und Inhaltsseiten                                             | Verzeichnisbereiche und Inhaltsseiten aus derselben Quelle wählen                       | Eine lange offene Runde erfordert beim Speichern weiterhin einen Komplettdurchlauf |
| Seite wiederverwenden                   | Pfad von der Anzeigewurzel über Verzeichnis- und Inhaltsseiten zu Feldern | Zeitstempel-Refresh alter Dateien und Löschen unter einer schmalen Sperre serialisieren | Zwei Beobachtungen verzögern die Freigabe; Bereinigung erhöht die Schreiblatenz    |
| Lokale Arbeit verbuchen                 | Einzelner Writer in SQLite                                                | Erst nach dem äußeren Commit bestätigen                                                 | Längere Stapel und langsamere parallele Lesevorgänge                               |
| Runs überwachen                         | Pool-Checkout und Zeilensperren                                           | Verbindungen reservieren und die Lease beim Commit nachweisen                           | Zusätzliche Verbindungen und Zeilenarbeit pro Stapel                               |
| Kontext ersetzen                        | Erstellung der Zusammenfassung                                            | Präfix abgleichen und gemeinsam mit dem gewinnenden Kopfzeiger verbuchen                | Verlustbehafteter Verlauf und wenig Gewinn bei abrupten Sprüngen                   |
| Prozess während eines Transfers stoppen | Geteilter Socket und Binärweiterleitung                                   | Unbestätigte Bytes über alle Streams begrenzen; gepufferte Frames atomar entnehmen      | Ein größeres Fenster erkauft Durchsatz mit längerer Wartezeit auf Steuerantworten  |

Dauert das Lesen von 64 Einträgen Sekunden, zähle die Bytes, die zum Auffinden dieser Einträge dekodiert wurden. Läuft ein Heartbeat mit sechs SQL-Anweisungen in ein Timeout, prüfe zuerst, ob er überhaupt eine Verbindung bekommen hat. Reagiert Stopp träge, miss sowohl den Eingang der Anfrage als auch den Abgang der Antwort. Erst das Wertepaar trennt die angeforderte Arbeit von der Warteschlange davor.
