---
title: Tools und Verbindungen
description: Binde integrierte Tools ein, verbinde externe MCP-Server (Model Context Protocol), richte die OAuth-Autorisierung ein und aktiviere die Tool-Suche bei Bedarf.
---

KI-Agenten in Service greifen über **integrierte Toolsets**, **Plattform-Tools** und **Verbindungen** (externe MCP-Server und SaaS-Konnektoren über Composio) auf Ausführungsumgebungen, das Web und externe Systeme zu.

## Integrierte Toolsets

Rufe die verfügbaren Toolsets und ihre Schemas über `GET /api/v1/toolsets` ab. Aktiviere die benötigten Toolsets pro Agent-Revision:

| Toolset    | Funktion                                                                    | Voraussetzung                                                                 |
| ---------- | --------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `files`    | Dateien im Workspace prüfen, durchsuchen, lesen und bearbeiten              | Eingebundene [Ausführungsumgebung](environments.md) (standardmäßig aktiviert) |
| `shell`    | Befehle ausführen und Prozesse verwalten                                    | Eingebundene [Ausführungsumgebung](environments.md) (standardmäßig aktiviert) |
| `computer` | Desktop-Screenshots, Maus- und Tastatureingaben sowie Barrierefreiheit      | Sandbox-Vorlage mit Desktop-Unterstützung                                     |
| `web`      | `search`, `scrape`, `fetch` und `download`                                  | Modelleigene Funktion oder Web-Provider für `search` und `scrape`             |
| `memory`   | Eingebundene Memory Spaces lesen und aktualisieren                          | Eingebundener [Agent-Speicher](memory.md)                                     |
| `assets`   | Dateien aus der Ausführungsumgebung im Asset-Speicher des Workspace ablegen | In der Agent-Revision aktiviert                                               |
| `browser`  | Einen verwalteten oder angebundenen Chromium-[Browser](browsers.md) steuern | An den Thread gebundener Browser                                              |

## Plattform-Tools

Aktiviere unter **Tools → Platform tools** gezielt die benötigten Toolgruppen (`agents`, `models`, `connections`, `skills`, `environment_templates`, `schedules`, `providers`, `execution`). So kann ein KI-Agent Ressourcen im Workspace im Rahmen der Berechtigungen des Aufrufers einsehen oder verwalten. Lesezugriffe sind standardmäßig erlaubt (`allow`); Änderungen erfordern eine Freigabe.

Unter **Advanced → Tool availability** steuerst du mit **Platform tools** die Tool-Suche für alle ausgewählten Plattform-Toolsets. Mit **Discover tools on demand → Group by source** erhält jedes Toolset mit aktivierten Tools eine eigene Suchgruppe. Wähle **Custom groups**, um verwandte Toolsets wie Agents und Models zusammenzufassen. Setze in der API `tool_search.groups.<name>.platform_groups` auf die Toolset-Schlüssel, zum Beispiel `["agents", "models"]`.

Der integrierte Agent Composer nutzt **Group by source** und lädt die Definitionen der Plattform-Tools bei Bedarf. Wähle in einem bestehenden Workspace die als Kandidat bereitstehende Composer-Revision als Standard aus, um diese Einstellung zu übernehmen.

## Websuche und Scraping

Lege im Toolset `web` des KI-Agenten für `search` und `scrape` eine geordnete Liste unter `backends` fest. Setze `"native"` an die erste Stelle, wenn der Modellanbieter Vorrang haben soll. Der Live-Webzugriff ist standardmäßig aktiviert (`true`); mit `native.external_web_access: false` beschränkst du die Suche auf zwischengespeicherte Ergebnisse. Ergänze für die Ausführung durch den Host oder als Fallback die IDs der unter **Providers → Add provider** registrierten Web-Provider (etwa Tavily, Brave Search, Firecrawl oder Exa):

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## Verbindungen

Registriere gemeinsam nutzbare externe MCP-Server mit Streamable HTTP oder SaaS-Konnektoren unter **Connections → New connection** oder über `POST /api/v1/connections`. Zum Anlegen brauchst du `write`, zur Nutzung der Verbindung `run`:

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- Wähle im Menü einer Verbindung **Archive**, um sie in der Standardliste und bei der Auswahl für neue KI-Agenten auszublenden. Bestehende KI-Agenten und Ereignisabonnements können sie weiter nutzen. Unter **Status → Archived** findest du sie wieder; mit **Unarchive** blendest du sie erneut ein.
- **Authentifizierungsmodi:** `none`, `bearer`, `headers` oder `oauth` (Browser-Flow mit `authorization_code` oder Machine-to-Machine mit `client_credentials`, jeweils mit automatischer Token-Aktualisierung). Prüfe die Verbindung über `POST /api/v1/connections/{id}/test` und rufe die Tool-Schemas über `GET /api/v1/connections/{id}/tools` ab.
- **Serveranweisungen:** Setze `config.authority` in der API oder wähle in der Console **Server instructions** unter **New connection** oder **Details**. `operator` (**System**, Standard) übernimmt Anweisungen bei direkten Verbindungen auf Systemebene. `user` übergibt Kontext auf Benutzerebene, `none` übergibt reine Referenzdaten ohne Weisungsbefugnis. Gruppen, deren Tools erst bei Bedarf geladen werden, erhalten den Text für `operator` in den Suchergebnissen. Beim Ändern der Einstellung bleiben Zugangsdaten und Tool-Berechtigungen erhalten. Bei `user` oder `none` liest das Modell den Tool-Katalog als Daten und ruft Tools über ein lokales Definition Gate auf. Identität und Berechtigungen des Ziel-Tools bleiben erhalten. Provider-natives MCP, explizite Proxy-Tool-Search-Gruppen und Live-Sitzungen setzen `operator` voraus. Jeder erfolgreiche Aufruf über das Gate zählt doppelt gegen `tool_calls_limit`. Bei der Freigabe lassen sich die ursprünglichen Argumente nicht ändern.
- **Einem KI-Agenten zuordnen:** Ergänze Einträge in `connection_tools` mit einer Standardberechtigung `permission` (`"ask"`, `"allow"`, `"deny"`) und überschreibe sie bei Bedarf pro Tool über `permissions`. Nicht vertrauliche Header pro Session übergibst du über `mcp_headers`. Deaktivierst du eine Verbindung, werden alle weiteren Aufrufe sofort blockiert.
- **Tool-Suche für große Kataloge:** Konfiguriere `tool_search` für den KI-Agenten (`{"mode": "native", "sources": {}}` oder nach Themen organisierte `groups`, denen du `connections` und `capabilities` zuordnest). So lädt der KI-Agent Tool-Schemas erst bei Bedarf. Wie du interaktive Tool-Oberflächen einbettest, erfährst du unter [MCP Apps einbetten](mcp-apps.md). Die automatische Proxy-Tool-Suche lässt diese Verbindungen außerhalb der Gruppen und behält ihre üblichen Tool-Präfixe bei.

### Composio-Verbindungen

Füge in den Workspace-Einstellungen einen Konnektor-Provider vom Typ `composio` hinzu. Lege dann eine Verbindung für die gewünschte SaaS-Anwendung (z. B. Jira, Slack, GitHub oder Google Drive) an, schließe den gehosteten OAuth-Flow im Browser ab und binde die Verbindung in `connection_tools` ein.

### Vorgeschlagene MCP-Server

Im [Integrationsverzeichnis](https://a13n.dev/integrations/) findest du Konfigurationsbeispiele. Die [GitHub-MCP-Anleitung](https://a13n.dev/integrations/github/) zeigt, wie du ein Bearer-Token einrichtest und den Lesezugriff auf einen Pull Request prüfst (beides auf Englisch).

Betreiber können empfohlene MCP-Endpunkte in der Console über `service.toml` vorbelegen:

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## Ein Tool aus einem Backend aufrufen

Öffne in der Console **Workspace settings → Service accounts**, wähle das Konto aus und markiere unter **Connection access** die Verbindungen, die deine Anwendung benötigt. Die Liste zeigt Verbindungen, die verbunden, aktiviert und nicht archiviert sind. Unterscheide gleichnamige Verbindungen anhand der ID, des Erstellungszeitpunkts oder des Links **Details**. Die Änderung gilt sofort für alle Tools, die die Verbindung bereitstellt, einschließlich Tools mit Schreibzugriff. Deaktiviere das Kontrollkästchen, um den direkten Zugriff zu entziehen. Bestehende Deployment-Freigaben für einzelne Tools erscheinen als **Configured tools only**. Ihr ursprünglicher Umfang bleibt erhalten, bis du die Verbindung änderst.

Verwende den Workspace-API-Schlüssel des Kontos. Der Schlüssel braucht die Berechtigung `run`, und die Verbindung muss das Tool bereitstellen. Rufe `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute` mit einem JSON-Body wie `{"arguments":{"project_id":"123"}}` auf. Control stellt die Zugangsdaten für das externe System bereit.

Jede Anfrage führt das Tool einmal aus und gibt eine Aufruf-ID und einen Status zurück. Bei erfolgreichen Composio-Aufrufen steht das Ergebnis des Providers unter `result.data`. Strukturierte MCP-Ergebnisse und Inhaltsblöcke findest du unter `result.data` beziehungsweise `result.content`. Ergebnisse über 8 MiB führen zu `result_too_large`. Über die Aufruf-ID findest du das Ausführungsprotokoll. Control protokolliert Kennungen, Tool-Namen, Status und Grund. Argumente und Ergebnisse bleiben außen vor. Eine erneute Anfrage startet einen neuen Aufruf. Wenn unklar ist, ob ein Schreibvorgang erfolgreich war, prüfe zuerst das externe System, bevor du ihn wiederholst.
