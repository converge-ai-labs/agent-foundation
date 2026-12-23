---
title: Connecter un client ACP à Harness UI
description: Utilisez Harness UI comme agent ACP v1 dans Zed ou JetBrains, ou lancez-le depuis un autre programme via stdio sans approbations interactives.
---

`a13n-harness-ui acp` implémente l’[Agent Client Protocol (ACP)](https://agentclientprotocol.com/) v1 sur `stdin` et `stdout` sous macOS, Linux et Windows. Le processus utilise la configuration locale de Harness UI et des Threads persistants dans SQLite. Les diagnostics sont écrits sur `stderr`.

## Connecter votre éditeur

Trouvez le chemin absolu de l’exécutable avec `command -v a13n-harness-ui` sous macOS ou Linux, ou avec `(Get-Command a13n-harness-ui).Source` dans PowerShell sous Windows. Un chemin absolu fonctionne même si l’éditeur utilise un autre `PATH`.

Dans Zed, ajoutez un agent personnalisé à vos paramètres :

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Dans JetBrains AI Assistant, ajoutez un agent ACP personnalisé si votre client se configure dans `~/.jetbrains/acp.json` :

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Sélectionnez **Harness UI** dans le client. Si **Set up Harness UI** s’affiche, sélectionnez cette option pour connecter un Model et configurer un Agent dans un terminal, puis relancez la session. Vous pouvez aussi exécuter `a13n-harness-ui acp --setup` ou suivre le [guide de configuration de Harness UI](setup.md). Envoyez ensuite une courte requête. En mode interactif, Harness UI transmet à l’éditeur les demandes d’approbation d’outil avec deux choix ponctuels, **Allow once** et **Reject once**. Les règles enregistrées restent inchangées.

Pour choisir une autre arborescence de configuration, placez les options globales avant `acp` :

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

`acp` et `acp --setup` acceptent les options globales `--config`, `--data-root` et `--no-update-check`. Utilisez les mêmes chemins de configuration et de données dans l’éditeur et dans l’assistant. `--resume`, `--agent`, `--environment-mode` et `--environment-profile` sont refusées au démarrage : ACP choisit les Threads via le protocole et utilise les valeurs par défaut configurées pour l’Agent et l’environnement.

## Exécuter Harness UI depuis un autre programme

Lancez `a13n-harness-ui acp --unattended` avec des tubes pour `stdin` et `stdout`, raccordez-y un client ACP v1 et lisez les diagnostics sur `stderr` :

1. Appelez `initialize`.
2. Appelez `session/new` avec le chemin absolu `cwd` de l’espace de travail, ou `session/resume` avec l’identifiant d’une session existante et sa première racine locale enregistrée. Si la reprise échoue, l’appel renvoie une erreur sans créer de session.
3. Envoyez `session/prompt`, suivez les notifications `session/update` en attendant la réponse et utilisez `session/cancel` pour arrêter un tour actif. Attendez le résultat de fin de tour avant de considérer le texte diffusé comme définitif.

Vérifiez les identifiants locaux avec `auth/status` et les options du modèle avec `session/options`. Pour `session/new`, `session/load`, `session/resume` et `session/fork`, envoyez la liste complète `additionalDirectories` avec `cwd`. Sans cette liste, seul `cwd` est utilisé. Dans `configOptions`, sélectionnez le modèle en premier. Pour ajouter des instructions textuelles, utilisez `systemPrompt` avec `mode: "append"`. Renvoyez ces paramètres à la réouverture. Les messages acceptent les images, le son et les ressources intégrées. Harness UI ne consulte pas les liens vers les ressources.

`session/status` renvoie `open` ou `saved`. `session/load` rejoue le texte et les appels aux outils, tandis que `session/resume` reprend directement. `session/fork` ouvre une copie indépendante dans le même `cwd`. Modifiez le titre avec `session/set_title`. `session/close` arrête le tour en cours et conserve le Thread. `session/archive` le masque aussi dans la liste par défaut. Utilisez `session/list` avec `archived: "only"`, puis `session/unarchive` pour le restaurer. `session/delete` supprime définitivement le Thread.

Le mode sans supervision masque les outils qui requièrent une intervention externe ou dont la permission effective est `ask` ou `deny`. Les outils MCP configurés et les autres outils non interactifs conservent leurs permissions habituelles. Le shell reste accessible lorsqu’il est autorisé, mais l’appel échoue si la commande exige une approbation humaine. Une décision en attente enregistrée dans un Thread bloque son admission tant que vous ne l’avez pas traitée dans le TUI ou la WebUI. Pour une seule requête sans interface, utilisez [`a13n-harness-ui run`](command-reference.md#run), qui s’exécute toujours sans supervision.

## Utiliser le profil a13n

Un client ACP standard peut afficher la progression des outils, les diffs de fichiers rattachés à l’espace de travail local, les titres de session, les commandes disponibles et la consommation observée. Les clients qui prennent en charge les avis ACP, la compaction et les sous-agents peuvent demander ces fonctions lors de `initialize`.

### Inspecter la session en cours

Saisissez `/status`, `/context`, `/usage`, `/tools`, `/work`, `/subagents`, `/executions` ou `/config` dans une session interactive. Ces commandes consultent le Thread en cours sans appeler le modèle ni ajouter de message à l’historique. `/usage root` limite les totaux à l’Agent racine ; `/usage subagents` affiche ceux de ses descendants. En mode sans supervision, activez explicitement les commandes slash.

Pour inspecter la session par programmation, appelez `_a13n/inspect` avec le `sessionId` admis. Par exemple, `sections: ["context", "usage", "inventory"]` indique le taux de remplissage du contexte, la consommation cumulée observée du Thread et l’inventaire. La même requête permet de lire `transcript`, `savedOutput` et `childOutput`. Utilisez les curseurs et les cibles de sortie enregistrée renvoyés par le serveur. Vous pouvez inspecter le Thread pendant le traitement d’une requête.

### Négocier les mises à jour structurées

La réponse à `initialize` annonce `dev.a13n.harness-ui` (`version: 2`) et ses fonctionnalités. Le protocole ACP standard reste à `protocolVersion: 1`. Les clients compatibles peuvent envoyer les `clientCapabilities` suivantes lors de `initialize` :

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

Le champ `version` est facultatif dans les requêtes ; s’il est renseigné, il doit valoir `2`. `events` active `_a13n/event`, les rapports de consommation détaillés et les mises à jour de citations. Une mise à jour de citation est un `agent_message_chunk` vide qui porte le `messageId` natif du texte annoté. `contextBreakdown` ajoute le détail facultatif du nombre de caractères. `slashCommands` active les commandes locales dans les sessions sans supervision. Un client peut utiliser les mises à jour ACP standard et lire `_a13n/inspect` indépendamment de ces options.

Utilisez `usage_update` pour afficher la fenêtre de contexte actuelle et le coût cumulé connu en USD. Le champ `usage` du résultat mesure le tour en cours. Les totaux du Thread dans les métadonnées du profil distinguent la consommation de l’Agent racine de celle de ses descendants et signalent les coûts inconnus. Les fragments de rapport indiquent des variations : pour un affichage agrégé, utilisez les totaux du Thread fournis par le serveur.

Pour identifier une instruction de pilotage, fournissez un nouveau `turnId` et des `inputIds` par bloc dans l’espace de noms du profil sous `_meta` de la requête. `_a13n/input_accepted` confirme qu’une entrée a rejoint la requête principale ; `_a13n/steer` cible le tour ouvert avec `sessionId`, `turnId`, `inputId` et `text`. Ne rejouez pas l’instruction après une perte de connexion ou un résultat `delivery: "unknown"`. En cas de succès, les métadonnées du résultat identifient la réponse enregistrée via `finalMessage`, lorsque ce champ est disponible.

### Fournir des serveurs MCP propres à la session

À chaque ouverture, indiquez dans `mcpServers` les serveurs de confiance utilisant stdio, Streamable HTTP ou SSE. Utilisez HTTPS à distance. Les adresses de bouclage acceptent HTTP avec des en-têtes d’autorisation. Les serveurs démarrent à la demande pendant un Run.

**Avec `--unattended`, si vous omettez `unattendedSafeMcpServers`, tous les serveurs fournis peuvent démarrer.** Envoyez `[]` pour tous les bloquer ou indiquez les noms autorisés comme dans cet exemple. Les permissions des outils restent en vigueur et les serveurs ne peuvent pas solliciter de saisie humaine. `omittedMcpServers` indique les exclusions :

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

Utilisez séparément le [point d’accès MCP d’administration de la WebUI](http-api.md#manage-projects-threads-and-inbox-over-mcp) pour gérer les Projects, les Threads et la boîte de réception.

> [!WARNING]
> Le processus ACP s’exécute dans l’environnement configuré dans Harness UI. Les règles du sandbox de l’éditeur ne s’y appliquent pas. Fournissez uniquement des commandes MCP stdio de confiance : elles s’exécutent directement sur l’hôte ACP.
