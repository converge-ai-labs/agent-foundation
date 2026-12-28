---
title: Choisir votre parcours
description: Comparez Service, Harness et Harness UI selon leur modèle d’exécution, la persistance de l’état et leurs publics pour choisir par où commencer.
---

Agent Foundation s’appuie sur un même moteur d’exécution, **Harness**, que vous pouvez utiliser de trois manières : comme SDK Python intégré à votre application, comme atelier interactif de développement (**Harness UI**) ou comme plateforme d’équipe auto-hébergée (**Service**).

Consultez les [cas d’usage d’a13n](https://a13n.dev/use-cases/) (en anglais) pour voir des workflows concrets et les résultats à vérifier.

Choisissez par où commencer en fonction de ce que vous souhaitez construire ou exécuter :

| Votre objectif                                                         | Prérequis                                                                                | Point de départ                                                           |
| ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- |
| **Déployer une plateforme d’agents pour votre équipe**                 | Docker Compose et une clé API de fournisseur de modèles                                  | [Démarrage rapide de Service](../a13n-service/get-started.md)             |
| **Utiliser les agents d’un déploiement d’équipe existant**             | URL de Console, compte et permission `run` dans l’espace de travail                      | [Utiliser Console](../a13n-service/use-platform.md)                       |
| **Appeler des agents managés depuis votre application**                | URL de Service, clé API de l’espace de travail et agent enregistré                       | [Connecter votre application](../a13n-service/connect-application.md)     |
| **Livrer un workflow d’agents auto-hébergé dans le cloud d’un client** | Accès à l’infrastructure du client et comptes approuvés chez les fournisseurs de modèles | [Ingénierie déployée chez le client](../a13n-service/forward-deployed.md) |
| **Intégrer l’exécution d’agents à votre application Python**           | Python 3.13 ou ultérieur et `uv` (le premier exemple utilise un modèle hors ligne)       | [Démarrage rapide de Harness](../a13n-harness/getting-started.md)         |
| **Travailler avec un agent dans votre dépôt**                          | Harness UI et un abonnement à un modèle ou une clé API                                   | [Configurer Harness UI](../a13n-harness-ui/setup.md)                      |

## Comparer les modèles d’exécution

Les trois produits exécutent leurs agents avec Harness. Ils se distinguent par la façon dont ils répartissent la gestion des identités, du stockage et du cycle de vie des processus :

```mermaid
flowchart TB
    Console["Console"] -->|"Configurer, tester, inspecter"| Service["Déploiement Service"]
    Client["Votre application"] -->|"SDK ou API HTTP"| Service
    Process["Votre processus Python"]
    Workbench["Harness UI : terminal ou navigateur"]
    Service -->|"Workers managés"| Harness["Harness exécute les agents"]
    Process -->|"SDK dans le processus"| Harness
    Workbench -->|"Atelier local"| Harness

    class Console,Client,Process,Workbench app
    class Service,Harness a13n
```

| Critère                               | Service                                                                                                                                 | Harness                                                                                                   | Harness UI                                                                       |
| ------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------- |
| **Public principal**                  | Ingénieurs plateforme, administrateurs d’équipe et équipes applicatives                                                                 | Développeurs Python qui construisent leur propre backend d’agents                                         | Développeurs indépendants, adeptes du DIY et petites équipes de confiance        |
| **Lieu d’exécution**                  | Des workers dédiés acquièrent des baux sur les exécutions dans PostgreSQL                                                               | Directement dans le processus de votre application Python                                                 | Votre machine locale ou un environnement connecté                                |
| **Gestion de l’état et des accès**    | Service gère les organisations, les espaces de travail, le contrôle d’accès par rôle (RBAC), les identifiants et les points de contrôle | Votre application prend en charge l’authentification, l’autorisation et la persistance en base de données | L’instance de confiance partage une base SQLite locale et une configuration YAML |
| **En cas de déconnexion d’un client** | Les workers poursuivent en arrière-plan les exécutions déjà acceptées                                                                   | Votre application contrôle l’annulation et l’exécution en arrière-plan                                    | Le serveur WebUI poursuit les exécutions actives après la fermeture de l’onglet  |
| **Interface navigateur**              | **Console** (gestion et débogage des espaces de travail dans un déploiement multilocataire)                                             | Votre propre interface, avec AG-UI si vous utilisez [Stream Protocol](../a13n-stream-protocol/index.md)   | **WebUI** (conversations, fichiers, modifications Git et terminaux partagés)     |

Pour appeler un déploiement Service depuis votre produit, installez un **[SDK Service](../a13n-service/sdks.md)** (Python, TypeScript, Go ou Rust). Pour exécuter des agents directement dans votre processus Python, installez **`a13n-harness`**.

## Utiliser les composants indépendamment

Vous pouvez intégrer les composants de base d’Agent Foundation séparément, dans un système Python ou Rust :

| Besoin                                                                                                                                            | Composant et guide                                  |
| ------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| Lire des fichiers, lancer des commandes shell et gérer des processus dans des répertoires locaux, Docker ou des sandboxes cloud                   | [Environnements](../environments/index.md)          |
| Isoler l’exécution au niveau du système, appliquer des règles de trafic sortant par domaine, accéder au bureau et collecter la télémétrie via EIP | [Envd](../a13n-envd/index.md)                       |
| Convertir les événements de Harness en flux AG-UI typés avec rejeu depuis un point de contrôle                                                    | [Stream Protocol](../a13n-stream-protocol/index.md) |
| Configurer des journaux JSON structurés et une sortie console pour les bibliothèques et les exécutables                                           | [Journalisation](../a13n-logging/index.md)          |
| Retrouver les noms des distributions PyPI, les chemins d’import Python et les exemples exécutables                                                | [Catalogue des paquets](packages.md)                |
