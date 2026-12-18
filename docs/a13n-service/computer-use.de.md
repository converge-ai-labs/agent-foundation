---
title: Mit einem Desktop arbeiten
description: Stelle grafische Linux- oder Cloud-Desktops für Agenten in Service bereit, wähle Pixelkoordinaten oder relative Positionen und übernimm in Console live die Desktop-Steuerung.
---

Richte zuerst einen [Provider und eine Vorlage für die Ausführungsumgebung](environments.md) ein. Bereite dann einen Desktop vor, den dein Deployment unterstützt. Aktiviere die Computer-Tools erst, wenn du die Bildschirmbeobachtung und die erforderlichen Berechtigungen geprüft hast. Hier erfährst du, wie der Agent mit dem Desktop arbeitet und wie du die Steuerung übernimmst. Für die reine Browserautomatisierung gibt es eine eigene [Browser-Anleitung](browsers.md).

## Computer Use (Desktop-Steuerung)

Für eine Desktop-Aufgabe brauchst du eine kompatible grafische Umgebung, das aktivierte Toolset **Computer** des Agenten und die passenden Computer-Berechtigungen für den Thread-Mount. Bereite zuerst den Desktop vor und aktiviere dann die Beobachtung oder die Interaktion.

### Einen Docker-Desktop erstellen

1. Konfiguriere beim Docker-Provider **Environment operation channel** und **Host access address**. Die Worker müssen diese Adresse und den von Docker zugewiesenen Port erreichen können. Der Zugriff auf die Docker Engine läuft über eine separate Verbindung.
2. Erstelle eine Docker-Vorlage und wähle **Desktop environment**. Diese Voreinstellung legt das Desktop-Image und die Ausführung über HTTP fest und setzt einen betriebsbereiten Desktop voraus.
3. Wähle die Vorlage als Standardumgebung des Agenten aus oder erstelle eine Instanz und füge sie einer Unterhaltung hinzu.
4. Sobald die Instanz läuft, wähle unter **Environments and memory** die Option **Check desktop**. Erteile dann die unten beschriebenen Berechtigungen.

Verwende die Loopback-Adresse oder eine ausdrücklich als vertrauenswürdig eingestufte private HTTP-Route mit der passenden Richtlinie für ausgehenden Netzwerkzugriff. Für andere Hostnamen musst du die IP-Adresse explizit angeben, an der der Dienst lauscht. Setze bei einem eigenen grafischen Image, das mit Envd über HTTP kompatibel ist, `execution: "envd_http"` und `desktop: true`. Um den Desktop selbst zu steuern, brauchst du zusätzlich eine vom Browser aus erreichbare Route zum Viewer. Wie du sie einrichtest, erfährst du weiter unten.

### Vercel-Desktops automatisch einrichten

1. Füge einen Vercel-Provider mit einem Zugriffstoken hinzu. Wähle **Load Vercel teams** und dann ein Team und ein Projekt aus, auf die das Token Zugriff hat.
2. Erstelle eine Vorlage mit **Desktop environment → Automatic Envd**.
3. Erstelle eine Instanz. Die Installation kann auf jedem neuen Zielsystem mehrere Minuten dauern. Console zeigt die aktuelle Phase und die verstrichene Zeit an. Wenn du die Seite verlässt, kannst du den Fortschritt später unter **Environment instances** prüfen.
4. Sobald der Desktop bereit ist, prüfe die Vorschau und erteile dem Agenten die nötigen Berechtigungen.

Verwende ein Token mit Berechtigungen für den gesamten Lebenszyklus der Sandbox und einer für den unbeaufsichtigten Betrieb geeigneten Gültigkeitsdauer. Service installiert die Komponenten direkt in der endgültigen, persistenten Ubuntu-Sandbox. Wird der Erstellungsprozess erneut aufgerufen, behält die Sandbox ihre Identität. Eine temporäre Build-Sandbox oder ein Snapshot zur Vorbereitung entfällt. Alternativ kannst du einen bestimmten eigenen Snapshot mit vorinstallierten Komponenten verwenden. Für native Snapshots zum Stoppen und Fortsetzen gelten weiterhin eigene Lebenszyklusberechtigungen.

### Beobachtung und Interaktion aktivieren

1. Aktiviere das Toolset **Computer** des Agenten und speichere die Änderung. Die Freigaberegeln für einzelne Tools gelten weiterhin.
2. Öffne unter **Environments and memory** die **Computer permissions** des Mounts. Erlaube die Beobachtung für Screenshots oder die Interaktion für Maus- und Tastatureingaben.
3. Bitte den Agenten in einer neuen Nachricht, den Bildschirminhalt zu beschreiben. Klappe die Arbeitsschritte auf und wähle beim Beobachtungsschritt **View screenshot**.
4. Prüfe bei einer interaktiven Aufgabe anhand des nächsten Screenshots, ob sich die Anwendung wie gewünscht verändert hat.

Standardmäßig sind die Computer-Berechtigungen deaktiviert. Änderungen gelten für neu angenommene Runs, auch für den Mount `workspace`. Die Betriebsbereitschaft des Desktops prüfst du separat: **Check desktop** testet eine laufende Instanz, ohne Bildschirminhalte zu erfassen, Eingaben zu senden oder Berechtigungen zu erteilen. Gestoppte Instanzen bleiben gestoppt. Ein gespeicherter Screenshot zeigt den Stand zum Zeitpunkt des jeweiligen Schritts. Für die Live-Ansicht öffnest du die Desktop-Steuerung.

API-Clients aktualisieren einen Mount mit `PATCH /api/v1/threads/{thread_id}/environments/{name}` und dem ETag des Threads. Dieser Request-Body erlaubt nur die Beobachtung über Computer:

```json
{"permission_ceiling":{"operations":["environment.computer.describe","environment.computer.observe","environment.computer.zoom"]}}
```

Die Aktionsliste ersetzt sämtliche bisherigen Berechtigungen. Gib auch die Datei- und Ausführungsaktionen an, die du beibehalten möchtest. Die Voreinstellungen in Console erhalten diese Berechtigungen automatisch. Die Computer-Berechtigungen regeln den Zugriff über die Computer-Tools. Für die Shell und andere Tools gelten eigene Berechtigungen.

### Berechtigungen für native Barrierefreiheits-APIs

Das Computer-Toolset kann semantische Informationen auslesen und bietet mit `computer_ax`, `computer_uia` und `computer_atspi` drei Tools, die jeweils mehrere Aktionen für Änderungen bündeln. Ermittle mit `computer_accessibility_describe` das Backend und prüfe, welche Funktionen das Zielsystem tatsächlich unterstützt. Kontrolliere jede Änderung durch erneutes Auslesen oder anhand eines Screenshots. Ob das native Backend bereit ist, ist unabhängig von den Berechtigungen.

Die Berechtigung zur Beobachtung umfasst die sieben Leseaktionen `environment.computer.a11y_*`. Um einzelne Änderungen innerhalb der gruppierten Tools zu erlauben, gib in der Berechtigungsobergrenze des Mounts die jeweiligen Plattformaktionen frei, etwa `environment.computer.uia_invoke` oder `environment.computer.atspi_do_action`. Gespeicherte Verweise auf Knoten und Textbereiche bleiben an den ursprünglichen Mount und die jeweilige Ausführung gebunden. Fehlt ein Knoten in einem größenbeschränkten Ergebnis, prüfe zuerst, ob das Ergebnis vollständig ist.

Für semantische Lesezugriffe und Änderungen gelten bei einer Übernahme dieselben Zugriffsregeln wie für andere Computer-Aufrufe. Nach der Rückgabe der Steuerung braucht der Agent für eine native Änderung einen aktuellen Screenshot und eine anschließende Entscheidung des Modells. Semantische Lesezugriffe, Projektionen und das Auslesen des Zustands nach einer Änderung ersetzen diesen Screenshot nicht. Bleibt das Ergebnis einer nativen Änderung unklar, gleiche vor einem erneuten Versuch den tatsächlichen Zustand ab.

### Koordinatenmodus für Computer

Wenn das Modell relative Positionen liefert, ergänze die Agentenkonfiguration um diesen Abschnitt:

```json
{"toolsets":{"computer":{"enabled":true,"config":{"coordinate_space":"normalized_1000"}}}}
```

Übergib Positionswerte von 0 bis 1000 direkt. Die Tools rechnen sie in Pixelkoordinaten des Screenshots um, auch für Start- und Endpunkt einer Ziehbewegung. Für Modelle, die Pixelkoordinaten liefern, gilt der Standardmodus `pixels`. Scrollstrecken und Tastatureingaben bleiben unverändert. Prüfe nach jeder Aktion das Ergebnis in der Anwendung.

### Voraussetzungen für den Desktop-Zugriff

Aktiviere im Rezept `desktop: true` und `desktop_assistance: true`, damit du den Desktop in Console ansehen und interaktiv steuern kannst. Konfiguriere die Computer-Tools des Agenten und die Mount-Berechtigungen separat. Soll der Agent ausdrücklich um Unterstützung bitten können, kann deine Anwendung dafür ein eigenes Tool bereitstellen. Richte anhand der [Provider-Anleitung](../environments/providers.md) einen kompatiblen Endpunkt für desktop-access v2 ein.

Konfiguriere für Docker `desktop_viewer_url`, etwa `wss://desktop.example/{container_id}/websockify`. Leite die Verbindung an Port 6081 des jeweiligen Containers weiter. Diese Browserroute richtest du zusätzlich zum Zugriff auf Engine und Envd ein. Unverschlüsseltes WS ist nur über Loopback zulässig. E2B benötigt eine automatisch vorbereitete oder eine eigene kompatible Desktop-Vorlage. Die unveränderte Standardvorlage `desktop` reicht dafür nicht aus. Andere Provider verwenden ihren vorbereiteten Supervisor und providerspezifische Routen. Das Öffnen des Viewers startet die Umgebung nicht und verlängert ihre Laufzeit nicht.

### Desktop-Steuerung übernehmen und zurückgeben

1. Wähle in einer interaktiven Unterhaltung das Symbol **Desktop** neben **Browser**. Rechts öffnet sich automatisch eine schreibgeschützte Ansicht des ausgewählten Umgebungs-Mounts.
2. Wähle **Take control**, um den Eingabekanal für Computer zu reservieren. Service blockiert nachfolgende Computer-Aufrufe und schaltet deine Eingaben nach der Autorisierung frei. Bereits zugelassene Aufrufe können noch abgeschlossen werden und dabei auch Eingaben senden.
3. Arbeite auf dem Desktop weiter. Dateioperationen, Shell, Prozesse, Skripte, andere Desktops und die Modellaufrufe des Agenten laufen parallel weiter.
4. Wenn du den Desktop während der Lease nutzt, verlängert Console die Lease kurz vor Ablauf. Bei Inaktivität warnt dich Console, bevor die Steuerung ausläuft. Nutze den Desktop oder wähle **Renew control**, um fortzufahren. Die Lease gilt standardmäßig fünf Minuten. Betreiber konfigurieren den Standardwert und die Grenzen für die angeforderte Dauer über `control.desktop_control_seconds`, `control.desktop_control_min_seconds` und `control.desktop_control_max_seconds`.
5. Wähle zum Abschluss **Return control**. Service entzieht dir den Eingabezugriff und prüft, ob alle gedrückten Tasten und Maustasten wieder freigegeben sind. Erst dann öffnet Service den Computer-Kanal erneut.

Wenn du den Viewer oder die Seite schließt, trennst du nur die Verbindung dieses Viewers. Du behältst die Steuerung, bis du sie ausdrücklich zurückgibst oder die Lease abläuft. Die kurzlebigen Verbindungsberechtigungen werden unabhängig von deiner Lease erneuert. Jeweils nur eine Identität kann einen nativen Desktop steuern, auch wenn mehrere Umgebungsaliase oder Threads auf denselben Desktop verweisen. Schreibgeschützte Ansichten bleiben voneinander unabhängig. Die Browsersteuerung hat einen eigenen Lebenszyklus.

Jede reguläre Modellanfrage enthält für bekannte Mounts nativer Desktops die Information, ob Computer-Aufrufe aktuell zugelassen sind. Berechtigungen und Betriebsbereitschaft werden separat ausgewiesen. Erkennt der Agent, dass ein Mensch die Steuerung hat, kann er mit `computer_notify(alias="workspace")` eine Benachrichtigung für die Rückgabe anfordern, ohne eine gesperrte Aktion zu versuchen. Ein während der Übernahme blockierter Computer-Aufruf registriert dieselbe Benachrichtigung automatisch.

Service fasst mehrfache Anmeldungen pro Thread und Übernahme zusammen. Ist die Steuerung bereits zurückgegeben, liefert die Anmeldung `already_available` und gilt nicht für künftige Übernahmen. Der Agent kann ohne regelmäßige Statusabfragen andere Aufgaben erledigen oder seinen Gesprächsschritt beenden. Sobald die Übernahme endet, erhalten berechtigte Aufrufer über den bestehenden Posteingang jeweils eine Nachricht. Das gilt auch, wenn die Übernahme abgebrochen wurde, bevor Eingaben freigeschaltet waren. Eine spätere Übernahme löscht das Ereignis nicht.

Die Nachricht fordert den Agenten auf, den aktuellen Zugriff auf Computer zu prüfen. Der Desktop kann inzwischen wieder belegt sein. Für eine spätere Übernahme muss sich der Agent erneut anmelden. Bevor er Eingaben sendet, muss er den aktuellen Desktop beobachten und das Modell erneut entscheiden lassen. Frühere Gesten werden nicht wiederholt. Ein bereits abgeschlossener untergeordneter Thread wird nicht neu gestartet. Ausstehende Fragen und Freigaben erfordern weiterhin den üblichen vollständigen Satz an Antworten.

Solange unklar ist, ob der Eingabezugriff des menschlichen Viewers entzogen und alle gedrückten Tasten freigegeben wurden, bleibt der Computer-Zugriff bis zur Klärung gesperrt. Fehlgeschlagene oder aufgegebene Computer-Aufrufe des Agenten verzögern die Übernahme nicht. Die Sperre gilt für verwaltete Computer-Aufrufe, auch innerhalb von CodeAct. Andere Prozesse im Gastsystem, über die Shell gestartete UI-Automatisierungen und unabhängige Clients laufen weiter.

### Desktop-Steuerung aktualisieren

[Anleitung für das koordinierte Desktop-Upgrade](upgrade-notes.md#desktop-control-cutover).

### Sprites-Desktops automatisch einrichten

1. Füge einen Sprites-Provider mit seiner Organisation und einem Token hinzu. Das Token muss das Setzen von Eigentümerkennzeichnungen, die Ausführung, das Löschen und das Konfigurieren von URLs erlauben.
2. Erstelle eine Vorlage und aktiviere **Desktop environment**.
3. Erstelle eine Instanz. Auf jedem neuen Sprite werden Envd, die Desktop-Abhängigkeiten und Chrome installiert. Console zeigt den Fortschritt an. Du kannst ihn später prüfen oder die Installation nach einem bestätigten Fehlschlag erneut starten.
4. Sobald der Desktop bereit ist, wähle **View desktop** für eine Momentaufnahme. Für den interaktiven Zugriff nutzt du die Desktop-Steuerung in einer Unterhaltung.

Ein vorhandener Sprite behält Dateien und Installation im Ruhezustand. Bei einem neuen Sprite läuft die Installation erneut. Schlägt sie fehl, bleibt das verwaltete Zielsystem erhalten, bis du die Installation erneut anstößt oder das Zielsystem löschst. Sprites bietet keinen expliziten Stoppbefehl. Für den Browserzugriff kommen kurzlebige Berechtigungen und VNC-Authentifizierung zum Einsatz. Das Cloud-API-Token bleibt in Service.
