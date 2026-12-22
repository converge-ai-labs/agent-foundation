---
title: Harness
sidebarTitle: Vue d’ensemble
description: Harness est un harness d’agent Python open source conçu pour s’intégrer à vos applications. Exécutez des agents IA à typage sûr avec des outils composables, CodeAct, des sous-agents et un état durable.
---

**Harness** (`a13n-harness`) est le SDK Python pour agents au cœur d’Agent Foundation. Vous définissez les instructions, le modèle, les outils typés et les capacités. Harness exécute la boucle de raisonnement et d’appel d’outils dans votre processus Python, puis renvoie une sortie validée et un `HarnessState` sérialisable pour le tour suivant.

Suivez le [démarrage rapide](getting-started.md) pour exécuter un agent hors ligne, poursuivre un fil sur plusieurs tours, diffuser les événements au fil de l’eau et connecter un fournisseur de modèles.

## Boucle d’exécution

Suivez ces quatre guides dans l’ordre pour préparer votre première intégration pour la production :

| Étape                                                 | Ce que vous mettez en place                                                             | Résultat                                                                                       |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| 1. [Démarrage rapide](getting-started.md)             | Un `ExecutableAgent` avec un modèle déterministe hors ligne                             | Vous exécutez deux tours dans le même fil et diffusez les événements textuels en temps réel    |
| 2. [Outils et dépendances](tools-and-dependencies.md) | Une fonction Python typée servant d’outil, avec accès à l’`AgentContext` de l’exécution | L’agent appelle `double(4)` et utilise les métadonnées injectées dans la requête               |
| 3. [État et reprise](state-and-resume.md)             | Des points de contrôle JSON conservés après le redémarrage du processus                 | Vous rechargez `HarnessState` depuis le disque et reprenez le fil avec le même identifiant     |
| 4. [Tests](testing.md)                                | Des tests unitaires déterministes avec `FunctionModel` et `TestModel`                   | Vous vérifiez les appels d’outils, les sorties structurées et les politiques sans accès réseau |

```mermaid
flowchart TB
    Spec["Définir AgentSpec et les capacités"] --> Build["Construire un ExecutableAgent réutilisable"]
    Build --> Run["Appeler run() ou stream() avec RunBindings"]
    State["HarnessState précédent"] --> Run
    Run --> Result["Vérifier le statut et la sortie typée"]
    Result --> Save["Enregistrer le HarnessState renvoyé"]
    Save --> State

    class Spec,Build,Run a13n
    class State,Save store
    class Result success
```

Construisez l’`ExecutableAgent` une seule fois avec `HarnessBuilder`, puis appelez `await executable.run(...)` pour obtenir un résultat final ou `async with executable.stream(...)` pour recevoir les événements en temps réel. Passez `previous_state` pour poursuivre la conversation. Consultez [Agents et exécutions](agents-and-runs.md) pour le cycle d’exécution complet.

## Architecture : trois durées de vie

Harness distingue les définitions établies à la construction, les autorisations propres à chaque exécution et l’état portable de la conversation. Votre application garde ainsi la maîtrise de la gestion des tenants, des identifiants d’accès et du stockage :

| Durée de vie                             | Objets principaux                                | Contenu                                                                                                                                          |
| ---------------------------------------- | ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Construction (réutilisable)**          | `AgentSpec`, `AgentDefinition`, `HarnessBuilder` | Instructions, type de sortie ou schéma JSON, fonctions Python servant d’outils, capacités statiques, définitions de sous-agents et plugins       |
| **Exécution (renouvelée à chaque tour)** | `RunBindings`, arguments d’appel                 | Identité actuelle de l’appelant, résolveur de modèles actif, montages `Environment` autorisés, connexions MCP et règles d’approbation des appels |
| **Reprise (JSON portable)**              | `HarnessState`                                   | `thread_id` stable, historique des messages, état versionné des capacités et état portable de l’environnement                                    |

Votre application gère les identifiants d’accès, les politiques d’accès et le stockage en base de données. À chaque tour, chargez le `HarnessState` enregistré et associez-le à des `RunBindings` dont les autorisations viennent d’être établies.

## Ajouter des outils, du contexte et des capacités

Étendez votre agent une capacité à la fois :

| Objectif                                                                                     | Guide                                                                                                      |
| -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| Connecter OpenAI, Anthropic, Gemini, Bedrock, Vertex ou des passerelles personnalisées       | [Modèles](models.md) et [Authentification et clients HTTP](model-authentication.md)                        |
| Enregistrer des fonctions Python et injecter les services de votre application               | [Outils et dépendances](tools-and-dependencies.md)                                                         |
| Suspendre l’exécution pour poser une question ou faire approuver l’usage d’un outil sensible | [Intervention humaine](human-in-the-loop.md) et [Outils managés](managed-tools.md#select-tool-permissions) |
| Exécuter des outils dans l’interface de l’appelant ou sur un worker externe                  | [Outils côté client](client-tools.md)                                                                      |
| Valider des sorties Pydantic ou transmettre des entrées multimodales                         | [Entrées et sorties](inputs-and-outputs.md) et [Compréhension multimédia](multimedia-understanding.md)     |
| Donner à l’agent accès aux fichiers, au shell et au bureau dans un sandbox                   | [Environnements](environments.md)                                                                          |
| Connecter des serveurs MCP et des MCP Apps interactives                                      | [MCP](mcp.md)                                                                                              |
| Charger des procédures `SKILL.md` à la demande                                               | [Compétences](skills.md)                                                                                   |
| Gérer des centaines d’outils avec la découverte native ou par groupes                        | [ToolSearch](tool-search.md)                                                                               |
| Déléguer à des sous-agents ou orchestrer des outils en Python avec CodeAct                   | [Délégation et CodeAct](delegation-and-codeact.md)                                                         |
| Tenir des conversations vocales bidirectionnelles en temps réel                              | [Live](live.md)                                                                                            |
| Combiner des capacités intégrées ou personnalisées                                           | [Capacités](capabilities.md)                                                                               |

## Gérer les conversations longues et l’exploitation en production

| Objectif                                                                                     | Guide                                                                                |
| -------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| Enregistrer, restaurer ou ramifier l’état, ou reprendre des appels d’outils interrompus      | [État et reprise](state-and-resume.md)                                               |
| Compacter les longs historiques, filtrer le contexte et gérer les notes et tâches de travail | [Contexte](context.md)                                                               |
| Partager des fichiers ou des enregistrements de mémoire entre plusieurs fils                 | [Mémoire](memory.md)                                                                 |
| Concevoir une application hôte multi-tenant autour de Harness                                | [Hébergement](hosting.md) et [Plugins](plugins.md)                                   |
| Appliquer des budgets de tokens ou de requêtes et calculer les coûts                         | [Consommation et limites](usage-and-limits.md)                                       |
| Exporter des traces OpenTelemetry ou diffuser des événements AG-UI vers un navigateur        | [Observation](observation.md) et [Stream Protocol](../a13n-stream-protocol/index.md) |

[Harness UI](../a13n-harness-ui/index.md) est un atelier interactif prêt à l’emploi dans le terminal et le navigateur, construit sur Harness. [Service](../a13n-service/index.md) est une plateforme multi-tenant auto-hébergée avec Console, contrôle d’accès par rôles (RBAC) et workers d’arrière-plan.

## Projets d’exemple complets et exécutables

Découvrez les applications de référence, composées de plusieurs fichiers, dans le répertoire [`examples/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples) du dépôt :

| Exemple                                                                                                                       | Fonctionnalités illustrées                                                                           |
| ----------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| [Application d’agent](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)                      | Diffusion des événements hors ligne, persistance des points de contrôle et reprise après redémarrage |
| [Fournisseurs d’environnements](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) | Cycles d’exécution avec Direct Local, Local Envd et Docker                                           |
| [Plugins](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)                                    | Capacités personnalisées, plugins middleware de Harness et extensions d’environnement                |
| [Fournisseur installé](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/provider-plugin)               | Distribution et découverte d’un fournisseur d’environnements via les points d’entrée Python          |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/mcp-apps)                                   | Interface interactive pour un outil dans le navigateur, adossée à un serveur MCP sur stdio           |

## Versions et spécifications

Ces guides suivent la branche `main`. Le guide de démarrage rapide vous invite à installer le paquet Harness publié sur PyPI. Chaque exemple exécutable sous `examples/` utilise son propre fichier de verrouillage. `a13n-harness` et `a13n-stream-protocol` sont toujours publiés ensemble, avec le même numéro de version. Pour les contrats d’architecture détaillés, consultez [`spec/a13n-harness/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-harness).
