---
title: Agents et conversations
description: Découvrez comment les agents, les fils de conversation, les exécutions, les approbations humaines et l’état persistant s’articulent dans Service, Harness et Harness UI.
---

Service, Harness UI et les applications qui intègrent Harness partagent les mêmes concepts d’exécution. Harness étant leur moteur commun, le déroulement d’une conversation reste le même d’un produit à l’autre.

| Concept             | Rôle                                                                                                                 |
| ------------------- | -------------------------------------------------------------------------------------------------------------------- |
| **Agent**           | Réunit un modèle, des instructions, des outils et des capacités qui définissent la façon dont le travail s’effectue. |
| **Fil (thread)**    | Conserve l’historique ordonné des messages d’une conversation et l’état portable des fonctionnalités utilisées.      |
| **Exécution (run)** | Traite une nouvelle entrée ou reprend après une décision humaine, puis fait avancer le fil.                          |
| **Environnement**   | Fournit le système de fichiers, le shell, les processus ou le bureau sur lesquels opèrent les outils.                |
| **Mémoire**         | Conserve les connaissances, préférences et notes partagées d’un fil ou d’une session à l’autre.                      |

## Choisir un agent

Toute conversation commence par la sélection ou la création d’une définition d’agent :

- **Service :** sélectionnez un agent de l’espace de travail dans Console ou transmettez son `agent_id` à l’API. Chaque modification de configuration crée une révision immuable, ce qui préserve la reproductibilité des exécutions actives. Voir [Le déroulement des conversations dans Service](../a13n-service/core-concepts.md#choose-an-agent).
- **Harness UI :** sélectionnez un Agent dans la [configuration de votre instance](../a13n-harness-ui/configuration.md) avec `/agent` dans le terminal ou avec le sélecteur d’Agent dans WebUI.
- **Harness (SDK Python) :** construisez un `AgentSpec` (ou une `AgentDefinition`) et créez un `ExecutableAgent` réutilisable avec `HarnessBuilder` dans votre processus Python. Voir [Agents et exécutions](../a13n-harness/agents-and-runs.md).

## Démarrer une conversation

Quand vous envoyez un message, l’hôte démarre une exécution dans un fil nouveau ou existant :

- **Service :** envoyez un message depuis [Console](../a13n-service/core-concepts.md#start-a-conversation) ou via le [SDK et l’API HTTP de Service](../a13n-service/connect-application.md). Vous pouvez recevoir les événements en direct ou interroger l’état de l’exécution à intervalles réguliers.
- **Harness UI :** utilisez le [TUI](../a13n-harness-ui/everyday-use.md) ou [WebUI](../a13n-harness-ui/webui.md). Les deux interfaces partagent le même stockage local des conversations : commencez dans le terminal et examinez ensuite les fichiers ou les diffs dans le navigateur.
- **Harness (SDK Python) :** appelez `await executable.run(...)` pour obtenir le résultat final, ou utilisez `async with executable.stream(...)` pour recevoir les événements au fil de la génération de texte et des appels d’outils.

## Répondre à une question ou approuver un appel d’outil

Un agent peut mettre une exécution en pause pour vous demander une précision, solliciter votre accord avant d’utiliser un outil sensible ou attendre le résultat d’un outil externe exécuté par le client :

- **Service :** Console affiche des cartes interactives pour les [questions et approbations en attente](../a13n-service/core-concepts.md#answer-a-question-or-approve-a-tool-call). Les clients API lisent les demandes `pending` de l’exécution et envoient le lot complet de réponses à `/resume`.
- **Harness UI :** les cartes de décision s’ouvrent directement dans la zone de saisie du TUI ou dans le fil de WebUI. Vous pouvez autoriser un seul appel, le refuser en expliquant pourquoi ou modifier les arguments de l’outil avant de poursuivre.
- **Harness (SDK Python) :** configurez le [gestionnaire d’interactions](../a13n-harness/human-in-the-loop.md) et la [politique d’approbation des outils gérés](../a13n-harness/managed-tools.md). Vous pouvez aussi enregistrer le `HarnessState` suspendu et reprendre plus tard avec `DeferredToolResume`.

## Reprendre plus tard

L’état de la conversation est indépendant des ressources de calcul actives. Vous pouvez donc reprendre un fil après un redémarrage :

- **Service :** enregistre l’[historique du fil](../a13n-service/core-concepts.md#continue-later) dans PostgreSQL et les points de contrôle d’exécution dans le stockage objet. Les fils peuvent être associés à des [Memory Spaces](../a13n-service/memory.md) partagés.
- **Harness UI :** enregistre automatiquement les conversations et les points de contrôle dans sa base SQLite locale. Utilisez `/resume` dans le TUI ou sélectionnez un fil enregistré dans WebUI.
- **Harness (SDK Python) :** chaque exécution renvoie un `HarnessState` sérialisable. Fournissez-le à la prochaine exécution en mémoire via `previous_state`, ou sérialisez-le en JSON dans votre base de données pour [reprendre après le redémarrage du processus](../a13n-harness/state-and-resume.md).

## Examiner le déroulement d’une exécution

Pour déboguer un appel d’outil, examiner la consommation de tokens ou comprendre la reprise après une panne :

- **Service :** regroupe les fils liés (y compris les délégations aux sous-agents) dans une **session** et suit chaque **exécution** ainsi que chaque **tentative** d’un worker. Ouvrez la vue de débogage dans Console ou consultez [Le déroulement des conversations dans Service](../a13n-service/core-concepts.md#understand-execution-when-you-need-it).
- **Harness UI :** utilisez `Ctrl+O` dans le TUI pour afficher les arguments complets des outils et les diffs. Consultez les coûts et le travail délégué avec `/usage` et `/subagents`, ou examinez les traces structurées.
- **Harness (SDK Python) :** ajoutez les [hooks d’observation et OpenTelemetry](../a13n-harness/observation.md), ou convertissez les flux en événements AG-UI prêts à afficher avec [Stream Protocol](../a13n-stream-protocol/index.md).

Pour en savoir plus sur les machines à états internes, le stockage, la protection par bail et la reprise à plusieurs niveaux, consultez [l’architecture de la plateforme](architecture.md).
