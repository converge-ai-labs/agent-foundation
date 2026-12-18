---
title: a13n Harness sur FrontierHarness Eval avec Kimi K3
description: 21 des 30 tâches sélectionnées ont été réussies. Deux mesures du coût d’inférence, les résultats par tâche et les limites de cette comparaison locale en matière de durée.
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × FrontierHarness Eval: 21/30 tasks with Kimi K3'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1064
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Nous avons exécuté a13n Harness avec Kimi K3 sur les 30 tâches de FrontierHarness Eval. Il en a réussi **21 (70,0 %)**. Le coût médian rapporté par tâche était de **0,41 $**, et le total rapporté divisé par le nombre de réussites s’élevait à **2,93 $**. Les données brutes de consommation sont complètes pour **22 tâches sur 30**. [Rapport d’évaluation](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

Une question de durée reste ouverte : les données publiques ne permettent pas d’établir que les délais impartis aux tâches DeepSWE étaient identiques pour cette exécution locale et les configurations de référence publiées. Nous présentons les résultats observés sans leur attribuer de place dans le classement.

Le jeu de tâches figé en version 1.0 réunit **21 tâches de Terminal-Bench 2.1** et **neuf de DeepSWE v1.1**. a13n en a réussi respectivement **15 sur 21** et **6 sur 9**. Cette sélection est distincte de l’évaluation sur Terminal-Bench 4.0 présentée dans notre autre rapport. [Manifeste de la version figée du benchmark](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/benchmark.json)

## La question des délais derrière le score

Dans les données de référence figées, **20 échecs sur DeepSWE durent exactement 3 600 secondes** ; tous les autres essais de référence enregistrés se terminent en moins de temps. Cette répartition est compatible avec une limite d’une heure, mais les durées seules ne permettent pas de savoir quelles phases d’exécution cette limite englobe. Selon la méthodologie du projet amont, le watchdog de chaque cellule enregistre la limite configurée. [Données de référence](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/results/eval-data.json) · [Définition des durées](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

Trois essais DeepSWE locaux d’a13n ont duré plus de 3 600 secondes :

| Tâche                                     | Résultat retenu | Durée totale de l’essai |
| ----------------------------------------- | --------------- | ----------------------: |
| Références de schéma JSON dans Arktype    | Réussite        |               4 902,6 s |
| Déclarations de ressources dans Meriyah   | Échec           |               4 834,6 s |
| Portée des états dans Python statemachine | Échec           |               5 555,7 s |

Ces durées locales incluent la préparation et la vérification sur Apple Silicon avec émulation amd64. Le rapport public ne donne ni les durées par phase ni la configuration des délais nécessaires pour les comparer aux données de référence. L’émulation peut expliquer une partie du temps supplémentaire ; elle n’établit pas que l’agent disposait du même temps.

Pour tester la sensibilité du résultat, compter la réussite d’Arktype comme un échec donnerait **20/30 (66,7 %)**, soit le même nombre de réussites que Codex dans le jeu de données figé. En gardant le total rapporté de 61,4333 $ inchangé, on obtiendrait **3,07 $ par réussite**. Il s’agit d’un décompte hypothétique, pas d’une nouvelle exécution ni d’une correction validée pour dépassement de délai. Il faut clarifier le délai et la durée des phases avant d’attribuer au harness cet écart d’une tâche.

## Taux de réussite et deux mesures du coût

Le graphique utilise le **coût médian par tâche**, réussites et échecs compris. La médiane rapportée pour a13n est de 0,4137 $, contre 0,2305 $ pour Codex dans les données figées. Onze des douze configurations de référence publiées affichent une médiane inférieure à celle d’a13n, avec des différences de couverture et de conditions d’exécution.

![Taux de réussite et coût médian rapporté par tâche pour a13n et les 12 configurations publiées dans les données figées](comparison.svg "Figure 1. Le coût médian par tâche utilise les coûts disponibles après normalisation first-cold, échecs compris. L’exécution locale d’a13n est présentée hors classement : les données de consommation sont incomplètes et la comparabilité des durées reste à établir. Les points creux signalent les configurations de référence pour lesquelles certains coûts par tâche manquent. L’axe des coûts est logarithmique.")

Le tableau présente aussi le **coût par réussite**, qui répond à une autre question : comment le coût total rapporté, échecs compris, se répartit-il entre les tâches réussies ?

<details>
<summary>Les 13 configurations et la couverture des données de coût</summary>

| Harness                    | Réussites | Médiane par tâche | Coût par réussite | Données de coût                   |
| -------------------------- | --------: | ----------------: | ----------------: | --------------------------------- |
| **a13n Harness, en local** | **21/30** |      **0,4137 $** |      **2,9254 $** | 30 estimations ; **22 complètes** |
| Codex                      |     20/30 |          0,2305 $ |          3,4683 $ | 30 tâches sur 30                  |
| Claude Code                |     19/30 |          0,3941 $ |         18,3368 $ | 29 tâches sur 30                  |
| DSH Creator                |     19/30 |          0,1697 $ |          3,2849 $ | 27 tâches sur 30                  |
| DSH PTC                    |     18/30 |          0,1648 $ |          4,5774 $ | 27 tâches sur 30                  |
| DSH Standard               |     18/30 |          0,3088 $ |          3,4589 $ | 27 tâches sur 30                  |
| Pi                         |     18/30 |          0,2347 $ |          2,4330 $ | 30 tâches sur 30                  |
| DSH Minimal                |     17/30 |          0,3385 $ |          4,7180 $ | 26 tâches sur 30                  |
| Kimi Code                  |     17/30 |          0,2564 $ |          3,6471 $ | 30 tâches sur 30                  |
| Oh My Pi                   |     17/30 |          0,2392 $ |          4,7455 $ | 30 tâches sur 30                  |
| Exo Harness                |     16/30 |          0,3142 $ |          1,0452 $ | 30 tâches sur 30                  |
| Hermes                     |     15/30 |          0,4331 $ |          2,9043 $ | 28 tâches sur 30                  |
| OpenCode                   |     15/30 |          0,0870 $ |          3,2443 $ | 29 tâches sur 30                  |

Les médianes de référence sont recalculées à partir des valeurs canoniques non nulles de `cost_first_cold_usd` dans les données figées, échecs compris. Les coûts manquants sont exclus de la médiane. La médiane d’a13n provient des 30 estimations par tâche du rapport, dont huit reposent sur des données brutes de consommation incomplètes. Le total et le coût par réussite d’a13n excluent neuf requêtes dont le coût est inconnu. Les chiffres partiels reflètent la consommation disponible : leur couverture diffère de celle des lignes où tout a été mesuré.

Pi, Exo Harness et Hermes affichent un coût par réussite inférieur à celui d’a13n, avec moins de réussites. Hermes dispose de données de coût pour 28 tâches sur 30. La durée totale médiane d’un essai réussi était de 7 min 03 s pour l’exécution locale et de 6 min 43 s pour Codex. Ces durées incluent la préparation et la vérification.

Les consignes figées du projet amont emploient des conventions contradictoires pour nommer les mesures de coût. Elles comprennent notamment une règle ajoutée par la suite pour s’aligner sur le site web, qui divise le coût total par le nombre de réussites. Ici, **médiane** désigne toujours la médiane statistique des coûts par tâche et **coût par réussite** le total rapporté divisé par le nombre de réussites. [Consignes du projet amont](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

</details>

L’essentiel du coût rapporté provient des neuf tâches DeepSWE. Le sens de l’écart de coût s’inverse d’un sous-ensemble à l’autre :

| Sous-ensemble sélectionné     | Coût rapporté pour a13n | Coût pour Codex dans les données figées |
| ----------------------------- | ----------------------: | --------------------------------------: |
| DeepSWE, 9 tâches             |                 54,80 $ |                                 64,51 $ |
| Terminal-Bench 2.1, 21 tâches |                  6,63 $ |                                  4,86 $ |

Les configurations de référence utilisaient les environnements restaurés de Runta et Fireworks. a13n utilisait OrbStack en local, d’autres versions des outils d’exécution et la route `bailian-kimi-k3` via une passerelle interne. Aucun essai témoin dans des conditions identiques n’a été réalisé. Ces différences influent aussi sur la vitesse, la mise en cache et les coûts.

## Trois résultats retenus

**La tâche SCC de déversement avec mémoire bornée a été réussie en environ 3 065 secondes.** a13n a mené à bien `datacurve/scc-bounded-memory-spilling` ; aucune des 12 configurations ne l’a réussie dans les résultats publiés et figés. Les réserves ci-dessus sur les durées et les environnements s’appliquent aussi à ce résultat. [Résultats par tâche](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

**La tâche merge-diff reste comptée comme un échec, même si une tentative ultérieure a réussi.** La première tentative a dépassé le délai de 900 secondes imparti à l’agent, mais une erreur de nettoyage a masqué ce dépassement dans le statut brut de l’outil d’exécution. Nous avons conservé ce premier résultat valide et exclu la tentative ultérieure réussie.

**Pour Meriyah, nous avons retenu le premier nouvel essai valide réalisé dans des conditions propres.** Une tentative antérieure avait obtenu une solution de référence du projet amont et a été mise en quarantaine. Après un échec limité à la phase de préparation, le nouvel essai a réussi 48 des 49 tests censés passer de l’échec à la réussite et les 51 469 tests censés continuer à réussir. L’échec restant concernait `for-of` avec `using` et `of` comme nom de liaison. Nous avons conservé ce résultat d’échec sans sélectionner une autre tentative visant à améliorer le résultat.

Pour le nouvel essai de Meriyah, le cache des dépendances était disponible hors ligne, le trafic sortant de l’agent était limité à la passerelle du modèle et la vérification se faisait séparément, hors ligne. Les autres tâches ont conservé leurs propres politiques ou celles de leur suite. [Audit de la sélection et du nouvel essai en conditions propres](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

## Comment les coûts rapportés sont calculés

Nous avons chiffré les tokens à partir de la [grille tarifaire figée `kimi-k3-2026-08-20`](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/scripts/pricing.json) du projet amont : 3,00 $ par million de tokens d’entrée non mis en cache ou d’écriture dans le cache, 0,30 $ par million de tokens lus dans le cache et 15,00 $ par million de tokens de sortie. Ce sont des tarifs normalisés pour l’évaluation, pas les montants facturés par un fournisseur.

La normalisation *first-cold* applique le tarif d’entrée hors cache aux lectures dans le cache lors de la première génération racine prise en compte pour chaque tâche. Elle fait passer le total rapporté de 60,91 $ à **61,4332878 $**. Diviser ce total par les 21 réussites donne **2,9254 $ par réussite** ; la médiane des 30 estimations rapportées donne **0,4137 $ par tâche**.

Le calcul inclut **1 110 des 1 119 requêtes retenues**. Pour neuf requêtes, nous n’avons reçu ni réponse ni données de consommation ; leur coût est donc inconnu. Les tests préliminaires, les tentatives invalidées par des problèmes d’infrastructure, les tentatives mises en quarantaine, les nouvelles tentatives écartées et les coûts des machines sont exclus. Les données brutes de consommation sont complètes pour **22 tâches sur 30** ; les totaux publiés couvrent la consommation connue pour l’ensemble des 30 tâches. [Détail du calcul des coûts](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

<details>
<summary>Conditions d’exécution et limites de reproductibilité</summary>

| Paramètre                  | Exécution locale d’a13n                                                                                                                      |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Commit d’Agent Foundation  | [`c7e2871`](https://github.com/converge-ai-labs/agent-foundation/commit/c7e287142188dd581ef37daea8fdcfa59f310857)                            |
| Version figée du benchmark | FrontierHarness Eval v1.0 au commit [`e837a70`](https://github.com/frontier-harness-eval/eval/tree/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63) |
| Origine des tâches         | Sélection de Terminal-Bench 2.1 ; sélection de DeepSWE v1.1                                                                                  |
| Accès au modèle            | Kimi K3 via `bailian-kimi-k3` et une passerelle interne compatible OpenAI ; aucun paramètre du modèle modifié explicitement                  |
| Application                | Application Harness UI elle-même, avec les outils natifs pour les fichiers, le shell et la lecture d’images                                  |
| Outils d’exécution         | Harbor 0.23.0 pour Terminal-Bench ; Pier 0.3.1 pour DeepSWE                                                                                  |
| Hôte                       | Apple Silicon sous macOS avec OrbStack ; images de tâches Linux amd64 exécutées en émulation                                                 |
| Dates de l’évaluation      | 15 et 16 octobre 2026                                                                                                                        |

Nous avons utilisé les instructions générales de Harness UI et les mêmes consignes fixes dans l’adaptateur pour toutes les tâches, sans ajuster les instructions à ce benchmark pour réduire le nombre de tokens ou le coût d’inférence. Les instructions de chaque tâche ont été soumises en tant que demande utilisateur ; l’adaptateur a préservé la boucle de l’agent. Le [protocole de reproduction du projet amont](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/README.md) prévoit un essai témoin dans les mêmes conditions pour établir la comparabilité.

Le rapport public présente une sélection de résultats, le décompte des coûts et les identifiants des artefacts. Les artefacts bruts de l’exécution locale restent privés, et les données de durée nécessaires à une comparaison à conditions égales n’ont pas été publiées. Le rapport ne constitue donc pas un dossier public de reproduction.

</details>

## Exécuter a13n

Utilisez [Harness UI](https://a13n.dev/docs/a13n-harness-ui/) pour travailler sur une tâche de manière interactive, ou suivez la [documentation de Harness](https://a13n.dev/docs/a13n-harness/) pour intégrer un agent à votre application Python.

Pour découvrir GPT-6.1 Sol sur une autre version du benchmark, lisez [a13n Harness sur Terminal-Bench 4.0](/blog/fr/terminal-bench-4-benchmark/).
