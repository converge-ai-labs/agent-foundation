---
title: Comprendre les ressources
description: Comprenez le rattachement des ressources aux espaces de travail de Service, la concurrence optimiste avec ETag et If-Match, les identifiants en écriture seule et l’épinglage des révisions.
---

Pour créer un agent qui gère des notes de projet, connectez d’abord un compte fournisseur, enregistrez un modèle de ce fournisseur et sélectionnez le modèle dans un agent. Ajoutez une connexion pour accéder à des outils métier ou un modèle d’environnement pour manipuler des fichiers. Ces objets enregistrés sont des **ressources de l’espace de travail**. Cette page explique comment les identifier, les modifier et les retirer.

Pour créer des ressources, consultez [Modèles](models.md), [Outils et connexions](tools.md), [Compétences](skills.md), [Environnements](environments.md), [Mémoire](memory.md) ou [Fichiers et webhooks](files-and-webhooks.md).

## Espaces de travail

Sélectionnez l’espace de travail avant de configurer vos ressources. Chaque ressource appartient à un seul espace de travail, ne change pas d’espace et ne peut référencer que des ressources du même espace. Un modèle, par exemple, sélectionne l’un des fournisseurs de modèles de l’espace de travail. Une requête pour une ressource extérieure à l’espace sélectionné renvoie `404`.

Les collections de l’API se trouvent sous `/api/v1`, comme `/api/v1/agents`. Les identifiants déterminent l’espace de travail, comme indiqué dans les [conventions HTTP](http.md#workspace). La création et la modification de ressources exigent le droit `write` ; les abonnements aux webhooks exigent `admin`. Dans Console, gérez les comptes fournisseurs sous **Paramètres de l’espace de travail → Fournisseurs**.

## Cycles de vie

Choisissez l’opération en fonction de la modification :

| Modification                                                                                               | Effet                                                                                                                                                                        |
| ---------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Modifier un fournisseur, un modèle, une connexion, un modèle d’environnement, un abonnement ou une mémoire | La ressource est modifiée directement. Les changements apportés aux champs versionnés incrémentent sa `version` ; les utilisations ultérieures chargent la ressource à jour. |
| Modifier la configuration d’un agent ou d’une compétence                                                   | Service publie une révision numérotée et immuable. L’enregistrement principal identifie la ressource et désigne sa révision par défaut.                                      |
| Renommer un agent ou une compétence, ou modifier sa description ou ses libellés                            | Seul l’enregistrement principal change ; les révisions de configuration restent intactes.                                                                                    |

Une exécution épingle les révisions qu’elle a acceptées. Modifier la révision par défaut d’un agent ne change que les exécutions ultérieures qui n’épinglent pas de révision ; les exécutions déjà acceptées se terminent avec la révision épinglée. Les ressources modifiables restent soumises à leur état courant : désactiver un fournisseur ou une connexion bloque toute nouvelle utilisation. Publier une configuration identique à celle par défaut renvoie la révision existante avec le statut `201`, sans modifier l’enregistrement principal, même avec `make_default: false`.

Lorsque vous n’avez plus besoin d’une ressource, utilisez l’opération de retrait adaptée :

| Ressource                           | Opération et résultat                                                                                                                            |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Fournisseurs, modèles               | `PATCH {"enabled": false}` bloque les nouvelles utilisations. Les fournisseurs inutilisés peuvent aussi être supprimés ; voir ci-dessous.        |
| Connexions, modèles d’environnement | `PATCH {"enabled": false}` bloque les nouvelles utilisations. `POST …/revoke` retire les identifiants d’une connexion.                           |
| Agents, compétences                 | `POST …/archive` conserve l’enregistrement principal et l’historique des révisions ; `POST …/unarchive` rend la ressource de nouveau disponible. |
| Ressources binaires                 | `DELETE` retire la ressource tout en gardant son contenu lisible dans l’historique.                                                              |
| Abonnements, environnements         | Utilisez l’opération `DELETE` du type de ressource.                                                                                              |
| Mémoires autonomes                  | `DELETE` supprime les montages, les fichiers et l’historique ou purge l’espace de noms des enregistrements. Voir [Mémoire](memory.md).           |

## Conventions communes

Utilisez une **clé de modèle** dans les chemins des modèles et la configuration des agents. Les clés sont immuables et uniques dans l’espace de travail. Elles comportent 1 à 128 lettres minuscules, chiffres, `-` ou `.`, et commencent par une lettre ou un chiffre (`^[a-z0-9][a-z0-9.-]{0,127}$`). Les vues des modèles n’ont pas de champ `id`. Les autres ressources utilisent des identifiants préfixés par type, par exemple `ap_…` pour un agent et `sk_…` pour une compétence. Les révisions ont leurs propres identifiants.

Lisez la ressource actuelle et conservez son ETag avant de la mettre à jour. Transmettez cette valeur exacte dans `If-Match`. Une valeur périmée renvoie `412` ; si la valeur est obligatoire et absente, la réponse est `428`. Suivez l’[exercice de mise à jour conditionnelle](http.md#concurrency-control), puis relisez la ressource pour vérifier la modification.

Pour organiser vos ressources, ajoutez jusqu’à 32 libellés (`labels`) par agent, compétence ou modèle d’environnement. Filtrez avec `?label=key:value` : vous pouvez spécifier jusqu’à huit sélecteurs, qui doivent tous correspondre. Les listes d’agents et de compétences acceptent aussi `q` pour rechercher dans les noms et descriptions sans tenir compte de la casse, et `archived=true|false`. Les vues affichent les identifiants des créateurs et des éditeurs ainsi que les horodatages. Le [journal d’audit](identity.md#audit) enregistre les modifications des ressources.

## Fournisseurs

Un fournisseur enregistre la configuration d’un compte auprès d’un service sous-jacent. Choisissez la catégorie qui correspond à votre besoin :

| Catégorie     | Usage                                                                    |
| ------------- | ------------------------------------------------------------------------ |
| `model`       | [Inférence des modèles](models.md)                                       |
| `web`         | [Recherche web et extraction de contenu](tools.md#web-search-and-scrape) |
| `environment` | [Environnements d’exécution](environments.md)                            |
| `connector`   | [Connexions via des connecteurs](tools.md#composio-connections)          |
| `memory`      | [Mémoires à enregistrements](standalone-memory.md#record-memories)       |
| `browser`     | [Comptes de navigateur managé](browsers.md)                              |

1. Ouvrez **Paramètres de l’espace de travail → Fournisseurs**, choisissez la catégorie et ajoutez un fournisseur du type voulu.
2. Renseignez sa configuration et ses identifiants. Console construit le formulaire à partir de `GET /api/v1/provider-types/{kind}`. La réponse contient les schémas JSON de configuration et d’identifiants, les exigences d’authentification et les liens de configuration. Les types de modèles décrivent aussi les API et leurs paramètres, les types web listent les opérations, et les types d’environnement décrivent les recettes et les opérations prises en charge sur le cycle de vie.
3. Enregistrez le fournisseur et utilisez son identifiant pour créer le modèle, la connexion, le modèle d’environnement ou la mémoire qui en dépend. Les clients API le créent dans `/{kind}-providers` avec `type`, `name`, `config` et les identifiants requis par ce type.
4. Si le test du fournisseur est disponible, lancez-le, puis vérifiez le workflow réel. `POST …/{provider_id}/test` requiert `run` et renvoie `succeeded`, `failed` ou `unsupported`. Une fois la connexion vérifiée, testez la ressource lors d’une exécution réelle d’agent pour vérifier les autorisations de bout en bout.

Un résultat `unsupported` indique que ce type n’offre pas de test de connexion. Vérifiez-le dans une exécution. Les types web n’ont pas de test de connexion. Parmi les types d’environnement, seul Docker est testé : Service interroge le moteur sans créer de ressource. Les types de modèles utilisent le test de connexion qu’ils déclarent ; les fournisseurs de mémoire listent une page d’un espace de noms qu’aucune mémoire n’utilise.

Pour renouveler des identifiants ou changer d’endpoint, appliquez les règles de mise à jour suivantes :

- Les identifiants sont chiffrés et accessibles en écriture seule ; les vues exposent uniquement `credential_configured`. Dans un `PATCH`, transmettez `credential` pour remplacer les identifiants, utilisez `null` pour les retirer ou omettez le champ pour les conserver.
- Modifier `config`, y compris son URL de base, conserve les identifiants et les en-têtes supplémentaires d’un fournisseur de modèles si vous omettez ces champs. Un objet `extra_headers` vide conserve aussi les valeurs enregistrées. Définissez un en-tête nommé sur `null` pour le supprimer. La nouvelle configuration doit autoriser les identifiants et les noms d’en-tête conservés.
- Les endpoints doivent respecter la [politique de trafic sortant](configuration.md#outbound-requests) du déploiement. Le HTTP sans TLS exige une autorisation explicite pour l’origine. Cette politique autorise les adresses IP privées. Appliquez les restrictions réseau à la frontière du déploiement.

Désactivez un fournisseur avec `PATCH {"enabled": false}` pour empêcher toute nouvelle utilisation. La maintenance de ses environnements existants se poursuit. Pour retirer un fournisseur inutilisé, ouvrez sa fenêtre de modification, choisissez **Supprimer**, puis confirmez. L’opération supprime définitivement la configuration et les identifiants locaux dans Service, mais conserve le compte chez le fournisseur et les ressources natives. Les références de ressources, les configurations conservées ou un nettoyage en attente bloquent la suppression avec `provider_in_use`. Dans ce cas, désactivez le fournisseur. Les [fournisseurs d’environnement](environments.md#providers) affichent les références aux modèles et aux environnements avant suppression.

## Identifiants de trafic sortant

Un identifiant de trafic sortant stocke un jeton statique pour les requêtes HTTPS Envd soumises au contrôle du trafic sortant. Il appartient à un seul espace de travail et utilise un identifiant `ecred_…`. Sa création, sa modification, son renouvellement et sa révocation exigent le droit `write` sur l’espace de travail. Les valeurs sont chiffrées et accessibles en écriture seule. La consultation d’une ressource renvoie uniquement ses métadonnées et ses versions.

Dans Console, ouvrez **Fonctionnalités → Identifiants**. Sélectionnez **Ajouter un identifiant** pour créer une ressource de jeton, puis ouvrez sa page de détails pour modifier les métadonnées, renouveler le jeton ou vérifier son application aux sessions Envd. **Configuration** affiche les domaines immuables et propose une action de révocation. Les champs de jeton s’ouvrent vides et s’effacent à la fermeture de la fenêtre. Les valeurs enregistrées ne sont pas consultables. Un enregistrement réussi confirme la version affichée dans Service. **Synchroniser les sessions actives** demande une nouvelle tentative asynchrone et laisse les sessions inactives déconnectées. La vue de suivi s’actualise toutes les dix secondes tant qu’elle reste ouverte. Le panneau de détails de l’environnement comprend aussi une section **Identifiants**. Développez-la pour consulter les références aux identifiants et leur état d’application à cet environnement.

1. Créez la ressource avec `POST /api/v1/egress-credentials`, en transmettant `name`, une `description` facultative, `allowed_hosts` et `value`. Les hôtes autorisés sont des noms DNS ASCII exacts, comme `api.github.com`. Les URL, adresses IP et caractères génériques sont refusés. Le jeton doit contenir de 1 à 8 192 octets UTF-8, sans caractères de contrôle ASCII.
2. Lisez la ressource et conservez son ETag. Utilisez `PATCH /api/v1/egress-credentials/{id}` avec `If-Match` pour modifier son nom ou sa description. Les hôtes autorisés sont fixés à la création. Pour les changer, créez une nouvelle ressource.
3. Renouvelez le jeton avec `PUT /api/v1/egress-credentials/{id}/value`, `If-Match` et `{"value": "<new token>"}`. La réponse renvoie `202` et la nouvelle `credential_version`. Les modifications des métadonnées ne changent que la `version` ordinaire.
4. Révoquez le jeton avec `POST /api/v1/egress-credentials/{id}/revoke` et `If-Match`. Cette opération efface sa valeur enregistrée et marque l’identifiant comme définitivement révoqué. Pour reprendre son utilisation, créez une nouvelle ressource. Il n’existe pas d’opération de restauration ni de suppression définitive.

Utilisez `GET /api/v1/egress-credentials/{id}/sessions` pour vérifier l’état d’application de l’identifiant à chaque session Envd ou `GET /api/v1/environments/{id}/credential-sessions` pour cibler un environnement. Suivez `next_cursor` sans changer de cible. `applied` indique que la dernière version confirmée correspond à celle de la session native enregistrée ; cet état ne vérifie pas si la connexion est en ligne. `pending` et `retry` concernent une exécution active suivie, `on_next_use` attend un nouveau rattachement, `on_create` attend la création native et `unknown` indique que la session actuelle ne peut pas être confirmée. La révocation est confirmée dans une session seulement lorsque la version révoquée y est appliquée.

`POST /api/v1/egress-credentials/{id}/sync` requiert le droit `write` dans l’espace de travail et renvoie `202` après avoir demandé une nouvelle vérification de version aux processus qui gèrent les sessions actives. L’opération fonctionne pour les ressources actives et révoquées ; elle ne modifie aucune version de ressource, ne requiert pas `If-Match` et laisse les sessions inactives détachées. Pour suivre le déploiement de la modification, consultez les endpoints d’état d’application aux sessions ci-dessus.

Un statut `202` confirme que Service a enregistré le renouvellement ou la révocation et mis les mises à jour de session en file d’attente. Révoquez aussi tout jeton compromis directement chez le fournisseur. Les outils de plateforme des agents et le MCP de gestion ne peuvent pas modifier les identifiants. MCP expose seulement la consultation des métadonnées.

Pour sélectionner des identifiants pour un agent, ouvrez **Environnement → Configuration de session par défaut** dans son éditeur. Configurez le trafic HTTPS sortant contrôlé, les destinations autorisées et une liaison d’identifiant, par exemple `GH_TOKEN` pour `api.github.com`. Si vous utilisez une liste d’autorisation, chaque domaine d’injection doit aussi figurer parmi les destinations autorisées. **Aperçu de l’utilisation par l’agent** affiche la variable et un exemple de commande. Enregistrez l’agent pour publier ces valeurs par défaut pour les nouvelles liaisons d’environnement principal. Les liaisons des conversations existantes conservent leur propre configuration. **Modifier le JSON de la session** donne accès aux autres réglages de session et met à jour le brouillon avant l’enregistrement. Si vous importez un agent dans un autre espace de travail, sélectionnez les identifiants disponibles dans cet espace.

Pour une conversation existante, ouvrez **Configuration de session** sur son montage d’environnement pour consulter ou modifier la liaison persistante. L’enregistrement requiert le droit `run` sur l’espace de travail et s’applique aux exécutions ultérieures. Une exécution déjà acceptée garde sa configuration, et une nouvelle exécution ne peut pas remplacer la politique de session tant qu’un travail en cours utilise cette liaison. En cas de conflit, votre brouillon est conservé. Chargez la version actuelle, comparez-la avec votre brouillon, puis enregistrez explicitement. Dans les détails de l’exécution, développez **Environnements et mémoire → Configuration de session capturée** pour consulter les références acceptées pour cette exécution. La version actuelle de l’identifiant y est affichée à côté de l’instantané de l’exécution, pour comparaison.

Chaque page de résultats inclut des compteurs `summary` portant sur toute la collection. Console les affiche au-dessus des références paginées. Chaque version de liaison compte une seule fois, même avec plusieurs variables. Elle compte comme confirmée uniquement si toutes les références sélectionnées sont appliquées. Les compteurs distinguent aussi les états d’attente de synchronisation active, de nouvelle tentative, de prochaine utilisation et de création, ainsi que l’état non confirmé. Ces compteurs ne vérifient pas l’état des connexions natives.
