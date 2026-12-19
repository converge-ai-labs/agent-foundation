---
title: So funktionieren Unterhaltungen in Service
description: Erfahre, wie Workspaces, unveränderliche Agentenrevisionen, Sitzungen, Threads, Runs und Ausführungsversuche von Workern in Service zusammenspielen und eine ausfallsichere Ausführung ermöglichen.
---

Verfolge eine Unterhaltung in **Service**: Gib einem Agenten Projektnotizen, lies seine Antwort und stelle später eine Rückfrage. Dazu brauchst du über **Console** oder ein SDK Zugriff auf eine Service-Instanz. Wenn du die Ausführung in Python einbetten oder die interaktive Arbeitsumgebung nutzen möchtest, findest du unter [Den passenden Einstieg finden](../overview/choose-your-path.md) einen Überblick.

## Einen Agenten auswählen

Wähle den **Workspace** deines Teams und dann einen Agenten aus, den du ausführen darfst. Im Workspace sind Agenten, Ressourcen und Unterhaltungen gebündelt. Ein Administrator weist dir Rollen in der Organisation und im Workspace zu. Diese Rollen bestimmen deine Zugriffsrechte.

Die Konfiguration des **Agenten** legt fest, wie das Modell arbeitet und welche Tools es einsetzen kann. Ein Agent für Projektberichte könnte etwa diese Anweisung erhalten: „Fasse die bereitgestellten Notizen zusammen und nenne zwei nächste Schritte.“ Je nach Aufgabe kannst du weitere Ressourcen hinzufügen:

| Bestandteil             | Aufgabe                                                                                                        |
| ----------------------- | -------------------------------------------------------------------------------------------------------------- |
| **Modell**              | Verarbeitet Anfragen und erzeugt Antworten oder Tool-Aufrufe                                                   |
| **Tool**                | Sucht eine Aufgabe, liest eine Datei oder führt eine andere konfigurierte Aktion aus                           |
| **Verbindung**          | Ermöglicht den Zugriff auf externe Tools über MCP oder ein App-Konto                                           |
| **Ausführungsumgebung** | Stellt Dateien und die Befehlsausführung für Tools bereit                                                      |
| **Agent-Speicher**      | Hält Projektentscheidungen fest, die der Agent über mehrere Unterhaltungen hinweg lesen und aktualisieren kann |

Für eine Zusammenfassung deiner Notizen genügen ein Modell und entsprechende Anweisungen. Wenn der Agent den Fortschritt aus einem Projektsystem abrufen soll, konfiguriere ein [Tool oder eine Verbindung](tools.md) mit Lesezugriff auf dieses System.

## Eine Unterhaltung starten

1. Öffne in Console **Sessions → New session** und wähle den Agenten aus.
2. Sende: „Fasse diese Notizen zusammen und nenne zwei nächste Schritte: Entwurf fertig, Review steht aus, Release für Freitag geplant.“
3. Lies die Antwort, während sie eintrifft. Console zeigt die Aktivität konfigurierter Tools neben der Antwort an.
4. Frag nach: „Formuliere den ersten Schritt konkreter.“

Eine Anwendung führt denselben Dialog über ein [Service-SDK](connect-application.md). Solange der Agent arbeitet, kannst du ihm weitere Hinweise geben oder den Run stoppen. Hinweise, die sich im laufenden Run berücksichtigen lassen, fließen in die nächste Modellanfrage ein. Andere Nachrichten bleiben in der Warteschlange.

## Eine Frage beantworten oder einen Tool-Aufruf freigeben

Wenn der Agent auf deine Eingabe wartet, bearbeite alle Karten mit Fragen oder Tool-Freigaben. Wähle für jeden Tool-Aufruf **Approve once** oder **Deny**. Wenn alle offenen Punkte bearbeitet sind, wähle **Submit responses**. Sobald Service das vollständige Antwortpaket annimmt, setzt der Agent die Arbeit fort. Anwendungen [sammeln und übermitteln dasselbe vollständige Antwortpaket](agents-and-runs.md#waits-approvals-and-questions).

## Später weitermachen

Kehre zu **Sessions** zurück, wähle **Continue thread** und stelle eine weitere Frage. Service speichert den Gesprächsverlauf. Der Run läuft weiter, wenn deine Verbindung abbricht. Eine Anwendung sendet weitere Nachrichten an die Thread-Referenz, die Service zurückgegeben hat.

Was du aufbewahren möchtest, bestimmt den passenden Speicherort:

| Informationen                      | Zweck                                                                  |
| ---------------------------------- | ---------------------------------------------------------------------- |
| Thread-Verlauf                     | Diesen Thread fortsetzen                                               |
| Agent-Speicher                     | Informationen über mehrere Unterhaltungen hinweg speichern und abrufen |
| Dateien in der Ausführungsumgebung | Dokumente und andere Arbeitsdateien für Tools ablegen                  |

Binde den [Agent-Speicher](memory.md) an den Thread oder in den Standardeinstellungen des Agenten ein, um Entscheidungen über mehrere Unterhaltungen hinweg verfügbar zu machen. Über [Speicher und Lebenszyklus der Ausführungsumgebung](environments.md) legst du fest, wie lange die Arbeitsdateien verfügbar bleiben.

## Wie Service Eingaben ausführt

Die Unterhaltung findet in einem **Thread** mit eigenem Verlauf und Posteingang statt. Zusammengehörige Threads bilden eine **Sitzung**. Service verarbeitet Eingaben in einem **Run** mit dem Modell und den Tools des Agenten. Jede Ausführung des Runs ist ein **Versuch**. Bei der Wiederherstellung startet ein neuer Versuch.

```mermaid
flowchart TB
    Session["Sitzung"] --> Main["Gesprächs-Thread"]
    Session --> Child["Thread für delegierte Aufgaben"]
    Main --> Runs["Runs: Eingaben verarbeiten"]
    Runs --> Attempts["Versuche: Run ausführen oder wiederherstellen"]

    class Session,Main,Child store
    class Runs,Attempts a13n
```

Wähle **Inspect execution**, um die Debug-Ansicht in Console zu öffnen. Dort siehst du, welche Hinweise in einen laufenden Run eingeflossen sind und welche Antwortpakete einen Folge-Run ausgelöst haben.

Änderungen an der Agentenkonfiguration erzeugen unveränderliche **Revisionen**, die unter **Versions** aufgelistet sind. Für neue Nachrichten gilt die Standardrevision, sofern keine andere angegeben wurde. Laufende Runs und Runs, die nach einer Freigabe fortgesetzt werden, behalten ihre ursprüngliche Revision.

Lies als Nächstes die [Anleitung zur Console](use-platform.md) oder die [Anleitung zur Anwendungsintegration](connect-application.md). Wie du Revisionen auswählst und Ausführungen untersuchst, erfährst du unter [Agenten, Threads und Runs](agents-and-runs.md).
