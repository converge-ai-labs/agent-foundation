---
title: Wo Agenten ihre Befehle ausführen
description: Was eine Ausführungsumgebung ausmacht, wie Sandboxes für Isolation sorgen und was dafür spricht, Befehle direkt beim Agenten oder in einer separaten Umgebung auszuführen.
date: '2026-11-11'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Ein Nutzer bittet einen Agenten, eine CSV-Datei auszuwerten. Der Agent sieht sich die Datei an, installiert die benötigten Python-Bibliotheken, führt ein Analyseskript aus und liefert ein Diagramm zurück.

Ein vertrauter Ablauf. Doch wenn du die Anwendung entwickelst, musst du entscheiden: Wo laufen diese Befehle? Auf dem Server, auf dem auch der Agent läuft, in einer separaten Sandbox oder auf dem eigenen Rechner des Nutzers?

Davon hängt ab, auf welche Daten die Befehle zugreifen können, wie viel Schaden ein Fehler anrichten kann und was nach Abschluss der Aufgabe mit Dateien und Prozessen geschieht.

## Was ist eine Ausführungsumgebung?

Um eine Aufgabe zu erledigen, fordert das Modell Tool-Aufrufe an. Die Agentenlaufzeit führt die Aufrufe aus und gibt die Ergebnisse an das Modell zurück. Für ihre Arbeit brauchen die Tools Rechenleistung und Speicher: CPUs führen Skripte aus und verarbeiten Daten. Im Dateisystem liegen Eingabedateien, Programme und Ergebnisse. Mit diesen Ressourcen kann ein Agent beispielsweise Daten analysieren, Code ändern und Diagramme erstellen.

Den Ort, an dem ein Agent Dateien liest und schreibt, Programme ausführt oder einen Desktop bedient, nennen wir **Ausführungsumgebung** oder kurz **Umgebung**. Das kann ein lokaler Rechner sein, ein Docker-Container, eine virtuelle Maschine in der Cloud oder der Rechner eines Nutzers, der über das Netzwerk erreichbar ist.

Bei der CSV-Analyse bestimmt die Umgebung, wo die Daten liegen, welche Versionen von Python und seinen Bibliotheken verfügbar sind und wo das Diagramm gespeichert wird. Bei Programmieraufgaben enthält sie außerdem Quellcode, Build-Tools und Hintergrunddienste.

![Ein Agent fordert eine CSV-Analyse an. In der Ausführungsumgebung läuft Python auf der CPU. Das Dateisystem enthält die Eingabedatei, das Skript und das erzeugte Diagramm.](environment-capabilities.svg "Abbildung 1. Die Umgebung stellt Rechenleistung und Speicher für die Aufgabe bereit. Die dargestellte Schnittstelle setzt keine Ausführung auf einem entfernten Rechner voraus.")

Sobald Aufgaben es erfordern, Abhängigkeiten zu installieren, Dienste zu starten oder Dateien in einem späteren Run wiederzuverwenden, stehen weitere Entscheidungen an: Wie bereitet die Anwendung die Umgebung vor? Welche Aufgaben dürfen sie gemeinsam nutzen? Was soll anschließend erhalten bleiben, was kann weg?

## Was sollte eine Umgebung einschränken?

Eine Ausführungsumgebung stellt dem Agenten die Ressourcen bereit, um Daten zu verarbeiten und Ergebnisse zu erzeugen. Als Nächstes stellt sich die Frage, wie weit der Zugriff reichen soll: Welche Ressourcen darf der Agent nutzen, welche Operationen darf er ausführen und worauf dürfen sich diese auswirken?

Für vertrauenswürdige Aufgaben auf einem privaten Rechner sind andere Einschränkungen sinnvoll als auf einem gemeinsam genutzten Server, der Aufträge für mehrere Nutzer bearbeitet.

An erster Stelle steht die Sicherheit. Dazu gehört auch, welche Folgen Fehler für den Host und andere Aufgaben haben können. Ein falscher Pfad im Löschbefehl kann Dateien eines anderen Projekts kosten. Inhalte aus nicht vertrauenswürdigen Quellen können den Agenten außerdem dazu verleiten, auf Daten außerhalb seiner Aufgabe zuzugreifen. Laufen Befehle unter demselben Betriebssystemkonto wie der Plattformdienst, können sie unter Umständen auf dessen Konfiguration, Zugangsdaten oder Dateien anderer Nutzer zugreifen. Die Anwendung muss daher festlegen, welche Verzeichnisse und Netzwerkziele erreichbar sind und welche Zugangsdaten die Aufgabe tatsächlich benötigt.

Auch der Ressourcenverbrauch braucht Grenzen. Ein Programm kann immer neue Prozesse starten, den Arbeitsspeicher aufbrauchen oder die Festplatte mit Logs füllen. Ohne Limits kann eine einzelne Aufgabe die Agentenlaufzeit und andere Agenten oder Dienste auf demselben Rechner beeinträchtigen.

Hinzu kommen Abhängigkeiten und Lebenszyklen. Zwei Aufgaben können unterschiedliche Versionen einer Python-Bibliothek erfordern. Eine Änderung der Systemkonfiguration für die eine Aufgabe kann die andere lahmlegen. In getrennten Umgebungen lassen sich Abhängigkeiten leichter unabhängig voneinander installieren. Auch das Aufräumen nach einer Aufgabe oder ein Neustart mit einer frischen Umgebung fällt leichter.

Eine Sandbox kann diese Einschränkungen durchsetzen. Sie begrenzt, auf welche Ressourcen ein Programm zugreifen und welche Operationen es ausführen darf. Das reduziert die Auswirkungen auf den Host und andere Aufgaben. Eine Sandbox kann etwa nur Zugriff auf das Aufgabenverzeichnis erlauben, die erreichbaren Netzwerkziele einschränken und Obergrenzen für Arbeitsspeicher und CPU-Nutzung setzen. Sandboxes lassen sich mit Containern, virtuellen Maschinen oder Isolationsmechanismen des Betriebssystems umsetzen. Je nach Technik unterscheiden sich die Garantien für Isolation und Sicherheit.

Die Ausführungsumgebung beschreibt, wo ein Programm läuft und welche Ressourcen ihm zur Verfügung stehen. Die Sandbox bestimmt, wie seine Operationen isoliert und eingeschränkt werden. Eine Umgebung kann den lokalen Rechner direkt nutzen oder in einer Sandbox laufen.

Welche Garantien tatsächlich gelten, hängt von den Mechanismen und ihrer Konfiguration ab. Ein Container mit zu vielen Privilegien oder Schreibzugriff auf wichtige Host-Verzeichnisse kann den Host weiterhin beeinflussen. Wer eine Sandbox einsetzt, muss ausdrücklich festlegen, was sie isoliert und was sie erlaubt.

## Drei Varianten für den Betrieb

Stehen die benötigten Funktionen und Einschränkungen fest, geht es darum, wo die Agentenlaufzeit und die Umgebung für ihre Befehle laufen sollen. Drei Varianten sind üblich: Die Befehle laufen direkt auf dem Host des Agenten, jeder Run läuft mitsamt seinen Befehlen in einer eigenen Sandbox oder die Laufzeit verbindet sich mit einer separaten Umgebung. Jede Variante hat Vor- und Nachteile bei Berechtigungen, Ressourcenverwaltung, Lebenszyklen und Kommunikationsaufwand.

![Drei Varianten: Zwei Agenten führen Befehle direkt auf einem Host aus, jeder Agent läuft mit seinen Befehlen in einer eigenen Sandbox auf demselben Host oder eine Laufzeit ist mit einer separaten Ausführungsumgebung verbunden.](deployment-options.svg "Abbildung 2. Drei Möglichkeiten, die Agentenlaufzeit und ihre Befehle zu betreiben. Eine separate Ausführungsumgebung kann auf demselben oder auf einem anderen Rechner liegen. Wie gut sie isoliert ist, hängt von ihrer Konfiguration ab.")

### Befehle direkt auf dem Host des Agenten ausführen

Im einfachsten Fall startet die Agentenlaufzeit Kindprozesse auf dem Rechner, auf dem sie selbst läuft.

Für lokale Tools funktioniert das gut. Projektdateien und Entwicklungssoftware liegen bereits auf dem Rechner des Nutzers. Befehle können direkt darauf zugreifen, ohne Dateien synchronisieren oder eine Remoteverbindung aufbauen zu müssen. Für vertrauenswürdige Aufgaben und erste Prototypen ist der Einrichtungsaufwand gering.

Der Nachteil: Die Befehle haben unter Umständen Zugriff auf Ressourcen, auf die die Agentenlaufzeit selbst angewiesen ist. Laufen beide ohne weitere Einschränkungen unter demselben Konto, könnte ein Befehl Dateien der Laufzeit verändern oder Zugangsdaten lesen, auf die er keinen Zugriff haben sollte. Auch ein zu hoher Ressourcenverbrauch kann die Laufzeit zum Stillstand bringen.

Ob sich die direkte Ausführung eignet, hängt davon ab, wie sehr du der Aufgabe vertraust, welche Berechtigungen das Konto hat und wofür der Rechner sonst noch genutzt wird. Für interaktive Arbeit auf dem eigenen Entwicklungsrechner sind andere Einschränkungen angebracht als für einen Dienst mit vielen Nutzern.

### Jeden Agenten zusammen mit seinen Befehlen in einer Sandbox ausführen

Eine zweite Möglichkeit ist, für jeden Run eine Sandbox vorzubereiten. Darin laufen sowohl die Agentenlaufzeit als auch die von ihr gestarteten Befehle.

Damit lässt sich die Aufgabe als eigenständige Einheit bereitstellen. Programme, Abhängigkeiten und Dateien liegen in einer Umgebung. Zum Starten eines Befehls ist kein Netzwerkaufruf nötig. Bei entsprechender Isolation bleiben die Änderungen einer Instanz auf diese Instanz beschränkt. Nach Abschluss der Aufgabe lässt sich die gesamte Umgebung entfernen.

Die äußere Sandbox trennt die Instanz in erster Linie von externen Systemen. Teilen sich Befehle innerhalb der Sandbox Berechtigungen und Ressourcen mit der Agentenlaufzeit, können sie weiterhin deren Dateien verändern, auf ihre Zugangsdaten zugreifen oder ihren Arbeitsspeicher aufbrauchen. Um die Laufzeit zu schützen, müssen Berechtigungen und Ressourcen auch innerhalb der Sandbox getrennt werden.

Auch die Lebenszyklen sind eng gekoppelt. Wer die Sandbox stoppt oder neu aufsetzt, stoppt damit auch den Agenten. Damit Arbeitsdateien erhalten bleiben oder der Agent seine Arbeit später fortsetzen kann, muss die Anwendung für Speicherung und Wiederherstellung sorgen. Zudem müssen die Abhängigkeiten der Agentenlaufzeit in jeder Instanz verfügbar sein und gepflegt werden.

Für unabhängige, kurzlebige Aufgaben, die sich als Ganzes bereitstellen und entfernen lassen, ist das oft eine einfache Lösung. Manche Anwendungen müssen auch die Agentenlaufzeit selbst isolieren, etwa wenn sie Erweiterungscode von Nutzern lädt.

### Die Agentenlaufzeit von der Ausführungsumgebung trennen

Bei der dritten Variante greift die Laufzeit über eine Schnittstelle auf eine separate Ausführungsumgebung zu. Beide können voneinander isoliert auf demselben Rechner oder auf verschiedenen Rechnern laufen.

So lassen sich beide Seiten unabhängig voneinander verwalten. Ein Analyseskript läuft in einer eingeschränkten Umgebung. Die Agentenlaufzeit behält die nötigen Rechte, um Modelle aufzurufen, den Aufgabenstand festzuhalten und Nutzereingaben zu verarbeiten. Die Ausführungsumgebung erhält nur den Zugriff, den die Aufgabe erfordert.

Auch Dateien und Umgebungen können über einen einzelnen Run hinaus erhalten bleiben. Nach einem Neustart kann sich die Laufzeit wieder mit einem noch vorhandenen Ziel verbinden. Ist die aktuelle Aufgabe abgeschlossen, kann das Arbeitsverzeichnis für spätere Aufgaben verfügbar bleiben.

Agenten und Umgebungen müssen einander nicht eins zu eins zugeordnet sein. Ein Agent kann mehrere Umgebungen nutzen, etwa Code in einer Cloud-Sandbox ausführen und gleichzeitig freigegebene Unterlagen vom Rechner eines Nutzers lesen. Umgekehrt können mehrere berechtigte Agenten gleichzeitig dieselbe Umgebung nutzen und sich Projektdateien, Abhängigkeiten und Dienste teilen. So kann ein Agent Testprotokolle analysieren, während ein anderer den zugehörigen Code untersucht. Dafür braucht nicht jeder eine vollständige Kopie der Umgebung. Gleichzeitige Änderungen müssen die Agenten trotzdem koordinieren, damit sie sich nicht gegenseitig Dateien überschreiben.

Das erhöht den Entwicklungsaufwand. Beide Seiten müssen Verbindungen aufbauen, sich authentifizieren, Dateien übertragen und mit Verbindungsabbrüchen umgehen können.

Besonders wichtig: **Bleibt ein Ergebnis aus, heißt das nicht, dass der Befehl nie ausgeführt wurde.** Ein Befehl kann eine Datei bereits geändert haben, bevor beim Übertragen des Ergebnisses die Verbindung abbricht. Nach dem Wiederverbinden muss die Anwendung anhand der Ausführungsprotokolle oder des tatsächlichen Zustands entscheiden, wie es weitergeht. Sie kann nicht einfach jeden unterbrochenen Aufruf wiederholen.

Die Trennung allein garantiert weder Sicherheit noch Wiederherstellbarkeit. Die Umgebung braucht passende Zugriffsbeschränkungen und der Zustand des Agenten muss gespeichert werden. Ob Prozesse einen Verbindungsabbruch überstehen und sich ihre Ausgaben erneut lesen lassen, hängt ebenfalls von der Implementierung der Umgebung ab.

Die Vor- und Nachteile im Überblick:

| Variante                               | Größter Vorteil                                                                         | Größter Nachteil                                                                                          |
| -------------------------------------- | --------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Direkte Ausführung auf dem Host        | Einfacher Zugriff auf vorhandene Dateien und Software                                   | Befehle können den Host und andere Aufgaben beeinträchtigen                                               |
| Agent und Befehle in derselben Sandbox | Die komplette Umgebung einer Aufgabe lässt sich als Einheit bereitstellen und entfernen | Innerhalb der Sandbox sind weiterhin gegenseitige Störungen möglich. Die Lebenszyklen sind eng gekoppelt. |
| Getrennte Laufzeit und Umgebung        | Berechtigungen, Ressourcen und Lebenszyklen lassen sich unabhängig voneinander steuern  | Mehr Aufwand für Kommunikation, Authentifizierung und Fehlerbehandlung                                    |

Wie gut die Isolation greift, hängt neben der Verteilung der Komponenten auch von der Konfiguration der Umgebung ab. Für die Wahl der passenden Variante zählt, wie vertrauenswürdig die Aufgabe ist, wo die Daten liegen, was erhalten bleiben muss und wie viel Aufwand im Betrieb vertretbar ist.

## Wie a13n mit Ausführungsumgebungen umgeht

In a13n sind [Ausführungsumgebungen](/docs/environments/) eigenständige Ressourcen, die sich unabhängig auswählen und verwalten lassen. Eine Anwendung kann direkt eine lokale Umgebung nutzen oder sich mit einem Container, einer Cloud-Sandbox oder einem vorhandenen Gerät im Netzwerk verbinden, etwa dem Rechner eines Nutzers. Befehle können also auch lokal laufen, und es braucht nicht für jeden Run eine neue Sandbox.

Wir unterscheiden zwischen der Verwaltung einer Umgebung und ihrer Nutzung. Ein Ziel anzulegen, zu starten, zu stoppen, seine Laufzeit zu verlängern und es zu löschen, gehört zur Ressourcenverwaltung. Dateien auf dem ausgewählten Ziel zu lesen und zu schreiben oder dort Befehle auszuführen, gehört zu den Ausführungsfunktionen.

Diese Trennung macht die Lebenszyklen deutlich. Beim Schließen einer Ausführungsverbindung werden die Verbindung und die ihr zugeordneten Ausführungsressourcen freigegeben. Das Ziel selbst bleibt bestehen.

![Run A trennt die Verbindung. Die aufbewahrte Umgebung und ihre Dateien bleiben verfügbar. Ein späterer Run B verbindet sich erneut und nutzt beides weiter.](environment-lifecycle.svg "Abbildung 3. Bei entsprechender Konfiguration bleibt die Umgebung über einen einzelnen Run hinaus bestehen. Für das Weiterlaufen von Prozessen und die Wiederherstellung des Agentenzustands sind eigene Vorkehrungen nötig.")

Eine Umgebung muss nicht dauerhaft einer Agenteninstanz gehören. Eine Aufgabe kann eine eigene Umgebung nutzen, ein späterer Run kann auf eine bestehende zurückgreifen und berechtigte Agenten können sich für die Zusammenarbeit eine Umgebung teilen.

Zurück zum CSV-Beispiel: Eine lokale Anwendung kann die vom Nutzer ausgewählte Datei lesen. Ein gemeinsam genutzter Dienst kann sie in einer eingeschränkten Sandbox ablegen. Müssen die Daten auf dem Gerät des Nutzers bleiben, kann sich die Anwendung mit dem Gerät verbinden und die Arbeit dort ausführen. Dann muss sie auch kontrollieren, welche Daten zurückfließen: Ein entfernter Agent kann Dateiinhalte anfordern, und mit den Tool-Ergebnissen können diese Inhalte oder Analyseergebnisse in die Cloud gelangen. Die Rückgabe von Daten einzuschränken ist eine eigene Anforderung.

Im nächsten Beitrag [Wie Agenten Ausführungsumgebungen nutzen](/blog/de/how-agents-use-execution-environments/) erfährst du, wie Harness ein Ziel auswählt, seine Tools aufruft und Ergebnisse erhält.
