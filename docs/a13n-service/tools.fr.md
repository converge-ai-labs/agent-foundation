---
title: Outils et connexions
description: Associez des fonctionnalités intégrées, connectez des serveurs distants du Model Context Protocol (MCP), configurez l’autorisation OAuth et activez la découverte dynamique des outils.
---

Dans Service, les agents interagissent avec les environnements, le Web et les systèmes externes via les **groupes d’outils intégrés**, les **outils de la plateforme** et les **connexions** (serveurs MCP distants et connecteurs SaaS Composio).

## Groupes d’outils intégrés

Consultez les groupes d’outils disponibles et leurs schémas via `GET /api/v1/toolsets`, puis activez-les dans chaque révision de l’agent :

| Groupe     | Fonctionnalité                                                                                      | Prérequis                                                                                  |
| ---------- | --------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| `files`    | Examiner, rechercher, lire et modifier les fichiers de l’espace de travail.                         | [Environnement](environments.md) monté (activé par défaut).                                |
| `shell`    | Exécuter des commandes et gérer les processus.                                                      | [Environnement](environments.md) monté (activé par défaut).                                |
| `computer` | Capturer l’écran du bureau, piloter le pointeur et le clavier, accéder aux données d’accessibilité. | Modèle de sandbox avec bureau.                                                             |
| `web`      | Utiliser `search`, `scrape`, `fetch` et `download`.                                                 | Prise en charge native par le modèle ou fournisseur Web pour la recherche et l’extraction. |
| `memory`   | Lire et mettre à jour les Memory Spaces associés.                                                   | [Mémoire](memory.md) associée.                                                             |
| `assets`   | Publier des fichiers de l’environnement dans le stockage des ressources de l’espace de travail.     | Activation dans la révision de l’agent.                                                    |
| `browser`  | Automatiser un [navigateur](browsers.md) Chromium managé ou rattaché.                               | Navigateur lié au fil.                                                                     |

## Outils de la plateforme

Dans **Outils → Outils de la plateforme**, activez uniquement les groupes nécessaires (`agents`, `models`, `connections`, `skills`, `environment_templates`, `schedules`, `providers`, `execution`). L’agent peut ainsi consulter ou gérer les ressources de l’espace de travail dans la limite des autorisations de l’appelant. Par défaut, les lectures sont autorisées (`allow`) et les modifications demandent une approbation.

Dans **Avancé → Disponibilité des outils**, le réglage **Outils de la plateforme** contrôle la découverte de tous les groupes d’outils de la plateforme sélectionnés. Avec **Découvrir les outils à la demande → Grouper par source**, chaque groupe qui contient des outils activés dispose de son propre groupe de découverte. Choisissez **Groupes personnalisés** pour réunir des groupes liés, comme Agents et Modèles. Dans l’API, renseignez `tool_search.groups.<name>.platform_groups` avec les clés de groupes, par exemple `["agents", "models"]`.

L’agent intégré Agent Composer utilise **Grouper par source** pour charger les définitions des outils de la plateforme à la demande. Dans un espace de travail existant, définissez la révision candidate de Composer comme révision par défaut pour appliquer ce réglage.

## Recherche et extraction sur le Web

Dans le groupe d’outils `web` de l’agent, définissez une liste ordonnée `backends` pour `search` et `scrape`. Placez `"native"` en premier pour privilégier le fournisseur du modèle. L’accès direct au Web est activé par défaut (`true`) ; définissez `native.external_web_access: false` pour limiter la recherche aux résultats en cache. Ajoutez les ID des fournisseurs Web enregistrés dans **Fournisseurs → Ajouter un fournisseur** (Tavily, Brave Search, Firecrawl, Exa, etc.) pour l’exécution côté hôte ou comme solution de repli :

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

## Connexions

Enregistrez des serveurs MCP distants et partagés utilisant Streamable HTTP ou des connecteurs SaaS dans **Connexions → Nouvelle connexion**, ou via `POST /api/v1/connections`. L’enregistrement nécessite `write` ; l’utilisation d’une connexion nécessite `run` :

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

- Dans le menu d’une connexion, sélectionnez **Archiver** pour la masquer de la liste par défaut et des choix proposés lors de la configuration d’un agent. Les agents et abonnements aux événements existants peuvent continuer à l’utiliser. Pour la retrouver, sélectionnez **État → Archivé**, puis **Désarchiver** pour l’afficher de nouveau.
- **Modes d’authentification :** `none`, `bearer`, `headers` ou `oauth` (flux navigateur `authorization_code` ou flux machine à machine `client_credentials`, avec renouvellement automatique des jetons). Vérifiez l’état de la connexion via `POST /api/v1/connections/{id}/test` et consultez les schémas via `GET /api/v1/connections/{id}/tools`.
- **Instructions du serveur :** définissez `config.authority` dans l’API ou choisissez **Instructions du serveur** dans **Nouvelle connexion** ou **Détails**, depuis Console. `operator` (Système, par défaut) applique les instructions système pour les connexions directes ; `user` transmet du contexte au niveau utilisateur ; `none` transmet des données de référence qui ne font pas autorité en tant qu’instructions. Les groupes d’outils à découverte différée reçoivent le texte `operator` dans leurs résultats de découverte. Changer ce paramètre conserve les identifiants et les autorisations des outils. Avec `user` ou `none`, le modèle lit le catalogue d’outils comme des données et appelle les outils via une passerelle de définitions locale (Definition Gate). L’outil cible conserve son identité et ses autorisations. Le MCP natif du fournisseur, les groupes explicites de Proxy Tool Search et les sessions Live exigent `operator`. Chaque appel réussi via la passerelle compte pour deux unités dans `tool_calls_limit`. L’approbation ne permet pas de modifier les arguments d’origine.
- **Association à un agent :** ajoutez des entrées à `connection_tools` avec une `permission` par défaut (`"ask"`, `"allow"`, `"deny"`) et des exceptions par outil dans `permissions`. Transmettez les en-têtes propres à la session qui ne contiennent pas de secrets via `mcp_headers`. La désactivation d’une connexion bloque immédiatement les appels suivants.
- **Découverte d’outils dans les grands catalogues :** configurez `tool_search` sur l’agent (`{"mode": "native", "sources": {}}` ou des `groups` par domaine qui regroupent `connections` et `capabilities`) pour charger les schémas à la demande. Consultez [Intégrer des applications MCP](mcp-apps.md) pour les interfaces d’outils interactives. En mode automatique, Proxy Tool Search laisse ces connexions en dehors des groupes et conserve les préfixes habituels de leurs outils.

### Connexions Composio

Dans les paramètres de l’espace de travail, ajoutez un fournisseur de connecteurs `composio`. Créez ensuite une connexion pour l’application SaaS cible (Jira, Slack, GitHub, Google Drive, etc.), terminez le parcours OAuth hébergé dans votre navigateur et associez la connexion dans `connection_tools`.

### Suggestions de serveurs MCP

Le [répertoire des intégrations](https://a13n.dev/integrations/) propose des exemples de configuration. Le [guide GitHub MCP](https://a13n.dev/integrations/github/) montre comment configurer un jeton Bearer et vérifier l’accès en lecture à une pull request (ressources en anglais).

Les opérateurs peuvent proposer des endpoints MCP dans Console via `service.toml` :

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## Appeler un outil depuis un backend

Dans Console, ouvrez **Paramètres de l’espace de travail → Comptes de service**, sélectionnez le compte, puis cochez les connexions nécessaires à l’application dans **Accès aux connexions**. La liste affiche les connexions établies, activées et non archivées. Pour distinguer les connexions de même nom, utilisez l’ID, la date de création ou le lien **Détails**. La modification prend effet immédiatement et concerne tous les outils exposés par la connexion, y compris ceux qui écrivent. Décochez une connexion pour révoquer l’accès direct. Les autorisations déjà accordées dans le déploiement pour certains outils seulement apparaissent sous **Outils configurés uniquement**. Elles conservent leur périmètre d’origine jusqu’à ce que vous modifiiez la connexion.

Utilisez la clé API d’espace de travail du compte. Elle doit disposer de l’autorisation `run`, et la connexion doit exposer l’outil. Appelez `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute` avec un corps JSON comme `{"arguments":{"project_id":"123"}}`. Control fournit les identifiants nécessaires au service en amont.

Chaque requête déclenche une seule exécution et renvoie un ID d’appel et un état. En cas de succès, les réponses Composio contiennent le résultat du fournisseur dans `result.data` ; pour MCP, les résultats structurés et les blocs de contenu se trouvent respectivement dans `result.data` et `result.content`. Au-delà de 8 Mio, la réponse est `result_too_large`. Utilisez l’ID d’appel pour retrouver le journal d’exécution. Control consigne les identifiants, le nom de l’outil, l’état et le motif ; les arguments et les résultats restent hors du journal. Renvoyer la requête démarre un nouvel appel. Si vous ignorez si une écriture a abouti, vérifiez le système externe avant d’en lancer une autre.
