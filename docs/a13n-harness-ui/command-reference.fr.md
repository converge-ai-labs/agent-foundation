---
title: Référence des commandes
description: Référence complète des sous-commandes de la CLI a13n-harness-ui, des options globales et des commandes slash du TUI (/agent, /model, /steer, /goal, /resume).
---

Les commandes shell démarrent et administrent Harness UI. Les commandes slash pilotent une conversation depuis le TUI. Repérez votre tâche ci-dessous, puis consultez la référence pour connaître les arguments exacts.

| Je veux…                             | Commande                                          | Guide                                               |
| ------------------------------------ | ------------------------------------------------- | --------------------------------------------------- |
| Configurer mon premier Agent         | `a13n-harness-ui setup`                           | [Configuration initiale](setup.md)                  |
| Discuter dans le terminal            | `a13n-harness-ui`                                 | [Utiliser le TUI](everyday-use.md)                  |
| Discuter dans le navigateur          | `a13n-harness-ui webui`                           | [WebUI](webui.md)                                   |
| Connecter un éditeur ou client ACP   | `a13n-harness-ui acp`                             | [Agent Client Protocol](agent-client-protocol.md)   |
| Envoyer une requête depuis un script | `a13n-harness-ui run "PROMPT" --format json`      | [Automatisation](automation-and-troubleshooting.md) |
| Trouver ou valider mes fichiers      | `a13n-harness-ui config path` / `config validate` | [Configuration](configuration.md)                   |
| Inspecter l’exécution locale         | `a13n-harness-ui environment status`              | [Environnements](environments-and-projects.md)      |
| Vérifier l’authentification          | `a13n-harness-ui auth status`                     | [Modèles et comptes](models-and-authentication.md)  |

## Lancer depuis le shell

```console
a13n-harness-ui [GLOBAL OPTIONS] [COMMAND] [COMMAND OPTIONS]
```

Placez les options globales avant la commande. Par exemple, pour valider une autre arborescence de configuration :

```bash
a13n-harness-ui --config ./a13n-harness-ui.yaml config validate
```

Omettez `COMMAND` pour ouvrir le TUI. Utilisez `-h` ou `--help` à n’importe quel niveau, par exemple `a13n-harness-ui run --help`. L’aide et `--version` quittent avant d’initialiser l’application, la base de données, le Model ou l’environnement.

Les arguments en majuscules sont des valeurs à fournir. Les crochets indiquent les arguments facultatifs. Les tableaux distinguent les valeurs par défaut de l’analyseur des réglages chargés depuis la [configuration](configuration.md).

### Options globales

| Option                  | Valeur                    | Effet si renseignée                                                                                                |
| ----------------------- | ------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `--config`              | Chemin YAML               | Sélectionne une arborescence de configuration. La racine par défaut est `~/.a13n-harness-ui/a13n-harness-ui.yaml`. |
| `--data-root`           | Chemin de répertoire      | Remplace le répertoire de données local.                                                                           |
| `--resume`              | Identifiant de Thread     | Ouvre une conversation enregistrée.                                                                                |
| `--agent`               | Identifiant d’Agent       | Sélectionne l’Agent d’une nouvelle conversation.                                                                   |
| `--environment-mode`    | `full-control`, `sandbox` | Sélectionne un mode intégré pour une nouvelle conversation.                                                        |
| `--environment-profile` | Identifiant de profil     | Sélectionne un profil personnalisé pour une nouvelle conversation.                                                 |
| `--display`             | `concise`, `detailed`     | Remplace `display.mode` ; la valeur configurée par défaut est `concise`.                                           |
| `--no-update-check`     | Indicateur                | Ignore la vérification des mises à jour du terminal ou de la WebUI pour ce lancement.                              |
| `--version`             | Indicateur                | Affiche la version installée, puis quitte.                                                                         |

Ces options sont absentes par défaut et les indicateurs valent faux. `--environment-mode` et `--environment-profile` s’excluent mutuellement. `--resume` ne se combine pas avec les options qui remplacent l’Agent, l’environnement ou le titre d’une nouvelle conversation. Reprenez d’abord le Thread, puis modifiez la sélection dans le TUI.

## Commandes

Chaque titre ci-dessous désigne la sous-commande à placer après `a13n-harness-ui`. Lorsque `--format text|json` est proposé, la valeur par défaut est `text`. Les commandes d’authentification et de plugins peuvent modifier le stockage local. Les requêtes `config` ouvrent aussi l’état de l’application.

### `webui`

Démarre le serveur WebUI au premier plan. Terminez la [configuration des accès à la WebUI](webui.md) avant de l’exposer à d’autres machines.

| Option                                                            | Valeur par défaut | Usage                                                                                           |
| ----------------------------------------------------------------- | ----------------- | ----------------------------------------------------------------------------------------------- |
| `--host ADDRESS`                                                  | `127.0.0.1`       | Adresse d’écoute IPv4 ou IPv6.                                                                  |
| `--port PORT`                                                     | `8765`            | Port TCP de 1 à 65535.                                                                          |
| `--apikey KEY`, `--api-key KEY`                                   | Non défini        | Remplace `A13N_HARNESS_UI_API_KEY`. La valeur est visible dans les arguments shell.             |
| `--dangerous-skip-permissions`, `--dangerously-bypass-permission` | Désactivé         | Désactive l’authentification Web sans modifier les permissions de l’Agent.                      |
| `--share-computer` / `--no-share-computer`                        | Activé            | Partage les fichiers de l’hôte, les diffs Git et le terminal sous le compte système du serveur. |
| `--browser-no-sandbox` / `--browser-sandbox`                      | Sandbox activé    | Prend le pas sur `A13N_HARNESS_UI_BROWSER_NO_SANDBOX`.                                          |

`--no-share-computer` désactive aussi le panneau du navigateur de l’hôte, sa découverte et son automatisation. Le partage de l’hôte est indépendant des permissions de l’Agent.

Lancez l’hôte du navigateur sous un compte non root avec le sandbox Chromium activé. La désactivation du sandbox est un choix explicite à réserver à un hôte isolé séparément : le compte root est refusé sans ce choix. `--browser-sandbox` rétablit la protection même si la variable d’environnement la désactive. Configurez séparément les [remplacements d’exécutable du navigateur](configuration.md#host-browser).

### `envd update`

Met à jour l’installation native Envd sans ouvrir l’application. Arrêtez d’abord les démons qui utilisent cette installation. Sans exécutable de remplacement, la commande prépare la version gérée sélectionnée par le client Python.

| Option              | Valeur par défaut | Usage                                                                                                   |
| ------------------- | ----------------- | ------------------------------------------------------------------------------------------------------- |
| `--executable PATH` | Non défini        | Met à jour l’exécutable autonome à l’emplacement `PATH`.                                                |
| `--version VERSION` | Non défini        | Choisit une version native exacte. Les installations gérées restent épinglées sur la version du client. |
| `--check`           | Désactivé         | Vérifie la mise à jour sans l’installer.                                                                |
| `--force`           | Désactivé         | Réinstalle la version sélectionnée. Incompatible avec `--check`.                                        |

Consultez la [maintenance d’Envd](automation-and-troubleshooting.md#logs-updates-and-exit) pour la procédure de mise à jour.

### `update`

Met immédiatement à jour l’installation courante de `uv tool`. La commande ne prend aucun argument supplémentaire et ne demande pas de deuxième confirmation. Elle ne lance ni le TUI ni l’assistant de configuration.

### `setup`

Lance la configuration initiale interactive du Model, du budget de contexte et des permissions d’exécution. Ajoutez `--advanced` pour choisir explicitement le contexte, le raisonnement, la revue d’outils, les sous-agents et les instructions.

### `add agent`

Crée un autre Agent en conservant les Agents et valeurs par défaut existants. Ajoutez `--advanced` pour régler le raisonnement, la revue d’outils et les instructions.

### `add model`

Crée un Model réutilisable sans créer ni modifier d’Agent. Ajoutez `--advanced` pour personnaliser le contexte et le raisonnement des modèles sur abonnement.

### `run`

Soumet une requête et quitte à la fin de l’opération. Utilisez `--format json` si le script a besoin de l’identifiant du Thread, de l’état ou du résultat structuré.

```bash
a13n-harness-ui run "Reply with one short sentence." --format json
```

| Argument ou option                 | Valeur par défaut | Usage                                                                       |
| ---------------------------------- | ----------------- | --------------------------------------------------------------------------- |
| `PROMPT`                           | Obligatoire       | Texte de la requête ; placez-le entre guillemets s’il contient des espaces. |
| `--resume THREAD_ID`               | Non défini        | Reprend un Thread enregistré.                                               |
| `--agent AGENT_ID`                 | Non défini        | Choisit un Agent pour un nouveau Thread.                                    |
| `--environment-mode MODE`          | Non défini        | Choisit `full-control` ou `sandbox` pour un nouveau Thread.                 |
| `--environment-profile PROFILE_ID` | Non défini        | Choisit un profil personnalisé pour un nouveau Thread.                      |
| `--title TITLE`                    | Non défini        | Nomme un nouveau Thread.                                                    |
| `--format text\|json`              | `text`            | Choisit le format de sortie.                                                |

`run` s’exécute toujours sans supervision. Utilisez une interface interactive si le travail exige une approbation. `run --resume` conserve le Project et les racines enregistrés du Thread. Si une décision enregistrée bloque l’admission, traitez-la dans une interface interactive avant de réessayer.

### `acp`

Sert l’[Agent Client Protocol v1](agent-client-protocol.md) via `stdin` et `stdout` sous macOS, Linux et Windows. Les diagnostics sont écrits sur `stderr`.

| Option         | Valeur par défaut | Usage                                                                                                                            |
| -------------- | ----------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `--unattended` | Désactivé         | Filtre les outils qui exigent une intervention humaine au lieu de transmettre au client des demandes d’autorisation ponctuelles. |
| `--setup`      | Désactivé         | Ouvre `setup` en mode interactif pour connecter un Model. Incompatible avec `--unattended`.                                      |

Placez les options globales `--config`, `--data-root` et `--no-update-check` avant `acp`. `--resume`, `--agent`, `--environment-mode` et `--environment-profile` sont refusées : ACP choisit les Threads via le protocole et suit les réglages par défaut de l’Agent et de l’environnement.

### `storage compact`

Récupère l’espace inutilisé dans la base de métadonnées SQLite locale. Fermez toutes les applications Harness UI et tous les clients SQLite externes qui utilisent le répertoire de données sélectionné avant de lancer la commande. Prévoyez un espace disque libre qui peut atteindre deux fois la taille de la base.

| Option                   | Valeur par défaut | Usage                                                                                                         |
| ------------------------ | ----------------- | ------------------------------------------------------------------------------------------------------------- |
| `--busy-timeout SECONDS` | 30 secondes       | Attente maximale d’un verrou SQLite (0 à 60 secondes). Ce réglage concerne uniquement les attentes de verrou. |

### `config path`

Affiche `configuration_path` et `data_root`. Utilisez la première valeur pour localiser le YAML racine et les répertoires de ressources voisins. Accepte `--format text|json`.

### `config validate`

Valide l’arborescence de sources sélectionnée et signale les erreurs locales de YAML ou de schéma et les avertissements de capacités (`--format text|json`). Envoyez ensuite une requête de test pour vérifier la connexion aux fournisseurs ou aux serveurs MCP.

### `config show`

Affiche la configuration acceptée. Accepte `--format text|json`. Si une modification a échoué à la validation, la configuration acceptée peut différer des fichiers sur disque.

### `config subagents`

Liste les sous-agents fournis par le paquet et indique lesquels sont inclus. Accepte `--format text|json`.

### `import subagents`

Prévisualise la conversion de définitions de sous-agents externes. Inspectez les candidats avant de relancer avec `--apply` pour écrire ceux qui sont prêts.

```bash
a13n-harness-ui import subagents --product codex --scope project --project-root .
```

| Option                | Valeur par défaut       | Usage                                                   |
| --------------------- | ----------------------- | ------------------------------------------------------- |
| `--product PRODUCT`   | Obligatoire             | `claude-code`, `cursor` ou `codex`.                     |
| `--scope SCOPE`       | Obligatoire             | `user` ou `project`.                                    |
| `--project-root PATH` | Non défini              | Répertoire source, requis pour la portée Project.       |
| `--user-home PATH`    | Votre dossier personnel | Répertoire personnel source pour la portée utilisateur. |
| `--apply`             | Désactivé               | Écrit tous les candidats prêts.                         |
| `--format text\|json` | `text`                  | Choisit le format de sortie.                            |

L’importation écrit les fichiers de sous-agents convertis. Sélectionnez ceux dont vous avez besoin dans la [configuration de l’Agent](agents-and-subagents.md).

### `plugin install`

Installe un plugin de contenu depuis Git : `plugin install REPOSITORY`. Utilisez `--plugin ID` si le dépôt contient plusieurs plugins, et `--ref REF` pour choisir une branche, un tag ou un commit. Par défaut, ces deux options sont absentes. Accepte `--format text|json`.

### `plugin list`

Liste les plugins de contenu installés et leurs répertoires modifiables. Accepte `--format text|json`.

### `plugin uninstall`

Supprime un plugin avec `plugin uninstall PLUGIN_ID`. La commande supprime définitivement le répertoire installé et les modifications locales sans demander de nouvelle confirmation. Sauvegardez vos modifications avant de l’exécuter. Accepte `--format text|json`.

### `environment list`

Liste les modes et profils d’environnement disponibles. Accepte `--format text|json`.

### `environment status`

Inspecte l’installation locale Envd et l’état du runtime, sans téléchargement, démarrage de démon ni demande de permission de bureau. Accepte `--format text|json`.

### `environment check`

Prépare un profil intégré et vérifie qu’il est prêt sans modifier la valeur par défaut enregistrée. La préparation peut télécharger la version Envd correspondante.

```bash
a13n-harness-ui environment check --profile environment-envd
```

`--profile` accepte `environment-native`, `environment-envd`, `environment-desktop` ou `environment-sandbox`. La valeur par défaut est `environment-envd`. Accepte aussi `--format text|json`. Le code de sortie `0` indique que le profil est prêt ; `1` indique un échec de préparation.

Pour `environment-desktop`, activez d’abord Computer Use dans les paramètres du runtime, puis redémarrez Harness UI. La vérification peut demander des permissions de l’OS sur l’hôte Harness. Voir la [configuration locale d’Envd](environments-and-projects.md#manage-local-envd).

### `environment configure`

Prépare un profil puis l’enregistre comme valeur par défaut pour les nouvelles conversations. `--profile` est obligatoire et accepte les mêmes valeurs que `environment check`. Accepte aussi `--format text|json`.

La commande renvoie `0` en cas de succès, ou `1` en cas d’échec de préparation. Dans ce dernier cas, l’ancienne valeur par défaut est conservée. Les Threads existants gardent leur sélection. Les prérequis pour le bureau sont les mêmes que pour `environment check`.

### `doctor`

Inspecte les diagnostics de l’application et de ses extensions. Accepte `--format text|json`. Consultez le [dépannage](automation-and-troubleshooting.md) pour choisir la prochaine vérification selon le symptôme signalé.

### `extensions`

Liste les extensions installées et les diagnostics des fournisseurs de Models OAuth. Accepte `--format text|json`.

### `app-sdk types`

Exporte les déclarations TypeScript du SDK navigateur v1 installé pour les plugins d’application : `app-sdk types DESTINATION`. Utilisez `-` comme destination pour écrire sur la sortie standard.

```bash
a13n-harness-ui app-sdk types app-sdk-v1.d.ts
```

### `auth status`

Inspecte l’authentification des Models : `auth status [PROVIDER]`. Le fournisseur facultatif est `chatgpt`, `codex`, `grok`, `copilot` ou la clé d’un fournisseur de Models OAuth installé. Accepte `--format text|json`.

### `auth key list`

Liste les références des clés d’API enregistrées sans renvoyer leurs valeurs secrètes. Accepte `--format text|json`.

### `auth key set`

Stocke une clé avec `auth key set REFERENCE`, par exemple `auth key set key-primary`. Saisissez le secret à l’invite masquée ; seule la référence figure sur la ligne de commande.

### `auth key delete`

Supprime une clé avec `auth key delete REFERENCE`. La commande demande une confirmation sauf si vous ajoutez `--yes`. Remplacez la référence sur les Models qui utilisent la clé supprimée avant de vous authentifier de nouveau.

### `auth sources`

Liste les sources de comptes avec `auth sources PROVIDER`. L’analyseur accepte `chatgpt`, `codex`, `grok` et `copilot`. Copilot permet de choisir la source et le compte. ChatGPT permet de choisir l’enregistrement natif. Accepte `--format text|json` sans révéler d’identifiants secrets.

### `auth select`

Remplace l’association entre compte et source dans le répertoire de données courant. Exécutez d’abord `auth sources copilot`, puis sélectionnez une connexion dans la liste :

```bash
a13n-harness-ui auth select copilot --source native --account YOUR_GITHUB_LOGIN
```

`PROVIDER`, `--source` et `--account` sont obligatoires. `--source` accepte `native` ou `copilot_cli_file`. L’hôte résout le chemin du fichier. La syntaxe du fournisseur est celle de `auth sources`. Copilot prend en charge les deux sources. ChatGPT utilise `native` avec une clé d’enregistrement renvoyée par `auth sources chatgpt`. Accepte `--format text|json`.

### `auth logout`

Supprime les identifiants locaux sélectionnés avec `auth logout PROVIDER`, où le fournisseur vaut `chatgpt`, `codex`, `grok`, `copilot` ou la clé d’un fournisseur de Models OAuth installé. Pour un plugin, cette commande déconnecte son compte par défaut. Accepte `--format text|json`.

Si la source est un fichier partagé avec la CLI Copilot, la déconnexion supprime aussi les champs de jeton pris en charge pour ce compte dans le fichier, ce qui affecte la CLI Copilot. Les autres comptes restent intacts et l’hôte ne sélectionne pas de source de secours.

### `login`

Authentifie avec `login PROVIDER`, où le fournisseur vaut `chatgpt`, `codex`, `grok`, `copilot` ou la clé d’un fournisseur de Models OAuth installé.

| Option                                      | Valeur par défaut     | Usage                                                                     |
| ------------------------------------------- | --------------------- | ------------------------------------------------------------------------- |
| `--allow-account-switch`                    | Désactivé             | Autorise le remplacement d’un autre compte déjà enregistré.               |
| `--device-code` / `--browser`               | `--device-code`       | Choisit l’autorisation par appareil ou un retour via le navigateur local. |
| `--method device\|browser\|manual_callback` | Valeur du fournisseur | Choisit une méthode OAuth déclarée.                                       |
| `--format text\|json`                       | `text`                | Choisit le format de sortie.                                              |

ChatGPT utilise par défaut le collage de l’URL de retour. Codex et Grok prennent en charge les retours via un navigateur local. Copilot utilise uniquement l’autorisation par appareil et s’appuie par défaut sur l’identité publique de l’application Copilot. Les abonnés n’ont pas à enregistrer d’application OAuth. Consultez la [configuration Copilot](models-and-authentication.md#github-copilot-subscription) pour les permissions et la compatibilité.

## Commandes slash

Saisissez-les dans la zone de saisie du TUI. Utilisez Tab pour compléter les arguments, `/help` ou `/?` pour l’aide et `/help COMMAND` pour une commande précise. Lancez la configuration et la connexion depuis le shell. Répondez aux approbations et aux questions en attente via les sélecteurs interactifs du TUI.

Les tableaux regroupent les commandes par tâche. « Pendant un Run » signifie que l’analyseur accepte la commande pendant le travail ; sa cible doit encore être disponible. Appuyer sur Entrée pendant le travail transmet le texte et les pièces jointes du brouillon comme consigne de pilotage.

### Conversation et saisie

| Commande                 | Pendant un Run | Usage                                                                               |
| ------------------------ | -------------- | ----------------------------------------------------------------------------------- |
| `/new`                   | Non            | Démarre une conversation en conservant l’historique enregistré.                     |
| `/btw [question]`        | Oui            | Ouvre une conversation parallèle temporaire.                                        |
| `/resume [thread-id]`    | Non            | Recherche, prévisualise, nomme ou rouvre une conversation enregistrée.              |
| `/history`               | Non            | Parcourt les messages conservés ; également accessible par Ctrl+T.                  |
| `/notes`                 | Non            | Lit les notes enregistrées dans la limite du budget d’affichage.                    |
| `/goal task description` | Non            | Lance un travail guidé par un objectif avec vérifications et continuations bornées. |
| `/attach path`           | Oui            | Ajoute un fichier ou une image au brouillon.                                        |
| `/paste-image`           | Oui            | Lit une image dans le presse-papiers de l’hôte du TUI.                              |
| `/recover`               | Non            | Récupère une requête non envoyée.                                                   |
| `/review request-id`     | Non            | Examine une demande en attente par rapport à la continuation sélectionnée.          |
| `/steer message`         | Oui            | Envoie une consigne à une opération racine pilotable.                               |
| `/cancel`                | Oui            | Arrête le Run actif.                                                                |
| `/quit`, `/exit`         | Oui            | Quitte le TUI et conserve l’état enregistré de la conversation.                     |

`/steer` préserve le message qui suit la commande, guillemets et sauts de ligne compris. Le pilotage suit `input.steering_mode` au niveau global : interruption immédiate ou transmission coopérative par défaut, ou `queued` pour attendre le prochain point sûr. `/cancel` suspend également les réveils automatiques de fin d’outil jusqu’à la prochaine entrée. Pour annuler un outil séparément, utilisez la commande correspondante.

### Sélection du Model et de l’environnement

| Commande                               | Pendant un Run | Usage                                                                                                |
| -------------------------------------- | -------------- | ---------------------------------------------------------------------------------------------------- |
| `/agent [agent-id]`                    | Non            | Sélectionne un Agent, son Model, ses instructions et ses outils.                                     |
| `/model [model-id\|default\|defaults]` | Non            | Remplace le Model, rétablit la valeur par défaut ou règle la compréhension globale des médias.       |
| `/fast [on\|off\|ultrafast\|reset]`    | Non            | Règle Fast ou Ultrafast pour la session courante.                                                    |
| `/pro [on\|off\|reset]`                | Non            | Choisit le raisonnement Pro ou Standard, ou hérite du Model.                                         |
| `/thinking [level]`                    | Non            | Choisit un niveau de raisonnement pris en charge par le Model.                                       |
| `/environment [mode]`                  | Non            | Change le mode d’exécution locale des prochains tours.                                               |
| `/import`                              | Non            | Prévisualise les sous-agents externes et, éventuellement, les active avec héritage depuis le parent. |
| `/config`                              | Non            | Localise les fichiers de configuration.                                                              |

`/model` mémorise le remplacement du Model pour le Project. `default` efface le remplacement de session et le choix mémorisé. `defaults` ouvre l’éditeur global de compréhension des médias avec les options d’enregistrement et d’annulation. Les réglages Fast restent propres à la session.

`/thinking` et son autocomplétion utilisent les choix pris en charge par le Model sélectionné. `default` hérite de la configuration. Selon l’adaptateur, les niveaux explicites incluent `off`, `minimal`, `low`, `medium`, `high`, `xhigh` et `max`. Pour un modèle inconnu, seul `default` est proposé, accompagné d’une explication. Les niveaux non pris en charge sont refusés.

`/environment` accepte `full-control`, `envd`, `desktop` ou `sandbox` selon la plateforme. `envd` et `desktop` préparent le runtime avant de mettre à jour le profil du prochain tour du Thread courant. Les réglages globaux des nouvelles conversations restent inchangés. Un échec conserve la sélection précédente.

### État et affichage

| Commande                                                                    | Pendant un Run | Usage                                                                                                                           |
| --------------------------------------------------------------------------- | -------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `/help [command]`, `/?`                                                     | Oui            | Affiche l’aide et les raccourcis.                                                                                               |
| `/mode [concise\|detailed]`                                                 | Oui            | Change le niveau de détail de l’affichage du TUI (`concise` ou `detailed`).                                                     |
| `/theme [auto\|dark\|light]`                                                | Oui            | Change le thème du TUI.                                                                                                         |
| `/mouse [on\|off]`                                                          | Oui            | Active ou désactive la capture de la molette. `off` permet la sélection et la copie natives de texte.                           |
| `/status`                                                                   | Oui            | Inspecte le Model, le contexte, l’environnement et la consommation de l’abonnement.                                             |
| `/ps`                                                                       | Oui            | Inspecte les processus observés et leur dernier état signalé.                                                                   |
| `/executions [offset\|cancel execution-id]`                                 | Oui            | Parcourt les exécutions d’outils conservées ou demande leur annulation.                                                         |
| `/questions [list\|answer execution-id answers-json\|dismiss execution-id]` | Oui            | Ouvre la carte de questions asynchrones ou le sélecteur. Les sous-commandes listent les questions, y répondent ou les écartent. |
| `/subagents [execution-id\|next]`                                           | Oui            | Inspecte les exécutions enfants et leurs sorties conservées.                                                                    |
| `/usage [all\|root\|subagents\|details\|subscription\|accounts\|reset]`     | Oui            | Consulte la consommation du Thread, les limites d’abonnement, les comptes ou les crédits de réinitialisation Codex confirmés.   |

**F3** ou **Alt+Q** ouvre la même interface de questions que `/questions` sans arguments, même pendant un Run. `/questions list` affiche les identifiants d’exécution et les commandes de réponse à copier. Par exemple, `/questions answer exec-id ["Option label",["First choice","Second choice"]]` répond à une question à choix unique suivie d’une question à choix multiples. `/questions dismiss exec-id` ferme la demande sans réveiller l’Agent.

`/usage details` attribue la consommation aux Runs ; `all`, `root` et `subagents` choisissent son périmètre. Les limites de l’abonnement sont distinctes des totaux de jetons et de coût du Thread. `/executions` lit l’état local au processus sans consommer les résultats. `cancel execution-id` demande l’annulation de l’exécution conservée. Voir les [commandes d’exécution d’outils](webui.md#tool-executions-and-immediate-steering).

## Actions à conséquences et limites

| Action                               | Avant de l’utiliser                                                                                                                                          |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `plugin uninstall`                   | Sauvegardez les modifications locales du plugin : la suppression est immédiate.                                                                              |
| `auth key delete --yes`              | Vérifiez la référence, car cette option saute l’invite.                                                                                                      |
| `update`, `envd update`              | L’installation se lance sans deuxième confirmation. Si un avis de mise à jour s’affiche, lancez `a13n-harness-ui update` pour installer la nouvelle version. |
| `import subagents --apply`           | Vérifiez d’abord l’aperçu : cette option écrit les fichiers importés.                                                                                        |
| `run`                                | S’exécute toujours sans supervision. Traitez les décisions en attente dans une interface interactive.                                                        |
| `webui --dangerous-skip-permissions` | Désactive uniquement l’authentification HTTP de la WebUI. Les contrôles de permissions des outils de l’Agent s’appliquent toujours.                          |

## Guides par tâche

- [Configuration initiale](setup.md) : connectez un Model et envoyez une première requête.
- [Configuration](configuration.md) : repérez les fichiers, modifiez les ressources et validez les changements.
- [Modèles et authentification](models-and-authentication.md) : choisissez les routes et gérez les identifiants.
- [MCP](mcp.md) et [compétences et plugins de contenu](skills-and-content-plugins.md) : ajoutez des intégrations.
- [Utiliser le TUI](everyday-use.md) : rédigez des entrées, inspectez l’historique et traitez les décisions.
- [Agent Client Protocol](agent-client-protocol.md) : connectez Zed, JetBrains ou d’autres clients ACP v1 sans interface via stdio.
- [Automatisation et dépannage](automation-and-troubleshooting.md) : inspectez les résultats, diagnostiquez les échecs et reprenez le travail enregistré.
