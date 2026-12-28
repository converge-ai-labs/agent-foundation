---
title: MCP-Server
description: Binde MCP-Server per stdio oder Streamable HTTP in Harness UI ein, konfiguriere OAuth DCR und Tool-Filter und verwalte Host-Verbindungen und Benutzereingaben.
---

Binde Server für das Model Context Protocol (MCP) in drei Schritten ein: Registriere den Server als Datei unter `mcp/*.yaml` neben deiner `a13n-harness-ui.yaml` oder über **Settings → Connections → MCP**. Wähle ihn dann in einem Agenten oder Project aus und prüfe die Konfiguration mit `a13n-harness-ui config validate`.

## Einen MCP-Server hinzufügen

Lege unter `mcp/` entweder eine Konfiguration für einen entfernten Server mit **Streamable HTTP** oder für einen lokalen **stdio-Befehl** ab:

Das [Integrationsverzeichnis](https://a13n.dev/integrations/) bietet YAML-Beispiele zum Kopieren. Ein Beispiel mit Bearer-Token und einem Lesezugriffstest findest du in der [GitHub-MCP-Anleitung](https://a13n.dev/integrations/github/) (beides auf Englisch).

```yaml title="mcp/docs.yaml — Streamable HTTP server"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — stdio command server"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

Aktiviere den Server, indem du `mcp_servers: [mcp-docs]` in einem Agenten (`agents/*.yaml`), in `defaults.mcp_servers` eines Projects oder in den Gesprächseinstellungen einträgst. `null` übernimmt die Standardwerte, `[]` wählt keine Server aus. Du kannst auch eine übliche Client-Konfiguration im JSON-Format `{"mcpServers": {...}}` in **Settings → Connections** einfügen.

## MCP-Feldreferenz

| Feld                     | Zweck                                                                                                                                                                                                 |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | `"2"` und `mcp_server`                                                                                                                                                                                |
| `id`, `name`             | Eindeutige `mcp-`-ID und Anzeigename                                                                                                                                                                  |
| `transport`              | Entweder `{url, init_timeout_seconds, headers, oauth}` (HTTPS oder Loopback-HTTP ohne Header) oder `{command, arguments, environment}` (Start auf dem Host)                                           |
| `tools`                  | `null` oder weglassen (alle Tools), `[]` (keine Tools) oder eine Freigabeliste `[exact_name, ...]`                                                                                                    |
| `tool_prefix`            | `true` leitet das Präfix aus der Server-ID ab. Eine Zeichenkette setzt es explizit. `false` behält unveränderte Tool-Namen bei.                                                                       |
| `object_ref_tools`       | Optionale Liste mit Tools oder Namensmustern, für die [Object Reference Transport](../a13n-harness/capabilities.md#object-reference-transport) verwendet wird                                         |
| `expose_roots`           | Gespeicherte lokale Basisverzeichnisse des Threads freigeben. Standard: `true` für stdio, `false` für HTTP.                                                                                           |
| `on_error`               | Schlägt der Aufbau der MCP-Verbindung fehl, überspringt `skip` (Standard) den Server und `raise` gibt den Startfehler weiter.                                                                         |
| `authority`              | Umgang mit Serveranweisungen: `operator` (Standard; Systemanweisungen bei direkten Verbindungen), `user` (Benutzerkontext) oder `none` (Referenzdaten). Beim Serialisieren entfällt der Standardwert. |

Setze `authority` in der Ressource oder in einem benannten `mcpServers`-Eintrag. Um einen vorhandenen Server in der WebUI zu bearbeiten, öffne **Settings → Connections**, wähle den Server aus und ändere **Advanced → Server instructions**. Der Editor zeigt gespeicherte Zugangsdaten nicht an und lässt die Tool-Berechtigungen unverändert.

Bei `user` oder `none` liest das Modell den Tool-Katalog als Daten und ruft Tools über ein lokales Definition Gate auf. Identität und Berechtigungen des Ziel-Tools bleiben erhalten. Provider-natives MCP, explizite Proxy-Tool-Search-Gruppen und Live-Sitzungen setzen `operator` voraus. Jeder erfolgreiche Aufruf über das Gate zählt doppelt gegen `tool_calls_limit`. Bei der Freigabe lassen sich die ursprünglichen Argumente nicht ändern.

Über MCP Roots kann ein Server die gespeicherten lokalen Verzeichnisse eines Threads anhand ihres Namens und ihrer `file://`-URI ermitteln. Dazu zählen lokale Verzeichnisse von Threads ohne Project; Device-Bindings bleiben außen vor. Änderungen am Project ändern die Standardwerte nur für neue Threads. Wähle **Apply Project environments**, um einen bestehenden Thread zu aktualisieren.

Nach einem Upgrade erhalten bestehende stdio-Server ohne dieses Feld die MCP Roots. Setze `expose_roots: false`, um die Pfade gegenüber einem per Befehl gestarteten Server verborgen zu halten. Setze `expose_roots: true` nur bei HTTP-Servern, denen du lokale absolute Pfade anvertrauen willst. Das Feld gehört auf Ressourcenebene oder in einen benannten `mcpServers`-Eintrag.

### Literalwerte und Referenzen auf Geheimnisse

Wählen Sie unter **Settings → Connections → MCP servers** den Server. Mit **Environment variable** (`{env: VAR_NAME}`) für `transport.headers` oder `transport.environment` bleiben Zugangsdaten außerhalb der Datei. **Saved value** schreibt den Klartext in die Datei. Lassen Sie die Zeile unverändert, wählen Sie **Replace** zum Ersetzen oder entfernen Sie die Zeile zum Löschen. Speichern Sie Verbindung und Werkzeugauswahl getrennt.

## Tool-Namen und Präfixe

Öffne in der WebUI **Advanced → Tool prefix** für den Server. Alternativ kannst du `tool_prefix` in der YAML-Ressource des Servers oder im `mcpServers`-Eintrag setzen. Der Server `mcp-openviking` bietet zum Beispiel sein Tool `write` standardmäßig unter `openviking_write` an. Wähle ein eigenes Präfix, um ähnlich benannte Server zu unterscheiden, oder **None (raw names)**, um den Namen `write` beizubehalten.

| Wo du einen Tool-Namen eingibst             | Welchen Namen du verwendest                                          |
| ------------------------------------------- | -------------------------------------------------------------------- |
| Serverfelder `tools` und `object_ref_tools` | Ursprünglicher Name auf dem Server, z. B. `write`.                   |
| Regel für Tool-Berechtigungen               | Server-ID und ursprünglicher Name, z. B. `mcp/mcp-openviking/write`. |
| Agent-Feld `tools`                          | Kanonischer Name, den das Model sieht, z. B. `openviking_write`.     |

Eine Tool-Search-Gruppe ersetzt das automatische Präfix. In der Gruppe `openviking` ruft das Model `write` über den Gruppennamen und den lokalen Tool-Namen auf. In der Freigabeliste `tools` eines Agenten steht dafür `openviking__write`. Ein vom Gruppennamen abweichendes eigenes Präfix bleibt Teil des lokalen Namens. Entspricht das Präfix dem Gruppennamen, entfällt es, damit der Name nicht doppelt vorkommt.

## OAuth-Autorisierung

Lass bei HTTPS-Servern mit OAuth Dynamic Client Registration (DCR) `headers` weg und konfiguriere `transport.oauth`:

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

Öffne in der WebUI **Settings → Connections**, wähle den Server aus und bestätige über **Connect** die Freigabe im Browser. Bei einer entfernt betriebenen WebUI trägst du den exakten öffentlichen HTTPS-Origin in `webui.allowed_origins` ein und richtest das Routing für `/oauth/mcp/callback` ein. Die Tokens werden automatisch aktualisiert, auch über WebUI- und TUI-Runs hinweg, die sich dasselbe Datenverzeichnis teilen.

## Verbindungsdauer und Protokoll

- **Pro Run oder vom Host verwaltet:** Standardmäßig öffnen MCP-Clients ihre Verbindungen pro Run. Trage Server-IDs unter `mcp.host_owned_servers` in `a13n-harness-ui.yaml` ein, um Verbindungen über mehrere Runs hinweg offen zu halten. Über `mcp_status` oder **Connections** in der WebUI kannst du sie einsehen und schließen.
- **Protokollversion überschreiben:** Benötigt ein Server eine bestimmte Revision des MCP-Protokolls, setze `mcp.protocol_overrides` pro Server-ID auf `auto`, `legacy` oder `2026-07-28`.

## Benutzereingaben für MCP-Server

Wenn ein aktiver MCP-Server Formulareingaben oder die Bestätigung einer URL anfordert, zeigt Harness UI in der WebUI oder TUI außerhalb eines Tool-`iframe` eine interaktive Karte an. Unterstützt werden `accept` (mit den Formulardaten), `decline` und `cancel`.
