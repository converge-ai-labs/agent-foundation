---
title: Options d’exécution avancées
description: Initialisez les nouveaux fils de Service avec un historique importé, transmettez des en-têtes d’appelant par connexion MCP et réglez le transfert des appels d’outils en arrière-plan et le guidage en cours d’exécution.
---

Utilisez ces options si votre application doit importer un historique, transmettre un contexte métier par en-têtes ou régler le transfert des appels d’outils en arrière-plan et le guidage en cours d’exécution. Partez d’une [intégration applicative](connect-application.md) opérationnelle. Conservez la politique acceptée et vérifiez le résultat de tout appel d’outil dont l’issue est incertaine avant de le relancer.

## Choisir comment une exécution se termine

Pour une vérification périodique qui ne doit répondre que lorsqu’il y a quelque chose à signaler, ajoutez ceci à la requête d’exécution :

```json
{
  "options": {
    "overrides": {
      "output_spec": {
        "alternatives": ["text", "builtin.finish_silently"]
      }
    }
  }
}
```

Cette option remplace le contrat de sortie de l’agent pour cette seule exécution. Si le modèle choisit `finish_silently`, l’exécution s’achève (`status: "completed"`) avec `output: null` et sans réponse finale dans la conversation. Vérifiez toujours `status` pour distinguer cette fin silencieuse des états `waiting` et `failed`. Indiquez au modèle dans votre message ou vos instructions quand utiliser l’outil.

Pour que votre application fournisse la valeur finale, ajoutez une alternative `client_tool` avec `name`, une `description` facultative et un `schema` de paramètres de type objet. Lorsque `pending.calls` indique `terminal: true`, renvoyez le résultat de l’appel via `POST /runs/{run}/resume` en utilisant exactement `tool_call_id` comme clé dans `calls`, avec `"approvals": {}`. Un résultat `returned` termine l’exécution de reprise avec sa `value` ; un résultat `failed` la fait échouer. Aucun second appel au modèle n’a lieu. Si la valeur renvoyée dépasse la limite de sortie configurée pour l’exécution, la reprise renvoie `413 payload_too_large`. Réessayez sur la même exécution en attente avec une valeur plus petite. Envoyez tout texte de suivi dans un message distinct.

## Accès au réseau privé

Pour une exécution, définissez `options.configuration.private_network_access` sur `deny` ou `allow_local`. Si le champ est absent ou vaut `null`, Service applique d’abord le réglage de la session, puis le réglage effectif de l’agent, puis la [valeur de déploiement](configuration.md#outbound-requests). `providers.private_network_access` fixe la limite de l’opérateur : `deny` interdit aux nouvelles exécutions d’activer cet accès.

Ce fragment limite l’exécution à `vllm.internal` et conserve la politique héritée. Ajoutez `"private_network_access": "deny"` dans `configuration` pour exiger des destinations publiques. Si un message de pilotage contient une configuration, ses règles d’hôtes et ses extensions doivent correspondre à celles de l’exécution active. Si le message omet la politique réseau, celle de l’exécution active reste en vigueur.

```json
{"options": {"configuration": {"allowed_hosts": ["vllm.internal"]}}}
```

## Importer le contexte d’une conversation

Pour poursuivre une conversation externe, transmettez son historique terminé à côté du nouveau message dans `POST /threads`. Remplacez l’identifiant fictif de l’agent :

```json
{
  "agent_id": "ap_...",
  "message_history": [
    {"kind": "request", "parts": [{"part_kind": "user-prompt", "content": "We are planning a trip to Kyoto."}]},
    {"kind": "response", "parts": [{"part_kind": "text", "content": "How many days will you stay?"}]}
  ],
  "input": {"content": [{"type": "text", "text": "Three days. Suggest an itinerary."}]}
}
```

`message_history` utilise le format JSON des messages de Pydantic AI et est limité à 256 messages et 256 Kio de JSON normalisé. Il accepte du texte utilisateur, du texte généré par le modèle et des échanges terminés entre appels d’outils et résultats. Chaque appel importé doit être suivi d’un résultat correspondant par nom et par identifiant avant la réponse suivante, le message utilisateur suivant ou la fin de l’importation. Les appels importés servent uniquement de contexte ; ils ne sont pas exécutés.

Placez les instructions système dans la configuration de l’agent et les pièces jointes multimédias du message courant dans `input`. `message_history` accepte uniquement des tours de conversation antérieurs et terminés. Les métadonnées de l’application externe et les identifiants d’exécution ou de conversation sont lisibles dans le JSON transmis, puis supprimés avant l’exécution. Les données de consommation importées ne sont pas comptabilisées par Service.

L’importation initialise uniquement le nouveau fil. Les messages suivants et les bifurcations reprennent à partir de son point de contrôle enregistré. L’importation ne crée ni exécution historique dans Service ni élément d’affichage, et ne peut pas remplacer l’historique d’un fil existant. Les applications Python qui utilisent déjà Pydantic AI peuvent sérialiser les messages avec `ModelMessagesTypeAdapter.dump_json`. Les autres clients peuvent fournir le JSON directement.

## En-têtes de contexte des requêtes

Transmettez les métadonnées métier communes aux requêtes envoyées aux modèles et aux serveurs MCP dans le corps du message :

```json
{"options": {"context": {"headers": {"x-trace-id": "trace-123", "x-tenant-id": "acme"}}}}
```

La transmission est activée par défaut. N’incluez que les valeurs destinées à ces fournisseurs et serveurs MCP. Les valeurs sont lisibles dans les options d’exécution. Stockez les secrets dans les identifiants du fournisseur ou de la connexion. Les en-têtes HTTP entrants ne sont pas copiés automatiquement. L’objet accepte jusqu’à 32 noms distincts sans tenir compte de la casse, des valeurs en ASCII imprimable de 4 096 caractères au plus et un total de 8 Kio. Les noms liés à l’authentification et au transport sont réservés.

Par défaut, le contexte persiste au sein d’un fil. Les messages suivants qui l’omettent conservent la dernière valeur acceptée. Un objet explicite remplace tout le contexte, et `{"options": {"context": {"headers": {}}}}` l’efface. Une nouvelle exécution déclenchée par le résultat tardif d’un outil ou d’un sous-agent lit la dernière valeur du fil, tandis qu’une exécution active et ses tentatives de reprise conservent l’instantané pris lors de leur admission. Un message de guidage peut omettre le contexte ou le répéter ; s’il transmet une autre valeur, il est mis en attente jusqu’à une exécution ultérieure. Les fils fondés sur un instantané suivent les mêmes règles de contexte et conservent leur configuration d’exécution figée.

Les sous-agents asynchrones héritent d’abord de l’instantané de l’exécution parente, puis conservent leur propre contexte dans leur fil. Si aucun contexte n’est fourni, une bifurcation ordinaire part d’un contexte vide ; une bifurcation qui conserve l’instantané hérite du contexte du fil source. Les lectures HTTP exposent le contexte, tandis que les projections de requête MCP l’omettent. Le contexte n’est pas copié automatiquement dans les prompts, l’historique ou les environnements de commande.

En cas de noms communs, les en-têtes des requêtes au modèle et les `mcp_headers` propres à une connexion priment sur les en-têtes partagés. Les identifiants et les en-têtes de protocole protégés restent prioritaires. La transmission requiert l’activation de la catégorie dans le déploiement et de `config.forward_context_headers` sur la cible. Si le réglage de la cible est omis, `A13N_HARNESS_FORWARD_CONTEXT_HEADERS` s’applique (`true` par défaut). L’enregistrement d’une connexion MCP conserve la valeur effective. Désactivez une catégorie avec `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS=false` ou `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS=false`. Les opérations de récupération web, de navigateur et de shell ne transmettent pas automatiquement ces en-têtes.

## En-têtes propres à une connexion MCP

Utilisez `mcp_headers` au niveau du fil si seule une connexion MCP a besoin de données de contexte non secrètes. Renseignez ce champ à la création du fil ou modifiez-le par PATCH avec `If-Match` :

```json
{"mcp_headers": {"conn_...": {"x-tenant-id": "acme"}}}
```

Remplacez la valeur fictive par l’identifiant d’une connexion MCP activée dans l’espace de travail. L’objet accepte jusqu’à 32 connexions et 16 Kio au total. Les noms réservés à l’authentification et au protocole, y compris ceux qui servent aux identifiants de la connexion, sont refusés. Chaque exécution fige ces en-têtes lors de son acceptation. Les bifurcations et les sous-agents asynchrones en héritent. Les vues d’exécution n’en affichent pas les valeurs.

## Politique d’exécution

Réglez séparément le transfert des appels d’outils et le guidage :

- `tools.mode: inline` attend la fin de l’appel d’outil. `auto` peut renvoyer une référence d’exécution conservée une fois le délai d’attente au premier plan écoulé.
- `steering: boundary` applique le guidage à la frontière entre deux phases d’exécution du modèle. `immediate` peut interrompre l’attente au premier plan.

Par défaut, Service utilise `auto`, un délai d’attente de cinq secondes au premier plan et `immediate`. Ce fragment de configuration d’agent rend ces choix explicites :

```json
{"execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 5}, "steering": "immediate"}}
```

Chaque champ individuel suit cet ordre de priorité : **surcharge de l’exécution → surcharge du fil → révision de l’agent sélectionnée → valeur par défaut du déploiement**. Utilisez `config.execution` sur l’agent, `execution` à la création du fil ou dans un PATCH, et `options.execution` dans un message. Un PATCH sur le fil requiert `If-Match`. Les champs omis restent inchangés, les champs individuels mis à `null` héritent de leur valeur, et `{"execution":null}` efface toute la surcharge.

La politique effective est figée dès l’acceptation de l’exécution, y compris lors d’une mise en file d’attente. Elle reste la même en cas de récupération, de transfert, de reprise ou de continuation automatique. Les messages de guidage peuvent omettre les champs individuels ou répéter les valeurs en vigueur. Toute modification renvoie `execution_policy_immutable`. Pour changer de politique, envoyez le message avec `delivery: next_run`. Les appels conservés auparavant restent accessibles même si la nouvelle exécution utilise le mode inline.

Dans Console, les paramètres de l’agent présentent la **Politique d’exécution**, tandis que les **Actions de session** permettent de choisir les valeurs par défaut du fil. Les **Options** d’une nouvelle session et les réglages du champ de saisie quand le fil est inactif s’appliquent à une seule exécution. **Détails → Politique d’exécution** affiche les valeurs figées. Le délai d’attente au premier plan accepte de 0 à 300 secondes et limite le temps pendant lequel un appel d’outil reste bloquant avant de passer au suivi en arrière-plan.

### Variables d’environnement des commandes

Utilisez `execution.environment` aux trois mêmes niveaux pour définir des valeurs par défaut non secrètes pour les commandes :

```json
{"execution": {"environment": {"APP_MODE": "staging", "EMPTY": ""}}}
```

Chaque clé suit cet ordre de priorité : **commande → exécution → fil → agent → recette d’environnement figée**. Un PATCH sur le fil remplace l’objet entier s’il est fourni ; `null` ou `{}` efface ce niveau. Une chaîne vide définit une valeur vide. Supprimer une clé rétablit la valeur du niveau inférieur. La possibilité de retirer explicitement une variable au niveau d’une commande dépend du fournisseur. Utilisez une casse cohérente pour les noms sous Windows.

L’exécution fige la superposition des valeurs de l’agent, du fil et de l’exécution. Les commandes shell, les processus d’arrière-plan et leurs processus enfants ordinaires reçoivent ces valeurs sans modifier les variables globales du sandbox. Les sous-agents synchrones les partagent ; les sous-agents asynchrones héritent de la politique figée et les bifurcations qui conservent un instantané la gardent. Les bifurcations ordinaires utilisent l’agent et les options sélectionnés pour elles. Conservez les identifiants dans le stockage de secrets prévu à cet effet.

## Exécutions d’outils conservées

Avec le transfert automatique, un appel pris en charge se poursuit en arrière-plan après que le modèle a reçu une référence `exec-*`. Lisez le résultat associé à cette référence pour récupérer le résultat final. Une invocation CodeAct conservée comprend ses appels imbriqués.

Les exécutions shell sur Envd survivent au remplacement d’un worker tant que la génération d’origine du daemon et la session Envd restent disponibles. Le worker de remplacement suit le même processus avec son identifiant d’exécution initial, même si la réponse au démarrage a été perdue. Il utilise le montage capturé par l’exécution d’origine et les autorisations en vigueur, sans lancer une autre commande ou exécution. En cas de perte temporaire de connexion, la récupération reste en attente. Si la génération du daemon a disparu, que la session Envd a expiré ou qu’aucun élément natif ne confirme l’exécution, celle-ci se termine en état `lost`, avec des effets incertains. Les autres appels exécutés dans le processus du worker, dont les continuations CodeAct suspendues, passent à `lost` si ce worker disparaît.

Un fil réutilise les sessions Envd compatibles d’une exécution à l’autre et pendant les pauses qui attendent une intervention humaine. Un travail actif maintient la session en vie. À sa libération finale commence le délai d’inactivité de la session, d’une heure par défaut. Une modification des liaisons ou des politiques d’exécution entraîne l’utilisation de sessions distinctes. Les exécutions restent sur le worker qui détient le contexte d’exécution actif du fil jusqu’à ce qu’il en perde la propriété ou qu’un autre worker la reprenne.

Ouvrez **Exécutions d’outils** depuis le menu de la session ou les détails d’une exécution dans Console. Sélectionnez **Inspecter** pour voir les métadonnées et **Lire le résultat** pour en lire un fragment de taille limitée. Les opérations API sont disponibles sous `/threads/{thread_id}` :

| Endpoint                                       | Action                                                                        |
| ---------------------------------------------- | ----------------------------------------------------------------------------- |
| `GET /tool-executions`                         | Lister les appels, avec filtrage facultatif par `run_id`, `active` ou `kind`. |
| `GET /tool-executions/{execution_id}`          | Consulter l’état.                                                             |
| `GET /tool-executions/{execution_id}/result`   | Lire avec `offset`, `limit` et `version`.                                     |
| `POST /tool-executions/{execution_id}/cancel`  | Demander l’annulation.                                                        |
| `POST /tool-executions/{execution_id}/respond` | Transmettre le résultat d’une demande asynchrone.                             |

Dans Console, répondez aux questions asynchrones ou ignorez-les au-dessus du champ de saisie. Dans votre application, recherchez les demandes ouvertes avec `?active=true&kind=external`, puis envoyez `{"status":"succeeded","value":…}` ou `{"status":"failed","error":"…"}`. Vous devez disposer du droit `run` sur l’espace de travail pour répondre, et les questions requièrent un compte humain. En cas de nouvelle tentative, renvoyez la même réponse. Une réponse modifiée ou une demande annulée renvoie `409`. Ignorer une demande ne démarre pas de nouvelle exécution.

Les références appartiennent à un fil précis. La première récupération du résultat par l’agent ou sa première remise à la boîte de réception déclenche le délai de conservation des résultats remis : une heure par défaut, sans dépasser 24 heures après la fin de l’appel. L’inspection depuis Console ou via HTTP, y compris la lecture du résultat, ne change ni la remise ni la rétention. Les lectures répétées ne prolongent pas la rétention. Les références expirées renvoient `404`.

L’acceptation d’une annulation et la fin du nettoyage sont deux étapes distinctes. Arrêter l’exécution d’origine demande l’annulation de ses appels conservés et empêche le déclenchement d’exécutions par des résultats tardifs. L’arrêt d’une exécution ultérieure annule uniquement les appels qui lui appartiennent. Les montages restent utilisés jusqu’à la fin du travail conservé et du nettoyage.
