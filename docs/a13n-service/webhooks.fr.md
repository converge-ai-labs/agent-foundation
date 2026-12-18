---
title: Recevoir des webhooks de cycle de vie
description: Configurez des endpoints de webhook pour un espace de travail Service, vérifiez les signatures HMAC-SHA256 des requêtes et traitez les événements d’exécution et de planification de manière idempotente.
---

Utilisez des webhooks si votre serveur doit recevoir des notifications de cycle de vie sans maintenir un flux ouvert. Préparez un récepteur joignable qui vérifie les signatures et conserve durablement les informations nécessaires à la déduplication. Un administrateur de l’espace de travail peut ensuite créer un abonnement et vérifier qu’une notification a bien été livrée.

## Webhooks

Un abonnement envoie les événements de cycle de vie sélectionnés dans l’espace de travail à l’endpoint HTTPS de votre application. La permission `admin` dans l’espace de travail est nécessaire pour gérer les abonnements et inspecter les livraisons. L’endpoint doit respecter la [politique de trafic sortant](configuration.md#outbound-requests) du déploiement à l’enregistrement et à chaque livraison.

Pour valider l’intégration, créez un abonnement, vérifiez une notification dans votre récepteur, puis retrouvez la livraison correspondante dans Console. Avant de déclencher l’événement, préparez le récepteur à vérifier le corps brut de la requête comme décrit ci-dessous.

### Gérer les abonnements dans Console

1. Ouvrez **Settings → Webhooks** dans l’espace de travail, puis sélectionnez **Add Webhook**.
2. Saisissez un nom et l’URL de votre récepteur. Sélectionnez **Common outcomes** pour recevoir `run.waiting`, `run.completed`, `run.failed` et `run.cancelled`.
3. Si nécessaire, limitez les événements à un agent, une session ou un fil. Toutes les conditions indiquées doivent être satisfaites.
4. Sélectionnez **Create Webhook**. Enregistrez le secret de signature dans votre récepteur avant de fermer la boîte de dialogue : il ne s’affiche qu’une fois.
5. Envoyez un message à un agent qui correspond aux critères et attendez que l’exécution atteigne l’un des états sélectionnés.
6. Ouvrez **Deliveries** pour ce webhook, actualisez la liste et examinez l’état et le contenu de la livraison. Côté récepteur, confirmez que le même `webhook-id` a été vérifié et accepté.

Dans **Configuration → Edit**, vous pouvez modifier l’endpoint, les événements, les conditions ou le secret de signature. Laissez le champ du secret vide pour conserver sa valeur actuelle. Vous pouvez aussi activer, désactiver ou supprimer l’abonnement. Les modifications s’appliquent aux notifications futures. Les livraisons en attente conservent l’URL, le contenu et le secret enregistrés. La suppression de l’abonnement élimine ses livraisons en attente, mais les requêtes déjà envoyées peuvent encore parvenir au récepteur. Si un autre administrateur a modifié l’abonnement entre-temps, chargez la version actuelle et vérifiez les modifications que vous aviez saisies avant d’enregistrer.

### Créer un abonnement via l’API

Affectez à `AGENT` l’identifiant d’un agent existant et à `WEBHOOK_URL` l’URL HTTPS de votre récepteur. Utilisez une clé administrateur pour cette requête :

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/subscriptions" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Run outcomes\", \"url\": \"$WEBHOOK_URL\",
       \"kinds\": [\"run.completed\", \"run.failed\", \"run.waiting\"],
       \"filter\": {\"agent_id\": \"$AGENT\"}}"
```

Conservez l’identifiant de l’abonnement et le secret de signature renvoyés. Si vous omettez `signing_secret`, Service génère le secret à partir de 32 octets aléatoires. Si vous fournissez votre propre secret, utilisez le préfixe `whsec_` suivi de 24 à 64 octets encodés en base64 standard. Tout autre format donne `invalid_argument`. L’API renvoie le secret uniquement à la création.

Dans `kinds`, sélectionnez les événements dont votre application a besoin :

| Famille       | Types                                                                                                                                                          |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Exécution     | `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`                                                                   |
| Tentative     | `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed`, `run_attempt.cancelled`                     |
| Planification | `schedule.enabled`, `schedule.paused`, `schedule.completed`, `schedule.archived`                                                                               |
| Occurrence    | `schedule_occurrence.submitted`, `schedule_occurrence.skipped`, `schedule_occurrence.failed`, `schedule_occurrence.cancelled`, `schedule_occurrence.completed` |

`filter` accepte `agent_id`, `session_id`, `thread_id` et `schedule_id`. Chaque identifiant fourni doit être présent dans l’événement et correspondre au filtre. Un filtre de planification inclut aussi les exécutions et les tentatives issues de cette planification. Un événement uniquement lié à une planification ne correspond pas à un filtre de fil.

Pour les planifications, distinguez [la planification de la fin de l’exécution](schedules.md#read-the-result). La création d’une planification en pause n’émet aucun événement. Si la planification est active dès sa création, elle émet `schedule.enabled`. Réessayer la même commande de planification ne produit pas de notification de transition supplémentaire. Les événements passés ne sont ni rejoués ni livrés rétroactivement.

`PATCH /api/v1/subscriptions/{id}` modifie le nom, l’URL, les types d’événements, le filtre, `enabled` ou `signing_secret`. `DELETE` supprime l’abonnement. Les deux opérations exigent la valeur actuelle dans `If-Match`. Le nombre maximal d’abonnements par espace de travail est fixé par `control.subscriptions`, à 32 par défaut.

### Alertes budgétaires

Dans **Settings → Webhooks**, ajoutez **Budget warning** (`budget.warning`), **Budget exceeded** (`budget.exceeded`) ou les deux aux événements sélectionnés. Si une mise à jour de la comptabilisation fait franchir les deux seuils d’un coup, Service envoie uniquement l’événement de dépassement. La notification identifie le budget et sa période de réinitialisation. Elle indique le montant observé et le nombre de requêtes sans prix connu. Laissez le filtre d’agent vide pour inclure les alertes des espaces de travail et des comptes de service. Consultez les [budgets récurrents](monitoring.md#set-a-recurring-budget) pour la configuration.

### Corps de la requête et signature

Chaque notification est une requête `POST` au format JSON. Voici la structure d’un événement d’exécution, avec des identifiants fictifs :

```json
{
  "id": "obx_...",
  "type": "run.completed",
  "occurred_at": "2026-09-24T08:00:00+00:00",
  "workspace_id": "ws_...",
  "run": {"id": "run_...", "session_id": "sess_...", "thread_id": "thread_...", "agent_id": "ap_...",
          "agent_revision_id": "apr_...", "status": "completed", "trigger": "input", "wait_reason": null,
          "failure": null, "schedule_origin": null},
  "attempt": null
}
```

L’événement identifie la transition. Si vous avez besoin de l’état, des options retenues à l’acceptation ou du résultat de l’exécution, récupérez-la via l’API avec un droit de lecture dans l’espace de travail. Les événements de tentative renseignent `attempt` avec `id`, `number`, `status`, `start_reason`, `yield_reason` et `failure`. Si une tentative échouée est relancée, la même exécution revient à l’état `accepted`. Service crée alors une nouvelle livraison `run.accepted` qui possède son propre identifiant et inclut la tentative échouée. Pour dédupliquer les livraisons sans confondre des transitions distinctes, utilisez l’identifiant de livraison plutôt que la paire identifiant d’exécution et type d’événement.

Une exécution mise en attente est clôturée et conserve l’état `waiting` dans l’historique. Sa reprise crée une exécution qui prend le relais avec un nouvel identifiant. Récupérez le fil actuel et sa dernière exécution avant d’agir sur une notification d’attente.

Les événements de planification utilisent `schedule` à la place de `run` et `attempt`, avec `id`, `session_id`, `agent_id`, `name`, `state`, `pause_reason` et `version`. Les événements d’occurrence utilisent `occurrence`, un enregistrement succinct qui comprend les identifiants, l’état et son motif, ainsi que les champs de fin, sans l’instantané des données d’entrée. À la fin, il inclut `execution_outcome`, `completion_run_id` et `completed_at`. Toutes les familles partagent `id`, `type`, `occurred_at` et `workspace_id`. Les exécutions planifiées contiennent `run.schedule_origin: {schedule_id, occurrence_id}`.

Vérifiez les notifications avec une bibliothèque [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks). Transmettez à la fonction de vérification le corps brut exact et les en-têtes suivants :

| En-tête             | Signification                                                                                                                                    |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| `webhook-id`        | Identifiant de livraison, également présent dans `id` dans le corps de la requête. Utilisez-le pour dédupliquer le traitement.                   |
| `webhook-timestamp` | Horodatage de la signature en secondes Unix.                                                                                                     |
| `webhook-signature` | Préfixe `v1,`, suivi du HMAC-SHA256 de `{webhook-id}.{webhook-timestamp}.{body}` encodé en base64. La clé est le secret décodé depuis le base64. |

Pour un récepteur Python doté du paquet `standardwebhooks`, la vérification tient dans une courte fonction :

```python
from standardwebhooks import Webhook


def verify_event(secret: str, headers: dict[str, str], body: bytes) -> dict:
    return Webhook(secret).verify(body, headers)
```

Appelez cette fonction avant de traiter l’événement. Dans votre framework HTTP, associez `WebhookVerificationError` à une réponse `4xx`. Après vérification, dédupliquez par `webhook-id`, enregistrez durablement l’événement pour traitement et renvoyez `2xx`. Ne resérialisez pas le corps avant de vérifier la signature. Synchronisez l’horloge du récepteur : la fonction de vérification refuse les horodatages qui s’en écartent de plus de cinq minutes.

### Livraison et nouvelles tentatives

Service enregistre durablement les livraisons correspondantes en même temps que la transition, puis renouvelle les tentatives qui échouent dans la limite autorisée. Les livraisons peuvent arriver dans le désordre ou plusieurs fois. Une livraison peut passer à `dead` sans atteindre le récepteur. Toute réponse `2xx` reçue dans le délai `control.webhook_timeout` (10 secondes par défaut) valide la livraison. Service ne suit pas les redirections. Le délai peut expirer après l’acceptation de l’événement par votre récepteur : dédupliquez donc chaque nouvelle tentative de la même manière.

Après un échec, Service réessaie avec un délai exponentiel pouvant atteindre 2, 4, 8, … secondes, avec une variation aléatoire de 20 % et un plafond d’une heure. Le nombre maximal de tentatives est défini par `outbox.by_kind.webhook.max_attempts` ou, à défaut, par `outbox.defaults.max_attempts` (12 par défaut). Une livraison passe à `dead` lorsqu’elle épuise ses tentatives.

Consultez `GET /api/v1/subscriptions/{subscription_id}/deliveries` ou la rubrique **Deliveries** de Console. Les enregistrements sont classés du plus récent au plus ancien et indiquent l’état (`pending`, `delivered`, `dead`), les tentatives, la dernière erreur et le contenu. Ajoutez `/{delivery_id}` au chemin de la liste pour consulter une livraison en particulier.

Corrigez le problème du récepteur, puis sélectionnez **Retry delivery** ou appelez `POST /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}/redeliver` pour une livraison `dead` admissible à une relance. La réponse `202` confirme que la relance a été mise en file d’attente avec un nouveau quota de tentatives, tout en conservant l’identifiant, l’URL, le contenu et le secret d’origine. Consultez à nouveau la livraison pour vérifier son issue.

Par défaut, Service conserve les enregistrements un jour après une livraison réussie ou quatorze jours après le passage à `dead`. La politique de la file d’envoi des webhooks fixe ces durées.

Si vous mettez à niveau un déploiement existant, consultez les [signatures des webhooks](upgrade-notes.md#webhook-signatures).
