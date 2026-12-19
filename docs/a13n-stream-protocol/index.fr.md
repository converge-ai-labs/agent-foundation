---
title: Stream Protocol
sidebarTitle: Vue d’ensemble
description: Convertissez les observations d’exécution de Harness en événements AG-UI typés pour alimenter vos interfaces en temps réel.
---

**Stream Protocol** convertit les observations internes d’exécution de Harness en événements normalisés et typés selon le protocole AG-UI. Il relie le moteur d’exécution des agents côté serveur à vos interfaces : vous pouvez afficher le texte jeton par jeton, les fragments de raisonnement et la chronologie des appels d’outils, puis exploiter les données structurées de fin d’exécution.

## Commencer l’intégration

Si vous développez une interface de chat, un tableau de bord en temps réel ou un client de bureau sur mesure, suivez ce parcours d’intégration :

1. [Démarrage rapide avec Stream Protocol](getting-started.md) : attachez un `HarnessAguiObserver` à une exécution Harness et lisez les événements AG-UI produits.
2. [Référence des événements](events.md) : explorez les types d’événements du flux (fragments de texte et de raisonnement, appels d’outils, changements d’état).
3. [Relecture et résilience](replay.md) : rejouez les événements à partir de points de contrôle pour remettre les clients web à jour après leur reconnexion.
4. [Référence de l’API](api-reference.md) : consultez les modèles d’événements Pydantic, les signatures des fonctions de sérialisation et les contraintes du schéma.

| Étape                        | Ce que vous allez mettre en place | Vérification                                                                     |
| :--------------------------- | :-------------------------------- | :------------------------------------------------------------------------------- |
| **Flux de base**             | Flux d’un agent sur un seul tour  | Vérifiez la réception de `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` et `RUN_FINISHED` |
| **Chronologie des outils**   | Flux d’appels de fonctions        | Observez `TOOL_CALL_START`, les fragments d’arguments et `TOOL_CALL_END`         |
| **Reconstitution de l’état** | Reconnexion du client             | Reprenez le flux à partir d’un numéro de séquence de votre choix                 |

## Installer

Stream Protocol est publié sous le nom `a13n-stream-protocol` en même temps que Harness :

```bash
uv add a13n-stream-protocol
```

Stream Protocol exige exactement la même version publiée de `a13n-harness` pour garantir la compatibilité des schémas binaires.

## Un observateur par exécution

Créez un nouvel observateur Stream Protocol pour chaque exécution logique. L’observateur suit le cycle de vie de l’exécution, convertit les événements internes de manière déterministe dans un ordre de séquence croissant et s’arrête quand l’exécution atteint un état final.

## Répartition des responsabilités

Stream Protocol distingue l’exécution de la sérialisation :

| Couche                          | Responsabilité                                                                                                    |
| :------------------------------ | :---------------------------------------------------------------------------------------------------------------- |
| **Moteur Harness**              | Exécute la logique de l’agent, coordonne les modèles et gère les appels d’outils                                  |
| **Observateur Stream Protocol** | Capte les observations internes et les convertit en événements AG-UI standard                                     |
| **Transport de l’hôte**         | Sérialise les événements pour les transmettre via Server-Sent Events (SSE), WebSockets ou gRPC                    |
| **Client frontal**              | Analyse les trames reçues et affiche le texte avec sa mise en forme, les blocs de raisonnement et les différences |

## Étapes suivantes

- Suivez le [démarrage rapide](getting-started.md) pour mettre en place votre premier observateur de flux.
- Consultez les [schémas d’événements](events.md) pour créer des composants web qui affichent la progression des outils.

## Passer à AG-UI 1.0

Si vous migrez depuis une version préliminaire du protocole, voici les principaux changements d’AG-UI 1.0 :

- **Flux de fragments unifiés :** le texte, les jetons de raisonnement interne et les arguments d’outils suivent le même modèle de transmission par fragments.
- **Numérotation strictement croissante :** chaque événement porte une valeur `seq` croissante, ce qui permet au client de réconcilier son état.
- **Traçabilité des exécutions :** les exécutions des sous-agents indiquent explicitement leur exécution parente, ce qui facilite la visualisation des fils imbriqués.

## Références

- [Spécification de l’API](api-reference.md)
- [Cycle de vie des séquences d’événements](events.md)
- [Protocole de reconnexion et de relecture](replay.md)
