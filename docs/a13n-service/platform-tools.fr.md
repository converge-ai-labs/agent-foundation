---
title: Référence des outils internes de la plateforme
description: Découvrez comment les agents de Service exécutent des outils de gestion avec les autorisations déléguées par l’appelant et des modifications de configuration soumises à un contrôle de version.
---

Consultez cette référence pour configurer [Agent Composer](agent-composer.md) ou vos propres outils de la plateforme. Pour connecter un client externe, utilisez le [MCP de gestion](mcp.md).

## Outils internes des agents

Les agents managés par Service utilisent un catalogue distinct d’outils internes de la plateforme. L’hôte fournit l’identifiant d’exécution à `/api/v1/platform-tools/` ; les clés d’espace de travail externes passent par la connexion de gestion décrite ci-dessous. Les outils internes acceptent directement les champs propres à la tâche et les modifications soumises à un contrôle de version. Ils renvoient des résultats métier et n’utilisent pas les outils d’API bruts comme solution de repli. Par exemple, pour changer le modèle d’un agent, envoyez `agent_id`, la version observée `expected_version` et `model` ; Service conserve le reste de la configuration. Les outils de planification construisent l’invocation à partir des instructions de la tâche et des options d’exécution. Les secrets de connexion restent dans la configuration ou les flux d’autorisation de confiance. Les identifiants d’exécution internes ne permettent pas de contourner cette séparation en appelant le MCP de gestion externe ou directement les endpoints HTTP du produit.

Pour les agents enregistrés avec une ancienne version, suivez les [instructions de transition vers les outils internes de la plateforme](upgrade-notes.md#internal-platform-tools) avant la mise à niveau.

Pour modifier la configuration d’un agent en indiquant `base_revision_id`, fournissez aussi explicitement `make_default` ; sinon, la requête renvoie `invalid_argument`. Une version obligatoire manquante entraîne une erreur de validation et une version périmée renvoie `precondition_failed`. En cas de conflit de version, relisez la configuration actuelle et soumettez des modifications que vous avez vérifiées à nouveau.

Les clients externes utilisent le [MCP de gestion](mcp.md), avec des enveloppes HTTP et des arguments `request_body`.

## Utilisation, webhooks et identifiants d’environnement

Le groupe `usage` expose neuf opérations de consultation existantes. Elles requièrent un accès en lecture à l’espace de travail et, pour attribuer l’utilisation à des membres, des droits d’administration. Le groupe `subscriptions` expose trois lectures et trois écritures. Les écritures ne manipulent pas de secrets et sont soumises à évaluation. Toutes ces opérations requièrent des droits d’administration dans le périmètre d’autorisation accepté pour l’exécution. Le groupe `egress_credentials` expose uniquement quatre opérations de lecture des métadonnées et de l’état d’application des identifiants. Ces groupes sont désactivés par défaut pour les agents ordinaires et activés dans la définition actuelle de Composer.

Les outils clients natifs `configure_webhook` et `configure_egress_credential` de Composer suspendent l’exécution pour afficher des formulaires privés dans Console. L’utilisateur courant effectue les écritures via les API HTTP existantes ; les clés et les jetons restent en dehors des arguments et des résultats des outils. Les écritures d’identifiants sont exclues du MCP, qu’il soit interne ou externe. Consultez [Composer](agent-composer.md#configure-webhooks-and-credentials) pour le parcours utilisateur, les conflits de version et l’application asynchrone des identifiants.

## Gérer des conversations indépendantes

Activez `execution_control` pour utiliser `create_thread`, `send_thread_message` et `interrupt_run`. Ce groupe est désactivé par défaut, y compris dans Composer ; ses écritures sont soumises par défaut à une évaluation. Activez `execution` pour consulter l’avancement et les résultats, puis sélectionnez la compétence intégrée `platform-operations` pour fournir les consignes du workflow. Les appels requièrent l’autorisation `run` actuelle sur l’espace de travail, dans la limite du périmètre d’autorisation enregistré pour l’exécution appelante.

```json
{
  "toolsets": {
    "execution": { "enabled": true },
    "execution_control": { "enabled": true }
  },
  "builtin_skills": ["platform-operations"]
}
```

Démarrez une tâche avec `create_thread(agent_id="agent_...", message="Investigate the failed deployment", idempotency_key="investigation-1")`. Indiquez `agent_revision_id` pour sélectionner une révision précise. Omettez `session_id` pour créer une session, avec `title` et `labels` facultatifs ; fournissez `session_id` pour ajouter un fil à une session existante. Les métadonnées de création de session sont incompatibles avec un ID de session existante. Le champ facultatif `environments` accepte les montages initiaux habituels ; s’il est omis, les valeurs d’environnement par défaut de l’agent sélectionné s’appliquent.

L’accusé de réception renvoie `session_id`, `thread_id`, `entry_id`, `entry_status`, `run_id` et `run_status`. Il confirme la soumission. Si l’ID d’exécution est nul, l’entrée est toujours en file d’attente. Suivez l’entrée avec `get_inbox_entry` et consultez les ID de l’exécution en cours et de la plus récente avec `get_thread`. Utilisez ensuite `get_run` et `list_run_items` pour suivre l’exécution. Consultez les sorties voulues par référence avec `read_content`.

| Outil                 | Comportement                                                                                                                                                                                                           |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `create_thread`       | Crée un fil indépendant et soumet son premier message texte.                                                                                                                                                           |
| `send_thread_message` | Accepte `thread_id`, l’agent et sa révision, le texte et une clé d’idempotence. `delivery="steer"` peut transmettre le message à une exécution active compatible ; `next_run` le met en file d’attente pour plus tard. |
| `interrupt_run`       | Accepte `run_id`. Annule immédiatement le travail accepté ou demande au travail en cours de s’arrêter à un point sûr. Interrogez l’exécution pour confirmer l’annulation.                                              |

Si le résultat d’une création ou d’un envoi de message est inconnu, conservez la clé d’idempotence d’origine et tous les arguments lors d’une nouvelle tentative. Une requête modifiée qui réutilise la même clé renvoie `idempotency_key_reused`. Si vous renvoyez la requête à l’identique, Service renvoie la même entrée avec son affectation et son état actuels, sous réserve des autorisations en vigueur. Vous pouvez répéter une demande d’interruption ; si l’exécution est terminée, en échec ou en attente, la demande renvoie un conflit.

Les fils indépendants n’ont pas de lien de délégation avec un agent parent et n’envoient pas automatiquement leurs résultats. Ils ne copient ni l’historique de l’appelant, ni ses en-têtes MCP, ni son identité de bot. Pour déléguer une tâche avec un lien parent-enfant, utilisez des sous-agents configurés. L’envoi d’un message ne résout pas une exécution en attente. Une annulation suspend le traitement automatique de la file jusqu’à ce qu’une action explicite fasse reprendre le fil. Une interruption n’archive pas le fil et ne met pas le bot en pause de façon persistante. Le bot reste responsable de l’association de ses sessions et des commandes de mise en pause qui lui sont propres.

## Connecter un environnement existant

Activez le groupe `environments` pour proposer `list_connectable_environments` et `connect_environment`. Ces outils utilisent les autorisations déléguées à l’exécution en cours et gardent les identifiants confidentiels. La découverte recense les instances existantes utilisables et les opérations configurées, sans démarrer les instances ni vérifier qu’elles sont prêtes.

Pour connecter un environnement, fournissez son ID et un nouvel alias, par exemple `connect_environment(environment_id="env_...", alias="dev")`. L’appel ajoute un montage nommé à l’exécution en cours. Pour l’enregistrer aussi pour les prochaines exécutions ordinaires, définissez `persist_to_thread=true` et fournissez la version du fil observée avec `get_thread` dans `expected_version`. Une version périmée ou un conflit d’alias entraîne le rejet des deux écritures. Les montages existants et l’environnement par défaut sont conservés.

Le nouvel alias est disponible à partir de la prochaine requête principale au modèle, une fois le lot d’outils en cours terminé. N’utilisez pas cet alias dans le même lot, même si vous orchestrez les appels de façon séquentielle. Au tour suivant du modèle, vérifiez le contexte d’environnement courant avant d’utiliser les outils Shell, Files ou Computer avec cet alias. Aucun message supplémentaire de l’utilisateur n’est nécessaire. Même si la connexion a été acceptée, le premier usage peut encore déclencher la préparation de l’environnement ou signaler que la cible est indisponible. Les paramètres d’outils de l’agent et les autorisations sur l’environnement restent applicables.

Consultez les montages par défaut du fil dans `get_thread.environment_mounts`, renvoyé de façon cohérente avec la `version` du fil. Pour consulter les montages acceptés pour une exécution, utilisez `get_run`, puis `read_content` sur `content.environment_mounts`. Les montages ajoutés pour une seule exécution ne figurent pas parmi les valeurs par défaut du fil. Ces deux requêtes consultent l’état enregistré sans vérifier la connexion en direct. La reprise conserve les ajouts acceptés. Les opérations d’arrière-plan déjà lancées gardent leur périmètre d’environnement d’origine.

Mettez à niveau tous les nœuds Control et tous les workers, puis appliquez la migration de protection de la base de données avant d’activer ce groupe d’outils. Les anciens workers peuvent lire les enregistrements de montage, mais ne peuvent pas appliquer des ajouts en cours d’exécution.
