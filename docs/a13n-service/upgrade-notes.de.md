---
title: Service-Upgrade-Hinweise
description: Versionsspezifische Migrationsanleitungen, inkompatible Schnittstellenänderungen und Datenkonvertierung beim Upgrade einer bestehenden Service-Instanz.
---

Nutze diese Seite beim Upgrade einer bestehenden Service-Instanz. Neue Installationen starten mit dem Schema und den Schnittstellen des installierten Releases. Wähle die Umstellungen aus, die deine Ausgangs- und Zielversion betreffen, und befolge das [Verfahren für Sicherung und Migration](operations.md). Nimm erst dann wieder neue Anfragen an, wenn Daten, Worker und Clients kompatibel sind. Halte offene Fälle mit ungewissem Ausgang externer Operationen für den späteren Abgleich fest.

## Upgrade auf 1.0

Prüfe beim Wechsel von `0.x` vor dem Rollout beide Images:

- **Service:** Verwende ein Release-Image ab `1.0.1`. Seitdem bestimmt die Datei `uv.lock` des jeweiligen Releases, welche Versionen der Python-Pakete von Drittanbietern beim Image-Build installiert werden.
- **Docker-Sandbox:** Neue Instanzen ohne explizite Image-Angabe verwenden das [Sandbox-Image von Envd `1.0.0`](environments.md#docker-image-versions). Prüfe festgelegte Tags oder Digests. Bestehende Instanzen behalten ihr Image, bis du sie neu erstellst.

Lies die folgenden Abschnitte zu den Funktionen, die du nutzt. Prüfe beispielsweise die [Modellpreise](#model-pricing-cutover), bevor du die Ausfallzeit planst, und die [Webhook-Signaturen](#webhook-signatures), bevor du die Empfänger umstellst.

## Umstellung der Modellpreise

Plane für das Upgrade auf einen Build mit Preismodi für Modelle (Datenbankrevision `b684f589e53b`) ein Wartungsfenster ein. Stoppe die Annahme neuer Runs, lass aktive Runs auslaufen und halte alle alten Prozesse der Rollen `all`, `control` und `worker` an. Führe die Migration mit dem Ziel-Build einmal aus und starte danach nur Repliken dieses Builds. Alte Prozesse können im neuen Schema keine Modelle anlegen; auch einige Preisaktualisierungen schlagen fehl.

Eigene Preise bleiben erhalten. Modelle ohne gespeicherten Preis folgen jetzt standardmäßig dem Katalog ihres Anbieters, sofern dieser das unterstützt. Prüfe die Modellliste und wähle **None**, wo die Kostenschätzung deaktiviert bleiben soll. Historische Kosten ändern sich nicht.

## Realtime ausrollen

Führe bei getrennten Prozessrollen den Migrationsjob des Ziel-Builds aus, aktualisiere danach **alle** `worker`-Repliken und erst dann die `control`-Repliken. Prüfe vor dem Start neuer Control-Repliken, dass kein alter Worker mehr Runs übernehmen kann. Wenn der alte Build Realtime noch nicht unterstützt, legt der Migrationsjob die Tabellen für Realtime-Tickets und -Anrufe an. Spätere Änderungen an Transport und Anrufsteuerung verwenden dasselbe Schema. Das [Verfahren zum Ausrollen](operations.md#roll-out-realtime-in-split-deployments) beschreibt die Prüfung der Betriebsbereitschaft und den Funktionstest.

## Modulare Anleitungen für den Agent-Speicher ausrollen

Die gespeicherte Konfiguration für Dateianleitungen mit Standardeinstellungen oder Voreinstellungen lässt den optionalen Schlüssel `modules` aus. Fixierte Speichereinbindungen behalten ihr bisheriges Format. Bereits vorhandene Runs mit eingebundenem Speicher bleiben während eines rollierenden Upgrades lesbar. Aktualisiere alle Control- und Worker-Repliken, bevor du eine explizite Modulauswahl speicherst oder die neuen Organisationsabläufe startest. Alte Prozesse können explizite Modulkonfigurationen nicht lesen und neu hinzugekommene Tools nicht ausführen.

Setze vor der Rückkehr zu einem Build ohne modulare Anleitungen explizite Auswahlen über die aktuelle API auf `modules: null` zurück und lass neue Organisationsaufgaben auslaufen. Behalte für bereits angenommene Runs kompatible Lesekomponenten: Ein Schema-Downgrade konvertiert den Verlauf bereits angenommener Ausführungen nicht. Für die automatische Organisation braucht der Richtlinieneigentümer die aktuellen und die bei der Annahme erfassten Berechtigungen `read`, `write` und `run`. Service protokolliert entzogene Berechtigungen als fehlgeschlagene Annahme und hält vor dem nächsten Versuch die konfigurierte Wartezeit ein.

## Automatische Speicherrichtlinien ausrollen

Die Migration ergänzt Tabellen für eigenständige Richtlinien und für erfolgreich verarbeitete Verlaufsabschnitte. Vorhandene Scheduler-Einträge der Memory Spaces, IDs von Speichern und Spaces, Dateien, Revisionen, Sitzungszuordnungen und angenommene Runs bleiben erhalten. Während der Migration werden keine Daten nachgetragen, keine historischen Einträge durchsucht und keine Modelle ausgeführt. Neue Fremdschlüssel erfordern kurze Sperren für die referenzierten Tabellen. Migrationszeitlimits begrenzen das Warten auf Sperren. Nach einem Rollback der Migration kannst du sie erneut ausführen.

Aktualisiere alle Control- und Worker-Prozesse, bevor du die Richtlinienfelder `instructions` oder `history` konfigurierst oder eigenständige Automatisierungen nutzt. Neue Felder ohne Wert werden nicht gespeichert, sodass Standardrichtlinien ihr bisheriges Format behalten. Alte Prozesse lehnen neu konfigurierte Felder ab. Deaktiviere vor einem Downgrade eigenständige Richtlinien, leere `instructions` und `history` in den Memory Spaces und lass angenommene Runs zur Organisation auslaufen. Behalte für den angenommenen Verlauf die ergänzten Tabellen und kompatible Lesekomponenten. Wenn du die Tabellen löschst, gehen eigenständige Richtlinien und der Verarbeitungsstand verloren.

Für die automatische Verarbeitung des Verlaufs musst du die zulässigen Sitzungen und einen Ausgangszeitpunkt für abgeschlossene Runs ausdrücklich festlegen. Bestehende dateibasierte Richtlinien reagieren wie bisher auf gespeicherte Änderungen, bis du `history` ausdrücklich konfigurierst.

## Run-Suche ausrollen

Wenn das Upgrade die Run-Suche einführt, legt die Migration eine Suchspalte mit leerem Standardwert an und baut ihren GIN-Index parallel zum laufenden Betrieb auf. Historische Inhalte werden nicht nachgetragen. Änderungen an Spalte und Triggern benötigen weiterhin kurze Tabellensperren. Die konfigurierten Migrationszeitlimits begrenzen diese Arbeit. Nach einem fehlgeschlagenen Indexaufbau kannst du die Migration erneut starten. Sie entfernt ungültige Indizes und behält bereits erstellte gültige Indizes.

Aktualisiere alle Control-Prozesse und Lesekomponenten, bevor du die neuen Worker aktivierst. Aktuelle Worker schreiben Checkpoint-Format 4 und lesen die Formate 1–4. Ältere Worker überspringen Formate, die sie nicht fortsetzen können. Sobald Daten im neuen Format vorliegen, müssen auch bei einem Rollback kompatible Lesekomponenten, Console und Worker verfügbar bleiben. Ein Datenbank-Downgrade entfernt abgeleitete Suchdaten und lässt gespeicherte Objekte unverändert.

## Run-Objekte im alten Format konvertieren

Nutze dieses Verfahren nur beim Upgrade von der ursprünglichen, nicht paginierten Run-Anzeige und wenn der Migrationsbefehl Verweise im alten Format meldet. Die Schema-Migration benennt das Datenbankfeld um. Die separate Konvertierung ergänzt Positionsnummern für Nachrichten und erzeugt komprimierte Objekte.

1. Lass angenommene und laufende Aufgaben auslaufen und halte **alle** Control- und Worker-Repliken an.
2. Schließe die Schema-Migration ab. Eine anschließende Fehlermeldung zu Objekten im alten Format weist auf den noch nötigen Konvertierungsschritt hin.
3. Verwende die Rechte des Datenbankeigentümers und ein privates, dauerhaftes Sicherungsverzeichnis außerhalb des Repositorys. Die Sicherungen enthalten Gesprächsdaten.
4. Prüfe einen Stapel und wende die Konvertierung an:

```sh
a13n-service --config service.toml migrate-run-objects
a13n-service --config service.toml migrate-run-objects --apply --backup-dir /private/backups/a13n-run-objects
```

Der Befehl bearbeitet standardmäßig 100 Runs. `--limit` akzeptiert 1–1000. Der Befehl prüft und sichert ursprüngliche Objekte und Datenbankverweise, bevor er die Verweise des jeweiligen Runs ersetzt. Nachrichten-IDs, Reihenfolge, Inhalt, Stream-Abdeckung und Checkpoint-Payload bleiben erhalten. Bereits konvertierte Runs werden übersprungen, sodass du einen unterbrochenen Stapel fortsetzen kannst.

5. Wiederhole den Befehl mit `--apply`, bis er `"converted": 0` meldet. Kläre jeden Fall, in dem die Konvertierung verweigert wird. Dazu zählen ausstehende Checkpoint-Bereinigungen, vorhandene Anzeigeseiten, fehlende oder beschädigte Objekte und bereits gekürzte Verläufe.
6. Prüfe die abgeschlossene Migration der Instanz:

```sh
a13n-service --config service.toml migrate --check
```

7. Starte die Repliken wieder, öffne einen früheren Run mit seiner Nachrichtenliste und setze die Unterhaltung fort.

Für die Rückkehr zur alten, nicht paginierten Anzeige hältst du die Repliken an und stellst die gesicherten Datenbankverweise und Objekte gemeinsam wieder her. Spätere Bereinigungen können ursprüngliche Objekte entfernen. Bewahre die private Sicherung deshalb unabhängig davon auf.

## Interne Plattform-Tools

Diese Umstellung betrifft Instanzen, die die alten, aus API-Endpunkten abgeleiteten internen Plattform-Tools genutzt haben. Bereits normalisierte Agentenkonfigurationen musst du unter Umständen vollständig neu schreiben, selbst wenn die entfernten Einträge deaktiviert waren. Plane die Umstellung ohne Kompatibilitätsschicht, gemischte Control-/Worker-Versionen oder Wiederherstellung alter Runs. Stoppe vor dem Upgrade die Annahme neuer Runs sowie geplante und manuelle Auslösungen. Lass aktive Runs auslaufen und kläre ausstehende Freigaben, wartende Runs und externe Operationen mit ungewissem Ausgang. Fahre die alte Instanz herunter, aktualisiere Control und Worker gemeinsam, migriere oder erstelle die Daten neu und öffne danach die Annahme wieder.

## Selektoren für die Tool-Erkennung

**Inkompatible Änderung in Service:** Ersetze `environment` unter `capabilities` einer Tool-Erkennungsgruppe durch `files`, `shell` und `computer` oder die benötigte Teilmenge. Betreiber müssen betroffene gespeicherte Agentenrevisionen und fixierte Run-, Inbox- und Zeitplankonfigurationen selbst aktualisieren. Service konvertiert sie nicht automatisch. Einzelabrufe und die Wiederverwendung inkompatibler Datensätze liefern `409 conflict` mit `reason: configuration_unavailable` und der betroffenen Ressourcen-ID. Listen von Agentenrevisionen, Inbox-Einträgen und Zeitplänen enthalten weiterhin gültige Einträge und weisen inkompatible Datensätze in `unavailable` aus. Folge `next_cursor` auch bei leeren `items`. Thread-Frames eines Sitzungsstreams melden inkompatible Runs und offene Inbox-Einträge ebenso, damit sich andere Threads weiter aktualisieren. Die Änderung betrifft weder eigenständig genutztes Harness noch Harness UI.

## Webhook-Signaturen

Ersetze bei Abonnements, die noch vor Einführung von Standard Webhooks angelegt wurden, das Geheimnis per `PATCH` mit Admin-Berechtigung durch einen gültigen Wert `whsec_…` oder lege das Abonnement neu an. Vorgemerkte alte Zustellungen behalten ihr bisheriges Geheimnis und schlagen mit `signing_secret_unavailable` fehl. Eine erneute Zustellung behebt das nicht. Neue Zustellungen nutzen das ersetzte Geheimnis. Empfänger werten die [Header `webhook-*`](webhooks.md#payload-and-signature) aus. Service sendet das frühere Signaturformat `X-A13n-*` nicht mehr.

## Desktop-Steuerung umstellen

Die Umstellung ersetzt die an Runs gebundenen APIs für Desktop-Assistenz, Pausieren und Fortsetzen durch Computer Use auf Ebene der Ausführungsumgebung. Stelle die beteiligten Komponenten koordiniert um:

1. Stoppe im alten Release die Annahme neuer Aufgaben und Übernahmen. Lass aktive Worker-Aufgaben und gespeicherte Tool-Ausführungen auslaufen.
2. Widerrufe mit dem alten Release alle bisherigen Desktop-Freigaben und -Reservierungen und gleiche ihren Zustand ab. Schließe alte Desktop-Wartefälle ab und setze sie fort oder brich den aktuellen Run des Threads ab. Lass abgeschlossene historische Runs unverändert. Kläre vor dem nächsten Schritt Bereinigungen mit ungewissem Ausgang.
3. Halte alle alten Control- und Worker-Repliken an. Sichere die Datenbank und führe dann einmal die unterstützte Schema-Migration aus. Die Migration verweigert den Start, solange aktive Reservierungen, offene Assistenzfälle oder fortsetzbare Desktop-Wartefälle bestehen.
4. Aktualisiere Control, Worker und Clients gemeinsam. Bereite Desktop-Gäste mit Protokoll v2 vor, bevor du den menschlichen Zugriff freigibst. Bestehende v1-Gäste erfordern einen ausdrücklich bereitgestellten kompatiblen Ersatz oder ein Upgrade durch den Betreiber. Die Anbindung aktualisiert sie nicht.
5. Prüfe Liveansicht, Übernahme und Rückgabe der Steuerung an einem vorbereiteten Ziel, bevor du wieder Anfragen annimmst.

Ein Mischbetrieb alter und neuer Repliken ist bei dieser Umstellung nicht möglich. Ein Datenbank-Downgrade scheitert, sobald der Verlauf neue Steuerungs- oder Rückgabevorgänge enthält, die das alte Release nicht darstellen kann. Behebe Fehler dann auf der neuen Version.
