---
title: Exploiter les Sessions et les sorties conservées
sidebarTitle: Sessions et sorties
description: Gérez le cycle de vie des Sessions Envd, les délais d’inactivité, les époques de réattachement, la capacité de rétention des sorties et les transferts de fichiers par blocs.
---

Ouvrez une Session pour chaque périmètre de travail, lisez les sorties nécessaires et fermez la Session à la fin. Une Session gère ses commandes, ses transferts, ses sorties conservées et son historique d’opérations. Un même démon sert plusieurs Sessions ; son lanceur en gère le cycle de vie.

## Vérifier que l’exécution est prête

1. Créez le répertoire parent privé de l’environnement d’exécution, puis configurez le [démon](configuration.md) : identité de l’appareil, répertoire de travail par défaut, règles des exécutables, limites et transport.
2. Lancez le démon et initialisez une connexion à l’appareil. L’initialisation renvoie son descripteur sans ouvrir de Session.
3. Consultez les méthodes disponibles et le périmètre du descripteur. Parcourez les répertoires de l’appareil si vous devez choisir un répertoire de travail.
4. Ouvrez une Session avec ce répertoire et les méthodes requises. Attendez qu’elle soit prête avant de lui confier du travail.
5. Sauvegardez ensemble la génération de l’appareil, l’identité de la Session et les accusés d’opération pour que les lectures et vérifications ultérieures visent les mêmes opérations.

Maintenez le périmètre actif en envoyant des keepalives à la Session. Par défaut, elle expire après une heure d’inactivité et n’a pas de durée de vie maximale. Appuyez-vous sur les règles de cycle de vie effectives du descripteur. Le réattachement à la même Session est explicite : il exige la même génération et une époque de propriétaire plus récente avant l’échéance. Après reconnexion du transport, rattachez explicitement les Sessions conservées à l’aide de leurs descripteurs sauvegardés.

Fermez la Session à la fin de son périmètre de travail. Le nettoyage préserve les Sessions voisines et les fichiers de l’espace de travail. L’admission des Sessions et les quotas globaux de l’appareil limitent la concurrence. Un nettoyage en échec continue de consommer de la capacité tant que la récupération des ressources n’est pas confirmée.

Le répertoire de travail fixe les chemins par défaut. L’accès aux autres chemins de l’appareil dépend du compte d’exécution et des droits accordés au sandbox. Pour des charges qui ne se font pas confiance, utilisez des comptes, conteneurs ou sandboxes externes distincts. Consultez [Périmètres d’exécution](isolation.md).

Le [client EIP Python](python-client.md) permet de gérer les Sessions par périmètre et fournit la table des méthodes. Configurez séparément les délais du client et du démon.

## Redémarrer après l’installation d’une version

Sous un gestionnaire de services externe, utilisez `a13n-envd daemon` et demandez au gestionnaire de le redémarrer après l’installation. Sans gestionnaire fiable, utilisez `a13n-envd supervise`. Le superviseur natif remplace un démon arrêté au plus trois fois sur sa durée de vie, avec des délais d’une, deux et quatre secondes. Un arrêt demandé par l’opérateur laisse le processus enfant terminer et nettoie ses ressources sans le remplacer. Stdio reste sous la responsabilité de l’appelant.

Si les trois remplacements après incident sont épuisés ou qu’un redémarrage accepté ne confirme pas l’identité du nouveau processus après l’arrêt de l’ancien, le superviseur se termine en erreur et son point d’accès local de redémarrage devient indisponible. Examinez le journal du lanceur ou de l’invité et corrigez l’échec au démarrage. Demandez ensuite au service ou au lanceur de conteneur externe de démarrer un nouveau processus `a13n-envd supervise` avec les mêmes arguments de confiance, le même état d’installation, les mêmes fichiers d’identifiants et le même espace de travail. Vous repartez ainsi avec un nouveau budget de remplacement. `a13n-envd restart` ne peut pas relancer un superviseur terminé. Vérifiez via EIP authentifié que le démon est prêt, puis ouvrez de nouvelles Sessions. Si le fournisseur ne peut pas redémarrer la cible, utilisez sa procédure explicite de remplacement d’instance.

Après avoir installé atomiquement la version au chemin de l’exécutable d’origine, demandez depuis le même compte un redémarrage vers la version voulue :

```sh
a13n-envd restart --runtime-dir /run/a13n-envd-state --version 0.12.1
```

Le répertoire d’exécution provient par défaut de `A13N_ENVD_RUNTIME_DIR`. La commande vérifie la version installée avant d’arrêter l’ancien démon. Si la version sélectionnée tourne déjà, la commande réussit sans redémarrer à nouveau : vous pouvez répéter la commande si son accusé est perdu. Un redémarrage explicite n’entame ni ne réinitialise le budget de remplacement après incident. L’accusé confirme que la version compilée du processus enfant correspond à celle demandée. Vérifiez l’état opérationnel via EIP authentifié avant de lancer du travail.

L’hôte gère le téléchargement, la vérification des sommes de contrôle et l’installation. Le redémarrage crée une nouvelle génération du démon et met fin aux anciennes Sessions, à leurs processus et à leurs sorties conservées. L’identité de l’appareil, les identifiants et les fichiers de l’espace de travail subsistent. Une nouvelle Session ne rejoue pas les commandes et ne récupère pas leurs anciennes références. Le redémarrage natif du démon laisse le lanceur de bureau externe et l’affichage tourner. Pour un gestionnaire externe, le périmètre du redémarrage dépend du service qu’il gère.

Si la fermeture d’une Session signale que le répertoire privé n’a pas été complètement nettoyé, conservez le répertoire d’exécution de l’appareil. Au redémarrage, Envd utilise les enregistrements de la génération précédente pour vérifier et supprimer les répertoires de workers restants. Si un répertoire a été remplacé, la récupération s’arrête et le répertoire est signalé pour inspection.

**Récupération de session sur HTTP.** Avant de déployer un Host qui exige l’identité du répondant, mettez à jour les daemons Envd préinstallés vers une version compatible qui fournit cette identité lorsqu’une session est introuvable ou a expiré. Attendez la fin des travaux en cours avant de redémarrer. Avec Envd 0.12.0 sur HTTP, vous pouvez toujours rattacher une session active et confirmer une fermeture réussie. Si une réponse ultérieure indique que la session est introuvable ou a expiré, la liaison précédente reste non résolue : cette réponse ne peut ni déclencher un remplacement ni achever son retrait. Si la route HTTP a changé et que la session d’origine est toujours active, rétablissez la route puis réessayez. Sinon, utilisez la procédure de réinitialisation du Host si elle existe, ou démarrez les nouveaux travaux avec une nouvelle liaison. Le redémarrage crée une nouvelle génération, qui ne peut pas confirmer la perte d’une session pour la génération précédente. Le canal stdio de confiance et une seule connexion WebSocket inverse acceptée peuvent encore utiliser les anciennes réponses de la génération d’origine.

## Dimensionner la rétention avant de lancer le démon

Dimensionnez la capacité de sortie en fonction des commandes concurrentes et de l’historique conservé. Par défaut, pour un démon autonome :

| Limite                                | Valeur par défaut |
| ------------------------------------- | ----------------- |
| Aperçu dans la réponse                | 2 Mio             |
| Chaque flux stdout ou stderr          | 256 Mio           |
| Tampon de sortie par Session          | 1 Gio             |
| Tampon de sortie global de l’appareil | 4 Gio             |

Avant son lancement, chaque commande réserve de la capacité pour stdout et stderr. Avec ces valeurs par défaut, une paire active réserve 512 Mio. Deux paires peuvent remplir le tampon de 1 Gio de la Session avant même les autres charges. L’historique conservé réduit encore l’espace disponible. Diminuez la capacité maximale des sorties conservées pour réduire la mémoire réservée.

Si le lancement renvoie une erreur d’occupation, vérifiez les réservations de sortie et l’espace retenu par les tampons. Libérez les observations inutiles, augmentez le quota ou abaissez la limite par flux. Respectez `spool >= 2 * per_stream` et `preview <= per_stream`. En cas de pression, le démon peut récupérer de l’espace dans l’historique terminé et admissible. Les opérations actives conservent leur réservation.

Définissez ces limites dans la configuration de démarrage du démon. Le client Python Local Envd fournit ses valeurs par défaut d’aperçu et de taille de fichier via les [champs d’exécution](../environments/configuration-reference.md#localenvdlaunchconfiguration) de l’hôte. Docker natif possède ses propres limites de sortie. Si Docker utilise explicitement Envd, les limites du démon s’appliquent.

## Aperçu, octets conservés et achèvement

Un résultat de commande peut contenir un aperçu et une référence aux octets conservés. Pour récupérer la sortie :

1. Conservez la référence renvoyée, son intervalle, l’indicateur de fin et les champs de troncature.
2. Lisez des pages de taille bornée à partir de cette référence, en reprenant à chaque position ou curseur suivant renvoyé. Les lectures répétées laissent les données conservées disponibles.
3. Vérifiez la fin du producteur ainsi que la fin de la plage conservée. Une commande peut se terminer avant que vous ayez lu tous les octets retenus ; un producteur actif peut ajouter des octets après la fin actuelle.
4. Vérifiez séparément si le contenu est complet. Atteindre la fin du flux ne récupère pas les octets omis par une limite de rétention.
5. Copiez les sorties importantes dans des fichiers gérés par l’application ou des journaux durables. Libérez ensuite les observations de processus et de sortie inutilisées avec les méthodes EIP correspondantes.

L’inspection d’un processus renvoie son statut sans rattacher sa sortie ni remettre à zéro le budget de rétention. Libérer les observations et mettre fin à une commande active sont deux opérations distinctes. Le tampon privé et la connexion active sont des ressources d’exécution temporaires. Conservez les checkpoints durables de l’agent dans le stockage de l’hôte.

## Transferts et commandes à l’issue incertaine

Terminez un transfert de fichier en validant explicitement l’écriture, puis examinez le résultat. Fermer ou abandonner l’écriture annule les données non validées. Conservez l’accusé d’opération pour distinguer une opération non envoyée, une opération terminée et une issue inconnue.

Après un dépassement de délai ou une perte du transport, vérifiez l’opération initiale lorsque sa classe de relecture le permet. Si un accusé est perdu, inspectez l’état du fichier ou du processus cible avant de réessayer. Relancer une nouvelle opération peut répéter l’effet de bord.

Vérifiez la Session et la génération de l’appareil avant de réutiliser des références. Une nouvelle génération invalide les références et sélecteurs de sortie liés à l’ancienne, même si la cible distante du fournisseur existe encore. L’état sauvegardé du fournisseur identifie la cible, mais il ne reconstitue ni les sorties supprimées ni toutes les commandes.

Interrompez une exécution avec la commande prévue par le produit, fermez sa Session pour mettre fin à son périmètre et utilisez le nettoyage du lanceur pour arrêter un démon dont il est propriétaire. Après un arrêt brutal, vérifiez le résultat du nettoyage avant de le considérer comme terminé.

## Diagnostiquer la panne au bon niveau

| Symptôme                                          | À vérifier                                                                                            |
| ------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Initialisation ou admission d’une Session occupée | Capacité de Sessions de l’appareil, quotas globaux, nettoyage en attente et expiration sur inactivité |
| Méthode requise absente                           | Sélection des méthodes requises, identité d’exécution effective et politique des exécutables          |
| Erreur d’occupation ou de quota avant lancement   | Réservation par paire de flux et espace occupé par les sorties conservées                             |
| Aperçu partiel                                    | Référence ou intervalle renvoyé, état du producteur et preuve d’achèvement                            |
| Accès aux fichiers ou aux commandes refusé        | Identité d’exécution effective, droits du sandbox et [périmètre externe de l’hôte](isolation.md)      |
| Issue inconnue d’une commande ou écriture         | Accusé d’origine et classe de relecture ou de rapprochement ; ne soumettez pas une nouvelle opération |
| Cible distante indisponible                       | Accès au fournisseur ou backend et identité exacte de la cible sauvegardée                            |

Vérifiez via EIP que le démon est prêt. Le transport HTTP EIP sert des routes de contrôle et de transfert authentifiées. Pour surveiller la vitalité du déploiement, activez la [sonde de vitalité](configuration.md#optional-health-probe) distincte, qui fonctionne indépendamment du transport EIP. En mode stdio, écrivez les diagnostics hors du stdout réservé au protocole. Consultez la [configuration](configuration.md) pour les réglages du transport et de l’amorçage.
