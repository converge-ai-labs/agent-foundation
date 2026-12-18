---
title: Comment un environnement d’exécution lance une commande
description: Suivez le lancement d’un script Python depuis l’appel d’outil dans Harness. Découvrez comment envd collecte sa sortie et ce qui reste après la fermeture de la session.
date: '2026-11-24'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Dans l’[article précédent](/blog/fr/how-agents-use-execution-environments/), le modèle a examiné un CSV de ventes et écrit un script pour calculer leur total par mois. Harness a ensuite lancé `python analyze.py` dans `/workspace`. Le script prend quelques minutes. Pendant ce temps, le modèle peut vérifier les exigences du rapport et revenir chercher le graphique.

Le lancement du script et la vérification du résultat font l’objet de deux appels d’outils distincts. Pendant que le modèle lit le gabarit du rapport, qui suit le processus Python sur la machine cible et collecte sa sortie ? Dans cet exemple, c’est le rôle d’envd.

## Pourquoi avons-nous besoin d’envd ?

Les données de vente et le script d’analyse se trouvent dans `/workspace` sur la machine cible. Harness doit pouvoir y lire des fichiers, y lancer Python et récupérer les résultats. [Envd](/docs/a13n-envd/), le service d’exécution d’a13n, tourne sur la machine cible ou dans le sandbox. Il offre à Harness une interface commune pour manipuler les fichiers et les processus sur différentes machines.

Pour produire le rapport de ventes, envd remplit quatre fonctions.

- **Lire et écrire des fichiers.** Harness peut utiliser envd pour lire l’en-tête de `sales.csv`, enregistrer le script du modèle sous le nom `analyze.py` et récupérer le fichier `chart.png` obtenu.
- **Lancer et gérer les processus.** envd lance la commande dans le répertoire de travail demandé. Harness peut vérifier l’état d’un processus en arrière-plan, attendre qu’il se termine ou demander à envd de l’arrêter si la tâche est annulée.
- **Collecter la sortie des commandes.** envd enregistre séparément la sortie standard et la sortie d’erreur standard. Le modèle peut revenir lire les messages de progression du script ou comprendre pourquoi Python a échoué.
- **Gérer les sessions et leurs ressources.** envd garde la trace des processus et des sorties de chaque session d’exécution. Lorsqu’une session se ferme ou expire, envd arrête ses processus encore actifs et nettoie ses enregistrements de commandes et ses sorties temporaires.

![envd relie les fichiers de l’espace de travail, une commande Python en cours, deux flux de sortie distincts et la session à laquelle appartiennent les ressources temporaires.](envd-capabilities.svg "Figure 1. Les ressources qu’envd gère sur la machine cible pendant l’analyse des ventes.")

Une **session d’exécution** regroupe les opérations d’un même propriétaire, généralement sur une ou plusieurs exécutions de l’agent dans un même fil. Chaque session possède un répertoire de travail par défaut et garde une trace des processus qu’elle lance et des sorties qu’ils produisent.

Une **exécution (run)** correspond à une exécution de l’agent et peut comprendre plusieurs appels d’outils. Une session peut couvrir plusieurs exécutions. Lorsqu’une exécution se termine normalement, Harness cesse d’utiliser la session, et envd peut la laisser disponible. La fermeture explicite ou l’expiration de la session déclenche le nettoyage de l’ensemble de ses ressources.

## Comment un appel d’outil parvient-il à envd ?

Vous pouvez notamment exécuter envd comme serveur HTTP. Lorsque le modèle demande de lancer une commande, Harness vérifie que l’environnement courant l’autorise. L’adaptateur de l’environnement utilise alors le client envd pour envoyer une requête HTTP contenant l’identifiant de session. envd retrouve la session grâce à cet identifiant, y lance la commande et renvoie le résultat dans la réponse HTTP.

![Harness vérifie l’accès au shell et envoie process.start via HTTP. envd enregistre la commande et ses deux tubes de sortie dans la session avant le lancement, puis renvoie une référence.](command-request.svg "Figure 2. Lancement de Python en arrière-plan. Le processus et sa sortie sont rattachés à la session avant même que le programme ne tourne.")

Sur une même machine, Harness et envd peuvent aussi communiquer via l’entrée et la sortie standard. Une machine distante peut ouvrir une connexion WebSocket inverse pour recevoir les requêtes. Les trois modes de transport prennent en charge les mêmes opérations de lancement de commandes et de suivi des processus.

## Comment une commande devient-elle un processus ?

envd prépare la commande à partir du répertoire de travail et de la configuration du shell indiqués dans la requête. Le répertoire de travail détermine comment les chemins relatifs sont résolus. Python cherche `analyze.py` dans `/workspace`. Lorsque le script appelle `open("sales.csv")`, il ouvre `/workspace/sales.csv`.

Avant que le shell exécute la commande, envd vérifie que le répertoire est accessible et qu’il peut prendre en charge un processus de plus. Il enregistre l’exécution dans la session, réserve de l’espace pour la sortie standard et la sortie d’erreur standard, et raccorde un tube à chaque flux. Le shell peut alors lancer Python, qui lit le CSV et additionne les ventes.

Cet ordre compte même pour un script qui s’exécute en une fraction de seconde. Si la bibliothèque de tracé manque, Python peut s’arrêter dès le premier `import`. À ce stade, envd suit déjà le processus et lit sa sortie : Harness peut donc récupérer le code de sortie et le message d’erreur qui indique la bibliothèque manquante.

## Qui surveille un processus en arrière-plan ?

envd peut exécuter une commande au premier plan ou la lancer en arrière-plan. Au premier plan, l’appel attend la fin de la commande, puis renvoie son état et sa sortie. En arrière-plan, l’appel renvoie une référence au processus dès qu’envd confirme que le programme a démarré. Les deux modes peuvent exécuter la même commande dans le même répertoire, et envd suit le processus dans les deux cas.

Supposons que l’appel d’outil renvoie sa réponse alors que Python calcule encore le total des ventes de janvier. Le modèle peut utiliser un outil de gestion de fichiers pour vérifier les unités monétaires demandées dans le gabarit du rapport. Au prochain appel à l’outil d’attente, Harness utilise la référence pour retrouver cette même exécution. Si le script tourne encore, Harness peut attendre qu’il se termine, puis récupérer son état de sortie et les données qu’il a produites.

## Où va la sortie pendant que le modèle est occupé ?

Supposons que le script affiche un message de progression après avoir traité chaque mois. Même si Harness est occupé ailleurs, envd continue de lire la sortie standard et la sortie d’erreur standard et ajoute les données de chaque flux à son propre fichier temporaire. Un tube du système d’exploitation a une capacité limitée. Si personne ne le lit et qu’il se remplit, Python peut se bloquer à la prochaine écriture. En lisant les tubes au fur et à mesure, envd permet au script de continuer à avancer.

![Deux messages de progression de neuf octets dans stdout et un flux stderr vide. Harness peut lire le deuxième message à partir de l’octet d’indice neuf, alors que sa position dans stderr est toujours à zéro.](command-output.svg "Figure 3. La deuxième lecture de stdout reprend à l’octet d’indice neuf, juste après le premier message et son saut de ligne.")

Harness peut lire une portion de la sortie enregistrée, mémoriser sa position et reprendre au même endroit à la prochaine lecture. Pour une sortie courte, l’aperçu renvoyé en fin de commande suffit généralement. Pour un message d’erreur plus long, Harness peut poursuivre la lecture. Chaque flux est soumis à une limite de taille. Si l’un des flux dépasse sa limite, envd arrête la commande, conserve les octets déjà enregistrés et indique que la sortie est incomplète.

## Que reste-t-il après la fin du script ?

Lorsque le script se termine normalement, Harness peut récupérer le code de sortie, lire le journal et ouvrir `/workspace/chart.png` à l’aide d’un outil de gestion de fichiers. Le code de sortie indique comment la commande s’est terminée. Le journal aide à diagnostiquer les problèmes liés aux données. Le graphique est le fichier demandé par l’utilisateur.

Les enregistrements des processus et leurs journaux restent consultables après la fin de la commande. L’appelant peut libérer ces ressources dès qu’il n’en a plus besoin. envd récupère aussi périodiquement l’espace occupé par les enregistrements de commandes terminées qui n’ont pas été consultés depuis un certain temps. S’il manque de place, envd efface d’abord les éléments de l’historique qui peuvent être supprimés. Si cela ne libère pas assez d’espace, il refuse de lancer la nouvelle commande et laisse les processus qui fonctionnent normalement se poursuivre.

Une brève déconnexion pendant que Python trace le graphique peut laisser le script tourner. Tant que la session d’origine reste valide, Harness peut se reconnecter et vérifier si Python travaille encore ou a déjà enregistré le fichier.

Lorsque l’application ferme la session ou que celle-ci expire, envd commence à arrêter les processus qu’il gère encore et à effacer leurs sorties temporaires et leurs enregistrements. Un graphique enregistré dans un répertoire de travail persistant reste disponible après le nettoyage de la session. Sa durée de disponibilité dépend de celle du stockage associé à ce répertoire.

![Le modèle lit le gabarit du rapport pendant que Python calcule les totaux des ventes. Harness vérifie ensuite le graphique. La fermeture de la session libère l’enregistrement du processus et ses journaux, mais le graphique reste sur le stockage persistant.](background-lifetime.svg "Figure 4. L’appel d’outil renvoie sa réponse, Python s’arrête et la session se ferme à trois moments distincts de la même analyse.")
