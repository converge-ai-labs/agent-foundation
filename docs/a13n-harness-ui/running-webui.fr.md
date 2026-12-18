---
title: Exploiter et redémarrer la WebUI
description: Placez la WebUI derrière un proxy inverse, gérez les clés d’accès, redémarrez le serveur proprement pour reprendre les Runs interrompus et consultez ses journaux.
---

Utilisez ce guide pour exploiter votre instance Harness UI ou l’ouvrir à des collaborateurs de confiance. Commencez par [démarrer la WebUI et vérifier une conversation](webui.md#start-the-server). L’accès à l’instance donne accès aux permissions de l’atelier. Pour des utilisateurs managés et une exécution durable entre workers, utilisez [Service](../a13n-service/index.md).

## Authentification et conservation des clés

Au démarrage, le serveur affiche son adresse habituelle. S’il génère une clé, il affiche aussi cette clé et le lien de connexion qui la contient dans son fragment. Après connexion, le navigateur retire le fragment et conserve la clé dans le `localStorage` de la même origine pour authentifier les requêtes API. **Log out** retire la clé et ferme les vues protégées. Les ressources statiques ne contiennent aucune clé.

Ordre de priorité de la clé : `--apikey`, `A13N_HARNESS_UI_API_KEY`, puis une clé générée pour le processus. Les clés fournies ne sont pas réaffichées, mais le système d’exploitation peut exposer les arguments de la ligne de commande. Les clés vides et les valeurs répétées contradictoires sont refusées.

`--dangerous-skip-permissions` désactive uniquement l’authentification Web. Les permissions de l’Agent et les réglages de partage continuent de s’appliquer. Cette option est incompatible avec une clé fournie explicitement. `--api-key` et `--dangerously-bypass-permission` restent disponibles comme alias de compatibilité. Consultez les [options CLI](command-reference.md#webui) avant d’exposer le serveur.

## Proxys inverses et adresses publiques

1. Ajoutez votre adresse externe au YAML racine sélectionné. Remplacez le protocole, le nom d’hôte et le port d’exemple par les vôtres :

   ```yaml
   webui:
     allowed_origins:
       - "https://workbench.example.com:8090"
   ```

2. Configurez la terminaison TLS et les mises à niveau WebSocket. Conservez le `Host` externe (port compris) et l’`Origin` du navigateur ; transmettez le protocole HTTPS sous la forme `X-Forwarded-Proto: https`.

3. Si le proxy se connecte depuis une adresse autre que la boucle locale `127.0.0.1`, définissez `FORWARDED_ALLOW_IPS` dans l’environnement du processus WebUI. Indiquez les IP ou réseaux du proxy tels qu’ils apparaissent depuis le processus ou le conteneur. Configurez le proxy pour écraser les en-têtes de transfert fournis par le client.

4. Redémarrez la WebUI, ouvrez l’adresse externe, connectez-vous et vérifiez une conversation et une connexion interactive.

L’origine est vérifiée sur le protocole, le domaine et le port. L’exemple n’autorise ni HTTP ni le port 443. La valeur par défaut `[]` limite l’accès à l’adresse d’écoute ; `allowed_origins: ["*"]` autorise toute adresse. Ces réglages conservent l’authentification et n’activent pas l’accès API interorigines. Ne faites confiance qu’aux proxys réels : ne contournez pas le contrôle en réécrivant des en-têtes vers la boucle locale ou en acceptant les en-têtes de transfert de toutes les sources. Voir les [origines autorisées](configuration.md#webui-allowed-origins).

L’appairage d’un appareil renvoie des chemins relatifs à la racine, résolus par rapport à l’URL de l’hôte appairé. L’URL conserve le protocole HTTPS et le port publics. Après approbation, vérifiez que l’appareil est connecté et dispose des permissions de bureau de l’OS dans les paramètres.

## Redémarrer ou mettre à jour le serveur

1. Enregistrez vos modifications privées dans l’éditeur.
2. Appuyez une fois sur Ctrl+C ou envoyez SIGTERM. Attendez **WebUI stopped** et l’arrêt du processus.
3. Pour une mise à jour, installez le nouveau paquet après l’arrêt en suivant la [procédure d’installation](installation.md).
4. Redémarrez avec le même répertoire de données. Inspectez les conversations interrompues et les éventuelles erreurs de reprise.

Un arrêt normal enregistre les points de contrôle de la racine et de ses enfants, finalise les environnements et consigne une passation pour chaque famille de tâches complète. Une famille lente ne bloque pas les autres travaux déjà enregistrés. Au démarrage suivant, la passation est consommée une fois. Les tâches compatibles reprennent dans de nouveaux Runs avec les résultats d’outils terminés, sans renvoyer les requêtes utilisateur.

`shutdown_timeout_seconds` (60 secondes par défaut) est un délai de grâce commun à l’application, partagé entre l’admission, les points de reprise et le travail actif. Chaque phase utilise le temps restant. Appuyez à nouveau sur Ctrl+C pour écourter le délai et demander une annulation anticipée, tout en laissant le nettoyage et la finalisation du stockage s’achever.

Le délai de grâce ne borne pas la durée totale de l’arrêt. Après la fin de l’annulation, une racine qui attendait une réponse du modèle peut conserver son dernier point de contrôle de requête. Une famille dont des outils n’ont pas terminé, ou dont un point de contrôle ou un environnement n’a pas été finalisé, est exclue. L’annulation et le nettoyage prennent du temps. Du code Python de confiance qui ignore l’annulation peut retarder l’arrêt. Utilisez un superviseur externe si vous avez besoin d’une échéance stricte. Laissez l’ancien processus s’arrêter avant de lancer son remplaçant.

Après un arrêt forcé ou un incident, la WebUI qui redémarre avec les mêmes données reprend automatiquement le travail racine uniquement si celui-ci attendait une réponse du modèle à un point de contrôle durable marqué pour reprise. Le Model peut recevoir à nouveau cette requête ; les résultats d’outils déjà enregistrés restent dans l’historique. Des enfants asynchrones actifs n’empêchent pas la reprise à un point de contrôle racine sûr, mais ils ne sont pas redémarrés. Leur état enregistré reste consultable et l’inspection des enfants signale l’absence de processus local propriétaire. Une racine interrompue pendant le traitement d’un outil, y compris en attendant un enfant, reste hors de la reprise automatique après la perte du processus. Un arrêt explicite, un Thread archivé ou une décision humaine en attente reste en l’état. Live, le Bot et la mémoire suivent leurs propres cycles de vie.

Consultez l’historique et les journaux avant de rejouer un effet incertain ou de retenter une reconstruction qui a échoué. Avant d’appeler le modèle, la reprise vérifie l’exécution d’origine, le point de contrôle choisi et la configuration capturée. Une tentative échouée déjà consommée n’est pas répétée à chaque démarrage. Les zones de saisie partagées enregistrées sont restaurées dans la limite de leur rétention. Les terminaux natifs, anciens handles de shell et éditeurs non enregistrés ne sont pas restaurés. Utilisez des versions compatibles pour remplacer un processus par le suivant. Une ancienne version qui ne sait pas lire les nouvelles données de reprise ne convient pas à un retour arrière.

## Journaux du serveur et arrêt

Réglez les journaux avec `process.log_level` et `process.log_format`. INFO journalise l’activité API normale et les phases d’arrêt avec le temps écoulé et le délai de grâce restant. DEBUG ajoute les ressources statiques, les sondes de santé et les détails du nettoyage. Les entrées API consignent les modèles de route, les états, les durées, les codes et les identifiants générés, sans les corps, les clés, les valeurs de requête ou les chemins natifs.

| Observation                                                            | Action                                                                                                                    |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| **Stopping WebUI**                                                     | Attendez le nettoyage ; **WebUI stopped** confirme la fin                                                                 |
| Arrêt lent                                                             | Vérifiez la phase indiquée ; appuyez de nouveau sur Ctrl+C pour écourter le délai de grâce tout en terminant le nettoyage |
| **Connection interrupted**                                             | Laissez la reconnexion se faire ou sélectionnez **Retry now** ; si le serveur est arrêté, redémarrez-le d’abord           |
| `thread_history_continuation_changed` / `thread_continuation_conflict` | Actualisez la conversation                                                                                                |
| `object_payload_incompatible`                                          | Consultez l’objet, la version et la validation dans les avertissements du stockage ; conservez le répertoire de données   |

La reconnexion actualise l’état en direct. Vérifiez et renvoyez explicitement les saisies ou les enregistrements qui ont échoué. Les Runs et les terminaux continuent après la déconnexion du navigateur. Le niveau WARNING masque les messages de progression habituels.

## Durée de vie du serveur et de l’application

Le serveur conserve l’application même sans navigateur connecté. Une adresse d’écoute hors boucle locale partage les accès de l’instance avec un réseau de confiance ; utilisez TLS et des contrôles d’accès adaptés. Ce mode ne fournit pas d’isolation entre locataires. Les points d’accès non authentifiés `/healthz` et `/readyz` exposent des informations limitées de disponibilité. Une instance prête peut l’être pour la configuration initiale, avant même d’avoir un Model.

Les processus TUI et WebUI compatibles peuvent utiliser la même base locale d’une version à l’autre. Chaque lecteur compatible vérifie directement les tables et colonnes dont il a besoin, tout en conservant les enregistrements des migrations plus récentes. Les incompatibilités de stockage, de version de continuation ou de format des données restent bloquantes. La compatibilité de la base ne transfère pas la propriété des exécutions en cours. Chaque binaire publié conserve ses propres contrôles.

## Conteneurs et ressources installées

Installez la distribution Python sur l’hôte de l’atelier. Le wheel et le sdist incluent les ressources WebUI compilées : les utilisateurs n’ont besoin ni de Node.js ni du code source du frontend. Harness UI est distribué sous forme de paquet Python. Pour un déploiement en conteneur personnalisé, épinglez la version du paquet et configurez l’adresse d’écoute, l’authentification et les montages persistants. L’image `a13n-sandbox` publiée sert aux sandboxes d’exécution Envd des Agents.

Pour le développement dans le dépôt, `make webui` compile et installe les ressources puis démarre un serveur au premier plan, avec une configuration et des données isolées sous `var/harness-ui/`. Si aucune clé n’est fournie, la commande affiche un lien de connexion avec une clé générée. Utilisez `WEBUI_ARGS` pour les options serveur et `CLI_ARGS` pour les options globales :

```bash
make webui WEBUI_ARGS='--port 9000 --no-share-computer'
```

Consultez le [guide de développement](https://github.com/converge-ai-labs/agent-foundation/blob/main/dev/harness-ui/README.md) pour l’initialisation des données et les variables d’environnement de remplacement.

## Options et portée

L’adresse d’écoute, le port, l’authentification et le partage natif sont des options du processus. Les origines supplémentaires autorisées se définissent dans le YAML racine. Consultez la [référence des commandes](command-reference.md#webui) pour la liste complète.

Pour écrire votre propre client, poursuivez avec le [workflow HTTP](http-api.md). Pour intégrer l’application dans votre processus, utilisez l’[application Python](embedding.md). Pour les scripts qui n’ont pas besoin de serveur, utilisez l’[exécution ponctuelle](automation-and-troubleshooting.md#automation-and-diagnostics).
