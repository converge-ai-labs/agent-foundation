---
title: Développer a13n avec a13n
description: Un développement ouvert, des contrats communs et des outils de collaboration que nous améliorons en les utilisant au quotidien.
date: '2026-11-05'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

## Principes de développement

Nous suivons deux principes dans le développement d’a13n :

- Développer et discuter publiquement.
- Travailler par cycles de réflexion, de discussion, de mise en pratique et de validation.

### Développer et discuter publiquement

Nous utilisons les Issues et les PR pour rendre publics les problèmes, les échanges sur la conception, les actions à mener et les résultats de l’implémentation. La communauté peut participer à chaque étape : exprimer des besoins, questionner les choix de conception, apporter des informations, mettre en œuvre des changements et valider les résultats.

Nous discutons aussi lors de points de synchronisation hors des espaces publics. Nous publions nos conclusions et le raisonnement qui y mène dans les Issues pour que les développeurs et les membres de la communauté qui n’y ont pas assisté puissent suivre l’avancement et reprendre le travail avec les mêmes informations. Les actions de suivi restent dans l’Issue : les échanges restent ainsi liés au travail.

### Réfléchir, discuter, mettre en pratique, valider

Les Issues et les PR structurent la collaboration tout au long de ce cycle. Les Issues regroupent l’analyse du problème, les échanges qui suivent et les nouvelles actions à mener ; les PR présentent les résultats de l’implémentation et leur revue. La réflexion et la discussion fixent les objectifs, les contraintes et les responsabilités pour une itération. La mise en pratique et la validation mettent ces décisions à l’épreuve.

Quand la discussion aboutit, nous confions l’Issue à une personne chargée de la faire avancer. Elle choisit les outils et les agents adaptés à son travail. Elle dispose de temps sans interruption et de l’autonomie nécessaire pour réfléchir, mettre en œuvre et vérifier dans le cadre de ses responsabilités. Si des questions se posent, elle peut reprendre la discussion dans l’Issue ou échanger sur Slack ou Lark.

Les problèmes découverts en cours de travail remontent dans l’Issue. Si la pratique montre qu’un choix antérieur était erroné, nous reprenons la discussion et ajustons notre approche à la lumière des nouveaux faits. Chaque échange doit intégrer ce que le travail nous a appris et déboucher sur l’action suivante.

Les implémentations passent par une revue de PR. Une PR peut être fusionnée, auquel cas les tests et l’usage réel se poursuivent, ou renvoyée vers l’Issue pour reprendre la discussion. Les constats et nouvelles actions issus de la validation alimentent le prochain cycle de réflexion, de discussion et de mise en pratique.

![Le cycle de développement à travers les Issues et les PR](development-cycle.svg "Figure 1. Les échanges avec la communauté et les conclusions des points de synchronisation sont consignés dans une Issue. La personne responsable choisit des outils et des agents pour réaliser et vérifier le travail, puis soumet une PR. La revue peut renvoyer un changement en discussion ; les tests et l’usage se poursuivent après la fusion et font émerger de nouveaux constats et de nouvelles actions.")

## Spécifications et responsables

Nous maintenons la qualité du code grâce aux spécifications et aux responsables de chaque domaine. Les spécifications définissent le comportement du système, les responsabilités et les frontières. Les responsables tranchent les questions de conception et examinent les changements dans leurs domaines. Les personnes et les agents travaillent dans ce cadre.

Le dépôt consigne les choix produit et d’architecture adoptés dans `spec/`, les propositions et les échanges dans les Issues, et les revues d’implémentation dans les PR. Quand un contrat de conception évolue, nous mettons à jour ensemble les spécifications, l’implémentation, les tests et la documentation concernés. Les choix de conception restent ainsi cohérents avec le comportement réel. Les futurs contributeurs peuvent s’appuyer sur cette base pour comprendre, modifier et valider le système.

`MAINTAINERS.md` associe les mainteneurs à leurs domaines de responsabilité. Nous choisissons les personnes chargées de la revue selon l’objectif du changement et les frontières architecturales qu’il touche, en nous appuyant sur les chemins des fichiers concernés. Si un changement couvre plusieurs domaines, les mainteneurs concernés doivent le relire. Quand les frontières entre modules évoluent, les responsabilités évoluent avec elles.

`DEVELOPMENT.md` fixe nos attentes en matière de qualité du code : employer des concepts métier cohérents, attribuer clairement les responsabilités, donner aux règles partagées un endroit précis et garder des chemins d’exécution directs pour faciliter le suivi de l’état, des effets de bord, du cycle de vie des ressources et du traitement des erreurs. Introduisez des abstractions qui répondent aux besoins actuels et réduisez la quantité de code qu’un mainteneur doit comprendre ou modifier à la fois. Corrigez un problème à l’endroit où la règle est définie, puis vérifiez les appelants concernés.

Les mêmes exigences s’appliquent au code écrit par une personne et à celui produit par un agent. Un changement trouve sa place s’il s’inscrit dans la conception, résout un problème réel et justifie ses coûts d’exécution et de maintenance. L’IA ne se substitue pas à ces arbitrages. Pour évaluer la dette technique, nous commençons par examiner les compromis de conception, la clarté des responsabilités et la présence d’une personne qui assure toujours la maintenance.

![Le lien entre les spécifications, les responsables et la revue des changements](spec-owner.svg "Figure 2. Les spécifications donnent une base commune à l’implémentation et à la revue. Les responsables examinent les changements selon leur domaine et les frontières architecturales. Lorsqu’un contrat de conception évolue, les spécifications, le code, les tests et la documentation concernés évoluent ensemble. Le code écrit par une personne et celui produit par un agent répondent aux mêmes exigences de qualité.")

## Créer des outils de collaboration et améliorer a13n par l’usage

Nous suivons ce cycle de développement dans [a13n Harness UI](/docs/a13n-harness-ui/). L’article complémentaire sur [la répartition de l’attention dans un même dépôt](/blog/fr/partitioning-attention-in-one-repository/) suit un changement depuis sa conception jusqu’à une revue avec un regard neuf, en passant par l’implémentation.

Pour mieux collaborer, nous avons créé notre propre bot avec a13n et l’avons connecté à Lark, Slack et GitHub. Nous l’utilisons dans notre travail de développement, ce qui nous aide à repérer les points à améliorer dans a13n.

Nous voulons accéder au contexte de nos projets de la même manière partout. Les discussions peuvent se dérouler dans différents espaces, mais changer de plateforme doit permettre de reprendre une conversation ou un travail en cours sans réexpliquer le contexte. Notre bot relie le contexte du projet d’une discussion à l’autre. En parallèle, nous améliorons le partage de contexte et la communication entre fils dans a13n pour que l’information suive le travail.[^shared-context]

Nous voulons une excellente expérience utilisateur : un point d’entrée principal réactif, des réponses rapides et des résultats de qualité. Cet objectif guide nos améliorations de l’exécution asynchrone et de la gestion du contexte : exécution automatique en arrière-plan des outils de longue durée, réception de nouvelles contributions en cours d’exécution et compaction du contexte en arrière-plan. Le point d’entrée principal reste disponible pour communiquer, tandis que les agents chargés des tâches disposent de l’espace de travail et du contexte dont ils ont besoin.[^responsive-entry]

Nous voulons aussi que le système puisse grandir avec nos projets et nos tâches, et continuer à fonctionner sur la durée. Nous améliorons donc la mémoire, la gestion des environnements et celle des fils : nous accumulons les connaissances sur les projets, attribuons aux tâches des environnements d’exécution explicites et facilitons l’organisation, le suivi et la reprise des travaux répartis entre plusieurs fils. Ces capacités soutiennent la collaboration quotidienne du bot et deviennent des bases réutilisables dans a13n.[^long-running]

![Les points d’entrée du bot, la coordination des tâches et le contexte partagé du projet](bot-architecture.svg "Figure 3. Les discussions se déroulent dans Lark, Slack et GitHub. Le Main de chaque discussion planifie et coordonne ses propres fils Work. Un Core au niveau du projet relie les connaissances des différents Main et entretient la mémoire partagée. Les fils conservent leur propre contexte de travail et collaborent à partir des connaissances communes au projet.")

Voilà comment nous mettons nos propres outils à l’épreuve. Les besoins de collaboration fixent les objectifs ; l’usage réel teste la conception. Les problèmes reviennent dans les Issues pour être discutés, les responsables concernés pilotent les améliorations et la revue des PR permet de les remettre en service. Le cycle de réflexion, de discussion, de mise en pratique et de validation s’applique aussi à nos propres outils et à notre méthode de développement.

![La boucle de retour entre les besoins de collaboration, les améliorations d’a13n et l’usage quotidien](dogfooding-workflow.svg "Figure 4. Les objectifs de collaboration sont la continuité du contexte, la rapidité des réponses et le fonctionnement dans la durée. Les Issues transforment les problèmes en sujets de discussion et en actions. La personne responsable choisit les outils et les agents pour réaliser le travail, puis le soumet à la revue des responsables concernés via une PR. Les améliorations d’a13n se retrouvent dans le bot et le travail de développement au quotidien, où l’usage fait émerger de nouveaux éléments et de nouvelles questions.")

[^shared-context]: Mémoire partagée : [PR #711](https://github.com/converge-ai-labs/agent-foundation/pull/711). Coordination des fils : [PR #672](https://github.com/converge-ai-labs/agent-foundation/pull/672).

[^responsive-entry]: Exécution asynchrone et pilotage en cours d’exécution : [Issue #1130](https://github.com/converge-ai-labs/agent-foundation/issues/1130), [PR #1140](https://github.com/converge-ai-labs/agent-foundation/pull/1140), [PR #1162](https://github.com/converge-ai-labs/agent-foundation/pull/1162). Compaction en arrière-plan : [PR #1241](https://github.com/converge-ai-labs/agent-foundation/pull/1241), [PR #1250](https://github.com/converge-ai-labs/agent-foundation/pull/1250).

[^long-running]: Budgets de mémoire : [Issue #873](https://github.com/converge-ai-labs/agent-foundation/issues/873), [PR #874](https://github.com/converge-ai-labs/agent-foundation/pull/874). Cycles de vie des environnements : [PR #584](https://github.com/converge-ai-labs/agent-foundation/pull/584). Libération des ressources des fils : [PR #1339](https://github.com/converge-ai-labs/agent-foundation/pull/1339).
