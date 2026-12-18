---
title: Configurer votre premier Agent
description: Connectez un modèle par abonnement ou clé API, choisissez les permissions Full Control ou Sandbox et confiez votre première tâche dans un dépôt à Harness UI.
---

À la fin de ce guide, votre Agent saura répondre à un message. Pour commencer, [installez Harness UI](installation.md) et munissez-vous d’un abonnement pris en charge ou d’une clé API de votre fournisseur de modèles.

Lancez Harness UI depuis le répertoire dans lequel vous voulez travailler :

```console
cd your-repository
a13n-harness-ui
```

Remplacez `your-repository` par le nom de votre répertoire. L’assistant de configuration s’ouvre si l’Agent par défaut manque ou s’il n’a pas de Model. Pour relancer l’assistant alors qu’un Agent est déjà configuré, quittez l’interface terminal et exécutez `a13n-harness-ui setup` dans votre shell. Avec WebUI, ouvrez le lien de connexion affiché par `a13n-harness-ui webui` et suivez les écrans de configuration.

## 1. Connecter un Model

Un **Model** est une connexion enregistrée à un fournisseur de modèles. Pour cette première session, choisissez l’une des options suivantes :

- **Abonnement :** choisissez ChatGPT, Codex, Grok ou GitHub Copilot. Réutilisez un compte détecté ou suivez les instructions de connexion à l’écran. Si vous voulez tester une réponse tout de suite, terminez la connexion avant de poursuivre.
- **Clé API :** choisissez le fournisseur ou le protocole et saisissez votre clé dans le champ masqué de l’assistant. Pour un endpoint personnalisé, indiquez aussi l’URL de base de son API et sélectionnez le protocole qu’il prend en charge.

Une clé API saisie dans l’assistant est conservée séparément du YAML du Model. Si vous gérez déjà des identifiants, saisissez `env:OPENAI_API_KEY` pour lire une variable d’environnement, ou `key:key-primary` pour réutiliser une clé enregistrée. La variable d’environnement doit être accessible au processus qui lance Harness UI. Utilisez le champ prévu pour les clés et gardez-les hors des messages de conversation.

Vous pouvez configurer la connexion maintenant et vous authentifier plus tard avec `a13n-harness-ui login <provider>`. Le [guide d’authentification](models-and-authentication.md#subscription-login-and-api-keys) explique comment se connecter à chaque fournisseur et où sont conservés les identifiants.

## 2. Choisir le modèle et ses réglages

Sélectionnez un modèle dans le catalogue intégré ou saisissez son identifiant API en respectant la casse. Après l’enregistrement, envoyez un message de test pour vérifier que votre compte y a accès. Les nouveaux Models OpenAI API proposent GPT-6.2 Sol au départ, sur Responses comme sur Chat Completions. GPT-6.3 Astra est aussi proposé au démarrage sur OpenAI Responses et Codex. Les Models enregistrés conservent leurs réglages.

Pour une première session, gardez les réglages proposés, sauf besoin précis. Vous pourrez modifier les [budgets de raisonnement et de contexte](models-and-authentication.md#context-and-modality-policy) par la suite. Avec une connexion Codex, **Fast** demande un traitement prioritaire au fournisseur. Sa disponibilité dépend de la capacité du fournisseur et peut entamer davantage le quota.

La configuration par clé API propose aussi un modèle facultatif de revue des commandes shell (**Shell review model**). Si vous choisissez un modèle, l’assistant crée un Model distinct qui utilise le même endpoint et la même référence de clé. Chaque revue ajoute une requête de modèle. La revue des commandes et l’isolation de l’exécution se règlent séparément.

## 3. Choisir les permissions d’exécution

Ce réglage détermine les droits des outils qui accèdent aux fichiers et exécutent des commandes :

| Option                            | Effet                                                                                                                                                                 |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Contrôle total (Full Control)** | Les outils disposent des mêmes droits sur le système de fichiers et le réseau que votre compte sur l’hôte. L’exécution directe fonctionne sans téléchargement d’Envd. |
| **Sandbox**                       | L’assistant prépare l’isolation locale et vérifie ses prérequis avant l’enregistrement. Si une vérification échoue, l’assistant reste en mode Sandbox.                |

Pour utiliser Sandbox, consultez les [prérequis par plateforme](environments-and-projects.md#execution-permissions). Sous Windows, l’isolation native MXC est expérimentale.

Dans l’assistant du terminal, terminez les étapes de configuration pour enregistrer vos choix. Dans WebUI, attendez la fin des vérifications de l’espace de travail (**Workspace**), puis sélectionnez **Save and start chatting** (enregistrer et démarrer la conversation). La préparation de la sandbox peut télécharger et vérifier Envd. La progression et les échecs s’affichent près du choix d’exécution et dans le pied de page. Vous pouvez annuler la préparation ou relancer une vérification qui a échoué.

Le terminal utilise son répertoire de lancement. Au premier message, il sélectionne ou crée un Project à racine unique, sans fichier Project à préparer.

## 4. Vérifier que l’Agent répond

Lors de la première configuration depuis le terminal, l’assistant ouvre la zone de saisie. Si vous avez lancé la commande `setup` directement, vous revenez dans le shell : relancez alors `a13n-harness-ui`. WebUI ouvre une conversation vide après l’enregistrement. La requête au modèle part avec votre premier message.

Envoyez un message qui ne nécessite ni accès aux fichiers ni commande shell :

```text
Reply with one short greeting. Do not use tools.
```

Une réponse confirme que le Model sélectionné peut traiter une requête. Essayez ensuite une tâche en lecture seule dans votre dépôt :

```text
Read the README and summarize what this project does. Do not modify files.
```

Si le premier message échoue, vérifiez l’identifiant du modèle et l’authentification avant d’examiner les outils. Si le premier message fonctionne mais que la tâche sur les fichiers échoue, vérifiez le répertoire de travail et les [permissions de l’environnement](environments-and-projects.md). Le [guide d’utilisation quotidienne](everyday-use.md) explique comment donner des consignes complémentaires, arrêter un travail en cours et ouvrir une conversation sauvegardée.

## Examiner la configuration enregistrée

Quittez l’interface terminal avant de lancer ces commandes dans votre shell :

```console
a13n-harness-ui config path
a13n-harness-ui config show --format json
a13n-harness-ui config validate
```

`config path` affiche les chemins de configuration et de données sélectionnés. Le YAML racine contient les valeurs par défaut. Les répertoires voisins `models/` et `agents/` contiennent les ressources Model et Agent. `config validate` vérifie les fichiers et leurs références. Utilisez le test de réponse ci-dessus pour vérifier séparément l’accès au modèle.

L’assistant ajoute le Model de conversation choisi à `agent_creation.allowed_models`. Il laisse le modèle par défaut fixe non renseigné, de sorte que les sous-agents dynamiques héritent du Model de la conversation en cours. Pour modifier cette politique, ouvrez **Settings → Agents**, puis utilisez **New chats & workers**, **Subagents** ou **Allowed models** selon le réglage voulu.

**Mettre à niveau une installation existante.** Vérifiez **Settings → Agents → Allowed models**. Les anciennes clés `subagents.dynamic.allowed_models` et `subagents.dynamic.default_model` ont été déplacées vers `agent_creation` à la racine. Les fichiers YAML existants se chargent avec transfert automatique et avertissement d’obsolescence ; si des valeurs différentes sont définies aux deux emplacements, le chargement les rejette. L’enregistrement des Models autorisés à la création dans WebUI migre automatiquement les clés vers `agent_creation`. Si `agent_creation.allowed_agents` n’est pas défini, tous les Agents natifs et ACP configurés sont autorisés. Une liste vide explicite empêche les agents de créer des conversations et des workers. Si `agent_creation.allowed_models` est vide, les nouvelles conversations et les workers utilisent le Model de leur Agent configuré ; les sous-agents peuvent utiliser le Model de la conversation en cours. Activez la création dynamique pour rendre `spawn_subagent` disponible ; le Model par défaut de ces sous-agents est facultatif. Si un Agent autorise explicitement `run_thread` ou `steer_thread` dans `tools`, supprimez ces entrées obsolètes : le chargeur de configuration les rejette. Ajoutez `send_thread_message` uniquement si vous voulez permettre à la fois de relancer un fil inactif et de réorienter un fil actif. Si vous aviez sélectionné un modèle via `webui.sidekick`, sélectionnez-le ici et supprimez l’ancien réglage. Le chargeur de configuration consigne le nom du champ obsolète s’il le rencontre.

## Ajouter une connexion ou un Agent

Une fois le premier Agent opérationnel, utilisez l’une de ces commandes depuis votre shell :

```console
a13n-harness-ui add model
a13n-harness-ui add agent
```

`add model` crée un Model réutilisable et peut ensuite ouvrir l’assistant de création d’Agent. `add agent` vous permet de réutiliser ou de créer un Model, puis de nommer l’Agent. La réutilisation ajoute une référence au Model sans le copier ni le modifier. Les réglages par défaut et les conversations existantes conservent leurs choix.

Dans le terminal, utilisez `/agent` pour changer d’Agent. Avec `/model`, changez uniquement le Model du Project courant en gardant les instructions et les outils de l’Agent. `/model default` annule ce choix. Pour modifier les fichiers directement, consultez les [recettes de configuration](configuration-recipes.md).

## Configuration avancée

Exécutez `a13n-harness-ui setup --advanced` pour régler le contexte, le raisonnement, la revue des commandes shell, les sous-agents et les instructions pendant la configuration. Les réglages générés sont modifiables en YAML.

La configuration standard inclut trois rôles de sous-agents, qui héritent du Model parent. En mode avancé, vous pouvez les inclure tous ou n’en inclure aucun. Utilisez `subagents.include` pour choisir les rôles individuellement par la suite. Pour importer des rôles de Codex ou Claude Code, utilisez `/import`.

Si vous activez la revue des commandes shell, l’assistant initialise uniquement les réglages manquants. Il configure la revue au lancement des commandes et une demande d’approbation au niveau de risque `extra_high`. Une configuration par clé API sans modèle de revue laisse la fonction désactivée. La configuration Codex crée un Model de revue distinct et active l’association aux crédits Guardian. Les réglages de revue existants restent en place. Consultez la [revue des commandes shell](configuration-recipes.md#configure-shell-review) pour changer de modèle de revue ou de politique.

L’assistant enregistre les formats d’entrée multimédias pris en charge par la route sélectionnée. Avant d’activer les images, l’audio ou la vidéo pour un endpoint personnalisé, vérifiez les formats qu’il accepte. Voir la [politique d’entrée du Model](models-and-authentication.md#context-and-modality-policy).

## Annuler ou reprendre la configuration

Dans l’assistant du terminal, utilisez les flèches haut et bas, puis Entrée, ou saisissez le numéro de l’option. Échap revient en arrière ; Ctrl+C ou Ctrl+D annule. L’annulation lors de la première configuration vous ramène au shell.

Les connexions terminées et les clés enregistrées restent disponibles après annulation. Si l’enregistrement de plusieurs fichiers échoue, examinez les chemins indiqués dans l’erreur avant de réessayer. Les anciens répertoires `.a13n-harness-ui-setup-recovery-*` sont conservés tels quels.
