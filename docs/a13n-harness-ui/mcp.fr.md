---
title: Serveurs MCP
description: Connectez des serveurs MCP sur stdio ou Streamable HTTP dans Harness UI, configurez OAuth DCR et les filtres d’outils, puis gérez les connexions conservées par l’hôte et les demandes adressées à l’utilisateur.
---

Connectez un serveur Model Context Protocol (MCP) en trois étapes : enregistrez-le dans `mcp/*.yaml` à côté du fichier racine `a13n-harness-ui.yaml` ou depuis **Settings → Connections → MCP**, sélectionnez-le sur un Agent ou un Project, puis vérifiez la configuration avec `a13n-harness-ui config validate`.

## Ajouter un serveur MCP

Dans `mcp/`, enregistrez soit un transport distant **Streamable HTTP**, soit une **commande stdio** locale :

Le [répertoire des intégrations](https://a13n.dev/integrations/) fournit des exemples YAML prêts à copier. Le [guide GitHub MCP](https://a13n.dev/integrations/github/) inclut un exemple de jeton Bearer et une vérification en lecture seule (ressources en anglais).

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

Activez le serveur en ajoutant `mcp_servers: [mcp-docs]` à un Agent (`agents/*.yaml`), à `defaults.mcp_servers` dans un Project ou dans les paramètres d’une conversation (`null` hérite des valeurs par défaut ; `[]` ne sélectionne aucun serveur). Vous pouvez également coller un JSON client standard `{"mcpServers": {...}}` dans **Settings → Connections**.

## Référence des champs MCP

| Champ                    | Rôle                                                                                                                                                                                                                                                         |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `schema_version`, `kind` | `"2"` et `mcp_server`.                                                                                                                                                                                                                                       |
| `id`, `name`             | Identifiant unique préfixé par `mcp-` et nom affiché.                                                                                                                                                                                                        |
| `transport`              | `{url, init_timeout_seconds, headers, oauth}` (HTTPS, ou HTTP sur boucle locale sans en-têtes) ou `{command, arguments, environment}` (commande lancée sur l’hôte).                                                                                          |
| `tools`                  | `null` ou omis (tous les outils), `[]` (aucun outil) ou liste d’autorisation `[exact_name, ...]`.                                                                                                                                                            |
| `tool_prefix`            | `true` déduit le préfixe de l’identifiant du serveur, une chaîne le fixe explicitement et `false` conserve les noms d’outils bruts.                                                                                                                          |
| `object_ref_tools`       | Liste ou motifs facultatifs des outils qui utilisent le [transport par référence d’objet](../a13n-harness/capabilities.md#object-reference-transport).                                                                                                       |
| `expose_roots`           | Partage les racines locales enregistrées du Thread. Par défaut, `true` pour stdio et `false` pour HTTP.                                                                                                                                                      |
| `on_error`               | Si la connexion MCP échoue au démarrage, `skip` (par défaut) ignore le serveur et `raise` propage l’erreur.                                                                                                                                                  |
| `authority`              | Définit comment appliquer les instructions du serveur : `operator` (par défaut, instructions système pour les connexions directes), `user` (contexte utilisateur) ou `none` (données de référence). La valeur par défaut est omise lors de la sérialisation. |

Définissez `authority` sur la ressource ou dans une entrée nommée de `mcpServers`. Pour modifier un serveur dans WebUI, ouvrez **Settings → Connections**, sélectionnez le serveur et modifiez **Advanced → Server instructions**. L’éditeur garde les identifiants enregistrés masqués et conserve les permissions d’outils.

Avec `user` ou `none`, le modèle lit le catalogue d’outils comme des données et appelle les outils via une passerelle de définitions locale (Definition Gate). L’outil cible conserve son identité et ses autorisations. Le MCP natif du fournisseur, les groupes explicites de Proxy Tool Search et les sessions Live exigent `operator`. Chaque appel réussi via la passerelle compte pour deux unités dans `tool_calls_limit`. L’approbation ne permet pas de modifier les arguments d’origine.

Avec MCP Roots, un serveur découvre le nom et l’URI `file://` des répertoires locaux enregistrés dans le Thread. Les répertoires des Threads sans Project sont inclus, tandis que les liaisons Device restent exclues. Modifier un Project change uniquement les valeurs par défaut des nouveaux Threads. Pour actualiser un Thread existant, utilisez **Apply Project environments**.

Après une mise à niveau, les serveurs stdio existants qui ne précisent pas ce champ commencent à recevoir les racines. Avec `expose_roots: false`, vous gardez les chemins privés vis-à-vis d’un serveur lancé par commande. Pour un serveur HTTP, ne définissez `expose_roots: true` que si vous lui faites confiance avec vos chemins locaux absolus. Ce champ se règle sur la ressource ou dans une entrée nommée de `mcpServers`.

### Valeurs littérales et références aux secrets

Sélectionnez le serveur dans **Settings → Connections → MCP servers**. Pour `transport.headers` ou `transport.environment`, choisissez **Environment variable** (`{env: VAR_NAME}`) pour garder les identifiants hors du fichier. **Saved value** écrit la valeur en clair dans le fichier. Laissez la ligne intacte pour conserver la valeur, utilisez **Replace** pour la remplacer ou supprimez la ligne pour la retirer. Enregistrez séparément la connexion et la sélection des outils.

## Noms et préfixes des outils

Dans WebUI, ouvrez **Advanced → Tool prefix** pour le serveur. Vous pouvez aussi définir `tool_prefix` dans la ressource YAML du serveur ou dans son entrée `mcpServers`. Par exemple, le serveur `mcp-openviking` expose par défaut son outil `write` sous `openviking_write`. Pour distinguer des serveurs dont les outils ont des noms proches, choisissez un préfixe personnalisé. Pour conserver `write`, choisissez **None (raw names)**.

| Où saisir le nom de l’outil              | Nom à utiliser                                                                       |
| ---------------------------------------- | ------------------------------------------------------------------------------------ |
| `tools` et `object_ref_tools` du serveur | Le nom natif du serveur, par exemple `write`.                                        |
| Règle de permission d’outil              | L’identifiant du serveur suivi du nom natif, par exemple `mcp/mcp-openviking/write`. |
| `tools` de l’Agent                       | Le nom canonique présenté au modèle, par exemple `openviking_write`.                 |

Un groupe Tool Search remplace le préfixe automatique. Dans le groupe `openviking`, le modèle appelle `write` via le groupe et son nom local, et une liste d’autorisation `tools` d’Agent utilise `openviking__write`. Un préfixe personnalisé distinct reste dans le nom local. S’il est identique au groupe, il est omis pour éviter le doublon.

## Autorisation OAuth

Pour les serveurs HTTPS qui prennent en charge l’enregistrement dynamique de clients OAuth (DCR), omettez `headers` et configurez `transport.oauth` :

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

Dans WebUI, ouvrez **Settings → Connections**, sélectionnez le serveur et cliquez sur **Connect** pour accorder les autorisations dans le navigateur. Si WebUI est déployé à distance, configurez son origine HTTPS publique exacte dans `webui.allowed_origins` et acheminez `/oauth/mcp/callback`. Le renouvellement des jetons est automatique pour les exécutions WebUI et TUI qui partagent le même répertoire de données.

## Durée des connexions et protocole

- **Connexion par Run ou conservée par l’hôte :** par défaut, les clients MCP s’ouvrent à chaque Run. Pour garder des connexions ouvertes d’un Run à l’autre, ajoutez les identifiants des serveurs à `mcp.host_owned_servers` dans `a13n-harness-ui.yaml`. Pour les inspecter ou les fermer, utilisez `mcp_status` ou **Connections** dans WebUI.
- **Version du protocole :** définissez `mcp.protocol_overrides` par identifiant de serveur (`auto`, `legacy` ou `2026-07-28`) si un serveur exige une révision précise de MCP.

## Répondre aux demandes d’un serveur MCP

Quand un serveur MCP actif demande à l’utilisateur de remplir un formulaire ou de confirmer une URL, Harness UI affiche une carte interactive dans WebUI ou le TUI, en dehors de toute iframe d’outil. Elle permet d’accepter en transmettant les données du formulaire (`accept`), de refuser (`decline`) ou d’annuler (`cancel`).
