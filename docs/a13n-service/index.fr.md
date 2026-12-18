---
title: Service
sidebarTitle: Vue d’ensemble
description: Plateforme d’agents IA auto-hébergée et multilocataire avec orchestration de workers distribués, contrôle d’accès par rôle et exécution durable.
---

**Service** est une plateforme d’agents auto-hébergée destinée aux ingénieurs plateforme et aux équipes d’infrastructure. Elle gère les identités, isole les espaces de travail et fournit l’exécution durable, la mémoire à long terme et la planification en arrière-plan sur une infrastructure distribuée.

Dans **Console**, son interface web, les équipes configurent et testent leurs agents. Les applications et les microservices accèdent à ces mêmes agents via les SDK officiels ou les API HTTP et SSE. Le plan de contrôle est séparé des workers qui réalisent le calcul : les tâches acceptées se poursuivent en arrière-plan même si les utilisateurs se déconnectent.

## Par où commencer

Choisissez le guide qui correspond à votre situation :

| Objectif                             | Parcours recommandé                                    | Résultat                                                                                                                         |
| ------------------------------------ | ------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| **Essai local ou preuve de concept** | [Déployer Service avec Docker Compose](get-started.md) | Lancez Console, PostgreSQL et Redis, puis obtenez la première réponse d’un agent.                                                |
| **Prise en main par l’équipe**       | [Utiliser Console](use-platform.md)                    | Accédez à un espace de travail existant, explorez les agents déjà configurés et démarrez des conversations collaboratives.       |
| **Intégration applicative**          | [Connecter votre application](connect-application.md)  | Authentifiez-vous par clé API, lancez des exécutions en arrière-plan et recevez les événements en flux.                          |
| **Mise en production**               | [Déployer avec Helm sur Kubernetes](operations.md)     | Faites évoluer séparément le plan de contrôle et les workers, avec des services externes de stockage S3 et de PostgreSQL managé. |

## Créer un agent adapté à votre travail

Commencez par choisir les instructions et les modèles de l’agent, puis associez-lui les ressources nécessaires aux workflows de votre organisation :

| Fonctionnalité                | Usage                                                                                                                 | Guide                               |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------- | ----------------------------------- |
| **Création visuelle**         | Décrire vos workflows en langage naturel et créer des agents avec l’aide de l’IA.                                     | [Agent Composer](agent-composer.md) |
| **Connexions aux modèles**    | Configurer des endpoints OpenAI, Anthropic, Gemini, vLLM ou Ollama auto-hébergés.                                     | [Modèles](models.md)                |
| **Intégrations d’entreprise** | Connecter des serveurs distants du Model Context Protocol (MCP) et des outils métier.                                 | [Outils et connexions](tools.md)    |
| **Procédures standard**       | Associer des fichiers de procédure versionnés et des consignes métier.                                                | [Compétences](skills.md)            |
| **Exécution en sandbox**      | Donner accès à des environnements conteneurisés et isolés pour exécuter des commandes shell et automatiser le bureau. | [Environnements](environments.md)   |
| **Mémoire d’équipe**          | Conserver les décisions, les préférences et la documentation du projet d’une session à l’autre.                       | [Mémoire](memory.md)                |

Chaque modification de configuration crée une **révision** immuable et auditable, ce qui facilite le retour à une version antérieure et le déploiement en production.

## Travailler dans les conversations

Les conversations s’organisent en plusieurs niveaux, chacun avec son propre rôle :

```mermaid
flowchart TB
    Session["Session : contexte du projet"] --> Main["Fil principal : conversation utilisateur"]
    Session --> Task["Fil délégué : tâche d’un sous-agent"]
    Main --> Runs["Exécutions : traitement des entrées"]
    Runs --> Attempts["Tentatives : baux d’exécution des workers"]

    class Session,Main,Task store
    class Runs,Attempts a13n
```

- **Sessions :** regroupent des fils collaboratifs liés à un même contexte de projet.
- **Fils :** conservent l’historique complet de la conversation, les pièces jointes et les journaux d’audit des outils.
- **Exécutions :** correspondent à des demandes distinctes de traitement de nouvelles entrées ou de reprise de tâches en pause.
- **Tentatives :** chacune est une exécution qui fait l’objet d’un bail attribué à un worker. Pour les exécutions récupérables, le planificateur peut reprendre au dernier point de contrôle durable. Si un appel temps réel se déconnecte, attendez que le fil soit inactif avant de relancer un appel.

Quand l’agent attend une confirmation, Console présente les demandes en cours sous forme de cartes interactives. L’API les renvoie dans sa réponse indiquant la suspension. Complétez et soumettez l’ensemble des réponses pour reprendre l’exécution.

## Connecter votre application

Intégrez vos systèmes externes via l’API HTTP de Service et les SDK clients officiels :

- **SDK :** utilisez les bibliothèques officielles pour Python, TypeScript/Node.js, Go ou Rust. Voir [SDK et CLI](sdks.md).
- **Endpoints de streaming :** abonnez-vous à `/api/v1/sessions/{id}/stream` pour recevoir en direct les événements typés AG-UI et SSE.
- **Voix en temps réel :** utilisez [l’API Realtime (alpha)](realtime.md) pour échanger de l’audio et du texte dans les deux sens avec des modèles à voix native.
- **Webhooks :** enregistrez des endpoints HTTPS pour recevoir des [webhooks](webhooks.md) à la fin ou à l’échec d’une exécution, ou au déclenchement d’une planification.
- **MCP de la plateforme :** connectez vos IDE et outils clients directement à l’endpoint MCP de Service pour découvrir et gérer les ressources de l’espace de travail.

## Exploiter un déploiement partagé

Service fournit les outils nécessaires à l’exploitation en production :

- **Identité et RBAC :** contrôlez les accès avec des [rôles d’organisation et d’espace de travail](identity.md) détaillés.
- **Configuration :** raccordez des clusters PostgreSQL externes, des caches Redis, un stockage objet compatible S3 et des proxys de trafic sortant via la [configuration](configuration.md).
- **Haute disponibilité et exploitation :** dimensionnez séparément les nœuds de contrôle sans état et les pools de workers, et configurez les sauvegardes automatiques. Pour connaître les mises à niveau prises en charge, suivez les instructions propres à chaque version dans le [guide d’exploitation](operations.md).
- **Supervision et télémétrie :** suivez la consommation de tokens, la latence des requêtes et les traces distribuées avec des collecteurs OpenTelemetry. Voir [Supervision](monitoring.md).
- **Référence API :** consultez les endpoints, les schémas et les codes d’erreur dans la [référence de l’API](api-reference/index.md).

Les ressources web de Console sont précompilées et livrées dans l’image de distribution Python (`ghcr.io/converge-ai-labs/a13n-service`). Node.js n’est donc pas nécessaire en production.
