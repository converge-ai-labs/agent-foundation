---
title: Wie Agenten Ausführungsumgebungen nutzen
description: Wie Harness Umgebungskontext, Tools und Rückmeldungen aus der Ausführung kombiniert, damit Agenten mit Dateien arbeiten, Programme ausführen und Aufgaben abschließen können.
date: '2026-11-17'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Ein Nutzer bittet einen Agenten, eine CSV-Datei auszuwerten, die monatliche Umsatzentwicklung zu untersuchen und ein Diagramm zu erstellen. Im [vorigen Beitrag](/blog/de/where-agents-run-their-commands/) ging es darum, wo diese Arbeit stattfinden kann: auf dem lokalen Rechner, zusammen mit dem Agenten in einer Sandbox oder in einer separaten Ausführungsumgebung.

Nehmen wir diesmal an, die Anwendung hat eine Umgebung ausgewählt und die CSV-Datei in deren Arbeitsverzeichnis abgelegt. Wie nutzt der Agent diese Umgebung nun konkret?

Das Modell muss wissen, wo die Datei liegt und welche Operationen verfügbar sind. Anschließend braucht es Tools, um Dateien zu lesen und zu schreiben, Programme auszuführen und Ergebnisse abzurufen.

In [a13n Harness](/docs/a13n-harness/) greifen drei Dinge ineinander: Der Kontext informiert das Modell über die verfügbaren Umgebungen, die Tools legen die erlaubten Operationen fest und Harness leitet die Tool-Aufrufe zur Ausführung an die ausgewählte Umgebung weiter.

## Was Harness dem Modell mitteilt

Über den Umgebungskontext und die Tools stellt Harness dem Modell die Informationen bereit, die es zum Handeln braucht.

Der Umgebungskontext beschreibt, worauf der aktuelle Run zugreifen kann. Er enthält die Namen und Stammverzeichnisse der Umgebungen, die Standardumgebung, die erlaubten Operationen und den bekannten Stand der Verfügbarkeit. Harness erzeugt diesen Kontext aus der aktuellen Auswahl an Umgebungen und aktualisiert ihn, sobald sich die Auswahl ändert.

Die Tool-Definitionen beschreiben die Operationen und ihre Parameter. Zu den Toolsets gehören auch Anleitungen: Wie wählt ein Pfad eine Umgebung aus? Wie liest man eine Datei? Wie wartet man auf einen Befehl oder prüft seine Ausgabe? Datei-, Shell- und Desktop-Tools liefern jeweils die Hinweise, die zu ihren Operationen passen.

Bei der CSV-Aufgabe gibt der Nutzer oder die Anwendung die Eingabedatei an. Aus dem Umgebungskontext erfährt das Modell, welche Umgebungen verfügbar sind und wie es sie ansprechen kann. Mit den Tools für Dateien und Befehle kann es die Daten lesen und die Analyse ausführen.

![Kontext und Tools in Harness verbinden das Modell mit der ausgewählten Umgebung.](context-tools-execution.svg "Abbildung 1. Harness stellt Kontext und Tools bereit, leitet Operationen weiter und meldet dem Modell die Ergebnisse der Ausführung zurück.")

## Warum Shell-Zugriff mit spezialisierten Tools kombinieren?

Eine grundlegende Entscheidung ist, ob das Modell ausschließlich Zugriff auf eine Shell erhält oder zusätzlich spezialisierte Tools nutzen kann.

- **Nur Shell.** Das Modell liest Dateien, bearbeitet Code und startet Programme über Befehle. Es gibt weniger Tool-Schnittstellen, und vorhandene Kommandozeilenprogramme bieten viel Flexibilität. Dafür muss das Modell die Befehle selbst zusammensetzen und sich um Argumente, das Maskieren von Sonderzeichen und Ausgabeformate kümmern. Auch die Berechtigungen werden komplizierter: Soll etwa nur das Lesen von Dateien erlaubt sein, muss die Anwendung kontrollieren, was Shell-Befehle tatsächlich tun können.
- **Shell und spezialisierte Tools.** Neben einer allgemeinen Befehlsschnittstelle gibt es eigene Operationen zum Lesen von Dateien, Bearbeiten von Text und Steuern von Prozessen. Das Modell kann direkt einen Pfad, einen Zeilenbereich oder den zu ersetzenden Text angeben. Die Anwendung kann außerdem für jede Operation einzeln Rechte vergeben. Dafür sind mehr Tools zu pflegen. Wo sich Funktionen überschneiden, muss die Wahl des passenden Tools trotzdem einfach bleiben.

Harness setzt auf die zweite Variante. Über die Shell kann das Modell Skripte ausführen, Kommandozeilenprogramme aufrufen und Operationen kombinieren. Für häufige Aufgaben bieten spezialisierte Tools einheitliche Schnittstellen. Dazu gehören etwa das Lesen eines Dateiausschnitts, das exakte Ersetzen einer Textstelle, das Warten auf einen Prozess oder die Bedienung eines Desktops.

Dafür gibt es zwei Hauptgründe. Erstens kann das Modell dank klar definierter Parameter und Ergebnisse direkt angeben, welche Operation es ausführen will. Harness kann dann die Berechtigung für genau diese Operation prüfen. Zweitens erfordern unterschiedliche Aufgaben unterschiedliche Funktionen. Für eine Recherche kann eine Anwendung nur Tools zum Lesen von Dateien bereitstellen. Muss für eine Aufgabe ein Analyseskript laufen, kann sie zusätzlich Shell-Zugriff gewähren. Welche Tools Harness zusammenstellt, hängt von den Fähigkeiten der Umgebung, den erlaubten Operationen und der Konfiguration der Anwendung ab.

Für die CSV-Analyse kann das Modell mit Datei-Tools die Daten sichten und ein Skript schreiben, über die Shell Python starten, mit Prozess-Tools die Ausführung verfolgen und anschließend mit Datei-Tools das Diagramm prüfen. Die Tool-Schnittstellen bleiben für das Modell gleich, ob das Backend lokale APIs, Docker oder einen Provider wie E2B, Modal oder Daytona nutzt.

## Wie ein Aufruf die richtige Umgebung erreicht

Die [Dokumentation zu Ausführungsumgebungen](/docs/environments/) beschreibt den Lebenszyklus des Ziels, das Harness für jeden Aufruf auswählt.

Sobald das Modell ein Tool und dessen Argumente ausgewählt hat, leitet Harness den Aufruf an die passende Ausführungsumgebung weiter.

Der erste Schritt ist die Zielauswahl. Die Anwendung legt fest, auf welche Umgebungen die Aufgabe zugreifen darf. Harness teilt dem Modell deren Namen und Stammverzeichnisse mit. Bei Dateioperationen bestimmt der Dateipfad die Umgebung. Bei Befehlen lässt sie sich über ein Arbeitsverzeichnis oder den Namen der Umgebung angeben. Fehlen beide Angaben, nutzt Harness die in der Anwendung konfigurierte Standardumgebung.

Anschließend prüft Harness, ob die ausgewählte Umgebung die Operation erlaubt, und bereitet bei Bedarf die Umgebung und die Verbindung vor. Will das Modell beispielsweise ein Skript in einem Arbeitsverzeichnis ausführen, prüft Harness, ob in der über dieses Verzeichnis ausgewählten Umgebung Befehle ausgeführt werden dürfen. Die Verbindung lässt sich beim ersten Zugriff aufbauen. Bereits einsatzbereite Umgebungen sind über dieselben Schnittstellen nutzbar.

Zum Schluss leitet Harness die Operation an das Backend weiter. Ein lokales Backend kann APIs des Betriebssystems aufrufen. Ein Remote-Backend kann das SDK eines Anbieters oder einen Ausführungsdienst in der Zielumgebung nutzen. In dieser Umgebung werden die Dateien gelesen, die Skripte ausgeführt und die Diagramme gespeichert. Status und Ausgabe gelangen als Tool-Ergebnis zurück zum Modell.

Das Modell wählt Operationen und Argumente. Harness übernimmt die Zielauswahl, die Berechtigungsprüfung und die Weiterleitung. Die Ausführungsumgebung stellt die eigentliche Rechenleistung und den Speicher bereit.

## Ergebnisse zurückgeben und die Aufgabe fortsetzen

Ein Analyseskript kann im Handumdrehen fertig sein oder mehrere Minuten brauchen. Für unterschiedliche Lastprofile können Ausführungsumgebungen sowohl die Ausführung im Vordergrund als auch den Start im Hintergrund unterstützen. Das [E2B JavaScript SDK](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/commands/index.ts) bietet zum Beispiel beides:

- **Ausführung im Vordergrund:** Der Aufruf wartet, bis der Befehl abgeschlossen ist, und gibt dessen Ergebnis zurück. Das ist praktisch für kurze Vorgänge.
- **Start im Hintergrund:** Der Aufruf liefert ein Handle für den Befehl zurück, während das Programm in der Umgebung weiterläuft. Der Aufrufer kann über Ausgabe-Callbacks Logs empfangen und mit `wait()` auf den Abschluss warten und das Ergebnis abrufen. Das eignet sich für längere Aufgaben und Programme, die dauerhaft laufen sollen.

Harness macht diese Funktionen über Tools zugänglich. Ruft das Modell `shell_exec` in einer Umgebung mit Prozesssteuerung auf, wartet Harness zunächst eine kurze Zeit. Endet der Befehl in diesem Zeitraum, gibt Harness das Ergebnis zurück. Andernfalls liefert es eine Referenz auf die Ausführung und den aktuellen Status. Das Modell kann dann mit Tools wie `shell_wait` den weiteren Verlauf verfolgen. Es verwendet in beiden Fällen dasselbe Tool für den Befehl und muss sich nicht vorab für einen Hintergrundmodus entscheiden.

![Ein kurzer Befehl liefert sein Endergebnis. Bei einem längeren Befehl erhält das Modell eine Referenz, während dasselbe Programm weiterläuft.](command-waiting.svg "Abbildung 2. In Umgebungen mit Prozesssteuerung wartet shell_exec kurz und gibt dann entweder das Endergebnis oder eine Referenz auf die Ausführung zurück.")

Unterstützt ein Backend nur die Ausführung im Vordergrund, wartet der zugrunde liegende Aufruf, bis der Befehl beendet ist. Ob Harness auch das Modell auf dieses Ergebnis warten lässt, hängt zusätzlich von den Regeln der Anwendung für die Tool-Ausführung ab.

Bei kurzen Befehlen genügt also oft ein einziger Aufruf, um das Ergebnis zu erhalten. Bei längeren Befehlen lässt sich der weitere Verlauf abfragen. Ist parallele Ausführung erlaubt, kann der Agent in der Zwischenzeit an unabhängigen Aufgaben weiterarbeiten.

Ein Tool-Ergebnis muss sowohl den Ausführungsstatus als auch die Ausgabe enthalten. Am Status erkennt das Modell, ob ein Programm noch läuft, beendet wurde oder fehlgeschlagen ist. Die Ausgabe liefert die Analyseergebnisse oder Einzelheiten zum Fehler. Beides zusammen bildet die Grundlage für den nächsten Schritt.

## Vom Einlesen der CSV-Datei bis zum fertigen Diagramm

Spielen wir den Ablauf für die ursprüngliche Aufgabe durch: die Monatsumsätze analysieren und ein Diagramm erstellen. Nehmen wir an, die Anwendung hat `sales.csv` in der ausgewählten Umgebung abgelegt und `/workspace/sales.csv` als Eingabepfad angegeben. Sie hat Lese- und Schreibzugriff auf Dateien, das Ausführen von Befehlen und die Prozesssteuerung erlaubt.

1. **Kontext und Tools bereitstellen.** Harness nennt den Namen und das Stammverzeichnis der Umgebung, die erlaubten Operationen und die Verfügbarkeit. Dazu liefert es die passenden Datei- und Shell-Tools samt Anleitungen. Das Modell erkennt, auf welche Umgebung sich `/workspace` bezieht und wie es Dateien lesen, Befehle ausführen und einen Prozess verfolgen kann.

2. **Daten prüfen und ein Skript vorbereiten.** Das Modell liest mit einem Datei-Tool die Kopfzeile und einige Beispielzeilen der CSV-Datei. So prüft es die tatsächlichen Namen und Formate der Datums- und Umsatzfelder. Anschließend schreibt es das Skript `/workspace/analyze.py`, das die Umsätze pro Monat zusammenfasst und grafisch darstellt. Die Dateiinhalte stammen aus den Tool-Ergebnissen, die Angaben zum Zugriff aus dem Umgebungskontext.

3. **Das Skript in der ausgewählten Umgebung ausführen.** Das Modell ruft `shell_exec` mit dem Arbeitsverzeichnis `/workspace` und dem Befehl `python analyze.py` auf. Harness bestimmt anhand des Pfads das Ziel, prüft die Berechtigung, stellt bei Bedarf eine Verbindung her und leitet den Aufruf weiter. Das Skript verarbeitet die Daten auf der CPU der Umgebung. Über deren Dateisystem liest es die CSV-Datei und speichert das Diagramm.

4. **Den Ausführungsstatus verfolgen.** Ist das Skript schnell fertig, erhält das Modell sofort das Ergebnis. Läuft es noch, gibt Harness eine Referenz auf die Ausführung zurück. Mit `shell_wait` wartet das Modell und ruft die Ausgabe ab. Meldet das Skript ein ungültiges Feldformat, kann das Modell die betreffenden Daten prüfen, das Skript anpassen und erneut ausführen. Jede Entscheidung stützt sich auf den zurückgemeldeten Status und die weiteren Informationen aus der Ausführung.

5. **Das Ergebnis prüfen und bereitstellen.** Nach erfolgreichem Abschluss des Skripts sieht sich das Modell das Diagramm mit einem Datei-Tool an und prüft, ob Monate, Werte und Beschriftungen zur Aufgabe passen. Dann erläutert es die Umsatzentwicklung und stellt das Diagramm über die Dateiansicht oder die Downloadfunktion der Anwendung bereit.

![Nummerierter Ablauf der CSV-Analyse mit dem Sprachmodell, dem Kontext und den Tools in Harness sowie der Sandbox, in der das Skript läuft.](csv-workflow.svg "Abbildung 3. Vom Kontext zum geprüften Diagramm: Aus den Entscheidungen des Modells werden Tool-Aufrufe. Die Ergebnisse der Ausführung bilden die Grundlage für die nächste Entscheidung.")

Das Modell entscheidet während des gesamten Ablaufs anhand der Aufgabe und der bisherigen Ergebnisse, was es als Nächstes tut. Harness stellt einheitlichen Kontext und Tools bereit und leitet die Aufrufe an die ausgewählte Umgebung weiter. Dort laufen die Berechnungen und Dateioperationen. Über diese Folge von Aufrufen und Rückmeldungen kommt die Analyse zum Abschluss.

In diesem Beitrag ging es darum, wie diese Teile auf der Seite des Aufrufers zusammenspielen. Im nächsten Beitrag schauen wir in die Ausführungsumgebung: Wie nimmt sie Anfragen entgegen, führt Befehle aus, verarbeitet Ausgaben und verwaltet die Ressourcen, die bei diesen Vorgängen entstehen?
