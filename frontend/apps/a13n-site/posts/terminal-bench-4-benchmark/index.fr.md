---
title: Évaluation d’a13n Harness sur Terminal-Bench 4.0
description: a13n a réussi 36 tâches sur 62 dans Terminal-Bench 4.0. Le coût d’inférence est estimé sur 61 tâches à partir des taux de succès du cache de Codex pour chaque tâche.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × Terminal-Bench 4.0: Comparable pass rate and inference cost'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1015
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Nous avons évalué [a13n Harness](/docs/a13n-harness/) sur 62 tâches de Terminal-Bench 4.0 avec GPT-6.1 Sol, au niveau de raisonnement maximal. a13n a réussi **36 tâches (58,06 %)**. Sur les mêmes tâches, **Codex 0.159.0 atteint 58,77 %** d’après notre recalcul des résultats publiés. L’écart observé est d’environ **0,7 point de pourcentage**.

Sur les 61 tâches dont les données d’utilisation officielles sont complètes, le coût d’inférence est estimé à **98,73 $ pour a13n**, contre **97,70 $ par série pour Codex**. **L’estimation pour a13n reprend les taux de succès du cache de Codex pour chaque tâche.** Elle ne mesure ni les performances réelles du cache d’a13n ni les montants facturés. [Rapport d’évaluation](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

![Taux de réussite et coûts d’inférence pour a13n et Codex](results.svg "Figure 1. Le taux de réussite porte sur les 62 tâches communes. Le coût porte sur les 61 tâches dont les données d’utilisation officielles sont complètes. L’estimation pour a13n repose sur les taux officiels de succès du cache par tâche. Les autres tentatives et les coûts des machines sont exclus.")

Les coûts couvrent les exécutions retenues ou finales, hors autres tentatives et coûts des machines.

## Comparaison sur les mêmes 62 tâches

| Condition                        | a13n Harness                                                             | Codex officiel                          |
| -------------------------------- | ------------------------------------------------------------------------ | --------------------------------------- |
| Modèle et niveau de raisonnement | GPT-6.1 Sol, `max`                                                       | GPT-6.1 Sol, `max`                      |
| Tâches évaluées                  | 62 des 66 tâches de Terminal-Bench 4.0.0                                 | Les mêmes 62 tâches                     |
| Résultats évalués                | 36 réussites et 26 échecs                                                | 181 réussites sur 308 résultats évalués |
| Exécutions retenues              | Un résultat final par tâche                                              | Cinq résultats finaux par tâche         |
| Version évaluée                  | Version de développement basée sur `4eb06e8`, avec modifications locales | Codex 0.159.0                           |

Sur les 310 résultats finaux officiels, 308 avaient un score valide. Nous avons exclu les deux scores manquants du dénominateur de Codex tout en conservant les 62 tâches dans le périmètre. Comme le nombre d’exécutions retenues diffère, les résultats observés ne permettent pas d’établir une équivalence statistique.

## Ce que mesure l’estimation du coût

Pour `cumulative-layout-shift`, les données d’utilisation manquent pour l’une des cinq exécutions officielles. Nous avons retiré cette tâche des deux côtés de la comparaison des coûts. Sur les 61 tâches restantes, le coût estimé pour a13n est supérieur de **1,03 $ par série**, soit environ **1,1 %**.

Nous avons conservé les nombres de tokens en entrée et en sortie d’a13n, appliqué le taux officiel de succès du cache pour chaque tâche correspondante, puis additionné les coûts obtenus. Les hypothèses de cache restent donc identiques : la comparaison porte sur la consommation de tokens à ces taux. La proximité des estimations vaut pour cette comparaison, sans établir une équivalence des performances réelles du cache ni des dépenses d’inférence. [Méthode d’estimation des coûts](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

Sur l’ensemble des 62 tâches, l’estimation est de 106,88 $ pour a13n et le coût officiel connu est de 102,53 $ par série. Sur ce périmètre plus large, les données d’utilisation officielles sont incomplètes : ces totaux n’ont donc pas la même couverture.

## Quatre tâches exclues faute de ressources sur l’hôte

Terminal-Bench 4.0 contient 66 tâches. Notre machine disposait de 12 threads CPU, d’environ 32 Gio de mémoire et d’aucun GPU NVIDIA répondant aux exigences des tâches concernées. Ces quatre tâches ont été retirées des deux côtés de la comparaison :

| Tâche exclue            | Contrainte de ressources                          |
| ----------------------- | ------------------------------------------------- |
| `fp8-rmsnorm-gemm`      | Fonctionnalité GPU requise indisponible           |
| `jax-speedrun-gpu`      | Fonctionnalité GPU requise indisponible           |
| `math-eval-grader`      | Fonctionnalité GPU requise indisponible           |
| `live-database-cutover` | Nécessite 16 CPU ; l’hôte disposait de 12 threads |

## Déroulement des tâches

Harbor 0.23.0 a préparé le conteneur Docker de chaque tâche. L’application Harness UI elle-même a piloté le modèle au moyen des outils natifs de fichiers et de shell, en connectant si nécessaire les compétences et services MCP déclarés par la tâche. Le vérificateur de chaque tâche a déterminé si elle avait réussi ou échoué. La version d’a13n évaluée comportait des modifications locales en plus du commit de base `4eb06e8`. **Le rapport public ne fournit ni le patch ni un manifeste de build complet pour ces modifications.** Récupérer le seul commit de base ne suffit donc pas à recréer la version évaluée : une reproduction exacte nécessite ces informations de build et la configuration d’exécution.

Le jeu de données était celui de Terminal-Bench 4.0.0. Les changements apportés aux ressources, aux environnements, aux consignes et aux vérificateurs font de la version du benchmark un paramètre de la comparaison. [Notes de version de Terminal-Bench 4.0](https://www.tbench.ai/news/terminal-bench-4-0)

## Exécuter a13n

Utilisez [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) pour traiter une tâche en mode interactif, ou suivez la [documentation de Harness](https://a13n.dev/docs/a13n-harness/) pour intégrer un agent à votre application Python.

Le [rapport d’évaluation complet](https://github.com/converge-ai-labs/agent-foundation/discussions/1015) détaille les résultats, les exclusions et le calcul des coûts. Pour voir les résultats avec un autre modèle et d’autres tâches, consultez [a13n Harness sur FrontierHarness Eval avec Kimi K3](/blog/fr/frontierharness-eval-kimi-k3/).

[L’espace de travail pour agents de développement (en anglais)](/use-cases/coding-agent-workbench/) présente le déroulement interactif. [Qu’est-ce que le harness engineering ?](/blog/fr/what-is-harness-engineering/) décrit comment un harness exécute la boucle du modèle, examine les appels d’outils et reprend le travail.
