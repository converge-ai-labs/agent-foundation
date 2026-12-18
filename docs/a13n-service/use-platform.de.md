---
title: Einen Agenten in Console ausführen und debuggen
description: Teste Agenten deines Workspace in Console, erstelle Verzweigungen von Threads, prüfe offene Tool-Freigaben und analysiere Ausführungstraces und Tokenkosten.
---

Wenn dein Team Service bereits betreibt, brauchst du die URL von Console, ein Konto und die Berechtigung, einen Agenten auszuführen. In dieser Anleitung sendest du eine Anfrage, stellst im selben Thread eine Rückfrage und erfährst, wie du die Ausführung prüfst oder das Gespräch verzweigst. Wenn du Service selbst bereitstellen möchtest, beginne mit dem [Schnellstart](get-started.md). Console ist die Anwendung für Service. Harness UI ist eine separate Arbeitsumgebung.

## Anmelden

1. Öffne die URL von Console, die du von deiner Administration erhalten hast.
2. Melde dich an oder nimm eine Einladung an und erstelle dein Konto.
3. Wähle den Workspace deines Teams aus.

Mit der Rolle **runner** kannst du Agenten ausführen, mit **builder** zusätzlich Ressourcen erstellen. Im ausgewählten Workspace gelten die Berechtigungen, die dir auf Organisations- und Workspace-Ebene erteilt wurden. Wende dich für weitere Berechtigungen an deine Administration. Details findest du unter [Rollen](identity.md#roles).

Fehlt dein Workspace oder Agent, teile deiner Administration die E-Mail-Adresse für deine Anmeldung, den Namen des Workspace und den gewünschten Agenten mit. Bitte sie, deine Berechtigungen für den Workspace zu prüfen.

Um die Anzeigesprache zu ändern, öffne dein Benutzermenü und wähle **Language → Display language**. Mit **System** übernimmt Console eine unterstützte Browsersprache und verwendet andernfalls Englisch. Deine Auswahl wird in diesem Browser gespeichert.

## Einen Agenten ausprobieren

1. Öffne **Sessions → New session** und wähle dann **Choose an agent**.
2. Sende eine Anfrage, die zum Einsatzzweck des Agenten passt. Bei einem Allzweckagenten kannst du dieses Beispiel ausprobieren: `Turn these notes into two next steps: draft ready; review pending; release planned for Friday.`
3. Lies die Antwort, während sie eintrifft. Daneben können Tool-Aufrufe und Überlegungen des Modells erscheinen.
4. Frage nach: `Make the first step more specific.` Der bisherige Gesprächsverlauf bleibt im selben Thread erhalten.

Während der Agent arbeitet, kannst du ihm Hinweise für den laufenden Run senden. Über **Run options** neben der Schaltfläche für Anhänge kannst du schon den nächsten Run vorbereiten. Sende nach Abschluss des aktuellen Runs eine weitere Nachricht, um diese Einstellungen zu verwenden.

Um später zum Gespräch zurückzukehren, öffne **Sessions** und wähle **Continue thread**. Wenn für eine Sitzung mehrere Hauptthreads infrage kommen, wähle einen davon aus. Über die Suche nach der Thread-ID öffnest du direkt den gewünschten Thread. In Chat setzt du das Gespräch fort, in Debug prüfst du die Ausführung.

### Mit einem Agenten sprechen

Wähle unter **Sessions** einen Agenten, dessen primäres Modell ein Echtzeitmodell ist, oder wähle in den Run-Optionen ein Echtzeitmodell aus. Wähle **Start voice chat** und erlaube den Zugriff auf dein Mikrofon. Während des Anrufs kannst du sprechen, tippen, bei unterstützten Modellen Bilder anhängen oder auf Anfragen zur Tool-Freigabe reagieren. Mit **End call** speicherst du das Gespräch und kehrst zum Thread zurück. Wenn du danach mit einem normalen Text-Run fortfahren möchtest, wähle ein Modell ohne Echtzeitfunktion. Hinweise zur Integration in Anwendungen findest du unter [Realtime API (Alpha)](realtime.md).

## Eine Unterhaltung verzweigen

Erstelle eine Verzweigung, um eine andere Richtung auszuprobieren und das ursprüngliche Gespräch beizubehalten:

1. Wähle unter einer Antwort **Create branch from here** oder in Debug neben einem Run **Create branch**.
2. Gib die erste Nachricht für die Verzweigung ein, zum Beispiel `Explore a plan that postpones the release by one week.`
3. Prüfe die ausgewählte Ausführungsumgebung und wähle **Create branch and send**.

Die Verzweigung bleibt in derselben Sitzung und übernimmt die Agentenversion und die Optionen des ausgewählten Runs. In der Kopfzeile kannst du zwischen Threads wechseln. Der Link zum Ursprung führt dich genau zu dem Run zurück, dessen Verlauf die Verzweigung übernommen hat.

Du brauchst die Berechtigung zum Ausführen von Runs. Der ausgewählte Run darf gerade nicht ausgeführt werden. Einen wartenden Run kannst du verzweigen: In der Verzweigung werden offene Freigabeanfragen abgelehnt und unbeantwortete Aufrufe als fehlgeschlagen markiert. Das Original wartet weiter. Bei einem fehlgeschlagenen oder abgebrochenen Run beginnt die Verzweigung am letzten gespeicherten Checkpoint. Nicht gespeicherte Arbeit kann deshalb fehlen.

Standardmäßig teilen sich beide Threads die Dateiumgebungen und den Agent-Speicher. Um mit einer neuen Dateiumgebung zu beginnen, wähle **Environment options → Use a new environment**. Dabei kommt die Standardumgebung des Agenten zum Einsatz, sofern eine konfiguriert ist. Vorhandene Dateien werden nicht kopiert. Beide Threads nutzen weiterhin denselben Agent-Speicher.

## Einen eigenen Agenten erstellen

Mit der Rolle builder oder admin kannst du deinen Agenten in [Agent Composer](agent-composer.md) beschreiben und die vorgeschlagene Konfiguration prüfen. So richtest du ihn manuell ein:

1. Prüfe, ob unter **Models** ein nutzbares Modell verfügbar ist, oder [füge eines hinzu](get-started.md#add-a-model).
2. Öffne **Agents → Create manually**, gib dem Agenten einen Namen, wähle das Modell und gib als Anweisung `Turn project notes into short, concrete next steps.` ein.
3. Wähle **Create agent** und dann **Try agent**.
4. Sende die Notizen aus dem Abschnitt [Einen Agenten ausprobieren](#try-an-agent), lies die Antwort und passe bei Bedarf die Anweisungen an.

Wähle nach der Bearbeitung **Save changes**. Jede Konfigurationsänderung erzeugt unter **Versions** eine Revision. Neue Aufgaben verwenden standardmäßig die gespeicherte Version. Laufende Aufgaben und Runs, die nach einer Freigabe fortgesetzt werden, behalten ihre ursprüngliche Version. Für Nachrichten mit einer ausdrücklich festgelegten Version gilt weiterhin diese Auswahl. Lies den Abschnitt zur [Auswahl der Revision](agents-and-runs.md#agents), bevor du einen Agenten änderst, den eine Anwendung nutzt.

Um den Agenten aus einer Anwendung heraus zu nutzen, öffne sein Menü **Connect to app**. Verwende die angezeigte Agenten-ID und die Service-URL wie in der [Anleitung zur Anwendungsintegration](connect-application.md) beschrieben.

Für umfangreichere Aufgaben kannst du [Tools](tools.md), [Skills](skills.md) oder [Sub-Agenten](agent-configuration.md#subagents) hinzufügen.

## Die Arbeit steuern

| Situation                                                      | Vorgehen                                                                                                                                                                                                                                                                                         |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Der Agent stellt Fragen oder bittet um Freigabe                | Beantworte jede Frage und wähle für jede Freigabeanfrage **Approve once** oder **Deny**. Bearbeite alle offenen Punkte und wähle **Submit responses**. Sobald Service die gesammelten Antworten angenommen hat, geht die Arbeit weiter. Eine gewöhnliche Nachricht beendet die Wartephase nicht. |
| Du möchtest die laufende Arbeit in eine andere Richtung lenken | Sende während des Runs eine weitere Nachricht oder stoppe den laufenden Run.                                                                                                                                                                                                                     |
| Die Aufgabe erfordert Dateien oder Befehle                     | Wähle unter **Run options** eine Ausführungsumgebung oder lege eine [Umgebungsvorlage](environments.md#templates) als Standard für den Agenten fest.                                                                                                                                             |
| Mehrere Unterhaltungen benötigen dasselbe Wissen               | Wähle in den Standardeinstellungen des Agenten oder in der Sitzung unter **Memory** die gewünschten [Memory Spaces](memory.md#memory-spaces) aus. Nutze für vorhandene Dateispeicher oder datensatzbasierte Speicher [separate Mounts](standalone-memory.md#mount-a-memory-on-a-thread).         |

## Eine Antwort prüfen

Wähle in Sessions **Inspect execution** oder wechsle im Gespräch zu Debug. Je nach Fragestellung findest du die Informationen an unterschiedlichen Stellen:

| Frage                                                   | Wo du die Antwort findest                                                                                                                                                                                                                                                                                                                     |
| ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Warum ist der Run fehlgeschlagen?                       | Öffne die Details des Runs und prüfe den Fehler. Gib bei Bedarf die Run-ID an deine Administration weiter. Siehe [Fehlerbehebung](monitoring.md#troubleshoot-a-request-or-run).                                                                                                                                                               |
| Mit welcher Konfiguration ist diese Antwort entstanden? | Wähle in Chat das Modell oder in Debug **Agent** oder **Configuration**. Die schreibgeschützte Ansicht zeigt die Agentenversion des Runs einschließlich der für diesen Run überschriebenen Einstellungen. Geänderte Abschnitte sind mit **Overridden** gekennzeichnet. Spätere Änderungen am Agenten wirken sich auf diese Ansicht nicht aus. |
| Was hat das Gespräch gekostet?                          | Wähle in der Kopfzeile von Debug die Sitzungskosten aus, um die Aufschlüsselung nach Modellen und Runs zu sehen. Unter **Details** eines Runs findest du dessen Verbrauch, Konfiguration, Ausführungsversuche und Herkunft.                                                                                                                   |
| Wer hat eine Nachricht gesendet?                        | Wähle den Absendernamen, um die E-Mail-Adresse oder Konto-ID anzuzeigen oder zu kopieren. Nachrichten zeigen den ursprünglichen Sendezeitpunkt und das aktuelle Profil des Absenders. Deine Nachrichten tragen die Kennzeichnung **You**, Nachrichten von Dienstkonten die Kennzeichnung **Service account**.                                 |

Die Nutzungsdaten umfassen Eingabe- und Ausgabetokens, zwischengespeicherte Eingabetokens, die Cache-Trefferquote, die Zeit bis zum ersten Token (TTFT), die Ausgabegeschwindigkeit und die Kosten. Zwischengespeicherte Eingabetokens zählen zur Gesamteingabe. Klappe einen Modellaufruf auf, um seine Zeitmessungen zu sehen. Bei jeder Antwort siehst du auch das verwendete Modell und die Anzahl der überschriebenen Einstellungen. Bei Nachrichten in der Warteschlange, Hinweisen während eines Runs und übernommenen Gesprächsverläufen in Verzweigungen bleiben die ursprünglichen Absender erhalten.

Als Nächstes kannst du den Agenten mit [Agent Composer](agent-composer.md) verfeinern oder [deine Anwendung anbinden](connect-application.md). Wie Unterhaltungen aufgebaut sind, erfährst du unter [Grundbegriffe](core-concepts.md).
