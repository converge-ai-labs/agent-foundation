---
title: Catalogue des paquets
description: Retrouvez les noms des distributions PyPI, les chemins d’import Python, les démons natifs, les SDK multilingues, les exemples exécutables et les groupes de publication.
---

Ce catalogue répertorie les paquets installables, leurs répertoires dans le dépôt et les exemples exécutables de l’écosystème Agent Foundation. Pour déterminer quel produit convient à votre architecture, commencez par [choisir votre parcours](choose-your-path.md).

## Paquets Python

Installez les distributions avec leur nom PyPI, qui utilise des tirets (par exemple `a13n-harness`), puis importez leurs modules avec des tirets bas (par exemple `a13n_harness`).

| Distribution           | Chemin dans le dépôt            | Rôle et documentation                                                                                                                                                                              |
| ---------------------- | ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `a13n-harness`         | `packages/a13n-harness`         | [SDK d’agents à intégrer dans Python](../a13n-harness/index.md) : composition d’agents, outils, capacités, persistance de l’état et fournisseurs d’environnements                                  |
| `a13n-stream-protocol` | `packages/a13n-stream-protocol` | [Conversion de flux AG-UI](../a13n-stream-protocol/index.md) : transforme les observations de Harness en événements typés, avec rejeu depuis un point de contrôle                                  |
| `a13n-harness-ui`      | `packages/a13n-harness-ui`      | [Atelier interactif pour le terminal et le navigateur](../a13n-harness-ui/index.md), aussi disponible comme [application Python intégrable](../a13n-harness-ui/embedding.md)                       |
| `a13n-envd-client`     | `packages/a13n-envd-client`     | [Client Python EIP](../a13n-envd/python-client.md) pour communiquer avec les sessions Envd via HTTP, WebSocket ou stdio                                                                            |
| `a13n-service`         | `packages/a13n-service`         | [Plateforme d’agents auto-hébergée et multilocataire](../a13n-service/index.md) avec Console, contrôle d’accès par rôle (RBAC), Memory Spaces, planifications et workers avec reprise sur incident |
| `a13n-logging`         | `packages/a13n-logging`         | [Configuration de la journalisation structurée](../a13n-logging/index.md) pour les bibliothèques et les exécutables                                                                                |

La couche d’exécution portable des [environnements](../environments/index.md) est fournie par `a13n-harness`. Elle fonctionne aussi bien dans un hôte d’agents que dans un script Python autonome.

## Démon natif (Envd)

**Envd** (`crates/a13n-envd`) est un démon d’exécution en Rust. Via le protocole EIP, il donne accès aux fichiers, aux commandes shell, aux processus en arrière-plan, aux flux de sortie conservés, au contrôle du bureau (Computer Use) et à la télémétrie de la machine.

- Sur un hôte autonome ou distant, [installez le démon](../a13n-envd/installation.md), [configurez l’isolation et les règles de trafic sortant](../a13n-envd/configuration.md), puis connectez-vous avec le [client Python](../a13n-envd/python-client.md).
- Avec Harness et Harness UI, sélectionnez le fournisseur `local_envd` pour utiliser l’isolation offerte par le système d’exploitation de l’hôte. Harness UI peut télécharger automatiquement le binaire `a13n-envd` de la version correspondante.

## SDK Service et CLI distante

Connectez votre application à un déploiement Service avec les bibliothèques clientes officielles en Python, TypeScript, Go ou Rust. Pour administrer les espaces de travail depuis le terminal, utilisez `a13n-service-cli`, publié depuis le dépôt du SDK Rust.

- Consultez [SDK et CLI](../a13n-service/sdks.md) pour l’installation et les exemples de démarrage dans chaque langage.
- Consultez la [référence de l’API HTTP de Service](../a13n-service/api-reference/index.md) pour les schémas complets des endpoints.

## Applications frontend

| Chemin dans le dépôt            | Rôle                                                                                                                               |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `frontend/apps/a13n-console`    | Interface web de Service (**Console**) pour administrer les espaces de travail, utiliser Agent Composer et déboguer les exécutions |
| `frontend/apps/a13n-harness-ui` | Interface web de Harness UI (**WebUI**) pour les conversations, les arborescences de fichiers, les diffs Git et le mode vocal Live |
| `frontend/packages/a13n-ui`     | Bibliothèque partagée de composants React, tokens de design et ressources graphiques de la marque                                  |
| `frontend/apps/a13n-docs`       | Site de documentation Fumadocs publié depuis `docs/` et `proto/a13n-service/openapi.json`                                          |
| `frontend/apps/a13n-site`       | Site vitrine et blog technique                                                                                                     |

Les ressources web de Console et de WebUI sont précompilées et incluses dans les wheels et les distributions source de `a13n-service` et `a13n-harness-ui`. Ces applications s’exécutent donc sans Node.js. Pour travailler sur le code du frontend, suivez [`frontend/README.md`](https://github.com/converge-ai-labs/agent-foundation/blob/main/frontend/README.md).

## Exemples de projets exécutables

Explorez des applications complètes et autonomes dans [`examples/`](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/README.md) :

| Projet                                                                                                                                  | Ce qu’il montre                                                                                               |
| --------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| [Application avec agent](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/agent-app/README.md)                   | Diffusion en flux sur plusieurs tours hors ligne, persistance de l’état en JSON et reprise après redémarrage  |
| [Fournisseurs d’environnements](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/environment-provider/README.md) | Cycles de vie des cibles Direct Local, Local Envd et Docker, accès aux fichiers et exécution de commandes     |
| [Capacités et plugins](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/plugins/README.md)                       | Capacités personnalisées, plugins Harness, plugins de fournisseurs d’environnements et extensions d’exécution |
| [Plugin de fournisseur installable](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/provider-plugin/README.md)  | Mise en paquet d’un fournisseur d’environnements personnalisé et découverte via les points d’entrée Python    |
| [Application MCP](https://github.com/converge-ai-labs/agent-foundation/blob/main/examples/mcp-apps/README.md)                           | Construction d’un serveur MCP sur stdio qui affiche un composant interactif dans le navigateur                |

Pour d’autres scripts d’environnements cloud ou conteneurisés, voir les [exemples d’environnements exécutables](../environments/examples.md).

## Groupes de publication et compatibilité des versions

Les composants sont publiés par groupes coordonnés :

| Groupe de publication                     | Règle de versionnage                                                                                                                                                          |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Harness et Stream Protocol**            | Sont publiés ensemble à la même version. `a13n-stream-protocol` dépend de cette version exacte de `a13n-harness`.                                                             |
| **Envd et `a13n-envd-client`**            | Sont publiés ensemble à la même version pour les binaires Rust, les images de conteneurs et le client Python.                                                                 |
| **Service, Harness UI et journalisation** | Sont publiés indépendamment, à leur propre rythme. Les métadonnées des paquets fixent les versions validées du groupe Harness et les bornes de compatibilité des dépendances. |

Pour contribuer au code ou comprendre la répartition des responsabilités dans le dépôt, consultez le [guide de contribution](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md) et la [spécification du modèle de dépôt](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
