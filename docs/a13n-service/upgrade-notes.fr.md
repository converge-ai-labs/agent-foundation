---
title: Notes de mise à niveau de Service
description: Instructions de migration propres à chaque version, bascules avec rupture de compatibilité et procédures de conversion des données pour mettre à niveau un déploiement Service existant.
---

Utilisez cette page pour mettre à niveau un déploiement Service existant. Les nouvelles installations démarrent directement avec le schéma et les contrats de la version installée. Repérez les bascules qui concernent vos versions de départ et d’arrivée, suivez la [procédure de sauvegarde et de migration](operations.md), puis recommencez à accepter des demandes une fois les données, les workers et les clients compatibles. Conservez les informations sur les opérations externes dont l’issue reste inconnue pour les vérifier ultérieurement.

## Mise à niveau vers la version 1.0

Si vous partez d’une version `0.x`, vérifiez les deux images avant le déploiement :

- **Service** : utilisez une image de la version `1.0.1` ou ultérieure. Depuis cette version, la construction de l’image fixe les versions des dépendances Python tierces d’après le fichier `uv.lock` de chaque publication.
- **Bac à sable Docker** : les nouvelles instances sans image explicite utilisent l’[image de bac à sable d’Envd `1.0.0`](environments.md#docker-image-versions). Vérifiez les tags ou les empreintes que vous avez fixés. Les instances existantes conservent leur image jusqu’à leur recréation.

Consultez les sections ci-dessous qui concernent les fonctionnalités utilisées. Par exemple, vérifiez la [tarification des modèles](#model-pricing-cutover) avant de planifier l’arrêt et les [signatures des webhooks](#webhook-signatures) avant de changer de récepteur.

## Bascule vers les modes de tarification des modèles

Prévoyez une fenêtre de maintenance si la version cible introduit les modes de tarification des modèles (révision de base de données `b684f589e53b`). Bloquez les nouvelles demandes, laissez se terminer les exécutions en cours, puis arrêtez tous les anciens processus `all`, `control` et `worker`. Exécutez une fois la migration fournie par la version cible, puis démarrez uniquement des répliques de cette version. Avec le nouveau schéma, les anciens processus ne peuvent plus créer de modèles et certaines mises à jour de tarifs échouent.

Les tarifs personnalisés existants sont conservés. Les modèles qui n’ont pas de tarif enregistré suivent désormais par défaut le catalogue de leur fournisseur lorsque celui-ci est pris en charge. Vérifiez la liste des modèles et sélectionnez **None** pour ceux dont vous souhaitez laisser l’estimation des coûts désactivée. Les coûts historiques restent inchangés.

## Déploiement du mode temps réel

Dans un déploiement à rôles séparés, lancez le Job de migration de la version cible, mettez à jour **toutes** les répliques `worker`, puis les répliques `control`. Avant de démarrer les nouvelles répliques de contrôle, vérifiez qu’aucun ancien worker ne peut encore prendre en charge d’exécutions. Si vous partez d’une version sans prise en charge du temps réel, le Job de migration crée les tables de tickets et d’appels correspondantes. Les mises à jour ultérieures des transports et du contrôle des appels en temps réel utilisent le même schéma. Suivez la [procédure de déploiement](operations.md#roll-out-realtime-in-split-deployments) pour vérifier la disponibilité des répliques et effectuer un test rapide.

## Déploiement des consignes de mémoire modulaires

Pour les consignes de gestion des fichiers qui utilisent les valeurs par défaut ou suivent un préréglage, le champ facultatif `modules` est omis de la configuration enregistrée. Les montages de mémoire figés conservent leur structure antérieure. Les exécutions existantes avec une mémoire montée restent lisibles pendant une mise à niveau progressive. Mettez à jour toutes les répliques de contrôle et tous les workers avant d’enregistrer une sélection explicite de modules ou de lancer les nouveaux workflows d’organisation de la mémoire. Les anciens processus ne peuvent ni interpréter une configuration explicite des modules ni exécuter les nouveaux outils.

Avant de revenir à une version qui ne prend pas en charge les consignes modulaires, réinitialisez les sélections explicites à `modules: null` via l’API actuelle et laissez se terminer les nouvelles tâches d’organisation. Conservez des lecteurs compatibles avec les exécutions déjà acceptées : le retour à l’ancien schéma ne convertit pas leur historique. L’organisation automatique exige les droits `read`, `write` et `run` du propriétaire de la politique, à la fois au moment de l’opération et dans l’instantané enregistré. Une habilitation révoquée entraîne un échec à l’admission, puis le délai configuré avant une nouvelle tentative s’applique.

## Déploiement des politiques automatiques de mémoire

La migration ajoute des tables distinctes pour les politiques autonomes et pour l’enregistrement du traitement réussi de l’historique. Elle conserve les entrées existantes du planificateur des espaces, les identifiants des mémoires et des espaces, les fichiers, les révisions, les associations aux sessions et les exécutions acceptées. La migration ne remplit pas les données rétroactivement, n’analyse pas l’historique et n’exécute aucun modèle. L’ajout de clés étrangères nécessite de courts verrous sur les tables référencées. Les délais d’expiration de la migration bornent l’attente de ces verrous. Vous pouvez relancer une migration qui a été annulée.

Mettez à jour tous les processus de contrôle et les workers avant de configurer les champs `instructions` ou `history` des politiques, ou d’utiliser l’automatisation autonome. Les nouveaux champs non renseignés sont omis du stockage, ce qui préserve la structure des politiques par défaut. Les anciens processus rejettent les nouveaux champs lorsqu’ils sont explicitement renseignés. Avant de revenir à l’ancienne version, désactivez les politiques autonomes, effacez `instructions` et `history` dans les espaces, puis laissez se terminer les exécutions d’organisation déjà acceptées. Conservez les nouvelles tables et les lecteurs compatibles avec l’historique accepté : supprimer les tables fait perdre les politiques autonomes et l’avancement du traitement de l’historique.

L’automatisation à partir de l’historique exige une liste explicite de sessions autorisées et une date et heure de clôture de départ. Tant que `history` n’est pas configuré explicitement, les politiques existantes limitées aux fichiers continuent de se déclencher à l’enregistrement des modifications.

## Déploiement de la recherche dans les exécutions

La migration qui introduit la recherche dans les exécutions ajoute une colonne de recherche vide par défaut et crée son index GIN de façon concurrente. Elle ne remplit pas cette colonne à partir du contenu historique. La modification de la colonne et des déclencheurs exige de courts verrous de table ; les délais d’expiration configurés pour la migration bornent ces opérations. Si la création de l’index échoue, vous pouvez la relancer : les index invalides sont supprimés et les index valides dont la création s’est terminée sont conservés.

Mettez à jour tous les processus de contrôle et les lecteurs avant d’activer les nouveaux workers. Les workers actuels écrivent les points de contrôle au format 4 et lisent les formats 1 à 4. Les anciens workers ignorent les formats à partir desquels ils ne peuvent pas reprendre une exécution. Une fois des points de contrôle écrits au nouveau format, gardez des lecteurs, une Console et des workers compatibles même en cas de retour à l’ancienne version. Le retour à l’ancien schéma supprime les données de recherche dérivées ; il ne convertit pas les objets enregistrés.

## Convertir les anciens objets d’exécution

Suivez cette procédure uniquement si vous partez de la version initiale, qui affichait les exécutions sans pagination, et que la commande de migration signale d’anciens pointeurs. La migration du schéma renomme le champ de la base de données. La conversion est une étape distincte qui ajoute les numéros d’ordre des messages et produit des objets compressés.

1. Laissez se terminer le travail accepté ou en cours, puis arrêtez **toutes** les répliques de contrôle et tous les workers.
2. Terminez la migration du schéma. Si une erreur signale ensuite la présence d’anciens objets, il reste à les convertir.
3. Utilisez les droits du propriétaire de la base de données et un répertoire de sauvegarde privé et persistant, en dehors du dépôt. Les sauvegardes contiennent des données de conversation.
4. Examinez un lot, puis appliquez la conversion :

```sh
a13n-service --config service.toml migrate-run-objects
a13n-service --config service.toml migrate-run-objects --apply --backup-dir /private/backups/a13n-run-objects
```

La commande traite 100 exécutions par défaut ; `--limit` accepte les valeurs de 1 à 1000. Elle vérifie et sauvegarde les objets d’origine et les pointeurs en base avant de remplacer les pointeurs de chaque exécution. Elle préserve les identifiants, l’ordre et le contenu des messages, la couverture du flux et les données du point de contrôle. Elle ignore les exécutions déjà converties, ce qui permet de reprendre un lot interrompu.

5. Répétez la commande avec `--apply` jusqu’à ce qu’elle indique `"converted": 0`. Examinez tout refus avant de continuer : nettoyage de points de contrôle inachevé, pages d’affichage déjà présentes, objets manquants ou endommagés, historique déjà tronqué.
6. Vérifiez que la migration du déploiement est terminée :

```sh
a13n-service --config service.toml migrate --check
```

7. Redémarrez les répliques, ouvrez une ancienne exécution et sa liste de messages, puis reprenez la conversation.

Pour revenir à l’ancien lecteur sans pagination, arrêtez les répliques et restaurez ensemble les pointeurs en base et les objets sauvegardés. Un nettoyage ultérieur peut supprimer les objets originaux : conservez la sauvegarde privée séparément.

## Outils internes de la plateforme

Cette bascule concerne les déploiements qui utilisaient les anciens outils internes de la plateforme exposés via l’API. Il peut être nécessaire de réécrire entièrement les configurations d’agent déjà normalisées, même si les entrées des outils supprimés étaient désactivées. Prévoyez la bascule sans couche de compatibilité, sans coexistence de versions entre le contrôle et les workers, et sans garantie de reprise des anciennes exécutions. Avant le déploiement, bloquez les nouvelles demandes et les déclenchements planifiés ou manuels. Laissez se terminer les exécutions actives et traitez les approbations en attente, les exécutions suspendues et les opérations externes dont l’issue reste inconnue. Arrêtez l’ancien déploiement, mettez à niveau ensemble le contrôle et les workers, migrez ou recréez les données, puis recommencez à accepter des demandes.

## Sélecteurs de découverte d’outils

**Rupture de compatibilité dans Service :** dans `capabilities` de chaque groupe de découverte concerné, remplacez `environment` par `files`, `shell` et `computer` (ou le sous-ensemble nécessaire). Corrigez vous-même les révisions d’agent enregistrées et les configurations figées des exécutions, des boîtes de réception et des planifications concernées. Service n’effectue ni migration ni conversion de ces configurations. La lecture individuelle et la réutilisation d’un enregistrement incompatible renvoient `409 conflict`, avec `reason: configuration_unavailable` et l’identifiant de la ressource concernée. Les listes de révisions d’agent, de boîtes de réception et de planifications conservent les éléments valides et indiquent les enregistrements incompatibles dans `unavailable`. Suivez `next_cursor` même si `items` est vide. Les trames des fils d’une session signalent de la même façon les exécutions et les entrées ouvertes incompatibles, pour que les autres fils continuent de s’actualiser. Ce changement de sélecteurs ne modifie pas la configuration de Harness utilisé seul ni de Harness UI.

## Signatures des webhooks

Pour les abonnements créés avant l’adoption des signatures Standard Webhooks, remplacez le secret par une valeur `whsec_…` valide via un `PATCH` en tant qu’administrateur, ou recréez l’abonnement. Les anciennes livraisons en file d’attente conservent l’ancien secret et échouent avec `signing_secret_unavailable` ; les renvoyer ne résout pas le problème. Les nouvelles livraisons utilisent le secret de remplacement. Les destinataires utilisent les [en-têtes `webhook-*`](webhooks.md#payload-and-signature). Les signatures dans l’ancien format `X-A13n-*` ne sont plus envoyées.

## Bascule du contrôle du bureau

Cette modification remplace les API d’assistance et de suspension ou de reprise propres à une exécution par le contrôle de l’ordinateur au niveau de l’environnement. Coordonnez la bascule comme suit :

1. Dans l’ancienne version, bloquez l’admission de nouvelles tâches et de prises de contrôle. Laissez les workers actifs et les exécutions d’outils conservées terminer leur travail.
2. Avec l’ancienne version, révoquez toutes les habilitations et réservations de bureau héritées, puis vérifiez que leur état est cohérent. Traitez les attentes liées au bureau et reprenez leurs exécutions, ou annulez l’exécution en tête du fil concerné. Conservez les exécutions historiques terminées. Si l’issue d’un nettoyage reste inconnue, clarifiez-la avant de poursuivre.
3. Arrêtez toutes les anciennes répliques de contrôle et tous les anciens workers. Sauvegardez la base de données, puis exécutez la migration du schéma une fois en suivant la procédure prise en charge. La migration refuse de s’exécuter s’il reste des réservations actives, des demandes d’assistance non résolues ou des attentes liées au bureau dont l’exécution peut reprendre.
4. Mettez à jour ensemble le contrôle, les workers et les clients. Préparez les systèmes invités qui hébergent le bureau avec le protocole v2 avant d’autoriser l’accès humain. Remplacez explicitement les invités v1 existants par des invités compatibles, ou faites-les mettre à niveau par un opérateur : le rattachement ne les met pas à niveau.
5. Vérifiez l’affichage, la prise de contrôle et la restitution du contrôle sur une cible préparée avant de recommencer à accepter des demandes.

Cette bascule exige des répliques de même version. Le retour à l’ancien schéma est refusé si le nouvel historique de contrôle ou de restitution ne peut pas être représenté dans l’ancienne version. Une fois ce nouvel historique créé, corrigez le déploiement dans la nouvelle version.
