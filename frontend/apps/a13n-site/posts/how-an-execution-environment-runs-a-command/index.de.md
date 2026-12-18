---
title: Wie eine Ausführungsumgebung einen Befehl ausführt
description: Verfolge den Weg eines Python-Skripts vom Tool-Aufruf in Harness bis zum laufenden Prozess. Erfahre, wie envd die Ausgabe erfasst und was nach Sitzungsende erhalten bleibt.
date: '2026-11-24'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Im [vorigen Beitrag](/blog/de/how-agents-use-execution-environments/) hat das Modell eine CSV-Datei mit Verkaufsdaten untersucht und ein Skript geschrieben, das die Umsätze pro Monat summiert. Anschließend hat Harness `python analyze.py` in `/workspace` ausgeführt. Das Skript braucht ein paar Minuten. In der Zwischenzeit kann das Modell die Anforderungen an den Bericht prüfen und danach das Diagramm abrufen.

Um das Skript zu starten und das Ergebnis zu prüfen, braucht das Modell zwei separate Tool-Aufrufe. Wer behält auf dem Zielrechner den Python-Prozess im Blick und erfasst dessen Ausgabe, während das Modell die Berichtsvorlage liest? In diesem Beispiel übernimmt das envd.

## Wozu brauchen wir envd?

Die Verkaufsdaten und das Analyseskript liegen beide unter `/workspace` auf dem Zielrechner. Harness muss dort Dateien lesen, Python starten und die Ergebnisse abrufen können. Der Ausführungsdienst von a13n, [Envd](/docs/a13n-envd/), läuft auf dem Zielrechner oder in der Sandbox. Er bietet Harness eine einheitliche Schnittstelle, um auf verschiedenen Rechnern mit Dateien und Prozessen zu arbeiten.

Für den Umsatzbericht hat envd vier Aufgaben.

- **Dateien lesen und schreiben.** Über envd kann Harness die Kopfzeile von `sales.csv` lesen, das Skript des Modells als `analyze.py` speichern und die erzeugte Datei `chart.png` abrufen.
- **Prozesse starten und verwalten.** envd startet den Befehl im angegebenen Arbeitsverzeichnis. Harness kann den Status eines Hintergrundprozesses abfragen, auf sein Ende warten oder envd bei einem Abbruch der Aufgabe auffordern, den Prozess zu stoppen.
- **Befehlsausgaben erfassen.** envd zeichnet Standardausgabe und Standardfehlerausgabe getrennt auf. Das Modell kann später die Fortschrittsmeldungen des Skripts nachlesen oder nachsehen, warum Python mit einem Fehler abgebrochen ist.
- **Sitzungen und ihre Ressourcen verwalten.** envd hält fest, welche Prozesse und Ausgaben zu welcher Ausführungssitzung gehören. Wenn eine Sitzung geschlossen wird oder abläuft, beendet envd die noch laufenden Prozesse und entfernt die Befehlseinträge und temporären Ausgaben dieser Sitzung.

![envd verbindet Dateien im Workspace, einen laufenden Python-Befehl und getrennte Ausgabeströme mit der Sitzung, der die temporären Ressourcen gehören.](envd-capabilities.svg "Abbildung 1. Was envd während der Umsatzanalyse auf dem Zielrechner verwaltet.")

Eine **Ausführungssitzung** bündelt Vorgänge, die zu einem einzigen Eigentümer gehören. Typischerweise umfasst sie einen oder mehrere Runs eines Agenten im selben Thread. Jede Sitzung hat ein Standardarbeitsverzeichnis und hält fest, welche Prozesse sie startet und welche Ausgaben diese erzeugen.

Ein **Run** ist eine einzelne Ausführung des Agenten und kann mehrere Tool-Aufrufe umfassen. Eine Sitzung kann sich über mehrere Runs erstrecken. Endet ein Run regulär, gibt Harness die Sitzung wieder frei und envd kann sie weiter bereithalten. Erst wenn die Sitzung explizit geschlossen wird oder abläuft, räumt envd die gesamte Sitzung auf.

## Wie gelangt ein Tool-Aufruf zu envd?

Du kannst envd zum Beispiel als HTTP-Server betreiben. Fordert das Modell die Ausführung eines Befehls an, prüft Harness, ob die aktuelle Umgebung das zulässt. Danach sendet der Umgebungsadapter über den envd-Client eine HTTP-Anfrage mit der Sitzungs-ID. Anhand dieser ID findet envd die Sitzung, startet dort den Befehl und schickt das Ergebnis in der HTTP-Antwort zurück.

![Harness prüft den Shell-Zugriff und sendet process.start per HTTP. Vor dem Start registriert envd den Befehl und beide Ausgabe-Pipes in der Sitzung und gibt anschließend ein Handle zurück.](command-request.svg "Abbildung 2. Python im Hintergrund starten. Schon vor dem Programmstart sind der Prozess und seine Ausgabe der Sitzung zugeordnet.")

Auf demselben Rechner können Harness und envd auch über die Standardein- und -ausgabe kommunizieren. Ein entfernter Rechner kann eine WebSocket-Verbindung in Gegenrichtung aufbauen, um Anfragen zu empfangen. Alle drei Transportwege unterstützen dieselben Operationen zum Starten von Befehlen und zum Abfragen des Prozessstatus.

## Wie wird aus einem Befehl ein Prozess?

envd bereitet den Befehl mit dem Arbeitsverzeichnis und der Shell-Konfiguration aus der Anfrage vor. Das Arbeitsverzeichnis bestimmt, wie relative Pfade aufgelöst werden. Python sucht `analyze.py` in `/workspace`. Wenn das Skript `open("sales.csv")` aufruft, öffnet es `/workspace/sales.csv`.

Bevor die Shell den Befehl ausführt, prüft envd, ob das Verzeichnis zugänglich ist und ob noch Kapazität für einen weiteren Prozess frei ist. Dann registriert envd die Ausführung in der Sitzung, reserviert Platz für die Standardausgabe und die Standardfehlerausgabe und schließt für jeden Datenstrom eine Pipe an. Jetzt kann die Shell Python starten, das die CSV-Datei einliest und die Umsätze addiert.

Diese Reihenfolge ist selbst dann wichtig, wenn das Skript nur einen Sekundenbruchteil läuft. Fehlt die Grafikbibliothek, beendet sich Python womöglich schon beim ersten `import`. Zu diesem Zeitpunkt überwacht envd den Prozess bereits und liest seine Ausgabe. So kann Harness sowohl den Exit-Code als auch die Fehlermeldung mit dem Namen der fehlenden Bibliothek abrufen.

## Wer kümmert sich um einen Hintergrundprozess?

envd kann einen Befehl im Vordergrund ausführen oder im Hintergrund starten. Im Vordergrund wartet der Aufruf, bis der Befehl beendet ist, und gibt dann Status und Ausgabe zurück. Im Hintergrund liefert der Aufruf ein Prozess-Handle, sobald envd den Programmstart bestätigt. Beide Varianten können denselben Befehl im selben Verzeichnis ausführen. In beiden Fällen überwacht envd den Prozess.

Angenommen, der Tool-Aufruf kehrt zurück, während Python noch die Januarumsätze addiert. Das Modell kann mit einem Datei-Tool nachsehen, welche Währungseinheiten die Berichtsvorlage vorsieht. Ruft es als Nächstes das Tool zum Warten auf, findet Harness über das Handle genau diese Ausführung wieder. Läuft das Skript noch, kann Harness darauf warten. Sobald es fertig ist, kann Harness den Exit-Status und die Ausgabe abrufen.

## Wohin geht die Ausgabe, während das Modell anderweitig beschäftigt ist?

Nehmen wir an, das Skript gibt für jeden fertig ausgewerteten Monat eine Fortschrittsmeldung aus. Auch wenn Harness gerade etwas anderes tut, liest envd die Standardausgabe und die Standardfehlerausgabe weiter und hängt die Daten jeweils an eine eigene temporäre Datei an. Eine Pipe des Betriebssystems hat nur begrenzt Platz. Liest niemand daraus und läuft sie voll, kann Python beim nächsten Schreibzugriff blockieren. Indem envd die Pipes laufend ausliest, kann das Skript weiterarbeiten.

![Zwei Fortschrittsmeldungen von je neun Byte in stdout und ein leerer stderr-Stream. Harness kann die zweite Meldung ab Byte neun lesen, während der Offset für stderr noch bei null liegt.](command-output.svg "Abbildung 3. Der zweite Lesezugriff auf stdout beginnt bei Byte neun, direkt nach der ersten Meldung und ihrem Zeilenumbruch.")

Harness kann einen Teil der gespeicherten Ausgabe lesen, sich die Position merken und beim nächsten Lesen dort fortfahren. Bei kurzen Ausgaben reicht meist die Vorschau, die der Aufruf nach dem Ende des Befehls zurückgibt. Bei einer längeren Fehlermeldung kann Harness weiterlesen. Für jeden Stream gilt ein eigenes Größenlimit. Überschreitet einer der beiden sein Limit, beendet envd den Befehl, behält die bereits gespeicherten Bytes und kennzeichnet die Ausgabe als unvollständig.

## Was bleibt nach dem Ende des Skripts erhalten?

Wenn das Skript erfolgreich endet, kann Harness den Exit-Code abrufen, das Log lesen und `/workspace/chart.png` mit einem Datei-Tool öffnen. Der Exit-Code zeigt Harness, wie der Befehl geendet hat. Das Log hilft, Probleme mit den Daten zu diagnostizieren. Das Diagramm ist die Datei, um die der Nutzer gebeten hat.

Prozesseinträge und Logs lassen sich auch nach Ende des Befehls noch einsehen. Wer den Befehl aufgerufen hat, kann sie anschließend freigeben. Auch envd selbst entfernt regelmäßig nicht mehr genutzte Einträge abgeschlossener Prozesse. Wird die Kapazität knapp, löscht envd zunächst die dafür infrage kommenden Einträge aus dem Verlauf. Reicht der Platz dann immer noch nicht, lehnt envd den Start des neuen Befehls ab und lässt die intakten Prozesse weiterlaufen.

Bricht die Verbindung kurz ab, während Python das Diagramm zeichnet, kann das Skript weiterlaufen. Solange die ursprüngliche Sitzung gültig bleibt, kann Harness die Verbindung wiederherstellen und prüfen, ob Python noch arbeitet oder die Datei schon gespeichert hat.

Wenn die Anwendung die Sitzung schließt oder die Sitzung abläuft, beginnt envd, die noch von ihm verwalteten Prozesse zu stoppen und ihre temporären Ausgaben und Einträge zu löschen. Liegt das Diagramm in einem persistenten Arbeitsverzeichnis, bleibt es dabei erhalten. Wie lange du darauf zugreifen kannst, hängt von der Lebensdauer des zugrunde liegenden Speichers ab.

![Das Modell liest die Berichtsvorlage, während Python die Umsätze summiert. Später prüft Harness das Diagramm. Beim Schließen der Sitzung werden der Prozesseintrag und die Logs entfernt, das Diagramm bleibt im persistenten Speicher.](background-lifetime.svg "Abbildung 4. Der Tool-Aufruf kehrt zurück, Python beendet sich und die Sitzung wird geschlossen – zu drei verschiedenen Zeitpunkten derselben Analyse.")
