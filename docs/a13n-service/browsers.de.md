---
title: Browser
description: Binde verwaltete Chromium-Browser in der Cloud oder im Container an Service-Agenten an, zeige das Livebild in Console und übernimm die Steuerung zur Anmeldung.
---

Binde einen `browser` an den Agenten, wenn er Websites öffnen, JavaScript-Inhalte rendern, Formulare ausfüllen oder Screenshots erstellen soll oder wenn ein Mensch die Anmeldung übernehmen muss. Service verwaltet Browser unabhängig von [Ausführungsumgebungen](environments.md).

## Browser-Backend auswählen

| Variante                                                            | Profil nach Stopp und Neustart                     | Livebild und Übernahme in Console | Datei-Upload und -Download |
| ------------------------------------------------------------------- | -------------------------------------------------- | --------------------------------- | -------------------------- |
| **Kubernetes** (`ghcr.io/converge-ai-labs/a13n-browser`)            | Bleibt erhalten (PVC bleibt beim Stoppen bestehen) | Ja                                | Nein                       |
| **Docker** / **Native** (Linux-Host von Service)                    | Bleibt erhalten                                    | Ja                                | Ja (`browser_files`)       |
| **Cloud** (`browserbase`, `kernel`, `browser_use`, `cloudflare`)    | Flüchtige Sitzung                                  | Nein                              | Nein                       |
| **Externes CDP** (Browser-Debug-Endpunkt mit `ws://` oder `wss://`) | Extern verwaltet                                   | Nein                              | Nein                       |

## Schnellstart in Console

1. Aktiviere in der Agentenrevision das Toolset `browser` und lege die [Tool-Berechtigungen](agent-configuration.md#tool-permissions) fest.
2. Füge unter **Providers → Browser providers** einen Anbieter für Cloud, Docker, Kubernetes oder Native hinzu und erstelle dann unter **Browsers** einen Browser. Eine externe CDP-URL kannst du direkt unter **Browsers** anbinden.
3. Öffne im Thread den Bereich **Browser** und wähle den Browser aus. Lege den Tab-Zugriff fest (`thread` für die Tabs dieses Threads, `global` für bestehende und gemeinsam genutzte Tabs) und speichere.
4. Bei Kubernetes-, Docker- und Native-Browsern kannst du jederzeit **Take control** wählen, um dich anzumelden oder Schritte im Livebild selbst auszuführen. Gib die Steuerung mit **Return control** (**Hand back to agent**) zurück.

Wenn die Liveansicht Größenänderungen unterstützt, übernimm die Steuerung und öffne **Display**. Passe die Ansicht an den Bereich an, wähle eine Desktop-Auflösung oder ändere den CSS-Viewport der ausgewählten Seite. Der Zoom der Liveansicht wirkt nur lokal. Überschreitet die gewählte Vorgabe die nativen Grenzen von Chromium, zeigt die Liveansicht die tatsächlich erreichte Größe an. Bereits vorhandene Docker-Browser aus älteren Images behalten ihre feste Desktop-Größe.

## Selbst gehostete Browser und Cloud-Anbieter konfigurieren

### Kubernetes

[Aktiviere Kubernetes-Browser mit Helm](configuration.md#kubernetes-browsers), erstelle anschließend in Console einen Kubernetes-Browser-Anbieter und setze `cluster: "in-cluster"`. Verwende den Namespace aus der Helm-Ausgabe. Halte CDP und VNC privat im Cluster und beschränke den ausgehenden Netzwerkzugriff über `NetworkPolicy`. Mit `width` und `height` im Browser-Rezept legst du die anfängliche Desktop-Größe fest.

### Docker und Native

Konfiguriere `service.toml` auf einem Linux-Host, auf dem `control` und `worker` dasselbe Browser-Stammverzeichnis und dieselbe Docker Engine nutzen. Wenn Service in einem Container läuft, verwende Host-Networking:

```toml
[browsers]
root = "/var/lib/a13n/browsers"
docker_host = "unix:///var/run/docker.sock"
```

Erstelle einen Anbieter über `POST /api/v1/browser-providers` mit `type: "docker"`, `browserbase`, `kernel`, `browser_use` oder `cloudflare` sowie der zugehörigen `config` und `credential.api_key`.

## Browser per API reservieren, anbinden und zuordnen

1. **Verwalteten Browser erstellen:** Sende `POST /api/v1/browsers` mit `{"provider_id": "...", "name": "Ops browser", "recipe": {}}`. Einen vorhandenen Browser-Debug-Endpunkt (`ws(s)://`) bindest du über `POST /api/v1/browsers/attach` mit `{"name": "...", "cdp_url": "...", "headers": {}}` an.
2. **Einem Thread zuordnen:** Übergib für einen neuen Thread ein sortiertes Array `browser_bindings` an `POST /api/v1/threads`. Bei einem vorhandenen Thread rufst du zuerst `GET /api/v1/threads/{thread_id}/browsers` auf und sendest dann `PUT` an denselben Pfad mit dem zurückgegebenen `ETag` in `If-Match`. Der erste Eintrag ist der Standardbrowser. Setze `items` auf `[]`, um die Zuordnungen zu entfernen.

```json
{
  "items": [
    {
      "browser_id": "browser_0123456789abcdef01234567",
      "tab_access": "thread",
      "preparation": "first_use"
    }
  ]
}
```

Über externes CDP bindest du genau eine bestimmte laufende Browser-Instanz an. Die Endpunkt-URL und ihre Header sind vertraulich. Übergib der API die vollständige WebSocket-URL auf Browser-Ebene mit Pfad und Query. Auch wenn die URL gleich bleibt, kann sich die Instanz ändern. Die [Cloudbrowser-Dokumentation zur Verbindung](https://cloudbrowser.tv/docs/connections) beschreibt zum Beispiel, wie du dich nach dem Pausieren und Fortsetzen wieder mit derselben URL verbindest; der fortgesetzte Browser kann dabei neue CDP-Target-IDs liefern. Ersetzt der externe Betreiber die Instanz, registriere einen Browser mit neuer Identität und ordne ihn dem Thread erneut zu. Stelle die Tab-Auswahl nicht anhand von URLs oder Titeln wieder her. Wenn du die externe Anbindung aufhebst, verliert Service den Zugriff; der Browser läuft extern weiter.

- **Lebenszyklus (`If-Match` erforderlich):** `POST /api/v1/browsers/{id}/prepare`, `/stop` (hält den selbst gehosteten Browser an und behält das Profil) und `/release` (löscht den verwalteten Browser samt Profil oder entfernt die externe CDP-Anbindung). Setze `stop_after_seconds` und `delete_after_seconds` für selbst gehostete Browser bzw. `idle_seconds` für Cloud-Browser (Standard `1800`).
- **Übernahme per API:** `POST /api/v1/browsers/{id}/takeover` → `/viewer` → `/renew` → `/handback`. Die Zeitgrenzen für Leases konfigurierst du in `service.toml` unter `[control]` über `browser_control_*`.
