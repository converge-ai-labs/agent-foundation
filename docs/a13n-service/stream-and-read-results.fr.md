---
title: Suivre et lire les résultats
description: Abonnez-vous aux flux SSE de session et de fil de Service, associez les entrées de la boîte de réception aux exécutions et reconstituez l’état de la conversation après une reconnexion.
---

Après avoir [envoyé une demande depuis votre application](connect-application.md), conservez les identifiants de session, de fil et d’entrée de la boîte de réception figurant dans l’accusé de réception. Pour obtenir le résultat final, lisez la sortie enregistrée de l’exécution. Si votre interface doit afficher la progression, abonnez-vous aussi au flux de la session. La déconnexion d’un client qui observe l’exécution ne l’annule pas.

## Résultats

Appelez `GET /runs/{run_id}` et choisissez la suite d’après le champ `status` :

| État                  | Action                                                                                |
| --------------------- | ------------------------------------------------------------------------------------- |
| `accepted`, `running` | Continuez à suivre cette exécution.                                                   |
| `completed`           | Lisez `output` : du texte ou du JSON conforme à `output_spec`.                        |
| `waiting`             | Lisez `pending` et fournissez une réponse complète pour reprendre l’exécution.        |
| `failed`              | Examinez `failure.code` et `failure.message`.                                         |
| `cancelled`           | Consultez l’historique enregistré avant de poursuivre le fil ou de créer une branche. |

Pour chaque message envoyé, vérifiez quelle exécution a traité l’entrée de la boîte de réception (`assigned_run_id` et état `consumed`). Une entrée affectée peut repasser à `pending` si elle n’a pas été intégrée, et d’autres exécutions peuvent se succéder dans le même fil.

Utilisez `/runs/{run_id}/items` pour consulter les éléments à afficher dans l’ordre. L’endpoint renvoie les éléments récents et le champ `complete`. Pour remonter dans l’historique, utilisez le numéro d’ordre du premier élément comme valeur de `before` ; pour avancer, utilisez `after`. Pour les champs de plus de 32 KiB, suivez les références `content_refs` et lisez le contenu enregistré à l’adresse `/runs/{run_id}/contents/{content_id}`. Service conserve au plus 16 MiB par champ ; `truncated` signale qu’il n’en a conservé que le début. Les actions de Console qui affichent le contenu intégral ou enregistré utilisent ces références.

Pour diagnostiquer un problème, `/runs/{run_id}/agent` renvoie la configuration utilisée, `/lineage` indique les exécutions antérieures dont celle-ci est issue et `/attempts` décrit l’exécution initiale, sa récupération ou son transfert à un autre worker. `/threads/{thread_id}/runs` liste les exécutions de la plus récente à la plus ancienne. `current_run_id` identifie le travail en cours ; `last_run_id` identifie l’exécution terminée dont l’historique sert de point de départ à la suite.

## Suivre le flux d’une session

Utilisez `GET /sessions/{session_id}/stream` pour afficher l’activité de toute la session en direct. À chaque connexion, le flux SSE repart de l’état courant, sans curseur de reconnexion.

| Événement   | Action du client                                                                                                                                                                             |
| ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread`    | Remplacez le fil ainsi que les exécutions courante et précédente indiquées.                                                                                                                  |
| `items`     | Remplacez les éléments de cette exécution à partir du numéro d’ordre `first` ; conservez les éléments définitifs qui précèdent. Poursuivez l’affichage en direct à partir de `continuation`. |
| `delta`     | Appliquez la sortie provisoire à l’affichage de l’exécution.                                                                                                                                 |
| `gap`       | Signalez la sortie manquante et attendez la prochaine trame `items` pour la rétablir.                                                                                                        |
| `app_ready` | Activez les [applications MCP](mcp-apps.md#mcp-apps-for-embedding-applications) indiquées.                                                                                                   |

Une trame `items` avec `complete: true` contient les éléments définitifs à afficher pour l’exécution. Consultez l’état de l’exécution pour connaître son issue. Après une reconnexion, écartez les affichages incomplets et reconstituez les exécutions actives à partir du nouvel instantané. Consultez `/runs/{run_id}/items` pour les exécutions qui se sont terminées pendant la déconnexion. Ignorez les noms d’événements inconnus.

Reconnectez-vous avec un délai d’attente croissant et aléatoire, plafonné à 30 secondes. Respectez `Retry-After` pour les réponses 429 ou 503. Pour tout autre refus `4xx` ou toute trame invalide, examinez et corrigez la requête ou les données avant de réessayer. Le flux transmet les mises à jour provisoires ; les éléments enregistrés constituent l’historique durable de l’affichage. Les schémas des trames sont exportés dans `proto/a13n-service/session-stream.schema.json`.
