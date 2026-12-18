---
title: Où les agents exécutent-ils leurs commandes ?
description: Environnements d’exécution, isolation par sandbox et compromis entre l’exécution des commandes aux côtés de l’agent ou dans un environnement distinct.
date: '2026-11-11'
authors:
  - name: Yuxuan Chen
    url: https://github.com/YuxuanChen98
    avatar: https://avatars.githubusercontent.com/u/42828324?s=80
---

Une personne demande à un agent d’analyser un fichier CSV. L’agent examine le fichier, installe les bibliothèques Python nécessaires, exécute un script d’analyse et renvoie un graphique.

Le workflow est familier, mais il vous reste une décision à prendre quand vous concevez l’application : où ces commandes vont-elles s’exécuter ? Sur le serveur qui héberge l’agent, dans un sandbox distinct ou sur l’ordinateur de la personne qui a lancé la tâche ?

Ce choix détermine les données auxquelles les commandes ont accès, les dégâts que peut causer une erreur et ce que deviennent les fichiers et les processus à la fin de la tâche.

## Qu’est-ce qu’un environnement d’exécution ?

Le modèle demande des appels d’outils pour accomplir une tâche. Le runtime de l’agent les exécute et lui renvoie les résultats. Pour fonctionner, les outils ont besoin de ressources de calcul et de stockage : les processeurs exécutent les scripts et traitent les données, tandis que le système de fichiers conserve les entrées, les programmes et les résultats. Grâce à ces ressources, l’agent peut par exemple analyser des données, modifier du code ou générer des graphiques.

Nous appelons **environnement d’exécution**, ou simplement **environnement**, la cible dans laquelle l’agent lit et écrit des fichiers, exécute des programmes ou interagit avec un bureau. Il peut s’agir d’une machine locale, d’un conteneur Docker, d’une machine virtuelle dans le cloud ou d’un ordinateur auquel l’agent accède par le réseau.

Pour l’analyse du CSV, l’environnement détermine l’emplacement des données, les versions disponibles de Python et de ses bibliothèques, ainsi que l’emplacement où le graphique sera enregistré. Pour une tâche de développement, il contient aussi le code source, les outils de build et les services d’arrière-plan.

![L’agent demande l’analyse d’un CSV : l’environnement d’exécution utilise le processeur pour lancer Python et le système de fichiers pour stocker l’entrée, le script et le graphique généré](environment-capabilities.svg "Figure 1. L’environnement fournit les ressources de calcul et de stockage nécessaires à la tâche. L’interface représentée n’implique pas une exécution à distance.")

Dès que les tâches doivent installer des dépendances, lancer des services ou réutiliser des fichiers lors d’une exécution ultérieure, l’application doit aussi décider comment préparer l’environnement, quelles tâches peuvent le partager et ce qu’il faut conserver ou nettoyer ensuite.

## Que doit restreindre un environnement ?

Un environnement d’exécution fournit à l’agent de quoi traiter des données et produire des résultats. Reste à choisir le niveau d’accès à lui accorder : les ressources qu’il peut utiliser, les opérations qu’il peut effectuer et la portée de ces opérations.

Les restrictions adaptées à des tâches de confiance sur un ordinateur personnel diffèrent de celles d’un serveur partagé qui traite les demandes de plusieurs personnes.

La sécurité passe en premier, y compris les conséquences d’une erreur sur l’hôte et les autres tâches. Une commande de suppression avec un mauvais chemin peut effacer les fichiers d’un autre projet. Du contenu non fiable peut aussi orienter l’agent vers des données sans rapport avec sa tâche. Si les commandes s’exécutent sous le même compte système que le service de la plateforme, elles peuvent avoir accès à sa configuration, à ses identifiants ou aux fichiers d’autres personnes. L’application doit donc préciser les répertoires et les destinations réseau accessibles, ainsi que les identifiants dont la tâche a réellement besoin.

Il faut aussi fixer des limites de consommation. Un programme peut multiplier les processus, épuiser la mémoire ou remplir le disque avec ses journaux. Sans limites, une seule tâche peut perturber le runtime et les autres agents ou services sur la même machine.

Les dépendances et les cycles de vie soulèvent d’autres questions. Deux tâches peuvent exiger des versions différentes d’une bibliothèque Python, et un changement de configuration système pour une tâche peut en casser une autre. Des environnements distincts facilitent l’installation indépendante des dépendances, le nettoyage après une tâche et le redémarrage dans un environnement neuf.

Un sandbox peut faire respecter ces restrictions. Il limite les ressources auxquelles un programme a accès et les opérations qu’il peut effectuer, ce qui réduit ses effets sur l’hôte et les autres tâches. Il peut par exemple autoriser l’accès au seul répertoire de la tâche, limiter les destinations réseau et plafonner l’usage de la mémoire et du processeur. Conteneurs, machines virtuelles et mécanismes d’isolation du système d’exploitation permettent tous de constituer des sandboxes, avec des garanties d’isolation et de sécurité différentes.

L’environnement d’exécution décrit où tourne un programme et quelles ressources sont à sa disposition. Le sandbox définit comment ces opérations sont isolées et limitées. Un environnement peut utiliser directement la machine locale ou s’exécuter dans un sandbox.

Les garanties dépendent des mécanismes et de leur configuration. Un conteneur doté de privilèges excessifs ou d’un accès en écriture à des répertoires importants de l’hôte peut quand même affecter celui-ci. Pour utiliser un sandbox, vous devez décider explicitement ce qu’il isole et ce qu’il autorise.

## Trois options de déploiement

Une fois les capacités et restrictions définies, il reste à choisir comment déployer le runtime de l’agent et son environnement d’exécution des commandes. Trois configurations courantes consistent à exécuter les commandes directement sur l’hôte de l’agent, à placer chaque exécution d’agent et ses commandes dans un même sandbox, ou à connecter le runtime à un environnement distinct. Chacune impose des compromis différents en matière d’autorisations, de gestion des ressources, de cycle de vie et de coût des communications.

![Trois configurations : deux agents exécutent leurs commandes directement sur un même hôte ; chaque agent est dans un sandbox avec ses commandes sur le même hôte ; un runtime est relié à un environnement d’exécution distinct](deployment-options.svg "Figure 2. Trois façons de déployer le runtime de l’agent et ses commandes. Un environnement d’exécution distinct peut être sur la même machine ou sur une autre ; l’isolation dépend de sa configuration.")

### Exécuter les commandes directement sur l’hôte de l’agent

L’implémentation la plus simple laisse le runtime de l’agent lancer des processus enfants sur sa propre machine.

Cette approche convient aux outils locaux. Les fichiers du projet et les logiciels de développement sont déjà sur l’ordinateur de la personne qui travaille : les commandes peuvent les utiliser directement. Il n’y a ni fichiers à synchroniser ni connexion distante à établir. Pour les tâches de confiance et les premiers prototypes, la préparation est minime.

En contrepartie, les commandes peuvent avoir accès aux ressources dont dépend le runtime de l’agent. Si tous deux utilisent le même compte sans restriction supplémentaire, une commande peut modifier les fichiers du runtime ou lire des identifiants auxquels elle ne devrait pas avoir accès. Une consommation excessive de ressources peut aussi empêcher le runtime de continuer.

L’intérêt d’une exécution directe dépend du degré de confiance accordé à la tâche, des autorisations du compte et des autres usages de la machine. Un travail interactif sur un poste de développement personnel ne demande pas les mêmes restrictions qu’un service utilisé par de nombreuses personnes.

### Exécuter chaque agent et ses commandes dans un même sandbox

Une autre approche prépare un sandbox pour chaque exécution d’agent et y place à la fois le runtime et les commandes qu’il lance.

La tâche dispose ainsi d’un déploiement autonome. Les programmes, les dépendances et les fichiers sont regroupés dans un environnement, et le lancement d’une commande ne nécessite aucun appel réseau. Si l’isolation est correctement configurée, les changements d’une instance peuvent y rester confinés. À la fin de la tâche, l’environnement entier peut être supprimé.

Le sandbox externe isole principalement l’instance des systèmes extérieurs. À l’intérieur, les commandes qui partagent les autorisations et les ressources du runtime peuvent toujours modifier ses fichiers, lire les identifiants à sa disposition ou épuiser sa mémoire. Pour protéger le runtime, il faut aussi séparer les autorisations et les ressources au sein du sandbox.

Leurs cycles de vie sont également liés. Arrêter ou reconstruire le sandbox arrête l’agent qui s’y trouve. Conserver les fichiers de travail ou reprendre l’agent exige des mécanismes de stockage et de reprise. Les dépendances du runtime doivent aussi être disponibles et maintenues dans chaque instance.

Pour des tâches indépendantes et de courte durée que l’on peut déployer et supprimer d’un bloc, c’est souvent une solution simple. Certaines applications doivent aussi isoler le runtime lui-même, par exemple quand il charge du code d’extension fourni par les utilisateurs.

### Séparer le runtime de l’agent de son environnement d’exécution

Une troisième approche relie le runtime à un environnement d’exécution distinct par une interface. Ils peuvent être isolés séparément sur la même machine ou s’exécuter sur des machines différentes.

Chaque composant peut alors être géré indépendamment. Un script d’analyse tourne dans un environnement restreint, tandis que le runtime conserve les capacités nécessaires pour appeler des modèles, enregistrer l’état des tâches et traiter les entrées utilisateur. L’environnement d’exécution reçoit uniquement les accès nécessaires à la tâche.

Les fichiers et les environnements peuvent aussi subsister au-delà d’une exécution d’agent. Après un redémarrage, le runtime peut se reconnecter à une cible toujours disponible. Le répertoire de travail peut rester accessible pour d’autres tâches une fois la tâche actuelle terminée.

Un agent n’est pas forcément associé à un environnement unique. Il peut en utiliser plusieurs, par exemple en exécutant du code dans un sandbox cloud tout en lisant des données autorisées sur l’ordinateur de l’utilisateur. Plusieurs agents autorisés peuvent aussi utiliser un même environnement simultanément, et partager ainsi les fichiers du projet, les dépendances et les services. Un agent peut analyser les journaux de tests pendant qu’un autre examine le code correspondant, sans que chacun ait besoin d’une copie complète de l’environnement. Les modifications concurrentes demandent toujours de la coordination pour éviter que les agents écrasent les fichiers des autres.

Ces possibilités demandent un travail d’intégration supplémentaire : connexion, authentification, transfert de fichiers et gestion des interruptions de communication.

En particulier, **l’absence de résultat ne signifie pas que la commande n’a jamais été exécutée.** Une commande peut avoir modifié un fichier, puis perdu la connexion au moment de renvoyer son résultat. Après la reconnexion, l’application doit consulter les traces d’exécution ou inspecter l’état réel avant de décider de la suite. Elle ne peut pas se contenter de relancer tous les appels interrompus.

La séparation ne garantit à elle seule ni la sécurité ni la reprise. Il faut appliquer à l’environnement les restrictions d’accès appropriées et sauvegarder l’état de l’agent. La survie des processus après une déconnexion et la possibilité de relire leurs sorties dépendent aussi de l’implémentation de l’environnement.

Voici les principaux compromis :

| Configuration                                        | Principal avantage                                                          | Principal coût                                                                    |
| ---------------------------------------------------- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| Exécuter directement sur l’hôte                      | Accès simple aux fichiers et logiciels existants                            | Les commandes peuvent affecter l’hôte et les autres tâches                        |
| Placer l’agent et les commandes dans un même sandbox | Environnement de tâche complet, déployé et supprimé d’un bloc               | Risque d’interférences à l’intérieur du sandbox et cycles de vie étroitement liés |
| Séparer le runtime et l’environnement                | Contrôle indépendant des autorisations, des ressources et des cycles de vie | Plus de communications, d’authentification et de gestion des défaillances         |

Le degré d’isolation tient autant à la configuration de l’environnement qu’à l’emplacement des composants. Le bon choix dépend du degré de confiance accordé à la tâche, de l’emplacement des données, de ce qu’il faut conserver et de la complexité opérationnelle que l’application peut assumer.

## Comment a13n gère les environnements d’exécution

Dans a13n, les [environnements d’exécution](/docs/environments/) sont des ressources que vous pouvez sélectionner et gérer séparément. Une application peut utiliser directement un environnement local ou se connecter à un conteneur, à un sandbox cloud ou à un appareil distant existant, comme l’ordinateur de l’utilisateur. Les commandes peuvent s’exécuter en local et il n’est pas nécessaire de créer un sandbox à chaque exécution d’agent.

Nous distinguons la gestion d’un environnement de son utilisation. Créer, démarrer, arrêter, renouveler et détruire une cible relève de la gestion de ressources. Lire et écrire des fichiers ou lancer des commandes sur une cible sélectionnée relève des capacités d’exécution.

Cette distinction rend les cycles de vie explicites. Fermer une connexion d’exécution libère la connexion et les ressources d’exécution qui lui appartiennent, sans détruire la cible elle-même.

![L’exécution A se déconnecte ; l’environnement conservé et ses fichiers restent disponibles, puis une exécution B se reconnecte pour les réutiliser](environment-lifecycle.svg "Figure 3. Si la conservation est configurée, l’environnement peut rester disponible au-delà d’une exécution d’agent. La survie des processus et la restauration de l’état de l’agent demandent des mécanismes distincts.")

Un environnement n’a pas à appartenir en permanence à une instance d’agent. Une tâche peut utiliser un environnement dédié, une exécution ultérieure peut en réutiliser un et plusieurs agents autorisés peuvent en partager un pour collaborer.

Revenons au CSV : une application locale peut lire le fichier choisi par l’utilisateur. Un service partagé peut le placer dans un sandbox restreint. Si les données doivent rester sur l’appareil de l’utilisateur, l’application peut s’y connecter et effectuer les opérations sur place, à condition de contrôler aussi ce qui revient : un agent distant peut demander le contenu d’un fichier, et les résultats d’outils peuvent renvoyer ce contenu ou les résultats d’analyse vers le cloud. La restriction des données renvoyées constitue une exigence distincte.

Poursuivez avec [comment les agents utilisent les environnements d’exécution](/blog/fr/how-agents-use-execution-environments/) pour voir comment Harness sélectionne une cible, appelle ses outils et reçoit les résultats.
