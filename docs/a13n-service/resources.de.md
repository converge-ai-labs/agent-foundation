---
title: Grundlagen zu Ressourcen
description: Erfahre, wie Service Ressourcen Workspaces zuordnet, gleichzeitige Änderungen mit ETag und If-Match absichert, Zugangsdaten nur zum Schreiben bereitstellt und Revisionen fest an Runs bindet.
---

Wenn du einen Agenten für Projektnotizen erstellst, verbinde zuerst ein Anbieterkonto, speichere ein Modell dieses Anbieters und wähle das Modell im Agenten aus. Ergänze eine Verbindung zu den Tools deiner Geschäftssysteme oder eine Umgebungsvorlage für den Umgang mit Dateien. Diese gespeicherten Objekte sind **Workspace-Ressourcen**. Hier erfährst du, wie du sie identifizierst, änderst und außer Betrieb nimmst.

Anleitungen zum Erstellen findest du unter [Modelle](models.md), [Tools und Verbindungen](tools.md), [Skills](skills.md), [Ausführungsumgebungen](environments.md), [Agent-Speicher](memory.md) oder [Dateien und Webhooks](files-and-webhooks.md).

## Workspaces

Wähle den Workspace aus, bevor du Ressourcen konfigurierst. Jede Ressource gehört dauerhaft zu genau einem Workspace und kann nur auf Ressourcen im selben Workspace verweisen. Ein Modell verwendet zum Beispiel einen der Modellanbieter des eigenen Workspace. Wenn du eine Ressource außerhalb des ausgewählten Workspace abfragst, erhältst du `404`.

Die API stellt Ressourcensammlungen unter `/api/v1` bereit, zum Beispiel `/api/v1/agents`. Die Zugangsdaten bestimmen den Workspace, wie in den [HTTP-Konventionen](http.md#workspace) beschrieben. Zum Erstellen und Ändern von Ressourcen brauchst du `write`, für Webhook-Abonnements `admin`. In Console verwaltest du Anbieterkonten unter **Workspace settings → Providers**.

## Lebenszyklen

Welche Operation du wählst, hängt davon ab, was du ändern willst:

| Änderung                                                                            | Ergebnis                                                                                                                                                   |
| ----------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Anbieter, Modell, Verbindung, Umgebungsvorlage, Abonnement oder Speicher bearbeiten | Service ändert die bestehende Ressource direkt. Änderst du versionierte Felder, erhöht sich ihre `version`. Bei späterer Nutzung gilt der aktuelle Stand.  |
| Konfiguration eines Agenten oder Skills bearbeiten                                  | Service veröffentlicht eine unveränderliche, nummerierte Revision. Der Kopfeintrag (Head) identifiziert die Ressource und legt ihre Standardrevision fest. |
| Agenten oder Skill umbenennen oder Beschreibung oder Labels ändern                  | Nur der Kopfeintrag ändert sich. Die Konfigurationsrevisionen bleiben unverändert.                                                                         |

Ein Run bleibt an die Revisionen gebunden, die Service bei seiner Annahme festgelegt hat. Änderst du die Standardrevision eines Agenten, gilt die Änderung für nachfolgende Runs ohne explizit gewählte Revision. Bereits angenommene Runs werden mit der festgelegten Revision beendet. Direkt veränderbare Ressourcen bleiben veränderbar: Sobald du einen Anbieter oder eine Verbindung deaktivierst, kann die Ressource nicht mehr neu genutzt werden. Wenn du eine Konfiguration veröffentlichst, die der aktuellen Standardrevision entspricht, gibt Service diese Revision mit `201` zurück und lässt den Kopfeintrag unverändert. Das gilt auch mit `make_default: false`.

Wenn du eine Ressource nicht mehr brauchst, verwende die dafür vorgesehene Operation:

| Ressource                          | Operation und Ergebnis                                                                                                                 |
| ---------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Anbieter, Modelle                  | `PATCH {"enabled": false}` verhindert jede neue Nutzung. Nicht verwendete Anbieter kannst du auch löschen (siehe unten).               |
| Verbindungen, Umgebungsvorlagen    | `PATCH {"enabled": false}` verhindert jede neue Nutzung. `POST …/revoke` entfernt die Zugangsdaten einer Verbindung.                   |
| Agenten, Skills                    | `POST …/archive` behält den Kopfeintrag und den Revisionsverlauf bei. Mit `POST …/unarchive` machst du die Ressource wieder verfügbar. |
| Assets                             | `DELETE` legt das Asset still. Seine Daten bleiben für den Verlauf lesbar.                                                             |
| Abonnements, Ausführungsumgebungen | Verwende die jeweilige `DELETE`-Operation.                                                                                             |
| Eigenständige Agent-Speicher       | `DELETE` entfernt Einbindungen, Dateien und Verlauf oder leert den Namespace für Einträge. Siehe [Agent-Speicher](memory.md).          |

## Allgemeine Konventionen

Verwende in Modellpfaden und Agentenkonfigurationen einen **Modellschlüssel**. Schlüssel sind unveränderlich und pro Workspace eindeutig. Sie bestehen aus 1–128 Kleinbuchstaben, Ziffern, `-` oder `.` und beginnen mit einem Buchstaben oder einer Ziffer (`^[a-z0-9][a-z0-9.-]{0,127}$`). Modelldarstellungen haben kein `id`-Feld. Andere Ressourcen verwenden IDs mit einem Präfix für den Ressourcentyp, etwa `ap_…` für einen Agenten und `sk_…` für einen Skill. Revisionen haben eigene IDs.

Lies vor einer Änderung die aktuelle Ressource und merke dir ihren ETag. Sende genau diesen Wert als `If-Match`. Ein veralteter Wert führt zu `412`, ein fehlender Pflichtwert zu `428`. Gehe das [vollständige Beispiel für bedingte Updates](http.md#concurrency-control) durch und lies anschließend die Ressource erneut, um die Änderung zu prüfen.

Organisiere Agenten, Skills und Umgebungsvorlagen mit jeweils bis zu 32 `labels`. Filtere mit `?label=key:value`. Du kannst bis zu acht Selektoren angeben, die alle zutreffen müssen. Agenten- und Skill-Listen unterstützen außerdem `q` für eine Suche nach Name oder Beschreibung ohne Beachtung der Groß- und Kleinschreibung sowie `archived=true|false`. Die API-Darstellungen enthalten die IDs der Personen oder Konten, die die Ressource erstellt oder bearbeitet haben, und Zeitstempel. Das [Audit-Protokoll](identity.md#audit) erfasst Änderungen an Ressourcen.

## Anbieter

Ein Anbieter speichert die Konfiguration für ein Backend-Konto. Wähle die Kategorie passend zur Aufgabe:

| Kategorie     | Verwendung                                               |
| ------------- | -------------------------------------------------------- |
| `model`       | [Modellinferenz](models.md)                              |
| `web`         | [Websuche und Scraping](tools.md#web-search-and-scrape)  |
| `environment` | [Ausführungsumgebungen](environments.md)                 |
| `connector`   | [Connector-Verbindungen](tools.md#composio-connections)  |
| `memory`      | [Eintragsspeicher](standalone-memory.md#record-memories) |
| `browser`     | [Verwaltete Browserkonten](browsers.md)                  |

1. Öffne **Workspace settings → Providers**, wähle die Kategorie und füge einen Anbieter des benötigten Typs hinzu.
2. Gib die Konfiguration und die Zugangsdaten ein. Console erstellt das Formular anhand von `GET /api/v1/provider-types/{kind}`. Die Antwort enthält JSON-Schemas für Konfiguration und Zugangsdaten, Anforderungen an die Zugangsdaten und Links zur Einrichtung. Modellanbietertypen beschreiben zusätzlich APIs und Einstellungen. Webanbietertypen listen Operationen auf. Typen für Ausführungsumgebungen beschreiben Vorlagenkonfigurationen und die unterstützten Lebenszyklusfunktionen.
3. Speichere den Anbieter und verwende seine ID, wenn du das abhängige Modell, die Verbindung, die Vorlage oder den Speicher erstellst. API-Clients legen den Anbieter unter `/{kind}-providers` mit `type`, `name`, `config` und den für diesen Anbietertyp erforderlichen Zugangsdaten an.
4. Führe den Anbietertest aus, sofern der Typ ihn unterstützt, und teste anschließend den eigentlichen Arbeitsablauf. `POST …/{provider_id}/test` erfordert `run` und gibt `succeeded`, `failed` oder `unsupported` zurück. Wenn der Verbindungstest erfolgreich ist, prüfe die Ressource in einem echten Agenten-Run. So überprüfst du die Berechtigungen entlang des gesamten Ablaufs.

Das Ergebnis `unsupported` bedeutet, dass für den Typ kein Verbindungstest verfügbar ist. Prüfe ihn in einem Run. Webanbietertypen bieten keinen Verbindungstest. Bei Ausführungsumgebungen unterstützt nur Docker einen Test: Service prüft die Erreichbarkeit der Engine, ohne Ressourcen anzulegen. Modellanbietertypen nutzen die jeweils definierte Verbindungsprüfung. Speicheranbieter fragen eine Seite eines Namespace ab, den kein Speicher verwendet.

Beachte beim Wechseln von Zugangsdaten oder beim Umzug eines Endpunkts diese Regeln:

- Service speichert Zugangsdaten verschlüsselt. Du kannst sie nur schreiben, und die API-Darstellung gibt nur `credential_configured` zurück. Bei einem `PATCH` ersetzt ein mitgesendeter Wert für `credential` die bisherigen Zugangsdaten, `null` entfernt sie und ein ausgelassenes Feld lässt sie unverändert.
- Wenn du `config` änderst, etwa die Basis-URL, bleiben nicht mitgesendete Zugangsdaten und zusätzliche Header für Modellanbieter erhalten. Auch ein leeres `extra_headers` lässt gespeicherte Werte unverändert. Setze einen bestimmten Header auf `null`, um ihn zu entfernen. Die neue Konfiguration muss die beibehaltenen Zugangsdaten und Header-Namen zulassen.
- Endpunkte müssen die [Regeln für ausgehende Anfragen](configuration.md#outbound-requests) der Bereitstellung erfüllen. Unverschlüsseltes HTTP erfordert eine explizite Freigabe der Origin. Diese Regeln erlauben private IP-Adressen. Setze Netzwerkbeschränkungen an der Infrastrukturgrenze deiner Bereitstellung durch.

Deaktiviere einen Anbieter mit `PATCH {"enabled": false}`, um jede neue Nutzung zu verhindern. Service verwaltet die bereits vorhandenen Ausführungsumgebungen des Anbieters weiter. Um einen nicht verwendeten Anbieter zu entfernen, öffne den Bearbeitungsdialog, wähle **Delete** und bestätige. Dadurch werden die lokale Konfiguration und die Zugangsdaten in Service dauerhaft entfernt. Das Konto beim externen Anbieter und dessen eigene Ressourcen bleiben erhalten. Verweise aus Ressourcen, aufbewahrten Konfigurationen oder ausstehenden Bereinigungen verhindern das Löschen mit `provider_in_use`. Deaktiviere den Anbieter in diesem Fall. Unter [Anbieter für Ausführungsumgebungen](environments.md#providers) siehst du vor dem Löschen, welche Vorlagen und Umgebungen auf den Anbieter verweisen.

## Zugangsdaten für ausgehende Anfragen

Eine solche Zugangsdatenressource speichert ein statisches Token für kontrollierte HTTPS-Anfragen aus Envd. Sie gehört zu einem Workspace und hat eine ID der Form `ecred_…`. Zum Anlegen, Bearbeiten, Rotieren und Widerrufen brauchst du `write` im Workspace. Service speichert die Werte verschlüsselt. Du kannst sie nur schreiben; Abfragen liefern nur Metadaten und Versionen.

Öffne in Console **Capabilities → Credentials**. Wähle **Add credential**, um eine Token-Ressource anzulegen. Auf ihrer Detailseite kannst du Metadaten bearbeiten, das Token rotieren und prüfen, in welchen Envd-Sessions die Zugangsdaten angewendet wurden. **Configuration** zeigt die unveränderlichen Domains und bietet die Aktion zum Widerrufen. Die Token-Felder sind beim Öffnen leer und werden beim Schließen geleert. Gespeicherte Werte lassen sich nicht wieder auslesen. Nach erfolgreichem Speichern zeigt Console die in Service hinterlegte Version an. **Sync active Sessions** fordert einen asynchronen Wiederholungsversuch an. Inaktive Envd-Sessions bleiben ohne Verbindung. Solange die Statusansicht geöffnet ist, aktualisiert sie sich alle zehn Sekunden. In der Detailansicht der Ausführungsumgebung gibt es ebenfalls einen Abschnitt **Credentials**. Klappe ihn auf, um die Verweise auf Zugangsdaten und den Anwendungsstatus für diese Umgebung zu prüfen.

1. Erstelle die Ressource mit `POST /api/v1/egress-credentials`. Übergib `name`, bei Bedarf `description`, sowie `allowed_hosts` und `value`. Bei den erlaubten Hosts sind ausschließlich exakte ASCII-DNS-Namen wie `api.github.com` zulässig. URLs, IP-Adressen und Platzhalter sind ausgeschlossen. Das Token muss 1–8192 UTF-8-Bytes umfassen und darf keine ASCII-Steuerzeichen enthalten.
2. Lies die Ressource und merke dir ihren ETag. Ändere Name oder Beschreibung mit `PATCH /api/v1/egress-credentials/{id}` und `If-Match`. Die erlaubten Hosts sind ab der Erstellung festgelegt. Für andere Hosts legst du eine neue Ressource an.
3. Rotiere das Token mit `PUT /api/v1/egress-credentials/{id}/value`, `If-Match` und `{"value": "<new token>"}`. Die Antwort enthält `202` und die neue `credential_version`. Änderungen an den Metadaten ändern nur die gewöhnliche `version`.
4. Widerrufe die Zugangsdaten mit `POST /api/v1/egress-credentials/{id}/revoke` und `If-Match`. Service entfernt den gespeicherten Wert und markiert die Ressource dauerhaft als widerrufen. Wenn du wieder Zugangsdaten brauchst, lege eine neue Ressource an. Die widerrufene Ressource lässt sich weder wiederherstellen noch endgültig löschen.

Prüfe mit `GET /api/v1/egress-credentials/{id}/sessions`, ob die Zugangsdaten in den einzelnen Envd-Sessions angewendet wurden, oder nutze `GET /api/v1/environments/{id}/credential-sessions` für eine einzelne Ausführungsumgebung. Verwende zum Blättern `next_cursor`, ohne die abgefragte Ressource zu wechseln. `applied` bedeutet, dass die zuletzt bestätigte Version mit der erfassten Envd-Session übereinstimmt. Ob die Verbindung aktuell online ist, wird dabei nicht geprüft. `pending` und `retry` beziehen sich auf eine laufende, nachverfolgte Ausführung. `on_next_use` wartet auf die nächste Anbindung und `on_create` darauf, dass Envd die Session anlegt. `unknown` bedeutet, dass sich die aktuelle Session nicht bestätigen lässt. Ein Widerruf gilt in einer Session erst als bestätigt, wenn dort die widerrufene Version angewendet wurde.

`POST /api/v1/egress-credentials/{id}/sync` erfordert `write` im Workspace und antwortet mit `202`, nachdem die für aktive Envd-Sessions zuständigen Instanzen zur erneuten Versionsprüfung aufgefordert wurden. Der Aufruf funktioniert für aktive und widerrufene Ressourcen, ändert keine Ressourcenversion, braucht kein `If-Match` und lässt inaktive Envd-Sessions getrennt. Verfolge den Fortschritt über die oben genannten Endpunkte für den Anwendungsstatus.

Ein `202` bestätigt, dass Service die Rotation oder den Widerruf gespeichert und die asynchronen Updates der Envd-Sessions in die Warteschlange gestellt hat. Widerrufe kompromittierte Tokens auch direkt beim externen Anbieter. Die Plattform-Tools für Agenten und der Management-MCP-Server gewähren keinen Schreibzugriff auf Zugangsdaten. Über MCP lassen sich nur Metadaten abfragen.

Um Zugangsdaten für einen Agenten auszuwählen, öffne in seinem Editor **Environment → Default Session configuration**. Konfiguriere den kontrollierten ausgehenden HTTPS-Zugriff, die erlaubten Ziele und eine Zugangsdatenbindung, etwa `GH_TOKEN` für `api.github.com`. Wenn du eine Positivliste verwendest, muss jede Domain, für die Zugangsdaten gesetzt werden, auch als Ziel erlaubt sein. **Agent usage preview** zeigt die Variable und einen Beispielbefehl. Speichere den Agenten, um die Standardwerte für neue primäre Umgebungsbindungen zu veröffentlichen. Bestehende Bindungen in Unterhaltungen behalten ihre eigene Konfiguration. Mit **Edit Session JSON** kannst du weitere Session-Einstellungen bearbeiten und den Entwurf vor dem Speichern aktualisieren. Beim Import eines Agenten in einen anderen Workspace musst du dort verfügbare Zugangsdaten auswählen.

Öffne bei einer bestehenden Unterhaltung **Session configuration** an der eingebundenen Ausführungsumgebung, um die dauerhafte Bindung zu prüfen oder zu bearbeiten. Zum Speichern brauchst du `run` im Workspace. Die Änderung gilt für spätere Runs. Ein bereits angenommener Run behält seine Konfiguration. Ein neuer Run kann die Session-Richtlinie erst ersetzen, wenn keine laufende Aufgabe die Bindung mehr verwendet. Bei Konflikten bleibt dein Entwurf erhalten. Lade die aktuelle Version, vergleiche sie mit deinem Entwurf und speichere dann gezielt. Klappe in den Run-Details **Environments and memory → Captured Session configuration** auf, um die für diesen Run übernommenen Verweise zu prüfen. Neben dem gespeicherten Snapshot des Runs zeigt Console zum Vergleich die aktuelle Version der Zugangsdatenressource an.

Jede Statusseite enthält unter `summary` Zähler für die gesamte Sammlung. Console zeigt sie oberhalb der seitenweise aufgeführten Verweise an. Jede Bindungsversion zählt einmal, auch wenn sie mehrere Variablen enthält. Sie zählt erst als bestätigt, wenn alle ausgewählten Verweise angewendet wurden. Die Zähler unterscheiden auch zwischen ausstehender aktiver Synchronisierung, Wiederholungsversuch, nächster Nutzung, Erstellung und unbestätigtem Zustand. Die Zähler prüfen nicht, ob die Verbindungen zu den Envd-Sessions bestehen.
