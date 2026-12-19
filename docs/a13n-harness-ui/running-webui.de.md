---
title: WebUI betreiben und neu starten
description: Betreibe die WebUI hinter einem Reverse-Proxy, verwalte Instanzschlüssel, setze unterbrochene Runs nach kontrollierten Neustarts fort und prüfe Server-Logs.
---

Diese Anleitung hilft dir beim Betrieb einer Harness-UI-Instanz für dich oder für Personen, denen du vertraust. [Starte zuerst die WebUI und prüfe ein Gespräch](webui.md#start-the-server). Wer Zugriff auf die Instanz erhält, teilt die Befugnisse der Arbeitsoberfläche. Für verwaltete Nutzer und ausfallsichere Ausführung über mehrere Worker hinweg nutze [Service](../a13n-service/index.md).

## Authentifizierung und Speicherung des Schlüssels

Beim Start gibt der Server die normale Adresse aus. Wenn er einen Schlüssel generiert, gibt er außerdem den Schlüssel und einen Login-Link mit URL-Fragment aus. Der Browser entfernt das Fragment und speichert einen erfolgreich verwendeten Schlüssel in der `localStorage` derselben Origin für authentifizierte API-Anfragen. **Log out** entfernt ihn und schließt geschützte Ansichten. Statische Assets enthalten keinen Schlüssel.

Die Reihenfolge beim Schlüssel lautet `--apikey`, `A13N_HARNESS_UI_API_KEY`, dann ein neu generierter Prozessschlüssel. Übergebene Schlüssel werden nicht ausgegeben; Befehlszeilenargumente können für das Betriebssystem jedoch sichtbar sein. Leere Schlüssel und widersprüchliche Mehrfachangaben werden abgewiesen.

`--dangerous-skip-permissions` deaktiviert nur die Web-Authentifizierung. Agent-Berechtigungen und Freigaben bleiben wirksam. Die Option lässt sich nicht mit einem übergebenen Schlüssel kombinieren. `--api-key` und `--dangerously-bypass-permission` bleiben Kompatibilitätsaliasse. Prüfe die [CLI-Optionen](command-reference.md#webui), bevor du den Listener zugänglich machst.

## Reverse-Proxys und öffentliche Adressen

1. Ergänze die ausgewählte Haupt-YAML um deine externe Adresse. Ersetze das Beispiel durch dein tatsächliches Schema, deinen Host und deinen Port:

   ```yaml
   webui:
     allowed_origins:
       - "https://workbench.example.com:8090"
   ```

2. Richte TLS-Terminierung und WebSocket-Upgrades ein. Erhalte den externen `Host` einschließlich Port sowie die Browser-`Origin` und leite das HTTPS-Schema als `X-Forwarded-Proto: https` weiter.

3. Verbindet sich der Proxy von einer anderen Adresse als Loopback `127.0.0.1`, setze `FORWARDED_ALLOW_IPS` in der Prozessumgebung der WebUI auf die IP-Adressen oder Netze des Proxys, wie der Prozess oder Container sie sieht. Der Proxy soll vom Client gesendete Forwarding-Header überschreiben.

4. Starte die WebUI neu, öffne die externe Adresse, melde dich an und prüfe ein Gespräch und eine interaktive Verbindung.

Die Origin-Prüfung gleicht Schema, Domain und Port ab. Das Beispiel erlaubt weder HTTP noch Port 443 zusätzlich. `[]` beschränkt weiterhin auf die Listener-Adresse; `allowed_origins: ["*"]` lässt jede Adresse zu. Beide Einstellungen lassen die Authentifizierung und die Beschränkung auf dieselbe Origin für API-Zugriffe unverändert. Vertraue nur tatsächlichen Proxy-Gegenstellen. Schreibe Header nicht auf Loopback um und umgehe die Prüfung nicht, indem du Forwarding-Headern uneingeschränkt vertraust. Siehe [Zulässige Origins](configuration.md#webui-allowed-origins).

Beim Koppeln von Geräten werden Pfade relativ zur Wurzel der gekoppelten Host-URL aufgelöst. Öffentliches HTTPS und Port bleiben erhalten. Prüfe in den Einstellungen nach der Freigabe eines Geräts, ob es verbunden ist und die nötigen Desktop-Berechtigungen im Betriebssystem hat.

## Server neu starten oder aktualisieren

1. Speichere private Änderungen im Editor.
2. Drücke einmal Ctrl+C oder sende SIGTERM. Warte auf **WebUI stopped** und das Ende des Prozesses.
3. Bei einem Update installierst du anschließend das neue Paket nach der [Installationsanleitung](installation.md).
4. Starte den neuen Prozess mit demselben Datenverzeichnis. Prüfe unterbrochene Gespräche und mögliche Wiederherstellungsfehler.

Beim kontrollierten Beenden werden Checkpoints von Haupt- und untergeordneten Runs gespeichert, die Ausführungsumgebungen abgeschlossen und für jede vollständig gesicherte Aufgabengruppe die Übergabe für den Neustart vermerkt. Eine langsame Gruppe hält andere gespeicherte Arbeit nicht auf. Der nächste Start übernimmt die Übergabe einmalig und setzt kompatible Arbeit in neuen Runs fort. Abgeschlossene Tool-Ergebnisse bleiben erhalten, Prompts werden nicht erneut gesendet.

`shutdown_timeout_seconds` (standardmäßig 60 Sekunden) legt ein gemeinsames Zeitbudget der App für Zulassung, Neustart-Übergänge und laufende Arbeit fest. Jede Phase nutzt die verbleibende Zeit desselben Budgets. Drücke erneut Ctrl+C, um die Schonfrist vorzeitig zu beenden und früher einen Abbruch anzufordern. Aufgabenbereinigung und Abschluss der Speicherung laufen weiterhin durch.

Das Zeitbudget begrenzt nicht die Gesamtdauer bis zum Prozessende. Wartet ein Haupt-Run noch auf eine Modellantwort, kann er nach abgeschlossenem Abbruch seinen zuletzt gespeicherten Anfrage-Checkpoint behalten. Nicht abgeschlossene Tools oder Fehler beim Sichern von Checkpoints oder Abschließen der Ausführungsumgebung schließen die jeweilige Aufgabengruppe von der Übergabe aus. Abbruch und Bereinigung brauchen weiterhin Zeit. Vertrauenswürdiger Python-Code, der einen Abbruch ignoriert, kann das Beenden verzögern. Nutze für eine harte Frist eine externe Prozessüberwachung. Warte mit dem nächsten Start, bis der alte Prozess beendet ist.

Nach einem erzwungenen Ende oder Absturz setzt der nächste WebUI-Start mit demselben Datenverzeichnis Haupt-Runs nur automatisch fort, wenn sie an einem dafür vorgemerkten, dauerhaft gespeicherten Checkpoint auf eine Modellantwort warteten. Das Model kann die Anfrage erneut erhalten; zuvor gespeicherte Tool-Ergebnisse bleiben im Verlauf. Aktive asynchrone untergeordnete Runs blockieren einen sicheren Checkpoint des Haupt-Runs nicht, werden selbst aber nicht neu gestartet. Ihr gespeicherter Zustand bleibt abrufbar; die Detailansicht zeigt fehlende lokale Zuständigkeit an. Haupt-Runs, die bei der Tool-Verarbeitung unterbrochen wurden, bleiben von der automatischen Wiederherstellung nach Prozessverlust ausgeschlossen. Das gilt auch beim Warten auf untergeordnete Runs. Explizit gestoppte oder archivierte Threads bleiben angehalten; Threads mit offenen menschlichen Entscheidungen warten weiter. Für Live, Bot und Memory gelten eigene Lebenszyklusregeln.

Prüfe den gespeicherten Verlauf und die Logs, bevor du Vorgänge mit unklarem Ergebnis oder fehlgeschlagener Wiederherstellung wiederholst. Die Wiederherstellung prüft ursprüngliche Ausführung, ausgewählten Checkpoint und erfasste Konfiguration, bevor sie eine Anfrage ans Model sendet. Ein bereits verbrauchter, fehlgeschlagener Versuch wird nicht bei jedem Start erneut ausgeführt. Gespeicherte gemeinsame Eingabeentwürfe werden innerhalb ihrer Aufbewahrungsgrenzen wiederhergestellt. Native Terminals, alte Shell-Handles und ungespeicherte Editorinhalte bleiben außen vor. Verwende beim schrittweisen Austausch kompatible Releases. Ein Release, das den neuen Wiederherstellungseintrag nicht lesen kann, eignet sich nicht zum Zurückwechseln.

## Server-Logs und Beenden

Steuere die Logs über `process.log_level` und `process.log_format`. INFO zeigt normale API-Aktivität und die Phasen des Beendens mit verstrichener Zeit und verbleibender Schonfrist. DEBUG ergänzt Assets, Zustandsprüfungen und Details zur Bereinigung. API-Einträge erfassen Routenvorlagen, Status, Laufzeit, Codes und generierte IDs. Anfrage- und Antwortinhalte, Schlüssel, Query-Werte und native Pfade werden nicht protokolliert.

| Beobachtung                                                            | Maßnahme                                                                                                             |
| ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| **Stopping WebUI**                                                     | Warte auf die Bereinigung. **WebUI stopped** bestätigt den Abschluss.                                                |
| Das Beenden dauert lange                                               | Prüfe die gemeldete App-Phase. Drücke erneut Ctrl+C, um die Schonfrist zu beenden und die Bereinigung abzuschließen. |
| **Connection interrupted**                                             | Warte auf die erneute Verbindung oder wähle **Retry now**. Starte den Server gegebenenfalls zuerst neu.              |
| `thread_history_continuation_changed` / `thread_continuation_conflict` | Lade das Gespräch neu.                                                                                               |
| `object_payload_incompatible`                                          | Prüfe Objekt-, Versions- und Validierungsdetails in den Speicherwarnungen. Behalte das Datenverzeichnis.             |

Beim erneuten Verbinden werden die Live-Ansichten aktualisiert. Prüfe fehlgeschlagene Speichervorgänge oder Eingaben und sende sie bei Bedarf ausdrücklich erneut. Bei einer Browsertrennung laufen Runs und Terminals weiter. Die Log-Stufe WARNING blendet normale Fortschrittsmeldungen aus.

## Lebensdauer von Listener und Anwendung

Der laufende Server hält die App auch ohne verbundene Browser-Clients aktiv. Ein Listener außerhalb von Loopback teilt die Befugnisse der Instanz mit einem vertrauenswürdigen Netz. Sichere ihn mit TLS und geeigneten Zugriffskontrollen ab. Mandantentrennung bietet er nicht. Die Endpunkte `/healthz` und `/readyz` melden ohne Authentifizierung in begrenztem Umfang, ob der Prozess läuft und bereit ist. Er kann bereits für die Einrichtung bereit sein, bevor ein Model existiert.

Kompatible TUI- und WebUI-Prozesse können über Paket-Updates hinweg dieselbe lokale Datenbank nutzen. Kompatible Leser prüfen die benötigten Tabellen und Spalten direkt und erhalten neuere Migrationseinträge. Echte Inkompatibilitäten von Speicher, Fortsetzungsstand, Version oder Payload führen weiterhin zu Fehlern. Datenbankkompatibilität bedeutet keine geteilte Zuständigkeit für laufende Ausführungen. Veröffentlichte Binärdateien behalten ihre eigenen Prüfungen.

## Container und installierte Assets

Installiere die Python-Distribution auf dem Host der Arbeitsoberfläche. Wheel und sdist enthalten die kompilierten WebUI-Assets. Nutzer brauchen deshalb weder Node.js noch einen Frontend-Checkout. Bei einer eigenen Container-Bereitstellung solltest du die Version des Python-Pakets festschreiben und Listener, Authentifizierung und persistente Mounts konfigurieren. Das veröffentlichte Image `a13n-sandbox` dient als Envd-Ausführungs-Sandbox für Agents.

Bei der Entwicklung im Repository baut und installiert `make webui` die Assets und startet einen Vordergrundserver mit isolierter Konfiguration und isolierten Daten in `var/harness-ui/`. Ohne vorgegebenen Schlüssel gibt es einen Anmeldelink mit generiertem Schlüssel aus. Verwende `WEBUI_ARGS` für Serveroptionen und `CLI_ARGS` für globale Optionen:

```bash
make webui WEBUI_ARGS='--port 9000 --no-share-computer'
```

Hinweise zum Befüllen mit Beispieldaten und zu abweichenden Umgebungen findest du in der [Entwicklungsanleitung](https://github.com/converge-ai-labs/agent-foundation/blob/main/dev/harness-ui/README.md).

## Optionen und Zuständigkeiten

Listener-Adresse, Port, Authentifizierung und native Freigabe sind Prozessoptionen. Zusätzliche zulässige Origins stehen in der Haupt-YAML. Die vollständige Liste findest du in der [Befehlsreferenz](command-reference.md#webui).

Für einen eigenen Client geht es mit dem [HTTP-Workflow](http-api.md) weiter. Für die Einbettung im selben Prozess nutze die [Python-App](embedding.md). Für Skripte ohne Listener eignet sich die [einmalige Ausführung](automation-and-troubleshooting.md#automation-and-diagnostics).
