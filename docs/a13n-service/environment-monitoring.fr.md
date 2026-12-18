---
title: Superviser les environnements
description: Visualisez dans Console l’activité CPU, mémoire, disque et réseau des sandboxes, et connectez Prometheus ou VictoriaMetrics pour conserver l’historique des métriques.
---

La supervision des environnements permet de suivre l’activité CPU, mémoire, réseau et disque d’une cible Envd indépendamment des exécutions des agents. Commencez avec **Cache local** pour obtenir des graphiques sans base de données de métriques. Ajoutez un backend externe pour conserver un historique durable. Pour suivre l’état de Service et l’usage des exécutions, consultez la [supervision de Service](monitoring.md).

## Associer une source de métriques et vérifier la collecte

Vous avez besoin d’un environnement que vous pouvez administrer, d’une cible Envd prise en charge et d’un déploiement de Service avec la supervision activée. Le cache local fonctionne avec les cibles HTTP externes et les cibles Docker ou E2B gérées qui utilisent `envd_http`. La cible doit être en cours d’exécution et l’échantillonnage Envd doit être activé.

1. Ouvrez l’environnement dans Console. Sous **Supervision**, sélectionnez **Configurer**.
2. Dans **Source de données de métriques**, choisissez **Cache local**, puis sélectionnez **Enregistrer la sélection**. Pour un nouvel environnement Docker ou E2B géré utilisant `envd_http`, sélectionnez la source avant la création afin que Service active l’échantillonnage toutes les 10 secondes.
3. Si l’échantillonnage est désactivé sur une cible existante, demandez à son opérateur d’activer l’[échantillonnage Envd](../a13n-envd/configuration.md#system-information-and-resource-monitoring). Sélectionner une source ou démarrer un environnement existant ne reconfigure pas son daemon.
4. Attendez que la cible produise des échantillons, puis sélectionnez **Ouvrir le tableau de bord**. Choisissez une période récente et consultez les **Détails de la requête** pour vérifier la fraîcheur des données et la période effectivement couverte. Exécutez votre charge habituelle pour observer l’évolution de l’utilisation des ressources.

Le cache local conserve les échantillons en mémoire dans le processus Service qui en a la charge. Redis coordonne l’attribution de cette responsabilité et les requêtes entre réplicas. Un redémarrage ou un transfert vers un autre processus peut effacer l’historique. Utilisez un backend externe pour le conserver dans ces situations.

Vous pouvez aussi consulter les 15 dernières minutes via HTTP. Définissez `A13N_SERVICE_URL` sur l’origine de Service, `A13N_API_KEY` sur une clé de l’espace de travail avec le droit de lecture, et `ENVIRONMENT_ID` sur l’identifiant de l’environnement choisi. Pour un environnement privé, vous devez aussi être propriétaire ou administrateur. Cet exemple shell utilise `curl` et `date` pour obtenir un horodatage Unix en secondes :

```sh
END=$(date +%s)
START=$((END - 900))
curl --fail-with-body --silent --show-error \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  --data "{\"metric\":\"system_memory_used_bytes\",\"history\":\"temporary\",\"start\":$START,\"end\":$END,\"step\":60}" \
  "${A13N_SERVICE_URL%/}/api/v1/environments/$ENVIRONMENT_ID/metrics/query"
```

Pour le cache local, examinez `observation.status` et `history.series`. Après avoir enregistré la liaison, vérifiez que des échantillons récents et des points de données apparaissent dans les graphiques. Si le graphique reste vide, vérifiez d’abord la source sélectionnée, la disponibilité de la cible et l’échantillonnage. Pour les sources en mode pull, consultez aussi `GET /api/v1/environments/{environment_id}/metrics/collector` et l’état de la cible dans le collecteur.

Les clients API peuvent définir `metrics_data_source_id` à la création ou appeler `PUT /api/v1/environments/{environment_id}/metrics-binding` en transmettant l’ETag de l’environnement dans `If-Match`. Pour retirer la liaison, définissez l’identifiant de la source sur `null`. Une validation par un administrateur est nécessaire pour sélectionner une source personnalisée sur une cible externe ou pour utiliser des libellés d’identité personnalisés.

Lors de la création d’un environnement géré, `metrics_application` enregistre la version de la source et le mode de collecte utilisés au démarrage. Son champ `applied_at` confirme la création avec ces paramètres. Pour confirmer l’ingestion, vérifiez les données reçues côté récepteur. Une sélection ultérieure en mode proxy ou pull peut modifier la collecte à chaud sur une cible déjà échantillonnée. Pour modifier un exportateur natif, reconfigurez ou remplacez la cible. Si vous dissociez ou désactivez une source, les identifiants déjà injectés restent sur la cible tant que vous ne retirez pas ou ne reconfigurez pas cet exportateur.

## Utiliser les tableaux de bord de Console

Ouvrez **Environnements → Métriques** et sélectionnez un environnement ou un appareil supervisé. Dans le sélecteur de cible, recherchez par nom, identifiant ou libellé tel que `region=west` ; vous pouvez combiner la recherche avec les filtres de type, d’état et de source de données.

Le sélecteur de période permet de choisir une plage récente, des dates précises ou l’actualisation automatique. Sélectionnez une plage à la souris dans un graphique pour zoomer ; **Revenir au direct** rétablit l’actualisation en direct. Survolez le graphique pour comparer les valeurs au même instant. Cliquez sur la légende pour masquer une série ou utilisez la recherche de séries dans les panneaux qui en affichent plus de quatre.

Pour adapter la **Vue d’ensemble de l’environnement** intégrée ou un tableau de bord personnalisé :

1. Sélectionnez **Modifier le tableau de bord**, puis ajoutez ou modifiez un panneau.
2. Choisissez une métrique typée pour un environnement ou un appareil. Les administrateurs peuvent aussi sélectionner une source de données et saisir du PromQL. Le cache local prend uniquement en charge les métriques typées.
3. Sélectionnez **Exécuter les requêtes**, examinez le résultat, puis sélectionnez **Appliquer le panneau**. Réglez l’unité, choisissez l’affichage en série temporelle ou en statistique, puis définissez la taille du panneau.
4. Déplacez les panneaux, puis sélectionnez **Enregistrer le tableau de bord** pour partager la disposition. **Abandonner** supprime le brouillon. **Rétablir les valeurs par défaut** remet la disposition intégrée dans le brouillon, que vous devez ensuite enregistrer.

La modification d’un tableau de bord nécessite le droit `write` dans l’espace de travail. La navigation dans Console conserve le brouillon de chaque tableau de bord. Enregistrez-le avant de recharger la page ou de vous déconnecter. Si quelqu’un d’autre enregistre avant vous, votre brouillon reste disponible jusqu’à ce que vous demandiez explicitement de recharger le tableau de bord.

Les graphiques demandent environ 600 pas d’évaluation et affichent jusqu’à 32 séries par panneau. Consultez les **Détails de la requête** pour vérifier la troncature, la rétention et la couverture, puis réduisez la portée des requêtes volumineuses. Si l’actualisation échoue, le panneau peut afficher l’erreur à côté du résultat précédent, signalé comme tel. Les observations manquantes apparaissent sous forme d’interruptions dans les courbes. Les dispositions des tableaux de bord sont persistantes ; les échantillons du cache local sont temporaires.

## Choisir une source de données

<span id="confirm-a-deployment-preset"></span> <span id="bootstrap-an-optional-collector"></span> <span id="vmagent"></span> <span id="grafana-alloy"></span> <span id="reconciliation-and-retirement"></span> <span id="connect-a-reverse-device"></span> <span id="query-and-size-temporary-history"></span>

- [Exploiter les collecteurs de métriques d’environnement](environment-collectors.md)
