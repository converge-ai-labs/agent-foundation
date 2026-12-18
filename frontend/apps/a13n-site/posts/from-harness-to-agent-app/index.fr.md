---
title: Du harness d’agent à la plateforme d’agents managés
description: Quand une application d’agents a besoin d’une exécution durable, d’accès limités au bon périmètre et de traces, découvrez quelles responsabilités passent du harness d’agent à la plateforme d’agents managés.
date: '2026-11-06'
authors: [a13n team]
---

Si vous développez une application d’agents, vous cherchez peut-être à intégrer un agent à un produit existant ou à permettre à une équipe interne de lui déléguer du travail. Un harness d’agent comme [a13n Harness](/docs/a13n-harness/) est un bon point de départ. Il prend en charge la boucle qui alterne appels au modèle et appels d’outils, ce qui vous laisse le temps de travailler sur les instructions, les outils et les compétences dont l’agent a besoin.

Un harness peut aussi prendre en charge les checkpoints, les approbations humaines, les connexions MCP et les traces. Selon l’application que vous développez, une bonne partie du code d’exécution est peut-être déjà disponible.

L’application a toutefois ses propres responsabilités autour de cette exécution. Quand elle accepte une tâche, elle doit en assurer le suivi. Quand un agent utilise une connexion, il doit agir avec les bonnes autorisations. Quand un utilisateur signale un mauvais résultat, l’équipe doit pouvoir comprendre ce qui s’est passé. Ces exigences concernent le harness, mais aussi le stockage, le déploiement, l’identité et le frontend. Relier ces éléments et les faire fonctionner ensemble dans la durée est une partie du travail de développement qu’un harness seul peut vous laisser à charge.

## Le cycle de vie d’une tâche acceptée

Certaines fonctionnalités d’agent tiennent sans difficulté dans une requête ordinaire : l’appelant attend, reçoit un résultat et poursuit son travail. Déléguer un travail de plus longue durée change la donne. L’application peut accepter une tâche qui prend plusieurs minutes, exige une approbation en cours de route ou produit un résultat que l’utilisateur viendra consulter plus tard. La tâche suit alors un cycle de vie qui lui est propre.

L’application a donc quelques obligations concrètes :

- **Acceptation :** dès que l’application confirme la prise en charge d’une tâche, les données d’entrée sont enregistrées et la tâche peut être reprise même si le processus qui l’a acceptée s’arrête.
- **Avancement :** l’application distingue les tâches en file d’attente, en cours, en attente d’une intervention ou terminées.
- **Interaction :** une approbation, une annulation ou un message de suivi parvient à l’exécution concernée.
- **Résultats :** le travail accompli et ses sorties restent disponibles après la fin de l’exécution.

Un harness peut exposer des événements et des callbacks pour tous ces cas. Le backend doit s’en servir pour produire un état persistant et des interfaces sur lesquels le reste de l’application peut s’appuyer. Un callback qui demande une approbation, par exemple, doit encore devenir une action en attente à laquelle une personne habilitée pourra répondre plus tard.

Une **exécution**, souvent appelée *run*, doit conserver un identifiant stable tout au long de ce cycle de vie. Une conversation peut contenir plusieurs exécutions, et une exécution peut comporter plusieurs actions en attente. Ces distinctions comptent quand les données arrivent de manière asynchrone. Il faut aussi dédupliquer les soumissions : si une réponse se perd, une nouvelle soumission avec la même clé d’idempotence doit renvoyer l’exécution existante sans relancer la tâche.

Ce contrat définit aussi le fonctionnement du frontend. Celui-ci peut s’abonner aux événements en direct et charger l’historique enregistré, tandis que le backend poursuit l’exécution de manière indépendante. L’interface n’a plus à déduire l’état du travail du fait que la connexion est toujours ouverte ou non.

## La fiabilité de l’exécution va au-delà des checkpoints

Une fois que l’application a accepté une tâche, un déploiement de routine ne doit pas la faire disparaître silencieusement. Cela vaut même avec un seul worker. Les processus redémarrent, les hôtes tombent en panne et les outils prennent parfois plus de temps que prévu. Le backend doit garder une trace des tâches inachevées et pouvoir déterminer lesquelles reprendre sans risque.

### Reprendre le travail sur un autre worker

Un checkpoint conserve l’avancement dans la boucle de l’agent. Pour reprendre le travail, il faut aussi un stockage durable pour le checkpoint, un processus qui retrouve les exécutions interrompues et un accès aux ressources qu’elles utilisaient.

Dans un déploiement distribué, la reprise impose une autre règle : seul le worker actuellement responsable d’une exécution doit pouvoir en enregistrer l’avancement. Un worker qui semble hors service est peut-être simplement déconnecté. Si un autre prend le relais puis que le premier revient, les deux peuvent tenter de faire avancer la même exécution. La couche de stockage et de coordination doit rejeter les mises à jour du worker qui a perdu la main.

Séparer une exécution de ses différentes tentatives permet de modéliser cette situation plus simplement. L’application suit une seule exécution, tandis que le backend consigne quels workers ont tenté de la mener à bien et où chacun s’est arrêté.

![Une même exécution reste identifiable lorsque le travail passe d’un worker interrompu à son remplaçant](execution.svg "Figure 1. Un worker de remplacement poursuit la même exécution à partir de l’état enregistré. Après le transfert de responsabilité, les anciens workers ne doivent plus pouvoir enregistrer de mises à jour.")

### Reprendre après un effet de bord externe

**Un checkpoint ne permet pas toujours de savoir si un appel d’outil a produit son effet.** Le système externe a pu accepter une écriture juste avant que le worker ne perde la réponse. Répéter l’appel risque alors de répéter l’action.

La reprise dépend du contrat de l’outil. Une clé d’idempotence peut rendre une nouvelle tentative sûre. Un identifiant d’opération externe peut permettre au backend d’en retrouver le résultat. Certaines opérations n’offrent ni l’un ni l’autre : l’exécution doit alors s’arrêter le temps d’un examen. Relancer toute la boucle de l’agent ne lève pas cette incertitude.

Cette responsabilité incombe à l’intégration de l’outil, même si un service managé prend en charge l’exécution. Un service peut conserver l’opération en attente et appliquer une politique de nouvelles tentatives. Une réponse manquante ne lui permet pas de déduire l’état d’un système externe.

### Garder les ressources d’exécution disponibles

Une exécution ne se limite pas à l’état de la conversation. Des fichiers peuvent se trouver dans un sandbox, et l’état du navigateur peut être géré par un autre fournisseur. La reprise échoue si le checkpoint est toujours là mais que le répertoire de travail ou la session de navigateur auquel il fait référence a disparu. La conservation, la restauration et le nettoyage des ressources doivent suivre le cycle de vie de l’exécution.

Ces ressources limitent aussi le débit. Un worker a besoin de plus que du temps CPU disponible : il peut lui falloir un sandbox et une capacité suffisante dans le quota du fournisseur de modèles. Lorsque plusieurs utilisateurs partagent le déploiement, l’ordonnancement doit tenir compte de ces limites et éviter que quelques tâches coûteuses ne monopolisent toute la capacité. Augmenter la capacité de la couche HTTP ne résout pas ce problème.

## Gérer les agents et leurs dépendances

L’agent qu’appelle une application évolue après sa mise en service. Les instructions sont révisées, les compétences sont mises à jour, et des connexions sont ajoutées ou retirées. L’application doit pouvoir continuer à appeler l’agent pendant que ces changements sont testés et mis en production.

### Conserver l’historique de la configuration

Conserver les définitions des agents dans le code peut être une bonne solution. L’important est de savoir quelle configuration une exécution a utilisée et de maîtriser le moment où une nouvelle configuration prend effet. Les instructions retenues, les versions des compétences et les paramètres pertinents du modèle doivent figurer dans l’historique de l’exécution. La configuration d’aujourd’hui peut différer de celle qui a produit le résultat d’hier.

Les ressources partagées amplifient l’impact des mises à jour. Une compétence utilisée par plusieurs agents constitue une dépendance pour chacun. Pour la mettre à jour, il faut savoir quels agents récupéreront le changement. Une connexion MCP demande aussi de la maintenance : les définitions des outils évoluent, les identifiants expirent et des serveurs deviennent indisponibles. Charger les outils dans un harness permet de les exécuter ; maintenir la connexion et ses intégrations est un travail continu.

Une interface de gestion permet à l’équipe d’inspecter ces dépendances, de tester un agent et de publier un changement. Elle doit utiliser la même configuration que l’API, pour que ses tests renseignent l’équipe sur ce que l’application exécutera réellement.

### Appliquer les autorisations à chaque appel d’outil

Un agent partagé peut agir pour des utilisateurs qui n’ont pas les mêmes autorisations. Le backend doit choisir les identifiants à utiliser et faire respecter les droits correspondants lors des appels d’outils, de l’accès aux fichiers et de l’allocation des environnements. L’authentification de la requête HTTP initiale ne propage pas automatiquement ces restrictions à chaque outil que l’agent appelle.

Les autorisations évoluent aussi indépendamment des versions de l’agent. Une exécution peut conserver ses instructions d’origine tout en perdant le droit d’utiliser une connexion. Figer tous les paramètres au démarrage pourrait maintenir un accès qu’un administrateur voulait révoquer. Recharger tous les paramètres à chaque étape pourrait modifier les instructions en pleine tâche. La configuration et les autorisations doivent obéir à des règles distinctes.

![Une exécution conserve la configuration choisie tandis que les appels d’outils vérifient les autorisations en vigueur](configuration.svg "Figure 2. Une exécution peut conserver les instructions sélectionnées tout en appliquant les autorisations en vigueur aux appels d’outils suivants.")

Les mêmes règles de propriété s’appliquent aux environnements réutilisables. Un sandbox ou une session de navigateur peut contenir des données issues de travaux précédents. Avant de le réutiliser, le backend doit savoir à qui appartiennent ces données et si l’exécution suivante est autorisée à y accéder.

## Suivre le comportement et mesurer les résultats

L’infrastructure peut indiquer qu’une exécution est terminée alors que son résultat est faux. L’agent a pu recevoir des données incomplètes, mal interpréter la réponse d’un outil ou répéter une série d’actions improductives. Une réponse finale et un code de statut HTTP disent peu de chose sur la cause de ces échecs.

### Des traces exploitables

Une **trace d’exécution** consigne les requêtes au modèle, les appels d’outils et les sous-agents impliqués dans une exécution. Les éléments utiles à l’analyse comprennent :

- la configuration et les données d’entrée utilisées par l’exécution ;
- les arguments et les résultats des outils, ainsi que les actions qui ont suivi côté modèle ;
- les erreurs, les nouvelles tentatives et les tentatives d’exécution ;
- le temps passé en exécution, en file d’attente ou dans l’attente d’une intervention humaine ;
- le nombre de tokens utilisés et le coût imputable à l’exécution.

Un harness peut émettre des spans sans fournir tout le parcours d’investigation. Il reste à stocker ces spans et à les relier aux exécutions et aux utilisateurs enregistrés dans l’application. Face à un signalement, un développeur doit pouvoir ouvrir l’exécution concernée et suivre les éléments de diagnostic dans une interface claire. Relancer le même prompt est un mauvais substitut : les données, la configuration ou les choix du modèle peuvent avoir changé.

![Un schéma de trace relie des requêtes au modèle, un appel d’outil et un sous-agent à une même exécution](trace.svg "Figure 3. Les opérations individuelles sont rattachées à une exécution que l’on peut inspecter. La largeur des spans est illustrative et ne correspond pas à des durées mesurées.")

Le stockage des traces relève aussi des règles d’accès aux données et de conservation de l’application. Les sorties d’outils peuvent contenir les mêmes informations privées que celles que l’application traite ailleurs.

### Les données de production comme piste d’amélioration

Une fois la consommation et le coût rattachés aux exécutions, l’équipe peut comparer les versions des agents, examiner les tâches coûteuses et repérer les défaillances récurrentes des outils. Les statistiques agrégées font ressortir des tendances ; les traces expliquent les cas particuliers qui les sous-tendent.

Les données d’exécution deviennent plus utiles lorsque l’application recueille aussi des retours sur le résultat. Une exécution terminée, un résultat accepté et un résultat que quelqu’un a dû corriger sont trois observations distinctes. Les consigner donne à l’équipe de quoi évaluer les modifications apportées aux instructions, aux compétences ou aux outils.

Cela donne aussi aux agents de la matière à analyser. Un agent peut examiner les échecs dans les exécutions de nombreux utilisateurs, repérer des problèmes récurrents et proposer des améliorations, sous réserve des mêmes contrôles d’accès que pour toute autre analyse. L’équipe peut confronter ces propositions aux échecs passés et à de nouvelles tâches avant de les mettre en production. Des historiques d’exécution partagés permettent de le faire à une échelle qui dépasse les conversations de test d’un seul développeur.

## Ce que prennent en charge les agents managés

Une grande partie de ce travail relève de l’ingénierie backend classique. Une équipe dispose peut-être déjà d’une file de tâches, d’un système d’identité et d’outils de traçage. Il est logique de s’en servir. L’intégration doit quand même relier toute tâche acceptée à ses autorisations, à sa configuration, à son état d’exécution et à ses résultats, y compris lorsqu’un worker tombe en panne ou qu’une ressource change.

Les agents managés fournissent un backend pour ce travail. Les applications appellent les agents via une API, tandis que le service prend en charge tout ou partie de l’exécution, de la persistance, de la reprise, de la gestion des ressources et de l’inspection. L’intérêt est que ces responsabilités sont mises en œuvre et maintenues ensemble. L’équipe applicative peut consacrer moins de temps à assembler l’infrastructure d’exécution et davantage au comportement de l’agent et à l’expérience qu’elle veut offrir.

Le périmètre du service compte. Il peut embarquer un harness particulier, limiter les environnements disponibles ou imposer un modèle d’accès inadapté à l’application. Les effets de bord externes exigent toujours des contrats d’outils sûrs. Les règles métier et les critères qui définissent un résultat utile restent du ressort de l’application. Pour une petite application dont le backend couvre déjà ces besoins, l’ajout d’un autre service peut apporter peu de valeur.

Dans a13n, Service fournit le backend des agents et s’exécute sur votre infrastructure. Console est le frontend qui permet de gérer et de tester les agents, d’inspecter les traces d’exécution et d’examiner la consommation et les coûts. Les applications appellent ces agents via une API ou un SDK. La [documentation de Service](/docs/a13n-service/) décrit ce fonctionnement et les prérequis de déploiement.
