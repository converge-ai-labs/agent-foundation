---
title: Lancer l’inférence avant le réveil du sandbox
description: a13n Service réutilise des observations de taille limitée sur l’espace de travail pour lancer l’inférence pendant le réveil du sandbox. Un modèle de latence illustratif compare préparation immédiate, préchauffage en parallèle et activation à la demande.
date: '2026-12-11'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Seules les opérations qui ont besoin du sandbox devraient avoir à attendre son réveil. Pour les tâches gourmandes en calcul dont l’espace de travail est sensible aux performances d’E/S, un disque NVMe local au sandbox permet d’éviter la latence réseau d’un montage NFS. En contrepartie, le sandbox doit être prêt pour qu’on puisse accéder à l’espace de travail. Si vous préchargez le contexte initial en lisant directement le système de fichiers, le réveil du sandbox s’ajoute en totalité au délai de la première requête au modèle, soit entre 0,5 et 5 s dans les exemples ci-dessous.

[a13n Service](/docs/a13n-service/) peut lancer l’inférence à partir des dernières observations autorisées de l’espace de travail pendant que le sandbox se prépare en parallèle. Le premier outil qui a besoin du sandbox n’attend que le temps de préparation restant. Si une réponse textuelle suffit pour terminer l’exécution, le mode à la demande peut laisser le sandbox à l’arrêt.

## Préparer le sandbox quand l’exécution en a besoin

Le [guide des environnements d’exécution](/docs/environments/) décrit comment préparer et réutiliser un environnement. Pour suivre le parcours d’une commande après cette préparation, consultez l’article [Comment un environnement d’exécution lance une commande](/blog/fr/how-an-execution-environment-runs-a-command/).

Service fige le choix des montages d’environnement pour la durée de l’exécution et le valide avant de créer les sources de Harness. La valeur effective de `lazy_environment` détermine à quel moment Service prépare les instances. Dès que Harness a besoin d’un accès direct, il ouvre une exécution via la source correspondante.

| `lazy_environment` | Début de la préparation                                                                                                                                                                     | Origine du contexte de l’espace de travail pour la première requête au modèle   |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `eager`            | Avant le démarrage de Harness. Service attend que toutes les instances sélectionnées soient prêtes.                                                                                         | Lecture directe du système de fichiers.                                         |
| `warmup`           | En parallèle de l’inférence si Files, Shell ou Computer est activé sur l’agent racine ou un agent enfant intégré. L’outil qui en a besoin rejoint la même opération durable de préparation. | Observations autorisées de l’instantané tant que l’exécution n’est pas ouverte. |
| `on_demand`        | À la première opération qui a besoin de l’instance. La mise en place des données d’entrée requises peut déclencher la préparation avant l’inférence.                                        | Observations autorisées de l’instantané tant que l’exécution n’est pas ouverte. |

Le mode par défaut est `on_demand`. Si le préchauffage a déjà pris en charge une opération du fournisseur, il peut se poursuivre après la clôture d’une exécution purement textuelle. Le gain de latence potentiel a donc un coût : Service peut consommer des ressources du sandbox avant de savoir si le modèle appellera un outil.

## Initialiser le contexte à partir d’observations de taille limitée

Dans Harness, un `EnvironmentBootstrapSnapshot` est un enregistrement autonome, indépendant du fournisseur, dont les chemins sont relatifs à la racine d’un seul montage. Service le stocke dans PostgreSQL pour l’instance d’environnement sélectionnée et le chemin canonique du répertoire de travail. Pour chaque demande d’observation, Harness applique les règles habituelles de routage des accès aux fichiers et les droits maximaux du montage. Les mêmes règles régissent donc la lecture directe et l’accès au contexte issu d’un instantané.

Une `FileBootstrapObservation` enregistre soit le début d’un fichier texte dans une limite de taille donnée, avec un indicateur de troncature, soit l’absence confirmée du fichier. Un préfixe enregistré ne vaut que pour le chemin et les limites de lecture correspondants. Une absence confirmée vaut pour ce chemin quelles que soient les limites de lecture. Si aucune entrée n’existe, l’état est **inconnu**. Une `ProjectGuidanceObservation` contient un index des chemins des fichiers `AGENTS.md` et des répertoires de compétences, établi par un parcours de faible profondeur, ainsi qu’un indicateur signalant si l’index est incomplet. Une `WorkspaceOutlineObservation` décrit la structure de l’espace de travail pour un profil d’analyse donné.

Si l’état d’une observation facultative est inconnu, sa collecte attend l’activation. Lorsqu’un fichier explicitement demandé est indispensable au contexte et qu’aucun préfixe n’est exploitable, Harness peut ouvrir le montage avant l’inférence. Si le cache indique que ce fichier est absent, Harness le vérifie directement sur le système de fichiers. Pour le contexte facultatif, Harness peut utiliser immédiatement la dernière observation, puis la comparer à l’état réel de l’espace de travail après activation et la mettre à jour si nécessaire.

Service construit aussi le catalogue de compétences de la racine de la conversation à partir de versions figées des manifestes dans PostgreSQL. Le premier prompt peut ainsi inclure le catalogue et les observations de l’espace de travail avant même l’ouverture du montage principal. Les fichiers des compétences sont matérialisés à l’ouverture de ce montage.

## Modéliser le chevauchement

Les durées ci-dessous sont données à titre d’exemple. On considère un seul sandbox et on suppose que, dans les deux modes de préparation différée, tout le contexte de la première requête est accessible sans ouvrir le sandbox. Le chronomètre démarre dès qu’il est possible de lancer la préparation ou d’envoyer la requête au modèle. Supposons qu’à partir de l’envoi de la requête, le modèle mette **0,7 s à produire le premier token (TTFT)** et **1,5 s à préparer son premier appel à un outil du sandbox**. Notons `W` la durée de préparation du sandbox jusqu’à ce qu’il soit prêt. Le calcul exclut le délai d’envoi commun aux trois modes, l’ouverture de l’exécution, les vérifications du répertoire de travail et la durée d’exécution de l’outil lui-même. La valeur indiquée pour le démarrage de l’outil correspond au moment où l’appel du modèle et le sandbox sont tous deux prêts.

En mode `eager`, il faut attendre `W` avant d’envoyer la requête au modèle. Le premier token arrive donc à `W + 0.7 s` et l’outil peut démarrer à `W + 1.5 s`. En mode `warmup`, les deux opérations démarrent ensemble : le premier token arrive à `0.7 s` et l’outil peut démarrer à `max(W, 1.5 s)`. En mode `on_demand`, le premier token arrive toujours à `0.7 s`, mais l’outil déclenche la préparation à `1.5 s` et peut s’exécuter à `1.5 s + W`.

| Exemple de sandbox | Durée du réveil | Préparation immédiate : token / outil | Préchauffage et instantané : token / outil | À la demande : token / outil |
| ------------------ | --------------- | ------------------------------------- | ------------------------------------------ | ---------------------------- |
| Conteneur à chaud  | 0,5 s           | 1,2 / 2,0 s                           | 0,7 / 1,5 s                                | 0,7 / 2,0 s                  |
| MicroVM en pause   | 2,0 s           | 2,7 / 3,5 s                           | 0,7 / 2,0 s                                | 0,7 / 3,5 s                  |
| Reprise à froid    | 5,0 s           | 5,7 / 6,5 s                           | 0,7 / 5,0 s                                | 0,7 / 6,5 s                  |

![Trois durées de réveil simulées pour la préparation immédiate, le préchauffage en parallèle avec instantané et la préparation à la demande. Chaque ligne indique l’arrivée du premier token et le moment où le premier outil peut démarrer.](startup-timeline.svg "Figure 1. Dans ce scénario, le préchauffage en parallèle masque jusqu’à 1,5 s de préparation du sandbox pendant le premier tour du modèle.")

Le temps gagné correspond à la plus courte de deux durées : celle du réveil et le temps que met le modèle à demander le premier outil du sandbox. Dans cet exemple, l’outil attend encore 0,5 s pour un réveil de 2,0 s et 3,5 s pour un réveil de 5,0 s. Si le modèle demande un outil au bout de seulement 0,5 s, le préchauffage masque au maximum 0,5 s dans les deux cas. Pour les tâches purement textuelles qui ne nécessitent pas de lecture directe du contexte, le mode à la demande lance l’inférence tout aussi tôt et évite toute préparation.

## Recueillir les observations en fin d’exécution pour les réutiliser ensuite

Harness enregistre des demandes de capture pour les chemins et les profils utilisés à l’initialisation. En fin d’exécution, si un accès direct a été ouvert, Harness recueille à nouveau ces observations tant que le sandbox et le client de fichiers sont encore actifs. Il applique les droits d’accès habituels aux fichiers et agit sous l’autorité de la tentative en cours. La boucle de capture est **protégée contre l’annulation pendant 2 s au maximum**. Pendant la libération des ressources de l’exécution, Service tente ensuite d’enregistrer les observations recueillies dans PostgreSQL, après avoir revérifié son autorisation d’écriture. Si le fournisseur suspend ou arrête plus tard le sandbox pour inactivité, il s’agit d’une opération distincte de son cycle de vie. Lorsque la capture et l’enregistrement aboutissent, les données sont déjà dans PostgreSQL avant que cette opération ne commence.

À l’exécution suivante, cet enregistrement peut fournir le contexte avant l’ouverture de l’accès direct, y compris pendant le préchauffage. Une fois qu’un outil ouvre le montage, Harness actualise le contexte des fichiers à partir des données réelles dès la prochaine entrée ou la réception des prochains résultats d’outils. Harness ajoute les blocs modifiés dans `REQUEST_EPILOGUE`, après les résultats d’outils ordinaires s’il vient d’en recevoir. Pour les blocs inchangés, il réutilise l’historique conservé. Le préfixe du prompt reste ainsi stable, ce qui facilite sa mise en cache. Cette actualisation ponctuelle du prompt et la capture en fin d’exécution ont des rôles distincts : la première met à jour la conversation en cours, la seconde enregistre l’état final de l’espace de travail pour une exécution ultérieure.

![À la clôture de l’exécution N, Harness recueille les observations et Service les enregistre dans PostgreSQL avant la suspension ou l’arrêt pour inactivité. L’exécution N+1 les utilise pour l’inférence pendant le préchauffage, puis actualise le contexte à partir des fichiers après l’ouverture du montage.](lifecycle-loop.svg "Figure 2. Les observations recueillies à la clôture restent disponibles après la période d’inactivité. Le contexte est actualisé après l’activation, et la clôture suivante permet de recueillir de nouvelles observations.")

## Limiter la conservation et empêcher les écritures obsolètes

Service limite chaque instantané sérialisé en JSON à **256 KiB** et conserve, pour chaque instance, les **huit répertoires de travail observés le plus récemment**. Au sein d’une même génération, une capture partielle conserve les observations précédentes si l’instantané issu de la fusion tient dans cette limite. Les données modifiées peuvent être écrites immédiatement. Si le contenu effectif reste identique, Service ne met à jour que `observed_at`, au maximum une fois toutes les **5 s**. Cet intervalle régit la mise à jour de l’horodatage qui détermine les répertoires à conserver. Les observations enregistrées restent disponibles entre deux mises à jour.

Service verrouille la ligne parente pour vérifier la génération actuelle de l’instance. À génération égale, toute capture antérieure à la valeur `observed_at` de la ligne est écartée. Si une nouvelle capture dépasse la taille limite ou ne peut pas être représentée au format JSONB de PostgreSQL, Service enregistre un instantané vide et avance le seuil en deçà duquel les écritures sont refusées. Cet enregistrement vide signifie que l’état est **inconnu**. Tant que la ligne est conservée, il empêche une capture plus ancienne de rétablir un contexte obsolète. Une suppression logique efface les observations dans la même transaction. L’instance de remplacement démarre sans aucune observation.

![Les observations distinguent trois états : présence, absence et état inconnu. La génération et l’horodatage de l’observation déterminent quelles écritures sont acceptées. Si une capture ne peut pas être représentée, Service enregistre un instantané vide et avance le seuil d’écriture.](snapshot-fencing.svg "Figure 3. Les limites de stockage s’appliquent aux observations. Le seuil d’écriture impose l’ordre des captures, y compris pour l’enregistrement vide qui remplace une capture impossible à représenter.")

La [PR nº 1866](https://github.com/converge-ai-labs/agent-foundation/pull/1866) permet de lancer l’inférence sans attendre qu’un environnement facultatif soit prêt. Le choix dépend donc de vos contraintes d’exploitation : la préparation immédiate fait attendre la première requête de chaque exécution, le préchauffage se déroule en parallèle du premier tour du modèle et le mode à la demande ne mobilise le sandbox que lorsqu’une opération en a besoin.
