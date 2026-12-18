---
title: Planifications
description: Automatisez l’exécution des agents en arrière-plan avec des expressions cron ou des déclenchements ponctuels, évitez les chevauchements et consultez l’historique de chaque occurrence.
---

Les **planifications** permettent à Service d’envoyer automatiquement des consignes ou des données structurées aux agents, à une date donnée ou à intervalles réguliers. Qu’il s’agisse de produire des synthèses techniques quotidiennes, d’analyser les journaux système la nuit ou d’envoyer des rapports aux clients, les tâches planifiées s’exécutent de façon autonome en arrière-plan sur vos workers distribués.

## Créer et gérer une planification

Vous pouvez créer et tester une planification récurrente directement dans Console :

1. Ouvrez **Schedules → Create schedule**.
2. Donnez un nom à la planification, par exemple `Daily Morning Standup Report`.
3. Sélectionnez **Recurring**, puis indiquez une expression cron à cinq champs (par exemple `0 9 * * 1-5` pour 9 h du lundi au vendredi) et un fuseau horaire IANA (par exemple `America/New_York` ou `Asia/Shanghai`).
4. Cliquez sur **Preview next times** pour consulter les cinq prochaines échéances calculées, en heure locale et en UTC.
5. Sélectionnez l’agent cible, choisissez entre épingler une révision précise et suivre la révision par défaut, puis saisissez les consignes, par exemple : « Résumez les commits Git de la veille et les pull requests ouvertes, en faisant ressortir les points importants pour l’équipe. »
6. Sous **Delivery target**, choisissez **New thread each time** pour créer un fil à chaque occurrence (recommandé pour des rapports indépendants) ou **Reuses one thread** pour conserver un journal au long cours dans un seul fil.
7. Enregistrez la planification. Les nouvelles planifications démarrent à l’état `paused`.
8. Cliquez sur **Run once** pour effectuer immédiatement un essai manuel. Inspectez le résultat pour vérifier les appels d’outils et les réponses.
9. Cliquez sur **Enable** pour activer les déclenchements automatiques par cron.

Service **empêche les chevauchements** : si une occurrence précédente a encore du travail en attente ou en cours à l’échéance cron suivante, Service ignore la nouvelle occurrence avec le motif `overlap`.

## Planifications ponctuelles

Pour exécuter une tâche une seule fois à une date donnée, par exemple déployer une modification de schéma approuvée pendant une fenêtre de maintenance :

1. Choisissez **One time** dans la boîte de dialogue de création.
2. Sélectionnez la date et l’heure souhaitées.
3. Enregistrez la planification, puis activez-la.
4. À l’heure prévue, Service soumet la tâche, fait passer la planification à l’état `completed` et enregistre le résultat de l’exécution.

En cas d’échec temporaire de la soumission, Service peut réessayer dans le délai de retard maximal (300 secondes par défaut). Les nouvelles tentatives s’arrêtent à l’échéance ou lorsque leur nombre maximal est atteint, même si la tâche n’a pas pu s’exécuter.

## Consulter le résultat

À chaque déclenchement, Service crée une fiche d’**occurrence** qui suit le cycle de vie de ce déclenchement :

| État de l’occurrence | Signification                                                                                                   |
| :------------------- | :-------------------------------------------------------------------------------------------------------------- |
| `pending`            | La demande est enregistrée et la soumission reste à terminer                                                    |
| `submitted`          | Le message est enregistré dans la boîte de réception ; il peut être en file d’attente ou en cours de traitement |
| `completed`          | L’exécution associée est terminée ; consultez son résultat                                                      |
| `failed`             | La soumission a été refusée ou le nombre maximal de tentatives a été atteint                                    |
| `skipped`            | Un chevauchement ou l’expiration du délai a empêché la soumission                                               |
| `cancelled`          | Une modification de la planification a annulé la demande en attente                                             |

Cliquez sur une ligne de l’historique de la planification pour consulter le résultat, vérifier les arguments exacts des outils ou suivre l’intégralité de la trace d’exécution dans la vue **Debug**.

## Échecs de soumission

En cas d’échec temporaire, Service réessaie avec un délai exponentiel plafonné et respecte `Retry-After`, dans la limite de l’échéance et du nombre de tentatives de l’occurrence. Les occurrences qui expirent passent à `skipped` ; celles qui épuisent leurs tentatives passent à `failed`. Un problème persistant d’autorisation ou de cible peut mettre la planification en pause automatiquement. Une entrée invalide ou une erreur interne inattendue fait échouer uniquement l’occurrence en cours ; les déclenchements suivants restent actifs. Consultez `reason` et `last_error` dans l’historique des occurrences.

À l’état `submitted`, le message a atteint la boîte de réception, même s’il attend la fin d’une exécution active. Un éventuel échec de l’exécution ne déclenche pas de nouvelle soumission du message.

## Utiliser l’API HTTP

Vous pouvez créer, modifier et déclencher des planifications par programme via l’API de Service.

Envoyez une requête `POST /api/v1/schedules` avec une clé d’idempotence :

```json title="create_schedule.json"
{
  "name": "Daily Morning Standup Report",
  "schedule": {
    "type": "cron",
    "expression": "0 9 * * 1-5",
    "timezone": "America/New_York"
  },
  "target": {
    "mode": "new_thread",
    "session_id": null
  },
  "invocation": {
    "agent_id": "agent_reporter_123",
    "agent_revision_id": null,
    "payload": {
      "content": [
        {
          "type": "text",
          "text": "Generate the morning engineering summary."
        }
      ]
    }
  }
}
```

La réponse contient l’identifiant de la planification et son ETag actuel :

```json
{
  "id": "sched_abc123",
  "name": "Daily Morning Standup Report",
  "state": "paused",
  "created_at": "2026-11-20T10:00:00Z"
}
```

Pour effectuer immédiatement un essai manuel via l’API :

```bash
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/schedules/sched_abc123/dispatch" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "If-Match: $SCHEDULE_ETAG" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{}'
```

Endpoints courants de gestion des planifications :

| Action                                        | Requête HTTP                                                   |
| :-------------------------------------------- | :------------------------------------------------------------- |
| **Consulter les détails d’une planification** | `GET /api/v1/schedules/{id}`                                   |
| **Modifier la configuration**                 | `PATCH /api/v1/schedules/{id}` (`If-Match` obligatoire)        |
| **Activer la planification**                  | `POST /api/v1/schedules/{id}/enable`                           |
| **Mettre la planification en pause**          | `POST /api/v1/schedules/{id}/pause`                            |
| **Archiver la planification**                 | `POST /api/v1/schedules/{id}/archive` (`If-Match` obligatoire) |
| **Lister les occurrences**                    | `GET /api/v1/schedules/{id}/occurrences`                       |

### Réutiliser un environnement et un navigateur à chaque déclenchement

Vous pouvez réutiliser les mêmes fichiers de travail et les mêmes connexions dans le navigateur tout en séparant l’historique des conversations de chaque occurrence. Réglez `target.mode` sur `new_thread`, puis ajoutez ces champs à `invocation` dans la requête de création. Remplacez les identifiants d’exemple par ceux de ressources du même espace de travail. Vous pouvez aussi sélectionner une seule des deux ressources.

```json
{
  "environments": [{"name": "workspace", "environment_id": "env_0123456789abcdef01234567"}],
  "browser_binding": {"browser_id": "browser_0123456789abcdef01234567"}
}
```

Déclenchez une occurrence manuellement et ouvrez sa première exécution. Vérifiez les identifiants des ressources sélectionnées dans `environment_mounts` et `browser_binding`. Au moment de soumettre l’occurrence, Service vérifie les identifiants des ressources, leur état et leurs droits d’accès. Si un identifiant est introuvable, si une ressource a été libérée ou si l’accès a été révoqué, consultez le motif de l’échec dans l’occurrence.

Par défaut, les fils partagent le profil du navigateur et l’état de connexion, et chacun gère ses propres onglets. Avec `target.mode: "thread"`, rattachez les ressources au fil cible et omettez ces deux champs dans la requête de création.

## Suivre l’état en direct et consulter l’historique

Pour suivre la progression des exécutions en temps réel au fil des déclenchements, connectez-vous au flux de session :

```text
GET /api/v1/sessions/{session_id}/stream
```

Le flux SSE transmet les changements d’état `schedule` et `occurrence` ainsi que les fragments de tokens générés en direct. Pour envoyer automatiquement les rapports dans Slack, par e-mail ou à un système de supervision interne, configurez un [webhook](webhooks.md) abonné à l’événement `schedule_occurrence.completed`.
