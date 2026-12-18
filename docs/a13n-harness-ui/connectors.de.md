---
title: Connectors
description: Verbinde externe Dienstkonten wie GitHub einmal mit Harness UI und nutze sie in interaktiven WebUI-Chats und automatisierten Bot-Workflows.
---

Connectors stellen instanzweit Konten und Tools für WebUI-Gespräche und den [Bot](bot.md) bereit. Jede Verbindung hat eigene Einstellungen, private Zugangsdaten und einen eigenen Status. Du kannst mehrere Konten desselben Typs verbinden. Terminalgespräche, Live und untergeordnete Agents erhalten Connector-Tools nicht automatisch.

## GitHub verbinden

1. Öffne **Settings → Connections → Connectors**.
2. Wähle **Add connection → GitHub**, benenne das Konto und klicke auf **Continue**. Wenn du vorher abbrichst, wird kein Konto angelegt.
3. Öffne **Create a personal access token**, wenn du ein Token benötigst. Wähle Repository- und Organisationsberechtigungen für die Arbeit, die du erlauben willst.
4. Gib das Token ein und wähle **Save connection**. Damit schließt du die Einrichtung ab und der Dialog schließt sich.
5. Sende gezielt eine neue Nachricht, um die Verbindung zu nutzen. Ein laufender Run behält die beim Start erfassten Tools.

Unter Connections stehen deine gespeicherten Konten zuerst, jeweils mit eigenem Bereitschaftsstatus. Lässt du die Einrichtung eines neuen Kontos offen, wähle **Keep for later** oder **Remove connection**. Bei einem behaltenen Konto kannst du mit **Continue setup** fortfahren.

Token-Typ, Freigabe durch die Organisation und GitHub-Berechtigungen bestimmen, welche Vorgänge möglich sind. Das Speichern legt die Konfiguration lokal ab. Prüfe die Verbindung anschließend gezielt über **Test connection** im Kontomenü. Die Verbindungsdetails für GitHub sind beim Anbieter hinterlegt; im Setup gibst du nur dein Token an.

Beim ersten Speichern muss das Token-Feld ausgefüllt sein. Führende und nachstehende Leerzeichen werden entfernt, Steuerzeichen abgewiesen. Ein leeres Feld behält ein bereits gespeichertes Token bei. **Saved** weist auf ein gespeichertes Token hin; **Remove saved token** entfernt es. Ersetzen und Entfernen lassen sich nicht gemeinsam absenden. Zugangsdaten liegen im Klartext in der privaten Datenbank der Instanz und sind über die Dateisystemrechte des Hosts geschützt. Füge Tokens weder in Chats noch in Agent-Anweisungen oder Tool-Aufrufe ein.

Der GitHub-Connector stellt MCP-Tools bereit. Er fragt keine Benachrichtigungen ab, erzeugt keine automatischen Bot-Eingaben und enthält keine eigene GitHub-OAuth-Anwendung.

## Linear oder Notion verbinden

1. Wähle unter **Settings → Connections → Connectors** **Add connection → Linear** oder **Notion**, benenne das Konto und fahre fort.
2. Wähle **Connect** und bestätige im Browser den Zugriff. Bei blockiertem Pop-up nutze **Continue authorization**. Die Autorisierung wird privat in dieser Instanz gespeichert; Tokens werden automatisch aktualisiert.
3. Wähle erst **Test connection**, um die MCP-Verbindung separat zu prüfen, und dann **Done**. Sende eine neue Nachricht, damit der Run die Tools der Verbindung erfasst.

Linear erlaubt standardmäßig Lesen und Schreiben. Um den Modus zu wechseln, öffne die Kontoeinstellungen, setze **Access** auf `read_only` oder `read_write` und wähle **Save settings**. Öffne dann **Edit connection** und autorisiere den Zugriff erneut. Der Lesemodus nutzt den schreibgeschützten Endpunkt und genau den Scope `read`; der Lese-/Schreibmodus nutzt den Standardendpunkt und die ermittelten Scopes. Jeder Moduswechsel löscht die bisherige lokale Autorisierung. Sende nach dem Autorisieren eine neue Nachricht, damit die gewählten Tools erfasst werden. Notion fordert ermittelte Scopes an und hat keinen lokalen Lesemodus-Schalter. Prüfe die Zustimmungsseite und die Workspace-Berechtigungen. Beide Integrationen deklarieren keine automatischen Ereignisse oder Bot-Starts. GitHub verwendet weiterhin ein PAT.

Nutze **Reconnect**, wenn die Autorisierung abläuft oder sich eine Aktualisierung nicht sicher abschließen lässt. **Disconnect** löscht die lokale Autorisierung. Wenn du ein noch nicht abgeschlossenes Setup schließt, wird die ausstehende Anmeldung abgebrochen. Eine abgeschlossene Autorisierung bleibt gespeichert. Erstanmeldung und Wiederverbindung brauchen die WebUI. Diese Dienstanbieter nutzen denselben [DCR-OAuth-Dienst](mcp.md#oauth-authorization) wie gewöhnliche MCP-Ressourcen, ohne separate OAuth-Anwendung oder eigenen Token-Speicher.

## Connectors und MCP-Server

Connectors stehen für konkrete Dienste wie GitHub. Der jeweilige Anbieter definiert die Kontoeinrichtung. **Add connection** listet die installierten Dienstintegrationen auf.

Beliebige MCP-Server konfigurierst du separat unter [MCP-Server](mcp.md). Sie bleiben vom Agent ausgewählte Ressourcen und sind auch in der TUI nutzbar. Die Remote-MCP-Unterstützung im Connector-SDK ist eine Python-Bibliothek für die Entwicklung konkreter Dienstintegrationen.

## Tool-Zugriff des Agenten

Connector-Tools werden mit `list_connectors`, `list_connector_tools`, `discover_connector_tools` und `describe_connector_tool` gefunden und mit `call_connector_tool` ausgeführt. Jedes Konto nutzt seinen gespeicherten **Group name**, etwa `github` oder `work-github`. Die Beschreibung nennt das Konto. Beim Anlegen wird ein normalisierter Name vorgeschlagen, den du vor dem Fortfahren oder später unter **Manage → Account settings** ändern kannst. Gruppennamen müssen verbindungsübergreifend eindeutig sein. Sie beginnen mit einem Kleinbuchstaben und bestehen aus höchstens 32 Kleinbuchstaben, Ziffern und einzelnen Bindestrichen. Eine Änderung des Anzeigenamens ändert die Gruppe nicht. Nach einer Gruppenänderung benötigt der Agent einen neuen Run, um die Tools zu nutzen.

Bei einem Update erhalten bestehende Konten automatisch lesbare Gruppennamen, bei Bedarf mit numerischen Suffixen. Konto-IDs, Zugangsdaten und gespeicherte Einstellungen bleiben erhalten. Erfassungen aus der Zeit vor der Einführung expliziter Gruppennamen werden nicht unterstützt. Starte einen neuen Run.

Bei aktivem CodeAct kann ein Agent dieselben Aufrufe in `run_code` oder `run_program` abwarten. GitHub und andere auf der Remote-MCP-Bibliothek basierende Anbieter unterstützen diesen Weg. Vorgelagerte Methoden bleiben hinter `call_connector_tool` und werden nicht zu separaten Python-Funktionen. Andere Plugins deklarieren ihre eigene CodeAct-Richtlinie, die in den Suchergebnissen als `codeact_eligible` erscheint. Tool-Berechtigungen und Prüfungen des erfassten Kontos gelten weiter. Benötigt ein Aufruf eine nicht inline auflösbare Freigabe, verwende den gewöhnlichen Tool-Aufruf. CodeAct speichert keinen pausierten Python-Ausführungspunkt und wiederholt frühere Aufrufe nicht automatisch.

## Aus einem Gespräch heraus einrichten

Ein Agent kann eine Karte zur Verbindungseinrichtung anbieten. Das Angebot selbst nimmt keine Zugangsdaten an und legt weder ein Konto noch eine Setup-Sitzung an. Wähle ein bestehendes Konto oder **Add another account** und öffne denselben Dialog wie in den Einstellungen. Formulare werden außerhalb des Gesprächsverlaufs geöffnet. Bei einem einsatzbereiten Konto wird aus der Karte eine kompakte Bestätigung mit dem Link **Manage**.

Karten in normalen Chats bleiben außerhalb eingeklappter Arbeitsdetails sichtbar, auch wenn sie über CodeAct angeboten wurden. Der Bot veröffentlicht eine gezielt erzeugte Setup-Karte direkt im normalen Gespräch und lässt seinen internen Tool-Stream eingeklappt. Gäste mit geteiltem Zugriff können veröffentlichte Karten ansehen. Für die Instanzkonfiguration ist voller Zugriff auf die Arbeitsoberfläche nötig.

Eine erfolgreiche Einrichtung aktualisiert die gespeicherte Konfiguration. Sie startet keinen Run und wiederholt keine blockierte Operation. Sende gezielt eine neue Nachricht, sobald der Agent die Verbindung nutzen soll.

## Ändern, deaktivieren oder löschen

**Manage** im Kontomenü öffnet eine schreibgeschützte Verbindungsübersicht mit Hinweisen zu gespeicherten Zugangsdaten und allgemeinen Kontoeinstellungen. **Edit connection** öffnet den separaten Setup-Dialog; **Set up again** ist ebenfalls im Kontomenü verfügbar. Namen unterscheiden die Konten. Beim Deaktivieren werden neue Vorgänge gestoppt und ausstehende externe Eingaben zurückgehalten. Bereits ausgeführte Schreibvorgänge beim Anbieter bleiben bestehen. Beim Löschen werden private Zugangsdaten, Zustand und ausstehende Eingaben der Verbindung entfernt. Gelöschte IDs können nicht erneut verwendet werden.

Ändern das Setup oder ein anderer Browser gespeicherte Einstellungen, aktualisiert sich ein unbearbeiteter Einstellungsdialog automatisch. Ein bearbeiteter Entwurf bleibt erhalten und zeigt einen Konflikt an. Wähle vor dem Speichern **Reload saved settings**. Beim Schließen eines bearbeiteten Dialogs wird vor dem Verwerfen ungespeicherter Änderungen nachgefragt. Das GitHub-Setup öffnet sich nach einer Kontoänderung mit den aktuellen gespeicherten Einstellungen. Ein bereits offenes, veraltetes Setup weist Aktionen zurück. Wähle **Refresh status** und dann **Start again**, um es neu zu laden. Private Eingabefelder werden beim Absenden geleert. Bei unklarem Ergebnis einer Aktion prüfe mit **Refresh status** zuerst den Status und wiederhole die Aktion erst bewusst, wenn du den externen Zustand geprüft hast. Setup-Sitzungen laufen ab und überstehen keinen App-Neustart; gespeicherte Einstellungen bleiben erhalten.

Nur eine WebUI-App verwaltet Bot- und Connector-Laufzeit eines Datenverzeichnisses. Andere Apps können den gespeicherten Status einsehen, aber keine Kontovorgänge ausführen. Fehlt ein Plugin, bleiben dessen Verbindungsdaten erhalten und sind als nicht verfügbar markiert.

## Ereignisregeln und Zustellung an den Bot

Ein Plugin kann Ereignisse, Bedingungen und optional **Deliver external input to Bot** deklarieren. In den Einstellungen erscheinen die Bedingungen des Plugins als strukturierte Felder. Das Plugin entscheidet über Treffer; der Host wertet keine gemeinsame Regelsprache aus.

Erfassung und Auswertung laufen unabhängig davon, ob der Bot aktiv oder pausiert ist. Angenommene Eingaben gehen in die gemeinsame begrenzte Inbox des Bots. Ist der Bot aus oder pausiert, fehlt ein Model oder steht eine menschliche Entscheidung aus, wartet die Zustellung. Regeländerungen behalten bereits aufbewahrte Treffer. Beim Deaktivieren werden sie zurückgehalten, beim Löschen entfernt. Der GitHub-Anbieter deklariert keine Ereignisquelle.

## Einen vertrauenswürdigen Connector entwickeln

Importiere das öffentliche SDK aus `a13n_harness_ui.connectors`. Eine `Definition` liefert eine sichere Deklaration, Pydantic-Validatoren für Konfiguration und Bedingungen sowie einen asynchronen Kontext, der einen `Controller` liefert. Der Controller stellt Status, optionales Setup, native Capability samt Erfassung, Dienste und einen Producer pro Konfigurationsgeneration bereit. Registriere explizite Definitionen über `HarnessUiIntegrations(connectors=(definition,))` oder veröffentliche eine parameterlose Factory in der Python-Entry-Point-Gruppe `a13n_harness_ui.connectors`.

```toml
[project.entry-points."a13n_harness_ui.connectors"]
example = "example_connector:Example"
```

Verwende den gebundenen Kontext für private Zugangsdaten, abgegrenzten Zustand, atomare Commits von Zustand und Eingaben sowie typisierte Dienstabfragen. Führe externe I/O vor dem kurzen Commit aus. Hinterlege eine Codec-Version in deinem eigenen Zustandsdokument. Wird ein ausgewähltes Ereignis aufbewahrt, schreibe seine Eingabe und seinen Cursor gemeinsam fest. Bei einem abgelehnten Commit darf der Cursor nicht vorrücken. Berücksichtige die erfasste Konfigurationsversion und die eingestellte Richtlinie zur Bot-Zustellung.

Das Formularprofil unterstützt Objekte, Strings und Passwörter, Boolesche Werte, Zahlen, Enums, Nullable-Felder, Arrays und Zeilen sowie azyklische lokale Referenzen. Setze `writeOnly` für geheime Setup-Felder. Mit `readOnly: true` an der Wurzel des Konfigurationsschemas bleibt die Kontoübersicht sichtbar, während die Bearbeitung im Setup erfolgt. Optionale Formularhinweise sind `x-a13n-saved` (Array an der Wurzel mit JSON-Pointer-Pfaden gespeicherter Geheimnisfelder), `x-a13n-null-label`, `x-a13n-selected-label`, `x-a13n-empty-label` und `x-a13n-add-label` (Anzeigetexte auf Feldebene). Die Hinweise enthalten nur Angaben zum Vorhandensein und Anzeigetexte. Halte Zugangsdaten aus Status, Kontext, Erfassungen, Setup-Werten, Logs und für das Model sichtbaren Eingaben heraus. Schemas außerhalb dieses Profils werden als nicht verfügbar markiert.

Controller halten gemeinsame Ressourcen, bis noch zugelassene Haupt-Runs sie nicht mehr benötigen. Native Tools bleiben Capabilities pro Run. Der Hintergrund-Producer startet bei Konfigurationsänderungen neu. Setup-Aktionen werden ausdrücklich ausgelöst und nacheinander ausgeführt. Lesezugriffe sehen den aktuellen Step, ein optionaler Flow-Worker führt externe Wartevorgänge weiter. Schließe optionale Flow-Ressourcen nach einem Abbruch. Connector-Plugins laufen als vertrauenswürdiger Host-Python-Code im selben Prozess.

### Anzeigevorgaben

Alle Connectors nutzen dieselbe Kontoliste und denselben Setup-Renderer. In `Declaration` wählt das optionale `brand="github"` ein bekanntes Markenlogo, `logo_url="https://example.com/logo.png"` ein öffentliches Bild für einen nicht registrierten Dienst. Eine Frontend-Registrierung ist nicht nötig. Nutze eine beständige URL ohne Zugangsdaten; der Browser lädt sie ohne Referrer. Bei fehlenden, nicht unterstützten oder fehlerhaften Bildern erscheint ein Standardsymbol. Halte den Dienstnamen und seine Beschreibung kurz.

`SetupAction(icon="save", ...)` deklariert einen semantischen Hinweis. Unterstützt werden `edit`, `test`, `save`, `continue`, `done`, `refresh`, `open_url` und `copy`. Der Host wählt Symbol und Layout. Sekundäre `edit`- und `test`-Aktionen werden zu Symbolschaltflächen mit Tooltips und barrierefreien Beschriftungen. Primäre Aktionen und Bestätigungen behalten ihren Text. Bei unbekannten oder fehlenden Hinweisen bleibt der Text erhalten. URL- und Kopieraktionen verwenden standardmäßig ihr typspezifisches Symbol. Leite kein Verhalten aus Symbolen ab, lege keine Geheimnisse in Logo-URLs und verwende keine Aktions-IDs zur Auswahl der Darstellung. Zeige Berechtigungen, getrennte Ergebnisse für Speichern und Testen sowie Anweisungen zur Wiederherstellung an.

### Einen Dienst mit Remote MCP implementieren

Leite die Controller-Basisklasse von `a13n_harness_ui.connectors.remote_mcp.RemoteMcp` ab, um native Tools und typisierten programmatischen Zugriff wiederzuverwenden. Kombiniere sie mit einer `Definition`, die Dienstname, Konfigurationsmodell und Setup festlegt und deinen Controller aus `open()` liefert. Implementiere `connection(configuration)` so, dass es ein sicheres `ResolvedMcpRecipe` zurückgibt oder `None`, solange das Konto unvollständig ist. Lege Dienstendpunkt und Transportrichtlinie im Code fest und referenziere private Header über `McpPrivateValueSource`, damit Zugangsdaten nicht in das Rezept gelangen.

Die Bibliothek stellt native MCP-Erfassung, Capability-Erstellung, Auflösung von Zugangsdaten und Prüfungen von Konfigurationsgeneration und Aktivierungszustand bereit. Setze für DCR OAuth `oauth` im Remote-Rezept und verwende den App-eigenen OAuth-Dienst des gebundenen Kontexts. Nutze eine Setup-Aktion `oauth` für die gemeinsamen Autorisierungsbedienelemente. Linear und Notion zeigen diesen Weg, ohne Token-Speicherung oder Aktualisierung zu duplizieren. Ein Anbieter kann in seinem Rezept native Tools auswählen (`None` erlaubt alle, ein leeres Tupel keines), ohne Transportoptionen von MCP im Frontend freizugeben. Der [GitHub-Anbieter](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-harness-ui/a13n_harness_ui/connectors/github.py) zeigt eine konkrete Implementierung.

Der Controller veröffentlicht außerdem Version 1 eines typisierten `mcp`-Dienstes, ohne Zugangsdaten auszugeben:

```python
from a13n_harness_ui.connectors.remote_mcp import RemoteMcpService

service = context.service(
    "connector-account-id", "mcp", api_version=1, expected_type=RemoteMcpService
)
tools = await service.list_tools()
```

Der Anbieter prüft Aktivierungszustand, aktuelle Konfiguration und Tool-Auswahl intern. MCP-Tools für den Agenten laufen weiterhin über den nativen Transport und ToolSearch. Das [ausführbare Connector-Beispiel](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/harness-ui-connectors) zeigt Deklarationen, Setup, Plugin-eigene Regelauswertung und atomare Eingangsverarbeitung.
