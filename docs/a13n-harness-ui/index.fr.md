---
title: Harness UI
sidebarTitle: Vue d’ensemble
description: Travaillez sur vos dépôts dans le terminal ou le navigateur, orchestrez plusieurs agents et personnalisez leurs capacités avec Harness UI.
---

**Harness UI** est un atelier interactif conçu pour les développeurs qui travaillent en solo ou montent leurs propres workflows. Utilisez l’interface terminal (TUI) pour examiner des dépôts Git et lancer des commandes aux côtés d’un agent. Dans l’interface web (WebUI), vous disposez aussi d’un explorateur de fichiers, d’une visionneuse de diffs Git et d’un mode vocal en temps réel. Les deux interfaces reposent sur le moteur d’exécution de Harness.

## Installer et démarrer

Deux étapes suffisent pour commencer dans votre dépôt :

1. [Installez Harness UI](installation.md) : le même paquet contient l’application en ligne de commande et le serveur web.
2. [Configurez votre premier Agent](setup.md) : connectez un modèle par clé API ou abonnement, accordez les permissions d’exécution et lancez votre première conversation.

Vous pouvez démarrer sans préparer de fichiers de configuration ni de base de données. Dès que votre premier message a reçu une réponse, poursuivez dans le terminal ou le navigateur.

## Choisir votre façon de travailler

Utilisez Harness UI depuis l’interface qui vous convient :

- **Terminal (TUI) :** lancez `a13n-harness-ui` dans n’importe quel répertoire de projet. Le TUI reste dans votre shell et propose des raccourcis clavier, des cartes de décision interactives et la possibilité de réorienter un Agent pendant l’exécution. [Prendre en main le TUI](everyday-use.md).
- **Navigateur (WebUI) :** lancez `a13n-harness-ui webui` et ouvrez le lien affiché. Retrouvez le rendu Markdown, l’explorateur de fichiers repliable, les diffs avec coloration syntaxique et les panneaux de terminal intégrés. [Découvrir WebUI](webui.md).
- **Mode vocal Live :** parlez directement à un Agent dans WebUI. Le flux audio WebRTC à faible latence vous permet de guider l’Agent à la voix tout en examinant les changements de code. [Utiliser le mode vocal Live](live-mode.md).
- **Éditeurs et clients ACP :** connectez Zed, JetBrains AI Assistant ou vos propres scripts sur stdio avec `a13n-harness-ui acp`. [Connecter un client ACP](agent-client-protocol.md).

## Configurer l’atelier

Trois ressources déclaratives structurent la configuration de Harness UI :

| Ressource   | Rôle dans l’atelier                                                                                 | Où la configurer                                       |
| ----------- | --------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| **Model**   | Identifiants du fournisseur, identifiants de modèle chez ce fournisseur et paramètres de génération | Répertoire `models/` ou assistant de configuration     |
| **Agent**   | Instructions système, modèle par défaut, permissions des outils et sous-agents personnalisés        | Répertoire `agents/`                                   |
| **Project** | Racines des répertoires de travail, paramètres locaux et environnements par défaut                  | `.a13n-project.yaml` ou racines de l’espace de travail |

Retrouvez des exemples prêts à l’emploi dans les [recettes de configuration](configuration-recipes.md) et la syntaxe YAML complète dans la [référence de configuration](configuration.md).

## Adapter votre workflow

Faites évoluer l’atelier avec les besoins de votre projet :

- **Connecter d’autres modèles :** passez d’OpenAI à Anthropic, Gemini ou à un serveur Ollama local avec [Modèles et authentification](models-and-authentication.md).
- **Organiser les sous-agents :** définissez des rôles spécialisés, par exemple pour la revue de code ou la recherche, avec les [Agents et sous-agents](agents-and-subagents.md).
- **Formaliser les workflows récurrents :** créez des guides de procédure en Markdown avec les [compétences et Content Plugins](skills-and-content-plugins.md).
- **Conserver vos notes de travail :** retrouvez vos consignes personnelles et la mémoire du projet d’une conversation à l’autre grâce à la [mémoire sur fichiers](configuration.md#file-memory).
- **Connecter des outils externes :** raccordez des outils via [MCP](mcp.md) et affichez des composants web interactifs avec [MCP Apps](mcp-apps.md).
- **Ajouter des outils natifs et web :** activez le contrôle de bureau (Computer Use), l’extraction de données dans le navigateur et la recherche avec les [outils natifs et web](native-and-web-tools.md).

La [référence des commandes](command-reference.md) répertorie l’ensemble des arguments de la CLI et des commandes commençant par `/`.

## Partager et reprendre le travail

La base locale conserve automatiquement le contexte de vos conversations, l’historique des exécutions et les brouillons.

- **Continuité des conversations :** après avoir fermé l’onglet du navigateur ou quitté le TUI, reprenez le travail avec `/resume` dans le TUI ou en sélectionnant le fil dans la barre latérale de WebUI.
- **Reprise après incident :** si un processus s’arrête de façon inattendue, Harness UI conserve les brouillons intermédiaires et enregistre des points de contrôle d’exécution pour reprendre en un clic.
- **Accès partagé :** Harness UI est une instance de confiance aux privilèges élevés. Si vous partagez l’instance avec votre équipe locale, celle-ci accède aux mêmes identifiants, fichiers du projet et terminaux.

Pour un déploiement centralisé multilocataire avec des rôles utilisateur détaillés et des clusters de workers distants, déployez [Service](../a13n-service/index.md).

## Intégrer Harness UI

Harness UI propose des interfaces pour vos propres intégrations :

- **Intégrer l’application Python :** importez et montez l’atelier complet dans votre application de bureau ou votre service local via [l’interface Python App](embedding.md).
- **Automatiser via HTTP :** intégrez des scripts tiers, des extensions d’éditeur ou des webhooks via [l’API HTTP](http-api.md).
- **Intégrer le moteur seul :** pour exécuter des agents sans interface, utilisez directement le [SDK Harness](../a13n-harness/getting-started.md).
