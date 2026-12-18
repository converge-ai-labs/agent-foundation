---
title: Gérer Service via MCP
description: Connectez Claude Code, Cursor ou un client MCP personnalisé au point d’accès MCP intégré à Service pour consulter, configurer et dépanner les ressources d’un espace de travail.
---

Connectez un client compatible MCP à Service pour gérer les ressources d’un espace de travail et examiner les exécutions. Commencez par lister les agents ou par effectuer une recherche dans la documentation installée. Utilisez ensuite la même connexion pour lire une ressource et la mettre à jour avec l’ETag renvoyé à la lecture.

## Se connecter avec une clé d’espace de travail

Vous avez besoin d’un processus Service qui expose l’API (`control` ou `all`), d’une URL accessible et d’une [clé API d’espace de travail](identity.md#api-keys) autorisée à effectuer les opérations voulues. Les processus dédiés au rôle de worker n’exposent pas MCP.

1. Ajoutez une connexion MCP **Streamable HTTP** dans votre client.
2. Utilisez comme URL l’origine de votre instance Service suivie de `/api/v1/mcp/`.
3. Enregistrez la clé d’espace de travail dans le coffre de secrets du client et envoyez-la comme jeton Bearer dans l’en-tête `Authorization`.
4. Connectez-vous et lancez la découverte des outils. Appelez `search_documents` ou un outil de listage des agents pour vérifier la connexion.

Voici les paramètres de connexion. Adaptez-les au format de configuration de votre client et remplacez la clé d’exemple :

```json
{
  "url": "https://service.example.com/api/v1/mcp/",
  "headers": {"Authorization": "Bearer REPLACE_WITH_WORKSPACE_KEY"}
}
```

La découverte et les appels d’outils s’authentifient uniquement avec une clé API d’espace de travail dans les en-têtes de connexion. Placez les secrets dans ces en-têtes ; les cookies du navigateur sont refusés. La clé conserve la portée et les autorisations de son espace de travail. Si vous indiquez `X-Workspace-ID`, sa valeur doit désigner ce même espace.

Pour un déploiement derrière un proxy, renseignez l’URL de Service accessible de l’extérieur dans `server.public_url` et préservez son en-tête `Host` public. MCP vérifie les en-têtes `Host` et `Origin` par rapport à la configuration d’entrée. Les requêtes sont sans état : les réplicas fonctionnent sans affinité de session MCP ni second processus d’exécution de Service.

## Opérations accessibles via MCP

Choisissez le transport adapté à la tâche :

| Tâche                                                                                                                                                         | Transport                                                                                 |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Gérer les agents, révisions, modèles, fournisseurs, compétences, connexions, environnements, mémoires, métadonnées des ressources et abonnements aux webhooks | MCP                                                                                       |
| Configurer des planifications, prévisualiser les horaires, activer, suspendre, archiver, déclencher manuellement et consulter l’historique des déclenchements | MCP ; voir les [planifications](schedules.md)                                             |
| Consulter les sessions, fils, entrées de la boîte de réception, exécutions, tentatives, contenu affiché, données d’utilisation, traces et spans               | MCP                                                                                       |
| Soumettre des constats et consulter les constats ou l’historique d’analyse                                                                                    | MCP ; voir les [problèmes d’exécution](inspect-runs.md#find-and-improve-execution-issues) |
| Rechercher dans la documentation intégrée                                                                                                                     | MCP `search_documents`                                                                    |
| Envoyer une entrée à un agent, reprendre, annuler ou attendre une exécution, ou suivre les résultats en direct via SSE                                        | HTTP direct                                                                               |
| Téléverser ou télécharger des fichiers et du contenu binaire brut                                                                                             | HTTP direct                                                                               |
| Administrer les organisations, les membres ou les autorisations ; se connecter dans le navigateur et effectuer les workflows OAuth                            | HTTP direct                                                                               |
| Examiner les constats, préparer l’agent chargé des constats ou lancer une analyse                                                                             | HTTP direct                                                                               |

Utilisez la découverte d’outils de votre déploiement pour obtenir leurs noms et schémas exacts. MCP expose les opérations explicitement admises dans la définition OpenAPI assemblée du déploiement, y compris les extensions de distribution autorisées. Les noms dérivent des identifiants d’opération. Toute nouvelle route HTTP doit être explicitement admise pour apparaître dans MCP. Les autorisations et le pouvoir d’approbation restent inchangés : par exemple, gérer les abonnements exige toujours le droit `admin` de l’espace de travail.

## Lire et mettre à jour des ressources

Faites un essai avec une mémoire autonome que vous pouvez modifier :

1. Découvrez les outils de lecture et de mise à jour des mémoires.
2. Lisez la mémoire par son identifiant. Conservez `body.id` et la valeur exacte de `headers.etag`, guillemets compris.
3. Appelez l’outil de mise à jour avec l’identifiant, l’ETag dans `expected_version` et la modification dans `request_body`.
4. Relisez la mémoire et vérifiez le guide enregistré.

Ces arguments de mise à jour rétablissent par exemple l’héritage du guide par défaut du déploiement. Remplacez les deux valeurs d’exemple par celles de la réponse de lecture :

```json
{
  "memory_id": "mem_REPLACE_WITH_RETURNED_ID",
  "expected_version": "mem_REPLACE_WITH_RETURNED_ID:1",
  "request_body": {"guide": null}
}
```

Les paramètres de chemin et de requête conservent leurs noms HTTP. Les arguments d’en-tête s’écrivent en minuscules et en snake_case : `Idempotency-Key` devient `idempotency_key`. La précondition `If-Match` devient `expected_version` et accepte `{id}:{version}` (`{key}:{version}` pour un modèle), avec ou sans guillemets. Les noms d’en-têtes HTTP ne sont plus acceptés comme arguments d’outil. Un argument inconnu produit une erreur qui énumère les noms acceptés.

Placez le corps JSON sous `request_body`. Un champ omis, un objet vide et la valeur explicite `null` gardent des significations distinctes. Si une opération accepte uniquement un objet vide, comme la commande `enable` d’une planification, vous pouvez omettre le corps : l’outil envoie alors `{}`.

Les résultats des outils API contiennent `status`, `headers` et le `body` JSON inchangé. Les en-têtes `etag`, `x-request-id` et `retry-after` apparaissent en minuscules lorsqu’ils sont présents. Une réponse `204` vide contient `body: null`. Les informations de pagination restent dans `body`. Les échecs HTTP deviennent des erreurs d’outil qui conservent l’enveloppe d’erreur de Service.

Une valeur `expected_version` manquante renvoie `428` ; une valeur périmée renvoie `412`. Relisez la ressource et adaptez votre modification avant de réessayer. MCP ne relance pas les écritures et ne génère pas de clé d’idempotence. Si vous perdez une réponse, consultez la ressource pour vérifier si l’écriture a pris effet.

## Examiner une exécution en échec

1. Découvrez les outils de consultation des exécutions et lisez l’exécution par son identifiant. Si vous devez d’abord la retrouver, interrogez la session ou le fil.
2. Consultez les tentatives et le contenu affiché pour repérer où le travail s’est arrêté. Vérifiez aussi l’état global : une tentative peut avoir échoué au cours d’une exécution qui a ensuite repris.
3. Interrogez la trace et les spans de l’exécution pour établir le diagnostic. Conservez l’identifiant de l’exécution et l’erreur pertinente si vous demandez de l’aide à un opérateur.

Ces requêtes appliquent les mêmes autorisations d’espace de travail, filtres d’isolation entre organisations et règles de masquage que l’API HTTP. Utilisez HTTP direct pour reprendre ou annuler le travail et SSE pour suivre les résultats en direct. Le guide de [surveillance](monitoring.md#troubleshoot-a-request-or-run) détaille les champs de diagnostic.

## Rechercher dans la documentation installée

Appelez `search_documents` avec des mots-clés, une valeur `limit` de 1 à 10 et `language` (`en` par défaut, ou `zh-CN`) :

```json
{"query": "upload skill", "limit": 3, "language": "en"}
```

Le résultat indique la version installée, le document source, la hiérarchie des titres, les lignes source et un extrait. `truncated` signale des résultats omis ou un extrait raccourci. Un tableau `results` vide indique qu’aucun résultat ne correspond. Affinez vos mots-clés si les résultats sont trop généraux.

La recherche s’effectue hors ligne sur les titres, les intertitres et le Markdown intégrés à la version installée de Service. Elle ne nécessite ni modèle ni recherche web. Les liens hors de `docs/a13n-service/` peuvent mener à une autre version. Le paquet contient la page d’accueil de la référence API ; les pages détaillées des opérations sont générées pour le site. Consultez `/api/v1/openapi.json` sur votre déploiement pour obtenir son schéma HTTP complet.

## Téléverser et télécharger via HTTP

Pour importer une compétence, transmettez le fichier ZIP via HTTP, puis effectuez l’opération JSON sur la ressource via MCP. Votre client doit pouvoir effectuer des requêtes HTTP ou exécuter des commandes shell et disposer d’une clé avec les autorisations requises.

Définissez `A13N_SERVICE_URL` sur l’origine de Service, `A13N_API_KEY` sur la clé d’espace de travail et `UPLOAD_KEY` sur une nouvelle clé pour ce téléversement. Conservez-la pour les nouvelles tentatives. Avec un [paquet de compétence](skills.md#add-a-skill) local valide nommé `release-notes.zip`, exécutez :

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/uploads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Idempotency-Key: $UPLOAD_KEY" -F file=@release-notes.zip
```

Relevez `upload_id` dans la réponse et transmettez-le à l’outil MCP de création de compétence identifié lors de la découverte :

```json
{"request_body": {"source": {"kind": "upload", "upload_id": "upl_REPLACE_WITH_UPLOAD_ID"}}}
```

Pour télécharger une révision, définissez `SKILL_ID` et `REVISION_ID` sur les identifiants renvoyés. Choisissez un nom de fichier de sortie qui n’écrase pas le ZIP source :

```sh
curl --fail-with-body \
  "${A13N_SERVICE_URL%/}/api/v1/skills/$SKILL_ID/revisions/$REVISION_ID/content" \
  -H "Authorization: Bearer $A13N_API_KEY" -o downloaded-release-notes.zip
```

Consultez les [téléversements et ressources](files-and-webhooks.md#uploads) pour connaître les limites de téléversement et joindre des fichiers aux messages.

## Exécuter un agent et consulter son résultat via HTTP

Sélectionnez un agent via MCP, puis envoyez-lui son entrée via HTTP. Définissez `AGENT_ID` sur l’identifiant de l’agent et `MESSAGE_KEY` sur une nouvelle clé pour ce message. La clé d’espace de travail doit autoriser l’exécution. Réutilisez `MESSAGE_KEY` uniquement pour réessayer le même envoi :

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$AGENT_ID\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Summarize these notes.\"}]}}"
```

Enregistrez `thread.id` dans `THREAD_ID` et `entry.id` dans `ENTRY_ID`. Tant que l’entrée est en file d’attente, `run` peut valoir `null` dans la réponse. Consultez l’entrée jusqu’à ce que `assigned_run_id` indique son exécution, puis définissez `RUN_ID` et lisez l’exécution :

```sh
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
curl --fail-with-body "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY"
```

`assigned_run_id` désigne l’exécution qui traite l’entrée de la boîte de réception. Interrogez cette exécution jusqu’à ce qu’elle soit dans un état stabilisé et que l’entrée passe à `consumed`. Si l’état est `completed`, lisez `output`. Pour `waiting`, recueillez la réponse, l’approbation ou le résultat d’outil demandé, puis reprenez explicitement l’exécution. Traitez séparément `failed` et `cancelled`. Les messages de suivi et les reprises peuvent créer de nouvelles exécutions. Suivez chaque entrée de la boîte de réception avec l’exécution qui lui est affectée tout au long de la conversation. L’exécution continue si le client se déconnecte.

Pour suivre la sortie en direct, utilisez le [flux de session](stream-and-read-results.md#follow-a-session-stream). Consultez ensuite le guide d’[intégration d’une application](connect-application.md) pour retrouver le workflow HTTP complet et les options offertes par le SDK.

## Outils internes des agents

[Consultez la référence des outils internes de la plateforme](platform-tools.md#internal-agent-tools).

## Noms et préfixes des outils

Utilisez **Préfixe des outils** dans le formulaire de connexion de Console (`config.tool_prefix` dans l’API). **Automatique** déduit le préfixe du nom de la connexion à l’enregistrement. Utilisez un préfixe personnalisé pour distinguer plusieurs comptes chez le même fournisseur, ou choisissez **Aucun (noms d’origine)** pour conserver les noms tels quels. Les nouveaux rattachements à un agent héritent par défaut du réglage de la connexion. La publication d’une révision d’agent fige le préfixe utilisé.

Un outil exposé directement ou disponible via la découverte native porte un nom comme `openviking_write`. Avec le proxy automatique Tool Search, `openviking` devient le nom du groupe et `write` le nom local. Dans un groupe configuré manuellement, le groupe remplace le préfixe hérité. Un préfixe personnalisé est conservé seulement s’il diffère du nom du groupe.

Utilisez le nom natif `write` du serveur dans `tools` pour la sélection de la connexion, dans `config.object_ref_tools` et dans la table `permissions` de la sélection. Les préfixes ne modifient pas l’identifiant d’autorisation sous-jacent `mcp/<connection-id>/write`.
