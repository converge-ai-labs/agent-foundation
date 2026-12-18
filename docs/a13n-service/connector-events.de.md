---
title: Connector-Ereignisse
description: Empfange signierte Composio-Ereignisse in a13n, speichere ihren Verlauf oder starte über ein Dienstkonto für jedes Ereignis eine Unterhaltung mit einem KI-Agenten.
---

Mit Connector-Ereignissen kann ein externes Konto einen KI-Agenten starten, beispielsweise wenn ein neues Issue oder eine neue E-Mail eingeht. a13n empfängt und speichert das Ereignis. Anschließend startet a13n einen neuen Thread oder sendet eine Nachricht an einen bestehenden Thread. Dafür verwendet a13n den KI-Agenten und das Dienstkonto, die du ausgewählt hast. Du kannst Ereignisse auch nur speichern, ohne einen KI-Agenten auszuführen.

## Abonnement erstellen

1. Füge einen Composio-Provider hinzu und autorisiere das Konto unter **Connections**. Bitte den Betreiber, die unten beschriebene öffentliche Callback-URL zu konfigurieren.
2. Öffne in der Verbindung den Tab **Events**. Ein Workspace-Administrator klickt einmal pro Composio-Projekt des Providers auf **Configure callback**.
3. Klicke auf **Add subscription**, wähle einen Ereignistyp aus, setze seine Parameter und folge den Einrichtungshinweisen. Composio stellt die verfügbaren Ereignistypen und Formulare bereit.
4. Wähle **Save event**, **New thread each time** mit einer vorhandenen **Session ID** oder **Reuse one thread** mit einer vorhandenen **Thread ID**. Damit ein Run starten kann, muss ein Administrator den KI-Agenten und ein [Dienstkonto](identity.md#service-accounts) mit der passenden Ausführungsberechtigung auswählen. Beim Speichern wird die ausgewählte Agent-Revision festgeschrieben.
5. Warte, bis **Updating subscription…** abgeschlossen ist. Löse anschließend im externen Dienst ein passendes Ereignis aus und öffne im Abonnement **Recent events**. Klicke nach der Übergabe auf **Open conversation**, um den Run zu prüfen.

Alle Abonnements eines Composio-Projekts nutzen denselben Callback. Wenn eine andere Anwendung den Callback des Projekts bereits nutzt, verwende ein separates Projekt mit eigenem Provider. a13n meldet den Konflikt und lässt den vorhandenen Callback unverändert.

## Ausführungsziel für Ereignisse wählen

- `new_thread` erfordert `session_id`: Jedes Ereignis startet einen eigenen Thread in dieser Session. Jeder Thread hat einen eigenen Gesprächsverlauf und übernimmt die Einstellungen der Session für gemeinsam genutzte Ressourcen und den Agent-Speicher.
- `thread` erfordert `thread_id`: Jedes Ereignis stellt eine Nachricht für einen späteren Run in diesem Thread in die Warteschlange und setzt so den Gesprächsverlauf fort. Laufende Runs werden durch diese Nachrichten nicht gesteuert. Wartet ein Run auf Antworten, musst du ihn ausdrücklich fortsetzen.
- `store_only` speichert Ereignisse ohne Ausführung.

Beide Ausführungsmodi speichern `principal_id`, `agent_id`, die optionale `agent_revision_id` und `instruction`. Das Ziel muss bereits im aktuellen Workspace vorhanden sein. Gib nur die zum Modus passende Ziel-ID an. Änderungen am Ziel gelten nur für künftige Ereignisse. Ist Inbox ausgelastet, versucht Service die Zustellung innerhalb fester Grenzen erneut. Ein ausgelasteter Thread allein führt nicht dazu, dass ein Ereignis verworfen wird. **Submitted** bestätigt die Übergabe an Inbox. Den Ausführungsstatus siehst du in der Unterhaltung.

Ältere, ohne Session gespeicherte Ziele behalten ihr bisheriges Verhalten bei: eine neue Session pro Ereignis. Gib eine Session an, wenn du ein solches Ziel bearbeitest. Aktualisiere alle Control-Instanzen, bevor du Ziele in den neuen Formaten speicherst, da ältere Versionen sie nicht lesen können. Eine Datenbankmigration oder das Umschreiben bereits angenommener Ereignisse ist nicht nötig.

## Öffentlichen Callback konfigurieren

Der Betreiber hinterlegt in der Service-Konfiguration eine öffentlich erreichbare HTTPS-Basis-URL:

```toml
[connector_events]
public_url = "https://events.example.com"
```

Leite `POST /api/v1/connector-webhooks/*` für diese Origin an den Control-Dienst der Installation weiter. Im Tab **Events** steht die genaue Callback-URL des Providers. Lass die Authentifizierung der Verwaltungs-API aktiviert; der Callback überprüft die Composio-Signaturen selbst. Aktualisiere alle Control-Instanzen, die Anfragen entgegennehmen, auf die neue Version, bevor du den Callback konfigurierst.

Mit **Rotate signing key** tauschst du den Signaturschlüssel des Projekts aus. Den API-Schlüssel tauschst du über den normalen Provider-Editor aus. Behalte dabei dasselbe Composio-Projekt bei. Nach einem unterbrochenen Schlüsseltausch prüft die Wiederherstellung den aktuell bei Composio hinterlegten Schlüssel. Sind alle automatischen Versuche ausgeschöpft, erscheint **Retry callback setup**.

## Abonnements und Verlauf verwalten

Mit **Pause** nimmt das Abonnement keine neuen Ereignisse zur Ausführung an. **Enable** prüft das Konto und die Ausführungsberechtigungen erneut. **Retire** beendet das Abonnement dauerhaft. Bereits angenommene Ereignisse verwenden auch nach diesen Änderungen weiterhin ihr gespeichertes Ziel.

Mit **Edit** änderst du den Namen oder das Ausführungsziel für künftige Ereignisse. Wenn du das Quellkonto, den Ereignistyp oder die Parameter ändern willst, beende das Abonnement und erstelle ein neues. Wird eine Verbindung widerrufen oder geändert, pausiert Service ihre Abonnements automatisch.

| Ereignisstatus | Bedeutung und nächster Schritt                                                               |
| -------------- | -------------------------------------------------------------------------------------------- |
| Stored         | Gespeichert, ohne einen KI-Agenten zu starten.                                               |
| Pending        | Angenommen; wartet auf die Übergabe.                                                         |
| Submitted      | An Inbox übergeben. Öffne die Unterhaltung, um den Ausführungsstatus zu prüfen.              |
| Ignored        | Eingegangen, während das Abonnement pausiert oder beendet war.                               |
| Failed         | Prüfe die Ursache. Ein Administrator kann die Zustellung bei geeigneten Fehlern wiederholen. |

Bei vorübergehenden Übergabefehlern, etwa durch Ratenlimits oder Zeitüberschreitungen, wiederholt Service den Versuch mit exponentiell steigenden Wartezeiten bis zur festgelegten Grenze und berücksichtigt `Retry-After`. Wird eine Übergabe wegen Berechtigungen, des Ziels oder der Eingaben abgelehnt oder tritt ein unerwarteter interner Fehler auf, beendet Service die automatischen Zustellversuche für dieses Ereignis. Das Abonnement bleibt aktiv. Prüfe den gespeicherten Fehlercode und den Grund, bevor du es erneut versuchst. Nach erfolgreicher Übergabe führt ein fehlgeschlagener Run zu keiner erneuten Zustellung des Ereignisses.

Mit **Retry subscription setup** wiederholst du einen fehlgeschlagenen Einrichtungsschritt bei Composio. Mit **Retry delivery** stellst du das gespeicherte Ereignis erneut zu, sobald die Ursache behoben ist. Bei einer erneuten Zustellung bleibt das ursprüngliche Agent-Ziel erhalten. Inkompatible Ereignisdaten lassen sich auch durch einen erneuten Zustellversuch nicht ausführen.

Service speichert Ereignisdaten standardmäßig sieben Tage, Ereigniskennungen und Empfangsbestätigungen dagegen 30 Tage. Unterhaltungen behalten ihren eigenen Verlauf. Die Betreiber können diese Werte sowie die Grenzwerte für Callbacks und den Rückstau in der [Konfigurationsreferenz](configuration-reference.md) anpassen.

## HTTP-API verwenden

Verwende einen Workspace-API-Schlüssel und wähle den Workspace wie gewohnt aus. Die folgenden Pfade beginnen mit `/api/v1`; Listenendpunkte verwenden Cursor-Paginierung.

| Aufgabe                               | Methode und Pfad                                                |
| ------------------------------------- | --------------------------------------------------------------- |
| Ereignistypen ermitteln               | `GET /connector-providers/{provider_id}/apps/{app}/event-types` |
| Gemeinsamen Callback lesen/einrichten | `GET` / `POST /connector-providers/{provider_id}/event-webhook` |
| Abonnements auflisten/erstellen       | `GET` / `POST /connector-triggers`                              |
| Ziel lesen/bearbeiten                 | `GET` / `PATCH /connector-triggers/{trigger_id}`                |
| Abonnement aktivieren                 | `POST /connector-triggers/{trigger_id}/enable`                  |
| Abonnement pausieren                  | `POST /connector-triggers/{trigger_id}/pause`                   |
| Abonnement beenden                    | `POST /connector-triggers/{trigger_id}/retire`                  |
| Abonnement abgleichen                 | `POST /connector-triggers/{trigger_id}/reconcile`               |
| Ereignisse abrufen                    | `GET /connector-events?trigger_id={trigger_id}`                 |
| Zustellung erneut versuchen           | `POST /connector-events/{event_id}/retry`                       |

Zum Erstellen brauchst du `Idempotency-Key`, bei Änderungen und Befehlen den aktuellen ETag in `If-Match`. Bei der Callback-Konfiguration gilt der ETag des Providers. Sobald alle zugehörigen Abonnements vollständig beendet sind, kann ein Administrator den gemeinsamen Callback mit `DELETE /connector-providers/{provider_id}/event-webhook` entfernen. Gib dazu den aktuellen ETag des Providers in `If-Match` an. Die Anfrageschemas findest du in der [API-Referenz](api-reference/index.md). Eine HTTP-Antwort mit Status 204 am signierten Callback bestätigt, dass der Empfang gespeichert wurde. Das Ausführungsergebnis findest du über die Inbox- und Thread-Verweise des zurückgegebenen Ereignisses.

Wenn du ein Abonnement während der Erstellung pausierst oder beendest, greift die Änderung, sobald sie lokal in der Datenbank gespeichert ist. Der Vorgang bei Composio muss dafür nicht abgeschlossen sein. Frühere Ereignisse werden weiter verarbeitet; spätere Ereignisse erhalten bei der Zuordnung zum Abonnement den Status `ignored`.

Wurde eine Erstellungsanfrage gesendet, aber die Antwort ging verloren, muss der Betreiber bei `subscription_creation_unconfirmed` eingreifen. Übereinstimmende Parameter reichen nicht aus, damit Service ein vorhandenes Abonnement übernimmt. Kläre den Status des Abonnements beim Provider, beende den lokalen Eintrag und erstelle dann ein neues Abonnement. Andere Vorgänge, die sich sicher wiederholen lassen, kannst du fortsetzen, sobald der letzte unterbrochene Versuch abgelaufen ist. Aktive Versuche lassen sich nicht ersetzen.
