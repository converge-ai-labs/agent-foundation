---
title: Agents et sous-agents
description: Définissez des Agents personnalisés en YAML et des sous-agents légers en Markdown, avec leurs consignes, leurs modèles dédiés ou hérités et leurs permissions d’outils.
---

Un **Agent** (`agents/*.yaml`) associe un Model à des instructions, à des capacités et, si nécessaire, à des sous-agents. Commencez par un Agent racine, puis ajoutez des sous-agents intégrés, dynamiques ou personnalisés pour déléguer des tâches ciblées.

## Créer un Agent à partir de fichiers

Exécutez `a13n-harness-ui config path` pour localiser le répertoire de configuration (généralement `~/.a13n-harness-ui/`).

1. **Créez un Model** ou réutilisez l’identifiant d’un Model déjà [configuré](setup.md) :

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. **Créez l’Agent racine** dans `agents/coder.yaml` :

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **Validez la configuration et lancez Harness UI :**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

Pour en faire l’Agent par défaut, définissez `defaults: {agent: agent-coder}` dans `a13n-harness-ui.yaml`.

## Ajouter un Agent ACP externe

Dans l’assistant de configuration de WebUI, ouvrez **External CLI agents (ACP)** et choisissez Antigravity, Claude Code, Codex ou un autre préréglage. Vous pouvez aussi ajouter un Agent ACP dans **Settings → Agents** ou lancer `a13n-harness-ui setup` dans un terminal. Installez la [CLI Antigravity](https://antigravity.google/docs/getting-started?tab=cli) sur l’hôte de Harness UI pour utiliser `agy acp`.

Pour Claude Code et Codex, un adaptateur installé dans le `PATH` de l’hôte est prioritaire. Quand **Can run with npx** s’affiche, sélectionnez **Check connection** pour lancer l’adaptateur. La première vérification peut télécharger le paquet et prendre quelques minutes. Les deux adaptateurs incluent leur CLI respective. Celui de Claude Code demande Node.js 22 ou une version ultérieure.

| Préréglage                                                             | Installer l’adaptateur sur l’hôte de Harness UI        | Exécutable ACP     |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

Si vous avez installé un ancien adaptateur `@zed-industries`, remplacez-le par le paquet correspondant ci-dessus. Les noms des exécutables n’ont pas changé : l’ancien adaptateur présent dans le `PATH` passe toujours avant `npx`. Si votre ressource fixe une commande personnalisée pour l’ancien paquet, mettez-la à jour ou supprimez-la pour revenir à la détection par préréglage. Consultez les instructions de connexion affichées par la vérification. Si la vérification ou la connexion prend trop de temps, sélectionnez **Cancel**, puis **Check again** pour voir l’état actuel de la CLI. Lancez les commandes de connexion sur l’hôte de Harness UI, dans PowerShell sous Windows. Si la connexion terminal exige d’autres variables d’environnement, suivez les instructions propres à l’adaptateur.

L’adaptateur actuel de Claude Code applique les règles de Claude pour les instructions de projet. Si le projet contient les deux fichiers et que vous souhaitez que Claude lise `AGENTS.md` en plus de `CLAUDE.md`, ajoutez `@AGENTS.md` à `CLAUDE.md`.

## Définir les options par défaut d’un Agent ACP externe

Dans WebUI, ouvrez **Settings → Agents**, sélectionnez l’Agent ACP enregistré, puis sélectionnez **Load options** sous **Default options**. Le catalogue utilise l’espace de travail du projet par défaut, qui peut fournir ses propres identifiants même si la vérification sur l’hôte vous demande de vous connecter. Changer de modèle actualise les options qui en dépendent, comme le niveau de raisonnement. Pour supprimer un réglage, sélectionnez **Agent default**, puis enregistrez.

Vous pouvez également modifier `default_options` dans la ressource sous `acp_agents/`. Utilisez les identifiants et les valeurs que renvoie l’Agent, par exemple :

```yaml
default_options:
  mode: plan
```

Ces valeurs deviennent les réglages initiaux des nouvelles sessions dans WebUI et le terminal, y compris celles des workers. Les choix propres à une conversation sont prioritaires, et les conversations dans lesquelles un message a déjà été envoyé conservent leurs choix. Si l’Agent ne propose plus un réglage par défaut, une nouvelle session utilise la valeur actuelle de cette option côté pair ACP.

## Sous-agents intégrés

Harness UI fournit trois sous-agents intégrés, configurés dans votre **YAML racine** (`a13n-harness-ui.yaml`) :

| Nom             | Rôle                                                                      |
| --------------- | ------------------------------------------------------------------------- |
| `explorer`      | Repérer les implémentations et indiquer où les trouver dans les fichiers. |
| `code-reviewer` | Examiner les modifications et signaler les défauts importants.            |
| `executor`      | Mener à bien une tâche délimitée dont le résultat attendu est clair.      |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

Les sous-agents intégrés héritent du Model, des capacités et des outils visibles de leur parent. Examinez-les avec `a13n-harness-ui config subagents`. Pour réserver un rôle intégré à un Agent en particulier, ajoutez `- markdown: subagent-builtin-explorer` à la liste `subagents` de cet Agent.

## Sous-agents dynamiques et transmission des résultats

Activez `spawn_subagent` pour que les conversations racines puissent créer à la demande des sous-agents dédiés à une tâche, sans leur propre niveau de délégation, et qui utilisent le Model de la conversation en cours :

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- Les sous-agents déclarés et dynamiques peuvent utiliser le Model effectivement sélectionné par le parent même si `agent_creation.allowed_models` est vide. Ajoutez des identifiants de Model à `allowed_models` pour rendre d’autres Models disponibles. Pour utiliser un autre Model lorsque `spawn_subagent` ne précise pas `model`, définissez `agent_creation.default_model` à l’un de ces identifiants.
- Dans **When to use** d’un Model ou d’un Agent, décrivez les tâches auxquelles il convient. Le parent voit ces indications lorsqu’il choisit un Model pour un sous-agent dynamique ou délègue à un Agent déclaré.
- Les sous-agents dynamiques héritent des outils et de l’environnement du parent, démarrent avec un historique vide et lui renvoient automatiquement leur résultat final.
- Les Agents gèrent les sous-agents en cours avec `subagent_info`, `wait_subagent`, `steer_subagent` et `resume_subagent`.

## Définir un sous-agent en Markdown

Utilisez un fichier Markdown dans `subagents/` pour un sous-agent qui partage le Model et les capacités de son parent, mais doit suivre des instructions ciblées ou n’accéder qu’à certains outils :

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

Référencez-le dans `agents/coder.yaml` :

```yaml
subagents:
  - markdown: subagent-investigator
```

## Réutiliser un Agent comme sous-agent

Si un sous-agent a besoin de son propre Model, de ses propres capacités ou de ses propres serveurs MCP, définissez-le comme un Agent ordinaire dans `agents/*.yaml` et référencez son identifiant. Son `name` et ses `instructions` viennent du fichier de l’Agent :

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## Instructions et consignes

- **`instructions` :** se définit dans le YAML de l’Agent.
- **`AGENTS.md` global :** se place dans le répertoire de configuration de Harness UI. Il est injecté dans les conversations racines et enfants.
- **`AGENTS.md` du projet :** est découvert automatiquement à partir de la racine active de l’espace de travail.

## Groupes de recherche d’outils

Lorsqu’un Agent dispose de nombreux outils, par exemple avec des serveurs MCP volumineux, configurez des groupes `tool_search` sur l’Agent. Les schémas d’outils sont chargés quand l’Agent les recherche, ce qui réduit le nombre de tokens dans les instructions envoyées au modèle sans changer les permissions des outils.

Pour regrouper les outils de l’hôte, choisissez **Navigateur** ou **Planifications** sous **Outils de l’hôte**. Chaque domaine a son propre groupe, sans autre source. Le groupe apparaît uniquement dans les exécutions racines où ces outils sont disponibles. Par exemple, `tool_search.groups.web: {description: Browser automation, host: browser}` crée le groupe `web` pour le navigateur. Dans une liste `tools` explicite, utilisez des noms comme `web__browser_observe`.

## Référence des fichiers Agent

| Champ                            | Valeur par défaut | Rôle                                                                                              |
| -------------------------------- | ----------------- | ------------------------------------------------------------------------------------------------- |
| `id`, `name`                     | Obligatoires      | Identifiant unique préfixé par `agent-` et nom affiché.                                           |
| `model`                          | Obligatoire       | Identifiant d’un Model enregistré.                                                                |
| `instructions`                   | `""`              | Consignes qui définissent le rôle de l’Agent.                                                     |
| `capabilities`                   | `[]`              | Capacités activées (`dynamic_environment`, `web`, `skills`, etc.).                                |
| `tools`                          | `null`            | Liste d’autorisation facultative qui filtre les outils visibles par nom exact.                    |
| `subagents`                      | `[]`              | Liste des entrées enfants `markdown:` ou `agent:`.                                                |
| `mcp_servers`, `harness_plugins` | `null`            | Identifiants des serveurs MCP (`null` hérite des valeurs par défaut) et des plugins sélectionnés. |
| `tool_search`                    | `null`            | Configuration facultative de la découverte d’outils par groupes.                                  |
