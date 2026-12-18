---
title: Comment les agents utilisent les environnements d’exécution
description: Comment Harness combine le contexte des environnements, les outils et les résultats d’exécution pour aider les agents à manipuler des fichiers, à lancer des programmes et à mener leurs tâches à bien.
date: '2026-11-17'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Un utilisateur demande à un agent d’analyser un fichier CSV, de dégager les tendances mensuelles des ventes et de produire un graphique. Dans l’[article précédent](/blog/fr/where-agents-run-their-commands/), nous avons vu où ce travail pouvait s’effectuer : sur la machine locale, dans un sandbox aux côtés de l’agent ou dans un environnement d’exécution distinct.

Supposons cette fois que l’application ait choisi un environnement et déposé le fichier CSV dans son répertoire de travail. Comment l’agent s’en sert-il concrètement ?

Le modèle doit savoir où se trouve le fichier et quelles opérations sont disponibles. Il lui faut ensuite des outils pour lire et écrire des fichiers, lancer des programmes et récupérer les résultats.

Dans [a13n Harness](/docs/a13n-harness/), trois éléments se complètent : le contexte renseigne le modèle sur les environnements disponibles, les outils définissent les opérations autorisées et Harness dirige les appels d’outils vers l’environnement sélectionné pour qu’ils y soient exécutés.

## Ce que Harness indique au modèle

Harness fournit au modèle les informations nécessaires pour agir, au moyen du contexte des environnements et des outils.

Le contexte des environnements décrit ce à quoi l’exécution en cours peut accéder : les noms des environnements, leurs chemins racine, l’environnement par défaut, les opérations autorisées et la disponibilité connue de chaque environnement. Harness génère ce contexte à partir des environnements actuels et le met à jour lorsque cet ensemble change.

Les définitions des outils décrivent les opérations et leurs paramètres. Les jeux d’outils comportent aussi des instructions : comment un chemin détermine l’environnement choisi, comment lire un fichier ou encore comment attendre la fin d’une commande ou examiner sa sortie. Les outils de gestion de fichiers, de shell et d’interaction avec le bureau fournissent chacun les indications utiles à leurs opérations.

Pour l’analyse du CSV, l’utilisateur ou l’application indique le fichier d’entrée. Le contexte précise au modèle quels environnements sont disponibles et comment les cibler. Les outils de gestion de fichiers et d’exécution de commandes fournissent les opérations nécessaires pour lire les données et lancer l’analyse.

![Dans Harness, le contexte et les outils relient le modèle à l’environnement sélectionné.](context-tools-execution.svg "Figure 1. Harness fournit le contexte et les outils, transmet les opérations et renvoie les résultats d’exécution.")

## Pourquoi associer un accès au shell à des outils dédiés ?

Un premier choix consiste à donner au modèle uniquement un accès au shell ou à y ajouter des outils dédiés.

- **Shell seul.** Le modèle utilise des commandes pour lire des fichiers, modifier du code et lancer des programmes. Il y a moins d’interfaces d’outils, et les programmes en ligne de commande existants offrent une grande souplesse. Le modèle doit aussi construire les commandes et gérer les arguments, les caractères d’échappement et les formats de sortie. Les permissions sont plus difficiles à gérer : pour n’autoriser que la lecture de fichiers, par exemple, il faut contrôler ce que les commandes shell peuvent réellement faire.
- **Shell et outils dédiés.** Une interface généraliste pour lancer des commandes côtoie des opérations spécifiques pour lire des fichiers, modifier du texte et contrôler des processus. Le modèle peut indiquer directement un chemin, une plage de lignes ou le texte à remplacer. L’application peut aussi accorder les permissions opération par opération. En contrepartie, il faut maintenir davantage d’outils et gérer le chevauchement de leurs fonctions pour que le choix reste simple.

Harness suit la seconde approche. L’accès au shell permet au modèle d’exécuter des scripts, d’appeler des programmes en ligne de commande et de combiner des opérations. Les outils dédiés offrent des interfaces cohérentes pour des tâches courantes : lire une partie d’un fichier, effectuer un remplacement de texte précis, attendre la fin d’un processus ou interagir avec un bureau.

Deux raisons principales motivent ce choix. D’abord, des paramètres et des résultats explicites permettent au modèle d’exprimer directement une opération et à Harness d’en vérifier l’autorisation. Ensuite, les tâches n’exigent pas toutes les mêmes capacités. Par exemple, une application peut ne proposer que des outils de lecture de fichiers pour une tâche de recherche, puis ajouter un accès au shell si une tâche exige d’exécuter un script d’analyse. Harness compose le jeu d’outils disponible à partir des capacités de l’environnement, des permissions par opération et de la configuration de l’application.

Pour analyser le CSV, le modèle peut examiner les données et écrire un script avec les outils de gestion de fichiers, lancer Python via le shell, puis suivre l’exécution avec les outils de gestion de processus et examiner le graphique avec les outils de gestion de fichiers. Le modèle utilise les mêmes interfaces, que le backend s’appuie sur des API locales, Docker ou un fournisseur comme E2B, Modal ou Daytona.

## Comment un appel atteint-il le bon environnement ?

La [documentation sur les environnements d’exécution](/docs/environments/) décrit le cycle de vie de la cible que Harness sélectionne pour chaque appel.

Une fois que le modèle a choisi un outil et ses arguments, Harness transmet l’appel à l’environnement d’exécution approprié.

La première étape consiste à choisir la cible. L’application indique à quels environnements la tâche peut accéder, et Harness fournit leurs noms et leurs chemins racine au modèle. Pour les opérations sur les fichiers, le chemin du fichier détermine l’environnement. Pour les commandes, le répertoire de travail ou le nom de l’environnement peut déterminer la cible. Si aucun des deux n’est précisé, Harness utilise l’environnement par défaut configuré par l’application.

Harness vérifie ensuite que l’environnement sélectionné autorise l’opération et prépare l’environnement et la connexion si nécessaire. Par exemple, lorsque le modèle demande à exécuter un script dans un répertoire de travail, Harness vérifie que l’environnement désigné par ce répertoire autorise l’exécution de commandes. La connexion peut être établie au premier appel, et les environnements déjà prêts restent accessibles via les mêmes interfaces.

Enfin, Harness transmet l’opération au backend. Un backend local peut appeler les API du système d’exploitation. Un backend distant peut utiliser le SDK d’un fournisseur ou un service d’exécution qui tourne dans l’environnement cible. C’est dans l’environnement sélectionné que les fichiers sont lus, que les scripts s’exécutent et que les graphiques sont enregistrés. Le résultat de l’outil renvoie l’état et la sortie au modèle.

Le modèle choisit les opérations et les arguments. Harness sélectionne la cible, vérifie les autorisations et transmet l’appel. L’environnement d’exécution fournit les ressources de calcul et de stockage.

## Récupérer les résultats et poursuivre la tâche

Un script d’analyse peut se terminer rapidement ou prendre plusieurs minutes. Les environnements d’exécution peuvent proposer l’exécution au premier plan et le lancement en arrière-plan pour s’adapter à différentes charges de travail. Par exemple, le [SDK JavaScript d’E2B](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/commands/index.ts) propose les deux modes :

- **L’exécution au premier plan** attend la fin de la commande et renvoie son résultat. Elle convient aux opérations courtes.
- **Le lancement en arrière-plan** renvoie une référence à la commande pendant que le programme continue de s’exécuter dans l’environnement. L’appelant peut recevoir les journaux via des fonctions de rappel et appeler `wait()` pour attendre la fin et récupérer le résultat. Ce mode convient aux tâches longues et aux programmes destinés à continuer de tourner.

Harness rend ces capacités accessibles via ses outils. Lorsque le modèle appelle `shell_exec` sur un environnement qui permet de contrôler les processus, Harness attend un court délai initial. Si la commande se termine dans ce délai, Harness renvoie le résultat. Sinon, Harness renvoie une référence d’exécution et l’état courant, ce qui permet au modèle de suivre l’exécution avec des outils comme `shell_wait`. Le modèle utilise le même outil de commande dans les deux cas, sans avoir à choisir à l’avance un mode d’arrière-plan.

![Une commande courte renvoie son résultat final ; une commande plus longue renvoie une référence pendant que le même programme continue de s’exécuter.](command-waiting.svg "Figure 2. Dans les environnements où les processus peuvent être contrôlés, shell_exec attend brièvement avant de renvoyer un résultat final ou une référence d’exécution.")

Avec un backend qui ne prend en charge que l’exécution au premier plan, l’appel sous-jacent attend la fin de la commande. La politique d’exécution des outils de l’application détermine aussi si Harness fait attendre le modèle jusqu’à ce que le résultat soit disponible.

Les commandes courtes peuvent donc renvoyer un résultat en un appel, tandis que les commandes plus longues peuvent être suivies par la suite. Lorsque l’exécution en parallèle est autorisée, l’agent peut avancer sur d’autres tâches indépendantes pendant qu’une commande tourne.

Le résultat d’un outil doit inclure l’état d’exécution et la sortie. L’état indique au modèle si le programme tourne encore, s’il s’est terminé ou s’il a échoué. La sortie fournit les résultats de l’analyse ou le détail de l’erreur. Ces deux éléments guident l’action suivante.

## De la lecture du CSV à la remise du graphique

Reprenons la tâche de départ pour voir comment tout s’enchaîne : analyser les ventes mensuelles et générer un graphique. Supposons que l’application ait placé `sales.csv` dans l’environnement sélectionné, fourni `/workspace/sales.csv` comme chemin d’entrée et autorisé la lecture et l’écriture de fichiers, l’exécution de commandes et le contrôle des processus.

1. **Fournir le contexte et les outils.** Harness fournit le nom de l’environnement, son chemin racine, les opérations autorisées et sa disponibilité, ainsi que les outils de gestion de fichiers et de shell utiles et leurs instructions. Le modèle peut déterminer à quel environnement correspond `/workspace` et comment lire les fichiers, lancer des commandes et suivre un processus.

2. **Examiner les données et préparer un script.** Le modèle utilise un outil de gestion de fichiers pour lire l’en-tête du CSV et quelques lignes, afin de vérifier les noms et les formats des champs de date et de montant des ventes. Il écrit ensuite `/workspace/analyze.py` pour calculer le total des ventes par mois et tracer le graphique. Les résultats des outils fournissent le contenu des fichiers ; le contexte indique comment y accéder.

3. **Exécuter le script dans l’environnement sélectionné.** Le modèle appelle `shell_exec` avec `/workspace` comme répertoire de travail et `python analyze.py` comme commande. Harness choisit la cible d’après le chemin, vérifie l’autorisation, prépare une connexion si nécessaire et transmet l’appel. Le script utilise le processeur de l’environnement pour traiter les données et son système de fichiers pour lire le CSV et enregistrer le graphique.

4. **Suivre l’état d’exécution.** Si le script se termine rapidement, le modèle reçoit le résultat immédiatement. Si le script tourne encore, Harness renvoie une référence d’exécution et le modèle utilise `shell_wait` pour attendre et récupérer la sortie. Si l’exécution signale qu’un champ est dans un format invalide, le modèle peut examiner les données concernées, corriger le script et le relancer. Chaque décision s’appuie sur l’état et les informations renvoyés.

5. **Vérifier et livrer le résultat.** Une fois le script terminé avec succès, le modèle utilise un outil de gestion de fichiers pour examiner le graphique et vérifier que les mois, les valeurs et les libellés répondent à la demande. Il explique ensuite les tendances des ventes et remet le graphique via le mécanisme d’affichage ou de téléchargement de fichiers de l’application.

![Les étapes numérotées de l’analyse du CSV relient le modèle de langage, le contexte et les outils dans Harness, et le sandbox où tourne le script.](csv-workflow.svg "Figure 3. Du contexte au graphique vérifié : les décisions du modèle deviennent des appels d’outils, et les résultats d’exécution éclairent la décision suivante.")

Tout au long du processus, le modèle choisit sa prochaine action en fonction de la tâche et des résultats d’exécution. Harness fournit un contexte et des outils cohérents et achemine les appels vers l’environnement sélectionné. L’environnement effectue les calculs et les opérations sur les fichiers. Cette succession d’appels et de retours permet de mener l’analyse à bien.

Cet article a expliqué comment les différents éléments s’articulent du côté de l’appelant. Dans le prochain, nous verrons ce qui se passe à l’intérieur de l’environnement d’exécution : comment il reçoit les requêtes, lance les commandes, traite leur sortie et gère les ressources que ces opérations créent.
