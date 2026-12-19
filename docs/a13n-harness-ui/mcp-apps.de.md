---
title: Interaktive MCP Apps
description: Zeige interaktive Bedienelemente aus MCP-Tool-Ergebnissen in der WebUI an und richte für entfernte Bereitstellungen getrennte Sandbox-Origins ein.
---

MCP Apps machen aus Tool-Ergebnissen interaktive Karten in der WebUI. Ein Zähler kann zum Beispiel nach Abschluss des Agent-Runs auf Klicks reagieren und dabei dieselbe MCP-Serververbindung nutzen. Die Karten sind eine Ergebnisansicht, getrennt von der [Steuerung des Host-Browsers](host-browser.md#browse-on-the-host).

## Apps für ausgewählte Server aktivieren

Du brauchst eine funktionsfähige WebUI und einen MCP-Server, der Apps erzeugt. Nach der Aktivierung erscheinen interaktive Karten für MCP-Tools, die Metadaten unter `ui.resourceUri` und eine Ressource vom Typ `text/html;profile=mcp-app` bereitstellen. Das ist das Standardprofil für MCP Apps. Älteres MCP-UI-HTML wird nicht unterstützt.

1. [Füge den MCP-Server hinzu](mcp.md), und zwar unter `mcp/` im gewählten Konfigurationsverzeichnis. Notiere die genaue Ressourcen-ID.

2. Ergänze die ausgewählte Hauptdatei `a13n-harness-ui.yaml` um Folgendes und ersetze `mcp-counter` durch diese ID:

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
   ```

3. Führe `a13n-harness-ui config validate` mit derselben Konfigurationsauswahl aus. Behebe Konfigurationsfehler, bevor du fortfährst.

4. Starte die WebUI neu, öffne ein Gespräch und bitte den Agenten, das App-erzeugende Tool des Servers aufzurufen.

5. Prüfe, ob neben dem gewöhnlichen Tool-Ergebnis eine App-Karte erscheint. Fehlt sie, siehe [Fehlerbehebung](#troubleshooting).

Apps sind standardmäßig deaktiviert. In der WebUI stehen die ausgewählten Server allen Haupt- und untergeordneten Agents zur Verfügung, ohne dass du ihre YAML-Dateien bearbeiten musst. Bestehende Tool-Filter und Berechtigungen gelten weiter. Die TUI und der einmalige `run` verwenden ihre normale MCP-Auswahl.

Für einen Test ohne Konto bereite die [Entwicklungsumgebung im Quellcode-Checkout](installation.md#run-from-source) vor und führe im Wurzelverzeichnis des Repositorys Folgendes aus:

```bash
make mcp-apps-demo
```

Öffne die ausgegebene Anmelde-URL, starte ein Gespräch und sende `[mcp-app] Open the counter.` Aktiviere die Karte und klicke nach Abschluss des Agent-Runs auf **Add one**. Der Wert sollte sich ohne weiteren Gesprächsschritt ändern. Ctrl+C beendet die Demo und entfernt ihren temporären Zustand. Die Demo nutzt ein skriptgesteuertes Model und einen echten stdio-Server. Build-Voraussetzungen und die separate Servereinrichtung findest du im Checkout unter `examples/mcp-apps/README.md`.

## Öffnen und bedienen

Ein laufendes Ergebnis kann seine App sofort anzeigen. Im gespeicherten Verlauf zeigt **Open App** das aufbewahrte Originalergebnis an. Beim Öffnen wird weder der Tool-Aufruf wiederholt noch eine Serververbindung aufgebaut.

1. Wähle in der Host-Karte **Activate interactions**, um eine View mit aktiven Bedienelementen für diese Darstellung zu erstellen.
2. Nutze die Bedienelemente der App. Tool- und Ressourcenanfragen an denselben Server werden anhand der aktuellen Agent-Auswahl, der sichtbaren Tools und der Berechtigungen geprüft.
3. Ist eine Freigabe nötig, prüfe Server, Tool und genaue Argumente in der Host-Karte außerhalb des iframes. Gib den Aufruf dann frei oder lehne ihn ab.
4. Ist der Ausgang eines Vorgangs unklar, rufe mit **Check result** sein bestehendes Receipt ab. Wiederhole keinen möglicherweise bereits ausgeführten Schreibvorgang.

Bei Aufrufen durch die App blockiert `deny` den Aufruf, während `ask` eine Freigabe verlangt. Eine `review`-Regel erlaubt die Ausführung ohne Aufruf eines Prüfmodells oder eigenen Agent-Reviewers. Aufrufe durch den Agenten behalten ihre normale Prüfrichtlinie. Apps aus untergeordneten Runs brauchen außerdem ihre ursprüngliche Delegationsroute in der aktuellen Auswahl.

Eine App-Anfrage kann eine [menschliche Eingabe per MCP](mcp.md#human-input-from-mcp-servers) erfordern. Antworte in der Host-Oberfläche außerhalb des iframes, um den Vorgang fortzusetzen. Nur das vollständige Endergebnis kann als App-Snapshot gespeichert werden.

Die Lebensdauer hängt von der Aktion ab:

| Aktion                                                                            | Ergebnis                                                                                                      |
| --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| View schließen                                                                    | Beendet ihre Bedienelemente und offenen Bestätigungen. Bereits gestartete Vorgänge können noch fertig werden. |
| Neu laden und Open App wählen                                                     | Zeigt das gespeicherte Originalergebnis. Änderungen in der interaktiven View bleiben flüchtig.                |
| Erneut aktivieren                                                                 | Prüft die aktuellen Berechtigungen und erlaubt der App, den aktuellen Serverzustand zu lesen.                 |
| Run abschließen oder Browser trennen                                              | Eine geeignete vom Host gehaltene Serververbindung bleibt aktiv.                                              |
| Host herunterfahren, Verbindung schließen, Bindung aufheben oder Thread verwerfen | Beendet die Verbindung. Die WebUI stellt serverinternen Zustand nicht wieder her.                             |

Verbindungen haben kein Leerlauf-Timeout. Nach einem Serverabsturz werden der Server nicht automatisch neu gestartet und fachliche Aufrufe nicht erneut ausgeführt. Entfernst du einen allgemeinen MCP-Eintrag vom Agent, bleibt der Server verfügbar, solange er für Apps ausgewählt ist. Entfernst du die App-Auswahl, endet die App-fähige Bindung. Eine unabhängige allgemeine Auswahl folgt weiterhin `mcp.host_owned_servers`. Änderungen an der Auswahl greifen in späteren Runs.

## Kontext gezielt übernehmen

So nimmst du einen Wert aus einer App in einen Prompt auf:

1. Nutze die App-Aktion, die Text oder strukturierten Kontext anbietet.
2. Prüfe den Wert in der Host-Karte und wähle ihn aus.
3. Schreibe wie gewohnt eine Nachricht im Eingabefeld und sende sie.

Beim Senden werden genau die ausgewählten Werte der eingebundenen Apps im Gespräch des aktuellen Browser-Tabs erfasst. Nicht ausgewählter Kontext bleibt außen vor. Veraltete oder fehlende Auswahlen führen zu einer sichtbaren Fehlermeldung. Jeder Wert ist auf 64 KiB begrenzt; pro Eingabe sind bis zu acht Views möglich. Bei regulären Prompts erhält das Model externe Daten mit Quellenangabe. Steering-Nachrichten enthalten keinen App-Kontext.

Eine App kann auch eine eigene Nachricht vorschlagen. Prüfe Text und Ziel, bevor du außerhalb des iframes **Send once** oder **Decline** wählst. Eine App eines untergeordneten Runs schlägt die Übergabe an das zuständige Hauptgespräch vor. Wenn es gerade arbeitet, lehnt es den Vorschlag sofort ab. Dein Entwurf im Eingabefeld bleibt erhalten. Ist die Antwort unklar, prüfe das Receipt, bevor du weiter vorgehst.

## Externe Links

Prüfe das in der Host-Karte angezeigte Ziel und klicke dann auf den Link. Der Host öffnet bestätigte HTTP(S)-Links in einem neuen Tab ohne Rückzugriff auf die Arbeitsoberfläche. Links mit eingebetteten Zugangsdaten und Links zur Host- oder Sandbox-Origin werden abgelehnt. Zum Öffnen brauchst du keine aktive MCP-Verbindung.

## Origins für lokalen Betrieb, Docker und Reverse-Proxys

Apps laufen in einem iframe mit opaker Origin hinter einem Sandbox-Proxy mit eigener Origin. Der Listener gehört zur WebUI und ist von der Ausführungsumgebung des Agenten getrennt. Er stellt weder die authentifizierte Host-API noch einen Login bereit. Leite Host-Authentifizierungsheader und Cookies nicht an ihn weiter.

### Entwicklung auf demselben Rechner

Laufen Browser und WebUI auf demselben Rechner, reichen die Vorgaben: `127.0.0.1` und ein automatisch gewählter freier Port. Andere Geräte erreichen die Loopback-URL nicht. Gib für Fernzugriff eine Origin an, die der Browser tatsächlich erreichen kann.

### Container oder entfernte WebUI

Wenn die WebUI unter `https://chat.example.com` erreichbar ist, richte eine eigene Sandbox-Origin wie `https://apps.example.net` ein:

1. Ergänze die Haupt-YAML um diesen Ausschnitt. Verwende deine Server-ID und den tatsächlichen Sandbox-Hostnamen.

   ```yaml
   webui:
     mcp_apps:
       enabled: true
       servers: [mcp-counter]
       sandbox:
         bind: 0.0.0.0
         port: 8766
         public_url: https://apps.example.net
   ```

2. Mach Port 8766 für den Reverse-Proxy erreichbar. Leite `https://apps.example.net/sandbox.html` an diesen Sandbox-Listener weiter und erhalte Query-Strings und Sicherheitsheader der Antwort.

3. Verwende für beide öffentlichen Origins HTTPS. Leite Sandbox-Verkehr nicht an Host-API- oder Auth-Endpunkte weiter und gib keine Host-Zugangsdaten an die Sandbox weiter.

4. Starte die WebUI neu. Rufe im entfernten Browser ein App-erzeugendes Tool auf und prüfe, ob sich die Karte öffnen und aktivieren lässt.

`public_url` akzeptiert eine reine Origin aus Schema, Host und Port (etwa `https://apps.example.net`, ohne Pfad). Sie muss von der WebUI-Origin abweichen. Verwende möglichst einen eigenen Hostnamen, der keine domainweit gültigen Host-Cookies erhält. Läuft der Proxy auf demselben Rechner, behalte `bind: 127.0.0.1` und leite den festen Port weiter. Gib für lokale Docker-Tests über HTTP getrennte WebUI- und Sandbox-Ports frei und veröffentliche die aus dem Browser erreichbare Sandbox-Origin.

| Einstellung          | Standard    | Wann ändern?                                                           |
| -------------------- | ----------- | ---------------------------------------------------------------------- |
| `enabled`            | `false`     | Setze `true`, um Apps bereitzustellen.                                 |
| `servers`            | `[]`        | Wähle die exakten Ressourcen-IDs der App-Server.                       |
| `sandbox.bind`       | `127.0.0.1` | Nutze eine erreichbare IP-Adresse für einen Proxy außerhalb des Hosts. |
| `sandbox.port`       | `0`         | Wähle einen festen Port für die Weiterleitung.                         |
| `sandbox.public_url` | `null`      | Erforderlich, wenn die WebUI an eine Nicht-Loopback-Adresse bindet.    |

Installierte Wheels und sdists enthalten die Sandbox und kompilierte Host-Assets. Für den Betrieb der installierten WebUI und den Build ihres Wheels aus einer sdist brauchst du kein Node.js. Zum Erstellen der Assets im Repository wird es benötigt.

## Fehlerbehebung

| Symptom                                                                     | Prüfung oder Maßnahme                                                                                                                                                                                                                                                                |
| --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Keine App-Karte                                                             | Prüfe Aktivierung und Server-ID, starte die WebUI neu und rufe ein App-erzeugendes Tool auf. Ein alter Verlauf ohne App-Metadaten erhält nachträglich keine Karte.                                                                                                                   |
| Sandbox nicht verfügbar                                                     | Prüfe Bind-Adresse, Portkonflikte und öffentliche Origin und starte neu. Gewöhnliche Textergebnisse bleiben nutzbar. Es gibt keinen HTML-Fallback auf derselben Origin.                                                                                                              |
| Initialisierung fehlgeschlagen                                              | Der SDK-Handshake vom Browser zur Sandbox hat länger als 15 Sekunden gedauert. MCP-Serververbindungen haben kein Leerlauf-Timeout. Prüfe Browserfehler und deklarierte Ressourcen- oder CSP-Origins.                                                                                 |
| Aktivierung schlägt nach einer Änderung fehl                                | Aktuelle Berechtigungen, Serverbindung, Delegationsroute oder der ursprüngliche Tool-Vertrag haben sich geändert. Rufe das Tool bei Bedarf unter der aktuellen Konfiguration erneut auf.                                                                                             |
| Vorgangslimit erreicht                                                      | Schließe die View und öffne sie ausdrücklich erneut. Pro View werden bis zu 128 Tool-Anfragen mit je höchstens 256 KiB vorgehalten.                                                                                                                                                  |
| Externe Assets lassen sich nicht laden                                      | Prüfe die exakten deklarierten Origins für Ressourcen und Verbindungen. Zugriff auf die Host-Origin und Wildcard-Freigaben sind nicht verfügbar. Externe Assets können auch die Offline-Anzeige verhindern.                                                                          |
| Die App erwartet Browser-Speicher oder andere nicht unterstützte Funktionen | Dieses Profil unterstützt Inline-Anzeige, Tools und Ressourcen desselben Servers, Text und strukturierten Kontext, Nachrichten, externe Links und Theme-Updates. Stabile Origins für Speicher, Bildkontext, von Apps bereitgestellte Modell-Tools und Vollbild sind nicht verfügbar. |
