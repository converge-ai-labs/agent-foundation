---
title: Intégrer des applications MCP
description: Intégrez à votre application web les composants interactifs MCP App issus des conversations Service, avec des origines isolées et des autorisations limitées.
---

Ce guide s’adresse aux développeurs d’applications qui affichent des résultats interactifs renvoyés par une connexion MCP distante. Vous avez besoin d’un client Service authentifié, d’un serveur MCP compatible et d’un pont de communication avec une iframe isolée. Commencez par [configurer et tester la connexion](tools.md#connections), puis ouvrez l’application enregistrée sans relancer l’appel d’outil d’origine.

## Afficher des applications MCP dans votre application

Votre application peut afficher une application MCP à partir d’un résultat d’outil. Service enregistre les arguments d’origine, la déclaration et le résultat complet, dont `_meta`. Il récupère le HTML à l’ouverture de l’application. Console n’affiche pas les applications MCP.

Pour afficher les résultats en direct :

1. Abonnez-vous à `GET /api/v1/sessions/{session_id}/stream`.
2. Traitez tout événement `delta` qui contient `a13n.mcp_apps` comme une référence en cours de chargement. Même `unavailable: false` reste provisoire à ce stade.
3. Attendez `app_ready`, qui confirme que les données d’origine et la référence ont été enregistrées durablement. Identifiez chaque application par la paire `(run_id, app_id)` : ces événements peuvent se répéter après une reconnexion.
4. Ouvrez l’application avec `run_id` et `apps[].app_id` de l’événement.

L’événement arrive après les événements `items` enregistrés qui suivent un point de contrôle contenant l’application. L’exécution peut être encore en cours. Si la publication échoue, la référence est marquée comme indisponible et aucun événement `app_ready` n’est émis. Vous pouvez ouvrir directement les références disponibles et enregistrées que renvoie `GET /api/v1/runs/{run_id}/items`, y compris après la fin d’une exécution survenue pendant votre déconnexion. Le flux du fil n’émet pas `app_ready`.

| Requête                                                   | Corps                                 | Résultat                                                           |
| --------------------------------------------------------- | ------------------------------------- | ------------------------------------------------------------------ |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/open`           | Aucun                                 | Données d’origine enregistrées et HTML actuel                      |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/tools/call`     | `{"name":"increment","arguments":{}}` | Résultat MCP brut dans `result`                                    |
| `POST /api/v1/runs/{run_id}/apps/{app_id}/resources/read` | `{"uri":"ui://counter/app.html"}`     | HTML actuel et métadonnées pour l’URI enregistrée de l’application |

Chaque requête utilise un nouveau client MCP et vérifie les droits d’accès en vigueur. L’ouverture ne relance jamais l’appel d’outil d’origine. Les serveurs qui exigent la session MCP d’origine du worker ne sont pas pris en charge. Les appels déclenchés par les boutons doivent respecter la sélection et les autorisations d’outils de l’agent d’origine, la sélection de la connexion actuelle et la visibilité de l’application. Les opérations qui exigent une approbation ou une validation par le modèle sont refusées. Si votre déploiement applique une politique d’admission, celle-ci doit aussi prendre explicitement en charge l’admission des applications.

Créez l’iframe, appliquez la politique de sécurité du contenu (CSP) de la ressource et les règles d’isolement, puis transmettez les arguments et le résultat d’origine via votre pont MCP App. Votre application gère l’état de la vue et envoie le contexte ou les messages via l’API d’exécution existante. Les résultats des appels d’outil ultérieurs restent chez l’appelant : ils ne remplacent pas le résultat d’origine et n’entrent pas dans l’historique du modèle. Aucun appel n’est relancé automatiquement. Si vous recevez `outcome_unknown`, vérifiez l’état du système externe avant de réessayer. Le HTML est récupéré à chaque ouverture et peut différer de la version utilisée pour un ancien résultat. Si vous passez au format 4 des points de contrôle, mettez à niveau les processus du plan de contrôle et les lecteurs avant de démarrer les nouveaux workers.
