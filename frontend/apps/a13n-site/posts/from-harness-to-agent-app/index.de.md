---
title: Vom Agent-Harness zur Plattform für verwaltete KI-Agenten
description: Welche Aufgaben übernimmt eine Plattform vom Agent-Harness, wenn deine App ausfallsichere Ausführung, gezielte Zugriffsrechte und Traces braucht?
date: '2026-11-06'
authors: [a13n team]
---

Vielleicht willst du einen KI-Agenten in ein bestehendes Produkt einbauen oder einem internen Team ermöglichen, Aufgaben an einen Agenten zu delegieren. In beiden Fällen ist ein Agent-Harness wie [a13n Harness](/docs/a13n-harness/) ein guter Ausgangspunkt. Er steuert die Schleife aus Modell- und Tool-Aufrufen. So kannst du dich auf die Anweisungen, Tools und Skills konzentrieren, die dein Agent braucht.

Ein Harness kann auch Checkpoints, Freigaben durch Menschen, MCP-Verbindungen und Tracing unterstützen. Je nach Anwendung ist damit schon ein Großteil des Codes für die Ausführung vorhanden.

Rund um die Ausführung hat die Anwendung eigene Aufgaben. Nimmt sie einen Auftrag an, muss sie seinen Fortschritt verfolgen. Nutzt ein Agent eine Verbindung, muss er mit den richtigen Berechtigungen handeln. Meldet jemand ein fehlerhaftes Ergebnis, muss das Team herausfinden können, was passiert ist. All das betrifft neben dem Harness auch die Datenspeicherung, das Deployment, die Identitätsverwaltung und das Frontend. Diese Teile zusammenzuführen und dauerhaft am Laufen zu halten, bleibt beim Bau einer Agenten-App mit einem Harness allein oft dir überlassen.

## Angenommene Aufträge brauchen einen Lebenszyklus

Manche Agentenfunktionen passen problemlos in eine gewöhnliche Anfrage: Der Aufrufer wartet, bekommt ein Ergebnis und macht weiter. Bei längeren Aufträgen sieht das anders aus. Die App nimmt vielleicht eine Aufgabe an, die mehrere Minuten dauert, zwischendurch eine Freigabe erfordert oder ein Ergebnis liefert, das jemand erst später abruft. Damit hat die Aufgabe eine eigene Lebensdauer.

Daraus ergeben sich für die Anwendung konkrete Anforderungen:

- **Annahme:** Sobald die App einen Auftrag bestätigt, ist die Eingabe gespeichert. Selbst wenn der Prozess endet, der den Auftrag angenommen hat, kann ein anderer ihn übernehmen.
- **Fortschritt:** Die App kann unterscheiden, ob ein Auftrag in der Warteschlange steht, läuft, auf eine Eingabe wartet oder abgeschlossen ist.
- **Interaktion:** Freigaben, Abbruchsignale und Folgeanfragen erreichen jeweils die richtige Ausführung.
- **Ergebnisse:** Abgeschlossene Aufträge und ihre Ausgaben bleiben nach Ende der Ausführung abrufbar.

Für all das kann ein Harness Ereignisse und Callbacks anbieten. Das Backend muss daraus einen dauerhaft gespeicherten Zustand und Schnittstellen machen, auf die sich der Rest der App verlassen kann. Aus einem Callback, der eine Freigabe anfordert, muss beispielsweise eine offene Anfrage werden, die eine berechtigte Person später beantworten kann.

Eine Ausführung, meist **Run** genannt, muss über ihren gesamten Lebenszyklus hinweg eindeutig identifizierbar bleiben. Eine Unterhaltung kann mehrere Runs umfassen, und in einem Run können mehrere Aktionen ausstehen. Diese Unterscheidungen zählen, wenn Eingaben asynchron eintreffen. Auch doppelt eingereichte Aufträge muss die App erkennen: Geht eine Antwort verloren, sollte ein erneuter Versuch mit demselben Idempotenzschlüssel den bestehenden Run zurückgeben, statt die Aufgabe noch einmal zu starten.

Damit steht auch fest, wie das Frontend arbeitet. Es kann Live-Ereignisse abonnieren und den gespeicherten Verlauf laden, während das Backend unabhängig davon weiterarbeitet. Die Oberfläche muss den Bearbeitungsstand nicht mehr daraus ableiten, ob eine Verbindung noch offen ist.

## Zuverlässige Ausführung braucht mehr als Checkpoints

Hat die App einen Auftrag angenommen, darf er bei einem routinemäßigen Deployment nicht unbemerkt verloren gehen. Das gilt schon bei einem einzigen Worker. Prozesse starten neu, Hosts fallen aus und Tools brauchen länger als erwartet. Das Backend muss festhalten, welche Arbeiten noch offen sind, und entscheiden können, was sich gefahrlos fortsetzen lässt.

### Auf einem anderen Worker weiterarbeiten

Ein Checkpoint hält fest, wie weit der Agent in seiner Schleife gekommen ist. Um die Arbeit wieder aufzunehmen, braucht es außerdem einen dauerhaften Speicher für den Checkpoint, einen Prozess, der unterbrochene Runs findet, und Zugriff auf die Ressourcen, die diese Runs genutzt haben.

Bei einem verteilten Deployment kommt eine weitere Anforderung hinzu: Nur der aktuell zuständige Worker darf Fortschritte für einen Run dauerhaft speichern. Ein vermeintlich ausgefallener Worker hat womöglich nur die Verbindung verloren. Übernimmt ein Ersatz und meldet sich der alte Worker später zurück, versuchen unter Umständen beide, denselben Run fortzuführen. Die Speicher- und Koordinationsschicht muss dann Aktualisierungen des alten Workers ablehnen.

Das lässt sich leichter abbilden, wenn man zwischen einem Run und seinen Ausführungsversuchen unterscheidet. Die Anwendung verfolgt einen einzigen Run. Das Backend hält fest, welche Worker ihn auszuführen versucht haben und wie weit jeder gekommen ist.

![Der Run bleibt eindeutig erkennbar, auch wenn nach einer Unterbrechung ein anderer Worker übernimmt](execution.svg "Abbildung 1. Ein Ersatz-Worker setzt denselben Run am gespeicherten Stand fort. Nach dem Zuständigkeitswechsel dürfen frühere Worker keine Änderungen mehr speichern.")

### Nach einer Unterbrechung externe Auswirkungen klären

**An einem Checkpoint lässt sich nicht immer ablesen, ob ein Tool-Aufruf Wirkung hatte.** Das externe System hat den Schreibvorgang womöglich angenommen, kurz bevor dem Worker die Antwort verloren ging. Ein erneuter Aufruf könnte die Aktion ein zweites Mal auslösen.

Wie es weitergeht, hängt davon ab, welche Garantien das Tool bietet. Mit einem Idempotenzschlüssel kann ein erneuter Versuch sicher sein. Über eine externe Vorgangs-ID kann das Backend unter Umständen das Ergebnis abfragen. Bei manchen Vorgängen gibt es beides nicht. Dann muss der Run für eine Prüfung anhalten. Auch ein Neustart der gesamten Agentenschleife beseitigt die Ungewissheit nicht.

Selbst wenn ein verwalteter Dienst die Ausführung übernimmt, bleibt dafür die Tool-Integration zuständig. Der Dienst kann den offenen Vorgang speichern und Regeln für Wiederholungsversuche anwenden. Aus einer ausbleibenden Antwort kann er aber nicht auf den Zustand eines externen Systems schließen.

### Ressourcen für die Ausführung verfügbar halten

Ein Run braucht mehr als den Gesprächsverlauf. Dateien können in einer Sandbox liegen, während ein separater Anbieter den Browserzustand verwaltet. Bleibt der Checkpoint erhalten, aber das darin referenzierte Arbeitsverzeichnis oder die Browsersitzung ist weg, scheitert die Wiederaufnahme. Wie lange Ressourcen erhalten bleiben, wie sie wiederhergestellt und wann sie aufgeräumt werden, muss zum Lebenszyklus des Runs passen.

Diese Ressourcen begrenzen auch den Durchsatz. Ein Worker braucht neben freier CPU-Kapazität unter Umständen eine Sandbox und ein Restkontingent beim Modellanbieter. Teilen sich mehrere Nutzer ein Deployment, muss der Scheduler diese Grenzen berücksichtigen und verhindern, dass wenige aufwendige Aufgaben die gesamte Kapazität belegen. Mehr Kapazität auf der HTTP-Ebene löst dieses Problem nicht.

## Agenten und ihre Abhängigkeiten verwalten

Der Agent, den eine Anwendung aufruft, verändert sich auch nach dem Start. Das Team überarbeitet Anweisungen, aktualisiert Skills, fügt Verbindungen hinzu oder legt sie still. Während das Team diese Änderungen testet und veröffentlicht, muss die App den Agenten weiter aufrufen können.

### Konfigurationen brauchen eine Versionshistorie

Agenten im Code zu definieren kann gut funktionieren. Entscheidend ist, dass du nachvollziehen kannst, welche Konfiguration ein Run verwendet hat, und steuern kannst, wann eine neue wirksam wird. Die ausgewählten Anweisungen, Skill-Versionen und relevanten Modelleinstellungen gehören ins Ausführungsprotokoll. Die heutige Konfiguration kann sich von der unterscheiden, mit der das gestrige Ergebnis entstanden ist.

Bei gemeinsam genutzten Ressourcen haben Änderungen weitreichendere Folgen. Nutzen mehrere Agenten denselben Skill, hängt jeder von ihnen davon ab. Vor einem Update musst du wissen, welche Agenten die Änderung übernehmen. Auch eine MCP-Verbindung erfordert Pflege: Tool-Definitionen ändern sich, Zugangsdaten laufen ab und Server sind zeitweise nicht erreichbar. Die Tools in den Harness zu laden reicht für die Ausführung. Die Verbindung und alle Systeme, die sie nutzen, brauchen laufende Betreuung.

In einer Verwaltungsoberfläche kann das Team diese Abhängigkeiten prüfen, einen Agenten testen und Änderungen veröffentlichen. Damit die Tests etwas darüber aussagen, was die Anwendung später ausführt, muss die Oberfläche dieselbe Konfiguration verwenden wie die API.

### Berechtigungen müssen bei jedem Tool-Aufruf greifen

Ein gemeinsam genutzter Agent kann für Nutzer mit unterschiedlichen Berechtigungen handeln. Das Backend muss entscheiden, wessen Zugangsdaten es verwendet, und die zugehörigen Zugriffsgrenzen bei Tool-Aufrufen, Dateizugriffen und der Zuweisung von Umgebungen durchsetzen. Die Authentifizierung der ersten HTTP-Anfrage überträgt diese Einschränkungen nicht automatisch auf jedes Tool, das der Agent aufruft.

Berechtigungen ändern sich außerdem unabhängig von der Agentenversion. Ein Run kann seine ursprünglichen Anweisungen behalten und zugleich die Berechtigung für eine Verbindung verlieren. Legt man zu Beginn alle Einstellungen fest, bleibt womöglich ein Zugriff bestehen, den ein Administrator entziehen wollte. Lädt man bei jedem Schritt alle Einstellungen neu, können sich die Anweisungen mitten in der Aufgabe ändern. Für Konfiguration und Autorisierung braucht es deshalb getrennte Regeln.

![Der Run behält die gewählte Konfiguration, während bei Tool-Aufrufen die aktuellen Berechtigungen geprüft werden](configuration.svg "Abbildung 2. Ein Run kann seine ursprünglichen Anweisungen behalten, während für spätere Tool-Aufrufe die aktuellen Berechtigungen gelten.")

Auch bei wiederverwendbaren Umgebungen kommt es darauf an, wem die Ressourcen gehören. Eine Sandbox oder Browsersitzung kann Daten aus früheren Aufträgen enthalten. Vor der Wiederverwendung muss das Backend wissen, wem diese Daten gehören und ob der nächste Run darauf zugreifen darf.

## Verhalten nachvollziehen und Ergebnisse messen

Die Infrastruktur kann einen Run als abgeschlossen melden, obwohl das Ergebnis falsch ist. Vielleicht hat der Agent unvollständige Daten erhalten, eine Tool-Antwort missverstanden oder dieselbe erfolglose Abfolge von Aktionen mehrmals durchlaufen. Die abschließende Antwort und ein HTTP-Statuscode verraten wenig über die Ursachen solcher Fehler.

### Traces müssen sich auswerten lassen

Ein **Ausführungstrace** zeichnet auf, welche Modellanfragen, Tool-Aufrufe und Sub-Agenten an einem Run beteiligt waren. Für die Analyse sind folgende Informationen hilfreich:

- Konfiguration und Eingaben des Runs,
- Argumente und Ergebnisse der Tool-Aufrufe sowie die anschließenden Aktionen des Modells,
- Fehler, Wiederholungsversuche und einzelne Ausführungsversuche,
- Ausführungszeit, Zeit in der Warteschlange und Wartezeit auf eine Person,
- Token-Verbrauch und zuordenbare Kosten.

Ein Harness kann Spans ausgeben, ohne den gesamten Ablauf der Fehlersuche abzudecken. Die Spans müssen noch gespeichert und mit den Run- und Nutzerdaten der Anwendung verknüpft werden. Wer einer Fehlermeldung nachgeht, sollte den betreffenden Run öffnen und die einzelnen Schritte in einer übersichtlichen Oberfläche nachvollziehen können. Denselben Prompt noch einmal auszuführen ist kein verlässlicher Ersatz: Die Daten, die Konfiguration oder die Entscheidungen des Modells können sich inzwischen geändert haben.

![Ein schematischer Trace ordnet Modellanfragen, einen Tool-Aufruf und einen Sub-Agenten demselben Run zu](trace.svg "Abbildung 3. Die einzelnen Vorgänge gehören zu einem Run, dessen Ablauf sich untersuchen lässt. Die Breite der Spans dient der Veranschaulichung und gibt keine gemessenen Zeiten wieder.")

Auch beim Speichern von Traces gelten die Zugriffs- und Aufbewahrungsregeln der Anwendung. Tool-Ausgaben können dieselben vertraulichen Informationen enthalten, die die App an anderer Stelle verarbeitet.

### Daten aus dem laufenden Betrieb zeigen, wo sich Verbesserungen lohnen

Sobald sich Nutzung und Kosten einzelnen Runs zuordnen lassen, kann das Team Agentenversionen vergleichen, teure Aufgaben untersuchen und wiederkehrende Tool-Fehler finden. Zusammengefasste Statistiken zeigen Muster, Traces erklären die Einzelfälle dahinter.

Die Ausführungsdaten gewinnen an Aussagekraft, wenn die App auch Rückmeldungen zum Ergebnis erfasst. Ob ein Run abgeschlossen wurde, ob jemand das Ergebnis akzeptiert hat oder ob es nachgebessert werden musste, sind drei verschiedene Beobachtungen. Hält das Team diese Unterschiede fest, kann es darauf aufbauend Änderungen an Anweisungen, Skills oder Tools bewerten.

Auch Agenten können diese Daten auswerten. Ein Agent kann fehlgeschlagene Runs vieler Nutzer untersuchen, Gemeinsamkeiten erkennen und Verbesserungen vorschlagen. Dafür gelten dieselben Zugriffskontrollen wie für jede andere Analyse. Vor der Veröffentlichung kann das Team die Vorschläge an früheren Fehlerfällen und neuen Aufgaben testen. Mit gemeinsamen Ausführungsprotokollen geht das in einem Umfang, der mit den Testdialogen eines einzelnen Entwicklers kaum zu erreichen wäre.

## Was eine Plattform für verwaltete KI-Agenten übernimmt

Vieles davon ist vertraute Backend-Entwicklung. Vielleicht hat dein Team bereits eine Job-Queue, ein Identitätssystem und einen Tracing-Stack. Diese Komponenten weiterzuverwenden ist sinnvoll. Bei der Integration musst du trotzdem jeden angenommenen Auftrag mit seinen Berechtigungen, seiner Konfiguration, seinem Ausführungsstand und seinen Ergebnissen verknüpfen. Diese Zuordnung muss auch dann stimmen, wenn ein Worker ausfällt oder sich eine Ressource ändert.

Eine Plattform für verwaltete KI-Agenten stellt dafür ein Backend bereit. Anwendungen rufen Agenten über eine API auf. Der Dienst kümmert sich je nach Angebot um Ausführung, Persistenz, Wiederherstellung, Ressourcenverwaltung und die Analyse der Abläufe. Der Vorteil liegt darin, dass diese Funktionen zusammen entwickelt und gepflegt werden. So bleibt dem Anwendungsteam mehr Zeit für das Verhalten der Agenten und das Nutzungserlebnis, weil es weniger Aufwand in die Integration der Ausführungsinfrastruktur stecken muss.

Entscheidend ist, welche Grenzen der Dienst setzt. Vielleicht gibt er einen bestimmten Harness vor, schränkt die verfügbaren Umgebungen ein oder verlangt ein Zugriffsmodell, das nicht zur App passt. Für Aktionen mit externen Auswirkungen müssen die Tools weiterhin klare Sicherheitsgarantien bieten. Die Geschäftsregeln und die Kriterien für ein brauchbares Ergebnis bleiben Sache der Anwendung. Deckt das vorhandene Backend einer kleinen App diese Aufgaben bereits ab, bringt ein weiterer Dienst womöglich wenig.

Bei a13n stellt Service das Agenten-Backend bereit und läuft auf deiner Infrastruktur. In Console kannst du Agenten verwalten und testen, Ausführungstraces untersuchen sowie Nutzung und Kosten einsehen. Anwendungen rufen diese Agenten per API oder SDK auf. Die [Dokumentation zu Service](/docs/a13n-service/) beschreibt diesen Ablauf und die Anforderungen an das Deployment.
