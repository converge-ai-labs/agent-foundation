---
title: Fonctionnement des conversations dans Service
description: Découvrez comment les espaces de travail, les révisions d’agent immuables, les sessions, les fils et les tentatives des workers assurent l’exécution durable dans Service.
---

Suivez une conversation de bout en bout dans **Service** : donnez des notes de projet à un agent, lisez sa réponse, puis revenez lui poser une autre question. Vous devez avoir accès à un déploiement de Service depuis **Console** ou un SDK. Pour l’exécution intégrée en Python ou l’atelier interactif, consultez [Choisir votre parcours](../overview/choose-your-path.md).

## Choisir un agent

Sélectionnez l’**espace de travail** de votre équipe, puis choisissez un agent que vous êtes autorisé à exécuter. L’espace de travail regroupe les agents, les ressources et les conversations. Vos droits d’accès dépendent des rôles d’organisation et d’espace de travail qu’un administrateur vous attribue.

La configuration de l’**agent** indique au modèle comment travailler et quels outils utiliser. Pour un agent chargé du suivi d’un projet, les instructions pourraient être : « Résumez les notes fournies et proposez deux prochaines étapes. » Ajoutez les autres ressources selon les besoins de la tâche :

| Élément           | Rôle dans le travail de l’agent                                                                           |
| ----------------- | --------------------------------------------------------------------------------------------------------- |
| **Modèle**        | Interprète les demandes et produit des réponses ou des appels d’outils                                    |
| **Outil**         | Recherche une tâche, lit un fichier ou effectue une autre action configurée                               |
| **Connexion**     | Donne accès à des outils externes via MCP ou un compte applicatif                                         |
| **Environnement** | Fournit aux outils les fichiers et les moyens d’exécuter des commandes                                    |
| **Mémoire**       | Conserve les décisions du projet que l’agent peut consulter et mettre à jour d’une conversation à l’autre |

Un modèle et des instructions suffisent pour résumer les notes que vous fournissez. Pour récupérer l’état d’avancement depuis un outil de gestion de projet, configurez [un outil ou une connexion](tools.md) capable de lire ses données.

## Démarrer une conversation

1. Dans Console, ouvrez **Sessions → New session** et choisissez l’agent.
2. Envoyez : « Résumez ces notes et proposez deux prochaines étapes : brouillon prêt, relecture en attente, publication prévue vendredi. »
3. Lisez la réponse au fur et à mesure. L’activité des outils configurés s’affiche à côté de la réponse.
4. Poursuivez avec « Précisez la première étape. »

Une application peut suivre le même échange via un [SDK de Service](connect-application.md). Pendant l’exécution, vous pouvez envoyer des consignes ou l’arrêter. Les consignes compatibles sont intégrées à la prochaine requête au modèle ; les autres messages restent en file d’attente.

## Répondre à une question ou approuver un appel d’outil

Lorsque l’agent attend votre intervention, remplissez chaque carte de question ou d’approbation. Pour un appel d’outil, choisissez **Approve once** ou **Deny**, puis sélectionnez **Submit responses** après avoir traité tous les éléments en attente. Le travail reprend une fois le lot accepté. Les applications [collectent et soumettent le même lot complet](agents-and-runs.md#waits-approvals-and-questions).

## Reprendre plus tard

Retournez dans **Sessions**, choisissez **Continue thread** et posez une autre question. Service enregistre l’historique de la conversation et poursuit l’exécution si vous vous déconnectez. Une application adresse ses messages suivants à la référence du fil renvoyée par Service.

Choisissez le mode de stockage selon les informations à conserver :

| Information                 | Usage                                                                            |
| --------------------------- | -------------------------------------------------------------------------------- |
| Historique du fil           | Reprendre ce fil                                                                 |
| Mémoire                     | Enregistrer et retrouver des informations d’une conversation à l’autre           |
| Fichiers de l’environnement | Conserver les documents et autres fichiers de travail dont les outils ont besoin |

Associez une [mémoire](memory.md) au fil ou à la configuration par défaut de l’agent pour partager les décisions entre conversations. Choisissez le [stockage et le cycle de vie de l’environnement](environments.md) pour contrôler la durée de disponibilité des fichiers de travail.

## Comprendre le déroulement d’une exécution

Une conversation se déroule dans un **fil**, qui possède son propre historique et sa propre boîte de réception. Les fils liés sont regroupés dans une **session**. Service traite les données d’entrée dans une **exécution** avec le modèle et les outils de l’agent. Chaque lancement de cette exécution constitue une **tentative** ; la récupération démarre une nouvelle tentative.

```mermaid
flowchart TB
    Session["Session"] --> Main["Fil de conversation"]
    Session --> Child["Fil d’une tâche déléguée"]
    Main --> Runs["Exécutions : traitement des entrées"]
    Runs --> Attempts["Tentatives : lancement ou récupération d’une exécution"]

    class Session,Main,Child store
    class Runs,Attempts a13n
```

Sélectionnez **Inspect execution** pour ouvrir la vue **Debug** de Console. Vous pouvez y distinguer les consignes intégrées à une exécution active des lots de réponses qui ont déclenché l’exécution suivante.

Les modifications de configuration de l’agent produisent des **révisions** immuables, répertoriées dans **Versions**. Les nouveaux messages utilisent la révision par défaut sauf si vous en indiquez une autre. Les exécutions actives et celles qui reprennent après une approbation conservent leur révision d’origine.

Poursuivez avec le [guide d’utilisation de Console](use-platform.md) ou le [guide d’intégration applicative](connect-application.md). Consultez [Agents, fils et exécutions](agents-and-runs.md) pour sélectionner des révisions ou examiner le comportement d’une exécution.
