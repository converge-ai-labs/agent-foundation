---
title: Outils natifs et fournisseurs Web
description: Activez la recherche et l’extraction Web sur l’hôte, les fournisseurs Web tiers, les outils natifs du fournisseur de modèles et la génération d’images dans Harness UI.
---

Dans **Web options** de l’Agent, choisissez séparément les **Backends** de Search et Scrape. **Native** utilise le fournisseur du modèle lorsqu’il est compatible. Les backends de l’hôte servent de repli dans l’ordre configuré. Fetch et Download utilisent indépendamment le client HTTP de l’hôte.

| Tâche                                                           | Capacité                                       | Lieu d’exécution                                                     |
| --------------------------------------------------------------- | ---------------------------------------------- | -------------------------------------------------------------------- |
| Rechercher et lire des pages Web publiques                      | `web`                                          | Harness UI ou le fournisseur du Model                                |
| Télécharger une URL sur disque                                  | Téléchargement `web` sur l’hôte                | Stockage accessible en écriture dans l’environnement sélectionné     |
| Générer et enregistrer une image                                | `native_image_generation`                      | Génération chez le fournisseur, enregistrement dans `tmp/` du Thread |
| Exécuter du code sur les fichiers d’un Project                  | Shell de l’environnement                       | Environnement sélectionné                                            |
| Exécuter du code ou rechercher des fichiers chez le fournisseur | `NativeTool` (`code_execution`, `file_search`) | Environnement du fournisseur du Model                                |

Lancez `a13n-harness-ui setup` ou choisissez **Add Agent** dans la WebUI pour une sélection guidée. Vous pouvez aussi modifier le YAML de l’Agent et le vérifier avec `a13n-harness-ui config validate`.

## Capacité Web de l’hôte et fournisseurs intégrés

Les backends Web intégrés à l’hôte (`DuckDuckGoSearchProvider`, `HtmlScrapeProvider` et `HttpxWebClient`) ne nécessitent pas de clé d’API. Pour les sites interactifs rendus avec JavaScript, utilisez le [navigateur de l’hôte](host-browser.md#browse-on-the-host) :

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

Placez `native` en tête pour privilégier le fournisseur du modèle. `default` sélectionne la recherche DuckDuckGo ou l’extraction HTML locale. `[]` désactive l’opération. La restriction par domaine s’applique aux opérations exécutées sur l’hôte.

### Comptes de fournisseurs Web

Enregistrez vos comptes de recherche ou d’extraction tiers (`tavily`, `exa`, `firecrawl`, `brave`, `jina`, `perplexity`, `serpapi`, `keenable`, etc.) dans **Settings → Connections → Web providers** ou dans `web_providers/*.yaml`, puis référencez l’identifiant avec `backends: [web-provider-research, default]` :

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

## Recherche native et génération d’images

Configurez la recherche native sous `web` et la génération d’images sous `native_image_generation`. `search.native` accepte `search_context_size`, `external_web_access` (`true` par défaut ; passez à `false` pour limiter OpenAI Responses à la recherche en cache), `user_location`, `max_uses` et `provider_settings`. `scrape.native` accepte `max_uses` et `provider_settings`.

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

Les images générées sont enregistrées automatiquement dans le répertoire `tmp/` du Thread. Copiez les résultats importants dans un répertoire du Project pour les conserver. Ajoutez d’autres entrées `NativeTool` pour activer les outils du fournisseur pris en charge par l’adaptateur de votre Model :

| Capacité ou `kind` de `NativeTool`    | Principaux champs de `configuration`                                                                                                              |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `native_image_generation`             | `output_format`, `provider_settings` (Harness UI enregistre les images dans `tmp/` du Thread)                                                     |
| `NativeTool` (`kind: code_execution`) | Exécution dans un sandbox du fournisseur, distinct des fichiers locaux du Project                                                                 |
| `NativeTool` (`kind: x_search`)       | Recherche X native de xAI (par exemple `allowed_x_handles`)                                                                                       |
| `NativeTool` (`kind: file_search`)    | `file_store_ids: [vs_your_store_id]` (identifiants de magasins de fichiers ou de vecteurs du fournisseur)                                         |
| `NativeTool` (`kind: mcp_server`)     | `id`, `url` publique, `allowed_tools` (connexion par le fournisseur ; utilisez [MCP sur l’hôte](mcp.md) pour les serveurs locaux ou authentifiés) |
| `NativeTool` (`kind: advisor`)        | `model` (identifiant du modèle conseiller chez le fournisseur) et `max_tokens`                                                                    |
