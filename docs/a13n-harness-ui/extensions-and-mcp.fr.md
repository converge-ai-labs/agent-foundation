---
title: Outils et types d’extensions
description: Comparez les compétences, les plugins de contenu, les serveurs MCP, les connecteurs et les plugins Harness en Python pour choisir comment étendre votre atelier.
---

Pour ajouter un outil à un Agent, identifiez d’abord qui le fournit. La plupart des fonctions intégrées sont des **capacités** sélectionnées dans le YAML de l’Agent. Les serveurs externes passent par **MCP**. L’environnement détermine où les opérations de fichiers et de shell s’exécutent.

| Je veux…                                                      | Configuration                                 | Guide                                                              |
| ------------------------------------------------------------- | --------------------------------------------- | ------------------------------------------------------------------ |
| Lire des fichiers ou exécuter des commandes                   | `dynamic_environment` sur l’Agent             | [Fichiers et shell](#files-and-shell)                              |
| Rechercher ou générer des images chez le fournisseur du Model | Capacités d’outils natifs                     | [Outils natifs](native-and-web-tools.md)                           |
| Connecter un serveur d’outils externe                         | Ressource MCP et sélection de son identifiant | [Configuration MCP](mcp.md)                                        |
| Ajouter des consignes écrites réutilisables                   | Compétences ou sous-agents Markdown           | [Compétences et plugins de contenu](skills-and-content-plugins.md) |
| Changer de machine d’exécution ou de niveau d’isolation       | Profil d’environnement                        | [Environnements](environments-and-projects.md)                     |
| Ajouter un middleware Python installé                         | Ressource de plugin Harness                   | [Fichiers de plugins](#harness-plugin-and-run-extension-files)     |

Utilisez les [connecteurs](connectors.md) pour les comptes à l’échelle de l’instance WebUI. Les intégrations de services comme GitHub disposent d’une configuration privée du compte et rejoignent automatiquement les nouveaux Runs racine de la WebUI. Le SDK des connecteurs donne aux développeurs accès à MCP distant ; pour déclarer un serveur MCP quelconque, utilisez la configuration MCP dédiée. Les serveurs MCP déclarés dans des fichiers restent des ressources à sélectionner explicitement sur l’Agent, y compris dans le terminal.

## Capacités des Agents

Utilisez un [Agent](agents-and-subagents.md#create-an-agent-from-files) existant. Exécutez `a13n-harness-ui config path` pour localiser son arborescence de configuration. Modifiez le fichier correspondant sous `agents/`, à côté du YAML racine indiqué par `configuration_path`.

1. Ajoutez l’entrée nécessaire à la liste `capabilities` de l’Agent. Conservez les entrées sans rapport et modifiez sur place une éventuelle entrée pour la même capacité.
2. Placez les paramètres de cette capacité dans son propre bloc `configuration`.
3. Lancez `a13n-harness-ui config validate`. Consultez `capability_warnings` en plus de `valid`. Une capacité ordinaire indisponible ou mal configurée peut être ignorée, tandis que le reste de la configuration demeure utilisable.
4. Démarrez une nouvelle conversation et demandez à l’Agent d’utiliser la fonction. Après la validation de la configuration, vérifiez la connectivité et la compatibilité du Model en examinant le résultat réel de cet appel d’outil.

La capacité installée définit son schéma de paramètres. Le YAML sélectionne l’implémentation par sa clé de catalogue, sans installer de code Python ni importer de module arbitraire. Les capacités de permissions et de revue restent hors du sélecteur courant. Configurez la revue shell via le raccourci racine ci-dessous. Les politiques de permissions déclarées explicitement restent prises en charge.

### Fichiers et shell

Ajoutez ce fragment au fichier de l’Agent :

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

Sélectionnez un [environnement](environments-and-projects.md) qui autorise les opérations de fichiers ou de shell nécessaires. Demandez ensuite à l’Agent de lister le répertoire de travail avant de lui faire effectuer des modifications. Les outils exigent à la fois la capacité et un environnement qui prend en charge l’opération. Des réglages à la racine peuvent les désactiver pour toute l’instance.

La liste `tools` d’un Agent permet de filtrer les outils visibles par nom exact. Inspirez-vous de l’[assistant en lecture seule](agents-and-subagents.md#write-a-markdown-subagent) pour exposer uniquement `glob`, `grep`, `ls` et `view`.

### Revue des commandes shell

Pour examiner les commandes shell avant exécution, ajoutez ce fragment au fichier **racine** `a13n-harness-ui.yaml`. `model-review` doit désigner un Model existant :

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

Validez le fichier, puis testez la politique dans un nouveau Run. Les champs de revue du fichier racine remplacent les réglages shell correspondants de l’Agent et laissent les autres règles intactes. `enable: false` préserve les politiques déclarées explicitement sur l’Agent. La revue évalue les demandes ; l’environnement assure l’isolation. Consultez l’[exemple de revue shell](configuration-recipes.md#configure-shell-review) pour les approbations, la gestion des erreurs et l’association avec Guardian.

### Gestion du contexte

Ajoutez ces entrées à l’Agent pour suivre son contexte, produire un résumé de passation et compacter les historiques longs :

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

Fixez le budget de contexte dans `model_characteristics` du Model (voir [les budgets des Models](models-and-authentication.md)). Pour remplacer le budget annoncé à l’Agent, configurez `runtime_context.configuration.context_window_tokens`. Pour modifier le seuil de compaction, configurez `compaction.configuration.trigger_tokens`.

Deux réglages de rappel figurent sous `handoff.configuration`. `summary_reminder_tokens` fixe le nombre de jetons avant un rappel suivant les résultats d’outils (`0` pour chaque lot, `null` pour les désactiver). `new_task_summary_reminder_threshold` remplace le [seuil de l’instance pour les nouvelles tâches](webui.md#organize-projects-and-work-in-a-conversation) par une fraction telle que `0.75`. `null` désactive les rappels de nouvelle tâche pour cet Agent. Définissez `include_summary_reminder: false` pour désactiver les deux types de rappel et garder l’outil `summarize` disponible.

### Boucles d’actions répétées

La détection des boucles est facultative. Activez-la en ajoutant la capacité native au fichier de l’Agent :

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge` demande au Model de changer d’approche lorsqu’il répète des appels, obtient des résultats identiques, alterne les mêmes appels ou répète du texte. Utilisez `action: error` pour faire échouer le Run lorsqu’une boucle est détectée. Pour des interrogations répétées prévues, augmentez les seuils ou la fenêtre, ou définissez `repeated_call_threshold: null` et `repeated_result_threshold: null`. La détection observe les appels du Model ; elle ne couvre pas les appels internes de CodeAct aux outils de l’hôte. Les compteurs repartent de zéro à chaque tentative native du Model, y compris lors d’une continuation ou d’une récupération. Conservez les limites de consommation pour imposer un budget strict. Consultez la [détection des boucles dans Harness](../a13n-harness/capabilities.md#detect-repeated-action-loops) pour les valeurs par défaut et la configuration en Python.

### Tâches, questions et CodeAct

Harness UI ajoute `file_context` et `working_state` par défaut. Les interrupteurs racine ajoutent aussi `user_interaction` et `codeact` lorsqu’ils sont activés. Les autres fonctions, comme les compétences, l’accès Web, la passation et la compaction proactive, se sélectionnent sur l’Agent. La [récupération du contexte](configuration.md#context-recovery) est activée par défaut, indépendamment de la compaction proactive.

| Fonction              | Configuration                                                                            | Vérification                                                                            |
| --------------------- | ---------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| Tâches et notes       | `working_state` par défaut ; `configuration: {notes_enabled: false}` désactive les notes | Demandez une liste de tâches ; F2 affiche les informations enregistrées                 |
| Questions structurées | `tools.enable_ask_user_question` à la racine                                             | Une question peut suspendre l’exécution en attendant votre réponse                      |
| CodeAct               | `tools.enable_codeact` à la racine                                                       | L’Agent peut enchaîner les appels d’outils admissibles avec `run_code` ou `run_program` |

Les interrupteurs de questions et de CodeAct s’appliquent aussi aux sélections explicites de l’Agent. CodeAct exécute du Python restreint et s’appuie sur les outils pour agir, selon leurs permissions existantes. `store`, `load` et `forget` gèrent un état JSON explicite ; les noms des clés enregistrées figurent dans le contexte. Pour adapter les limites de cet état, configurez `max_state_bytes` et `max_state_entries` dans la capacité `codeact`. Consultez les [réglages d’outils à la racine](configuration.md#built-in-tools-and-subagents) et le [traitement des questions](everyday-use.md#approvals-and-questions).

## Recherche native et génération d’images

Utilisez l’[exemple de recherche native et de génération d’images](native-and-web-tools.md#native-search-and-image-generation) lorsque le fournisseur du Model propose ces outils. Ces réglages de l’Agent sont distincts des fournisseurs de recherche et d’extraction Web sur l’hôte.

## Serveurs MCP

Suivez la [configuration MCP](mcp.md) pour créer la ressource du serveur, sélectionner son identifiant puis tester un appel. La création du fichier et la sélection du serveur sont deux étapes distinctes.

### Référence des champs MCP

Consultez la [référence des champs MCP](mcp.md#mcp-field-reference) pour la commande, le transport HTTP, l’authentification et la durée de vie des connexions.

## Compétences

Consultez les [compétences et plugins de contenu](skills-and-content-plugins.md) pour ajouter une procédure réutilisable ou du matériel de référence. Sélectionnez la capacité `skills` et rendez la source disponible via l’environnement. La découverte d’une compétence donne à l’Agent des documents à lire ; l’exécution suit les permissions et les outils configurés.

## Plugins de contenu

Les plugins de contenu regroupent des compétences modifiables et des sous-agents Markdown. [Installez un ensemble](skills-and-content-plugins.md#install-a-content-plugin), sélectionnez son contenu utile, puis testez-le dans un nouveau Run. La [désinstallation](skills-and-content-plugins.md#remove-a-content-plugin) supprime le répertoire installé et ses modifications locales. Utilisez le [format de dépôt](skills-and-content-plugins.md#author-a-content-plugin-repository) pour distribuer votre propre ensemble.

## Fichiers de plugins Harness et d’extensions de Run

Ces ressources sélectionnent des intégrations Python installées. Avant de créer un fichier, installez l’intégration dans le même environnement Python que Harness UI. Relevez sa clé de fabrique et son schéma de configuration dans sa documentation.

1. Créez une ressource sous `extensions/`, à côté du YAML racine sélectionné.
2. Sélectionnez l’identifiant de la ressource dans l’Agent, le Project ou les valeurs par défaut du fichier racine, selon sa portée.
3. Exécutez `a13n-harness-ui config validate`. Corrigez les erreurs de fabrique manquante ou de configuration invalide.
4. Démarrez un nouveau Thread avec cette sélection et vérifiez le comportement documenté de l’intégration.

Dans le modèle suivant, remplacez `vendor.memory` et `configuration` par la clé de fabrique et les réglages de votre intégration installée :

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

Pour sélectionner cette ressource, ajoutez `harness_plugins: [plugin-memory]` au fichier de l’Agent en conservant les autres identifiants. Les Threads existants gardent les plugins déjà sélectionnés. Modifier la valeur par défaut pour les créations ne les change pas.

| `kind` de la ressource      | Préfixe d’identifiant | Clés d’implémentation obligatoires | Paramètres                                                                   | Sélection                                                                              |
| --------------------------- | --------------------- | ---------------------------------- | ---------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`             | `plugin_key`                       | `configuration`, `{}` par défaut                                             | Agent ou `defaults.harness_plugins` à la racine                                        |
| `environment_run_extension` | `extension-`          | `extension_key`                    | `configuration`, `{}` par défaut                                             | Project ou `defaults.environment_run_extensions` à la racine pour les nouveaux Threads |
| `environment_profile`       | `environment-`        | `provider_key`, `adapter_key`      | `provider_configuration`, `adapter_configuration`, chacune à `{}` par défaut | Sélection de l’environnement                                                           |

Les trois ressources exigent aussi `schema_version: "1"`, `kind`, `id` et `name`. Utilisez les champs de référence aux identifiants de l’intégration pour garder les clés en clair hors des fichiers YAML. Consultez les [profils d’environnement personnalisés](environments-and-projects.md#custom-environment-profiles) pour configurer un fournisseur.
