---
title: Sessions und gespeicherte Ausgaben betreiben
sidebarTitle: Sessions und Ausgaben
description: Verwalte Envd-Session-Lebenszyklen, Inaktivitäts-Timeouts, Wiederverbindung mit Owner-Epochen, Ausgabekapazität und blockweise Dateiübertragungen.
---

Öffne für jeden Arbeitsbereich eine Session, lies die benötigten Ausgaben und schließe die Session nach getaner Arbeit. Eine Session verwaltet ihre Befehle, Übertragungen, gespeicherten Ausgaben und den Operationsverlauf. Ein Daemon bedient mehrere Sessions. Der Launcher verwaltet seine Lebensdauer.

## Einsatzbereitschaft herstellen

1. Lege das private übergeordnete Laufzeitverzeichnis an und konfiguriere den [Daemon](configuration.md): Device-Identität, Standardarbeitsverzeichnis, Richtlinie für ausführbare Dateien, Limits und Transport.
2. Starte den Daemon und initialisiere eine Verbindung zum Device. Die Initialisierung gibt den Device-Deskriptor zurück, ohne eine Session zu öffnen.
3. Prüfe die verfügbaren Methoden und die Ausführungsgrenze im Deskriptor. Durchsuche bei Bedarf die Verzeichnisse des Devices, um ein Arbeitsverzeichnis auszuwählen.
4. Öffne eine Session mit diesem Arbeitsverzeichnis und den erforderlichen Methoden. Warte auf ihre Bereitschaft, bevor du Arbeit übergibst.
5. Speichere Device-Generation, Session-Identität und Operationsquittungen zusammen. So beziehen sich spätere Lese- und Abgleichvorgänge auf dieselbe Arbeit.

Halte den zugehörigen Ausführungsbereich mit dem Session-Keepalive offen. Das standardmäßige Inaktivitätslimit beträgt eine Stunde; eine maximale Gesamtlaufzeit ist standardmäßig nicht gesetzt. Maßgeblich ist die effektive Lebenszyklusrichtlinie im Session-Deskriptor. Um dieselbe Session erneut anzubinden, musst du sie vor Ablauf der Frist ausdrücklich mit derselben Generation und einer neueren Owner-Epoche übernehmen. Binde nach Wiederherstellung des Transports bestehende Sessions anhand ihrer gespeicherten Deskriptoren ausdrücklich erneut an.

Schließe die Session, sobald ihr Ausführungsbereich endet. Die Bereinigung lässt andere Sessions und Workspace-Dateien unangetastet. Session-Zulassung und geräteweite Quoten begrenzen die Parallelität. Eine fehlgeschlagene Bereinigung belegt Kapazität, bis die Freigabe bestätigt ist.

Das Arbeitsverzeichnis bestimmt den Ausgangspunkt für Pfade. Der Zugriff auf andere Device-Pfade richtet sich nach dem Ausführungskonto und den Sandbox-Freigaben. Nutze für Workloads, die einander nicht vertrauen, getrennte äußere Konten, Container oder Sandboxes. Details stehen unter [Ausführungsgrenzen](isolation.md).

Der [Python-EIP-Client](python-client.md) verwaltet Sessions mit klar begrenztem Geltungsbereich und enthält die Methodentabelle. Konfiguriere Client- und Daemon-Timeouts getrennt.

## Nach der Installation eines Releases neu starten

Betreibe `a13n-envd daemon` unter einem externen Dienstmanager und starte den Daemon nach der Installation darüber neu. Verwende `a13n-envd supervise`, wenn das Deployment keinen zuverlässigen Dienstmanager hat. Der native Supervisor ersetzt einen beendeten Daemon über seine gesamte Lebensdauer höchstens dreimal, mit Wartezeiten von einer, zwei und vier Sekunden. Ein manueller Stopp fährt den Kindprozess herunter und räumt auf, ohne ihn zu ersetzen. Für Stdio bleibt der Aufrufer zuständig.

Sind alle drei Neustarts nach Abstürzen aufgebraucht oder kann ein angenommener Neustart nach dem Herunterfahren des alten Daemons die Identität des neuen Kindprozesses nicht bestätigen, beendet sich der Supervisor mit einem Fehler. Sein lokaler Neustart-Endpunkt ist dann nicht mehr erreichbar. Prüfe das Startprotokoll des Launchers oder Gasts, behebe die Ursache und lass den äußeren Dienst- oder Container-Launcher einen neuen `a13n-envd supervise`-Prozess mit denselben vertrauenswürdigen Argumenten, demselben Installationszustand, denselben Zugangsdaten-Dateien und demselben Workspace starten. Damit beginnt ein neues Neustartbudget. `a13n-envd restart` kann einen beendeten Supervisor nicht wiederbeleben. Prüfe die authentifizierte EIP-Bereitschaft und öffne neue Sessions. Wenn der Provider das Ziel nicht neu starten kann, nutze seinen expliziten Instanzersatz.

Wenn du ein Release atomar am ursprünglichen Pfad der Binärdatei installiert hast, fordere mit demselben Konto einen Neustart auf die gewünschte Version an:

```sh
a13n-envd restart --runtime-dir /run/a13n-envd-state --version 0.12.0
```

Das Laufzeitverzeichnis stammt standardmäßig aus `A13N_ENVD_RUNTIME_DIR`. Der Befehl prüft die installierte Version, bevor er den alten Daemon stoppt. Läuft die ausgewählte Version bereits, ist der Befehl ohne weiteren Neustart erfolgreich; bei verlorener Quittung kannst du ihn deshalb erneut ausführen. Ein expliziter Neustart verbraucht das Budget für Absturzneustarts nicht und setzt es auch nicht zurück. Die Neustartquittung bestätigt, dass der gestartete Kindprozess mit der angeforderten Version kompiliert wurde. Prüfe vor dem Übergeben von Arbeit die authentifizierte EIP-Bereitschaft.

Der Host lädt das Release herunter, prüft die Prüfsumme und installiert es. Beim Neustart beginnt eine neue Daemon-Generation. Alte Sessions, Prozesse und gespeicherte Ausgaben enden. Device-Identität, Zugangsdaten und Workspace-Dateien bleiben erhalten. In einer neuen Session musst du benötigte Befehle neu ausführen und neue Handles verwenden. Beim nativen Daemon-Neustart laufen der äußere Desktop-Launcher und die Anzeige weiter; bei einem externen Manager gilt dessen Dienstgrenze.

Bewahre das Device-Laufzeitverzeichnis auf, falls das Schließen einer Session eine unvollständige Bereinigung privater Verzeichnisse meldet. Beim Neustart verifiziert und entfernt Envd liegen gebliebene Worker-Verzeichnisse anhand der Einträge aus der vorigen Generation. Wurde ein Verzeichnis ersetzt, stoppt die Wiederherstellung und meldet es zur Prüfung.

**Session-Wiederherstellung über HTTP.** Aktualisiere vorinstallierte Envd-Daemons vor dem Host-Rollout auf ein kompatibles Release, das bei fehlenden und abgelaufenen Sessions seine Identität in der Antwort angibt. Warte vor einem Neustart, bis laufende Arbeit abgeschlossen ist. Mit Envd 0.12.0 über HTTP kannst du eine aktive Session weiterhin wieder anbinden und einen erfolgreichen Close bestätigen. Eine spätere Antwort, dass die Session fehlt oder abgelaufen ist, lässt die bisherige Bindung ungeklärt: Sie kann weder einen Ersatz auslösen noch die Stilllegung abschließen. Hat sich die Route geändert und ist die ursprüngliche Session noch aktiv, stelle die Route wieder her und versuche es erneut. Verwende andernfalls das vom Host unterstützte Reset-Verfahren, sofern verfügbar, oder beginne neue Arbeit mit einer neuen Bindung. Ein neu gestarteter Daemon gehört zu einer neuen Generation und kann den Verlust für die alte Generation nicht bestätigen. Vertrauenswürdiges stdio und eine einzelne akzeptierte Reverse-WebSocket-Verbindung können ältere Antworten der ursprünglichen Generation weiterhin verwenden.

## Ausgabekapazität vor dem Daemon-Start planen

Bemiss die Ausgabekapazität für alle gleichzeitigen Befehle und den gespeicherten Verlauf. Für den eigenständigen Daemon gelten standardmäßig:

| Limit                     | Standardwert |
| ------------------------- | ------------ |
| Inline-Vorschau           | 2 MiB        |
| Pro stdout-/stderr-Stream | 256 MiB      |
| Pro Session-Spool         | 1 GiB        |
| Geräteweiter Spool        | 4 GiB        |

Jeder Befehl reserviert vor dem Start Kapazität für stdout und stderr. Bei den Standardwerten belegt ein aktives Paar 512 MiB. Zwei Paare können den 1 GiB großen Session-Spool bereits füllen; zusätzlich gespeicherte Ausgaben verkleinern den verfügbaren Platz weiter. Senke bei Bedarf die Kapazität für gespeicherte Ausgaben, damit weniger Speicher reserviert wird.

Meldet der Start eine Überlastung, prüfe die Ausgabereservierungen und den belegten Spool-Speicher. Gib nicht mehr benötigte Beobachtungen frei, erhöhe die Quote oder senke das Limit pro Stream. Halte `spool >= 2 * per_stream` und `preview <= per_stream` ein. Unter Kapazitätsdruck kann der Daemon dafür geeigneten abgeschlossenen Verlauf freigeben; laufende Arbeit behält ihre Reservierung.

Setze diese Limits in der Konfiguration, die den Daemon startet. Python Local Envd hat eigene Standardwerte für Vorschauen und Dateiinhalte, die der Host über seine [Laufzeitfelder](../environments/configuration-reference.md#localenvdlaunchconfiguration) setzt. Natives Docker hat eigene Ausgabelimits; mit expliziter Envd-Ausführung gelten die Daemon-Limits.

## Vorschau, gespeicherte Bytes und Fertigstellung

Ein Befehlsergebnis kann eine Vorschau und eine Referenz auf gespeicherte Bytes enthalten. So liest du die Ausgabe:

1. Bewahre die Ausgabereferenz sowie die Angaben zu Bereich, Fertigstellung und Kürzung auf.
2. Lies begrenzte Seiten über die Referenz. Setze beim jeweils zurückgegebenen Offset oder Cursor fort. Wiederholte Lesezugriffe lassen den gespeicherten Inhalt bestehen.
3. Prüfe sowohl den Abschluss des ausgebenden Prozesses als auch das Ende der gespeicherten Ausgabe. Ein Befehl kann enden, bevor du alle gespeicherten Bytes gelesen hast. Ein laufender Prozess kann weitere Daten anhängen, nachdem du das aktuelle Ende erreicht hast.
4. Prüfe die Vollständigkeit des Inhalts separat. Am Ende der Ausgabe lassen sich Bytes, die ein Aufbewahrungslimit verworfen hat, nicht zurückholen.
5. Kopiere wichtige Ausgaben in Dateien deiner Anwendung oder dauerhafte Logs. Gib ungenutzte Prozess- und Ausgabebeobachtungen über die zuständigen EIP-Methoden frei.

Die Prozessinspektion meldet den Status, ohne Ausgaben anzuhängen oder das Aufbewahrungsbudget zurückzusetzen. Beobachtungen freizugeben und einen laufenden Befehl zu beenden sind getrennte Vorgänge. Der private Spool und die aktive Verbindung sind temporäre Ausführungsressourcen. Speichere dauerhafte Agent-Checkpoints im Datenspeicher deines Hosts.

## Übertragungen und Befehle mit unklarem Ausgang

Schließe eine Dateiübertragung mit einem expliziten Commit des Writers ab und prüfe das Ergebnis. Schließen oder Aufgeben des Writers verwirft nicht bestätigte Daten. Bewahre die Operationsquittung auf, um zwischen nicht ausgelöster Operation, bekanntem Abschluss und unbekanntem Ausgang zu unterscheiden.

Gleiche nach einem Timeout oder Transportverlust die ursprüngliche Operation ab, soweit ihre Replay-Klasse das erlaubt. Geht eine Bestätigung verloren, prüfe vor einer Wiederholung die Zieldatei oder den Prozesszustand. Ein erneuter Start als neue Operation kann die Wirkung wiederholen.

Prüfe Session und Device-Generation, bevor du Handles wiederverwendest. Eine neue Generation macht alte generationsgebundene Handles und Ausgabeselektoren ungültig, selbst wenn das Remote-Ziel des Providers noch existiert. Der gespeicherte Provider-Zustand identifiziert das Ziel. Damit lassen sich weder verworfene Ausgaben rekonstruieren noch sämtliche Befehle wiederherstellen.

Unterbrich einen Run mit der Run-Unterbrechung des Produkts, beende seinen Ausführungsbereich durch Schließen der Session und stoppe einen vom Launcher verwalteten Daemon über dessen Bereinigung. Nach einem abrupten Abbruch musst du prüfen, ob die Bereinigung abgeschlossen wurde.

## Fehler auf der richtigen Ebene diagnostizieren

| Symptom                                                | Prüfe                                                                                                           |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------- |
| Initialisierung oder Session-Zulassung ausgelastet     | Session-Kapazität des Devices, Gesamtquoten, ausstehende Bereinigung und Inaktivitätsfrist                      |
| Erforderliche Methode fehlt                            | Auswahl der erforderlichen Methoden, effektive Ausführungsidentität und Richtlinie für ausführbare Dateien      |
| Auslastungs- oder Quotenfehler vor Befehlsstart        | Reservierung für beide Ausgabestreams und belegten Spool-Speicher                                               |
| Unvollständige Vorschau                                | Zurückgegebene Referenz, Ausgabebereich und Status des ausgebenden Prozesses                                    |
| Zugriff auf Dateisystem oder Befehl verweigert         | Effektive Ausführungsidentität, Sandbox-Freigaben und die [äußere Grenze des Hosts](isolation.md)               |
| Unbekannter Ausgang eines Befehls oder Schreibvorgangs | Ursprüngliche Operationsquittung und Replay- bzw. Abgleichklasse. Starte die Operation nicht als neuen Auftrag. |
| Remote-Ziel nicht verfügbar                            | Zugriff auf Provider bzw. Backend und exakte gespeicherte Zielidentität                                         |

Prüfe die Bereitschaft über EIP. Der EIP-HTTP-Transport stellt authentifizierte Steuerungs- und Übertragungsrouten bereit. Für Liveness-Prüfungen eines Deployments aktiviere die separate [Health-Probe](configuration.md#optional-health-probe), die unabhängig vom EIP-Transport arbeitet. Leite bei Stdio Diagnosen getrennt von der Standardausgabe für das Protokoll um. Transport- und Bootstrap-Einstellungen stehen unter [Konfiguration](configuration.md).
