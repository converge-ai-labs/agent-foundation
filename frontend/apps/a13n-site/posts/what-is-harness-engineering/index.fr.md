---
title: Qu’est-ce que le Harness Engineering ?
description: Un harness d’agent détermine ce que voit le modèle, quelles actions sont exécutées et comment reprendre le travail. Suivez une publication de la boucle du modèle à l’évaluation, en passant par l’approbation des outils et les checkpoints.
date: '2026-12-18'
authors: [a13n team]
---

Un **harness d’agent** est le logiciel qui appelle un modèle en boucle, lui fournit du contexte, encadre ses actions et conserve son état d’une décision à l’autre. Le **Harness Engineering** consiste à concevoir ces conditions d’exécution et à mesurer leur effet sur la capacité de l’agent à mener une tâche à bien.

Prenons un agent chargé de publier un paquet. Il lui faut connaître la procédure avant d’appeler l’outil de publication, avoir accès au bon registre pendant le transfert et pouvoir vérifier si la version existe après un dépassement de délai. Chaque exigence intervient à un moment différent de la boucle. Les réunir dans le prompt système donne des consignes au modèle. C’est le harness, avec son application hôte, qui détermine ce qui se passe en pratique.

## Anatomie d’un harness d’agent

À chaque appel au modèle, le harness rassemble les instructions, l’historique pertinent et les définitions des outils disponibles. Le modèle peut proposer une action. Le runtime valide les arguments, applique les règles, exécute l’appel autorisé et renvoie son résultat au modèle pour la décision suivante. La boucle peut aussi se terminer avec une sortie validée, se mettre en attente d’une réponse ou s’arrêter sur une limite ou un échec.

Dans [a13n-harness](/docs/a13n-harness/), trois valeurs évoluent à des rythmes différents :

| Valeur         | Durée de vie                            | Dans l’agent de publication                                                                      |
| -------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------ |
| `AgentSpec`    | Définition réutilisable                 | Instructions, choix du modèle et limites d’utilisation                                           |
| `RunBindings`  | Fournis par l’hôte pour cette exécution | Environnement d’exécution, compétences sélectionnées et intégrations actives                     |
| `HarnessState` | État transférable pour reprendre un fil | Historique des messages, état des capacités et état de l’environnement défini par le fournisseur |

La distinction compte quand les autorisations changent en cours de tâche. Une personne peut approuver le build et révoquer l’accès au registre avant l’exécution suivante. L’agent doit se souvenir de l’artefact qu’il a construit, tout en obtenant une autorisation valide pour le publier.

Voici le passage entre deux tours réussis, avec un exécutable déjà construit et deux ensembles de ressources fournis par l’hôte. L’aller-retour par JSON montre l’endroit où l’hôte enregistrerait puis relirait un checkpoint.

```python
from a13n_harness import HarnessState

first = await executable.run("Inspect the release candidate.", bindings=build_bindings)
first.output_or_raise()
saved = first.state.model_dump_json()

second = await executable.run(
    "Check whether this version is already in the registry.",
    previous_state=HarnessState.model_validate_json(saved),
    bindings=inspection_bindings,
)
assert first.thread_id == second.thread_id
assert first.run_id != second.run_id
```

Le [démarrage rapide hors ligne](/docs/a13n-harness/getting-started/) exécute cette boucle en deux tours avec un modèle déterministe. Pour une interface en temps réel, [a13n-stream-protocol](/docs/a13n-stream-protocol/) convertit des observations comme les fragments de texte et les appels d’outils en événements AG-UI. Le navigateur peut donc afficher le début d’un transfert alors que l’hôte attend encore une preuve de son résultat.

| Défaillance observée                                                      | Couche du harness            | Vérification                                                                                |
| ------------------------------------------------------------------------- | ---------------------------- | ------------------------------------------------------------------------------------------- |
| La publication vise le mauvais registre.                                  | Instructions et contexte     | Vérifiez les règles de publication et le registre retenu dans la requête envoyée au modèle. |
| Une exécution limitée à la compilation propose de publier.                | Autorisation des outils      | Vérifiez le refus et confirmez que le registre n’a reçu aucune demande de publication.      |
| Le worker s’arrête après l’acceptation de la publication par le registre. | Point de contrôle et reprise | Consultez la version et l’empreinte de l’artefact dans le registre avant de réessayer.      |

## Ménager l’attention au moment de la décision

L’ingénierie de contexte détermine ce qui parvient au modèle. Deux coûts entrent en jeu : la place qu’occupe l’entrée dans la fenêtre de contexte et la quantité de contenu sans rapport que le modèle doit trier pour prendre sa décision. Même en cache, un catalogue occupe de la place. Même concis, le résumé d’un build en échec peut passer sous silence la ligne qui révèle que l’architecture cible n’est pas la bonne.

Gardez le nom de l’artefact, sa version, son empreinte et le contrôle qui échoue à portée de la décision en cours. Laissez le journal de build complet accessible pour une lecture ciblée. Si votre bibliothèque de procédures est volumineuse, distinguez les compétences disponibles pour l’exécution de celles présentées dans les instructions initiales.

Une compétence de publication peut déclarer un déclencheur de commande dans `SKILL.md`. Par exemple, cette règle correspond à la commande fictive `site-cli publish` :

```yaml
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
```

Quand le modèle propose cette commande sans avoir lu la compétence, Harness suspend l’appel avant de le transmettre. Le modèle peut alors lire la procédure, vérifier la cible et modifier ses arguments. [L’injection de compétences à la demande](/blog/fr/just-in-time-skill-injection/) allège le prompt initial et reporte le travail au premier déclenchement. Un déclencheur trop large, qui charge une douzaine de procédures, recrée le problème d’attention au moment de l’appel d’outil.

Un autre problème se pose quand l’auteur d’un patch le relit lui-même. Compacter son historique conserve les hypothèses qui sous-tendent le patch. Un relecteur peut partir du contrat, du diff et des résultats de tests. [Répartir l’attention dans un même dépôt](/blog/fr/partitioning-attention-in-one-repository/) explique comment nous utilisons des conversations indépendantes dans [Harness UI](/docs/a13n-harness-ui/) pour séparer ces tâches.

## Limiter les droits de l’outil à ce dont il a besoin

Une procédure de publication peut demander au modèle de vérifier l’URL d’un registre. L’outil décide quels arguments sont valides. L’hôte décide si l’appel nécessite une approbation. L’[environnement d’exécution](/docs/environments/) détermine à quels fichiers et à quelles destinations réseau la commande a réellement accès.

Supposons que le build exécute les scripts d’une pull request. Relire attentivement l’appel de publication ne protège guère si ces scripts ont déjà le jeton de publication. Exécutez le build sans ce jeton. Transmettez l’artefact validé et son empreinte à une étape de publication distincte. Sur les déploiements Linux compatibles, le [contrôle du trafic sortant d’Envd](/docs/a13n-envd/egress/) peut injecter un secret dans une requête HTTPS approuvée, en dehors du processus de la commande.

Reste à savoir ce que le point d’accès autorisé accepte. Une règle réseau peut permettre d’accéder à un registre qui héberge de nombreux paquets. Limitez les droits du jeton à l’opération prévue et vérifiez l’identité du paquet avant l’envoi.

## Retrouver l’effet de l’appel au-delà de la conversation

L’outil de publication envoie un paquet. Le registre l’accepte. Le worker s’arrête avant que le résultat de l’appel soit enregistré dans un checkpoint durable. Le worker de remplacement voit le même appel sans réponse que si la requête n’avait jamais quitté la machine.

> L’absence de résultat indique ce que sait l’agent. Elle ne dit rien de ce que le registre a enregistré.

Harness s’appuie sur la déclaration `recovery_retryable()` de l’outil et sur la politique de reprise pour déterminer quels appels restés sans réponse peuvent être relancés avec les autorisations en vigueur. Quand une publication est interrompue, interrogez le registre par nom de paquet et par version. Si l’empreinte correspond, enregistrez la réussite. Si elle diffère, arrêtez-vous et résolvez le conflit. Si le registre ne peut pas trancher, laissez le résultat indéterminé.

C’est l’hôte qui gère les [checkpoints durables](/docs/a13n-harness/state-and-resume/). Une application à processus unique peut enregistrer l’état après un tour. Un hôte à plusieurs workers doit en plus empêcher un worker dont l’autorisation a expiré d’écraser les progrès plus récents, et enregistrer les approbations en attente avec l’état auquel elles se rapportent. [Du harness à l’application d’agent](/blog/fr/from-harness-to-agent-app/) suit cette frontière jusque dans [Service](/docs/a13n-service/).

## Évaluer la boucle entière

Un harness d’évaluation donne à l’agent un état initial, un budget et un moyen indépendant de noter le résultat. Pour cette tâche de publication, provoquez la défaillance après l’enregistrement dans le registre, mais avant la réponse de l’outil. Après la reprise, vérifiez le registre et le journal des requêtes. Même si la réponse finale est correcte, une deuxième tentative d’envoi doit faire échouer le test.

Ne changez qu’une condition à la fois. Comparez le chargement initial des compétences et leur injection sur déclenchement avec les mêmes tâches et le même modèle. Relevez les réussites, les tokens d’entrée, le délai avant la première action utile et les appels suspendus pour approbation. Incluez des tâches qui ne publient jamais : elles paient le coût initial du catalogue sans en tirer parti.

Deux évaluations publiées montrent pourquoi il faut préciser le périmètre de mesure à côté du score :

- [Terminal-Bench 4.0](/blog/fr/terminal-bench-4-benchmark/) a enregistré 36 réussites sur 62 tâches avec GPT-6.1 Sol. Le coût d’inférence a été estimé sur les 61 tâches aux données d’utilisation officielles complètes, en reprenant les taux de succès du cache de Codex pour chaque tâche.
- [FrontierHarness Eval](/blog/fr/frontierharness-eval-kimi-k3/) a enregistré 21 réussites sur 30 tâches sélectionnées avec Kimi K3. Trois essais locaux de DeepSWE ont dépassé 3 600 secondes, un seuil visible dans les données de référence. Le choix des phases incluses dans le chronométrage influe sur la comparaison.

Pour l’agent de publication, le test de régression le plus utile tient peut-être à un seul envoi interrompu. Il oblige à préciser d’où viennent les autorisations, ce qui survit à une panne et quelle observation suffit à déclarer la réussite.

[L’espace de travail pour agents de développement (en anglais)](/use-cases/coding-agent-workbench/) applique les mêmes vérifications au travail sur un dépôt.
