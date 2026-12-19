---
title: Native Tools und Webanbieter
description: Aktiviere Websuche und Scraping auf dem Host, externe Webanbieter, anbietereigene Tools und KI-Bildgenerierung mit lokaler Speicherung in Harness UI.
---

Öffne die **Web options** des Agenten, um unter **Backends** die Anbieter für Search und Scrape getrennt auszuwählen. **Native** nutzt den Modellanbieter, sofern er den Vorgang unterstützt. Host-Backends dienen in der angegebenen Reihenfolge als Ausweichoptionen. Fetch und Download verwenden unabhängig davon HTTP auf dem Host.

| Aufgabe                                               | Capability                                     | Ausführung                                                                 |
| ----------------------------------------------------- | ---------------------------------------------- | -------------------------------------------------------------------------- |
| Öffentliche Webseiten suchen und lesen                | `web`                                          | Harness UI oder der Modellanbieter                                         |
| Inhalt einer URL auf den Datenträger laden            | Host-Download über `web`                       | Beschreibbarer Speicher der gewählten Ausführungsumgebung                  |
| Ein Bild erzeugen und speichern                       | `native_image_generation`                      | Der Anbieter erzeugt das Bild; es landet im `tmp/`-Verzeichnis des Threads |
| Code mit Dateien eines Projects ausführen             | Shell der Ausführungsumgebung                  | Gewählte Ausführungsumgebung                                               |
| Code ausführen oder Dateien durchsuchen beim Anbieter | `NativeTool` (`code_execution`, `file_search`) | Umgebung des Modellanbieters                                               |

Für eine geführte Auswahl starte `a13n-harness-ui setup` oder wähle **Add Agent** in der WebUI. Du kannst auch direkt die YAML-Datei des Agenten bearbeiten und sie mit `a13n-harness-ui config validate` prüfen.

## Web-Capability auf dem Host: integrierte Anbieter

Die integrierten Host-Backends für das Web (`DuckDuckGoSearchProvider`, `HtmlScrapeProvider` und `HttpxWebClient`) brauchen keinen API-Schlüssel. Verwende für interaktive Seiten, die per JavaScript gerendert werden, den [Host-Browser](host-browser.md#browse-on-the-host):

```yaml title="agents/web-reader.yaml"
schema_version: "1"
kind: agent
id: agent-web-reader
name: Web reader
model: model-primary
instructions: Read the requested sources and cite the URLs used.
capabilities:
  - capability: web
    configuration:
      search: {backends: [default]}
      scrape: {backends: [default]}
```

Setze `native` an die erste Stelle, wenn der Modellanbieter Vorrang haben soll. `default` wählt die lokale DuckDuckGo-Suche oder HTML-Scraping; `[]` schaltet einen Vorgang ab. Domain-Einschränkungen setzen die Ausführung auf dem Host voraus.

### Konten bei Webanbietern

Registriere Konten für externe Such- oder Scraping-Dienste (`tavily`, `exa`, `firecrawl`, `brave`, `jina`, `perplexity`, `serpapi`, `keenable` usw.) unter **Settings → Connections → Web providers** oder per `web_providers/*.yaml`. Verweise dann mit `backends: [web-provider-research, default]` auf die ID:

```yaml title="web_providers/research.yaml"
schema_version: "1"
kind: web_provider
id: web-provider-research
name: Research search
type: tavily
configuration: {}
credential:
  api_key: {env: TAVILY_API_KEY} # or {credential_ref: key-research}
```

## Native Suche und Bildgenerierung

Konfiguriere die native Suche unter `web` und die Bildgenerierung unter `native_image_generation`. `search.native` unterstützt `search_context_size`, `external_web_access` (standardmäßig `true`; nutze `false`, damit OpenAI Responses bei der Suche nur den Cache nutzt), `user_location`, `max_uses` und `provider_settings`. `scrape.native` unterstützt `max_uses` und `provider_settings`.

```yaml title="agents/creative.yaml — capabilities fragment"
capabilities:
  - capability: native_image_generation
    configuration:
      output_format: png
      provider_settings:
        openai:
          quality: auto
  - capability: web
    configuration:
      search:
        backends: [native, default]
        native: {search_context_size: high}
      scrape: {backends: [default]}
```

Erzeugte Bilder landen automatisch im Verzeichnis `tmp/` des Threads. Kopiere wichtige Ergebnisse zur langfristigen Aufbewahrung in ein Project-Verzeichnis. Füge weitere `NativeTool`-Einträge für Tools hinzu, die der Adapter des Models zur Ausführung beim Anbieter unterstützt:

| Capability bzw. `kind` von `NativeTool` | Wichtige `configuration`-Felder                                                                                                           |
| --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `native_image_generation`               | `output_format`, `provider_settings` (Harness UI speichert Bilder im `tmp/` des Threads)                                                  |
| `NativeTool` (`kind: code_execution`)   | Codeausführung in der Sandbox des Anbieters, getrennt von lokalen Project-Dateien                                                         |
| `NativeTool` (`kind: x_search`)         | Native X-Suche von xAI, etwa `allowed_x_handles`                                                                                          |
| `NativeTool` (`kind: file_search`)      | `file_store_ids: [vs_your_store_id]` (IDs der Vektor- oder Dateispeicher beim Anbieter)                                                   |
| `NativeTool` (`kind: mcp_server`)       | `id`, öffentliche `url`, `allowed_tools` (Verbindung über den Anbieter; für lokale oder authentifizierte Server nutze [Host-MCP](mcp.md)) |
| `NativeTool` (`kind: advisor`)          | `model` (Model-ID des Advisors beim Anbieter) und `max_tokens`                                                                            |
