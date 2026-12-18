---
title: Exemples de configuration courants
sidebarTitle: Exemples courants
description: Exemples YAML prêts à l’emploi pour les Agents par défaut, les budgets de raisonnement et de contexte, les passerelles, les sous-agents, la revue shell, MCP et les compétences.
---

Exécutez `a13n-harness-ui config path` pour trouver la configuration racine (`~/.a13n-harness-ui/a13n-harness-ui.yaml` par défaut). Appliquez ces exemples dans le répertoire correspondant, puis exécutez `a13n-harness-ui config validate`.

## Modifier l’Agent ou le Model par défaut, ou le budget de contexte

Définissez l’Agent par défaut des nouvelles conversations dans `a13n-harness-ui.yaml` (`defaults: {agent: agent-coder}`), enregistrez une clé d’API (`a13n-harness-ui auth key set key-primary`), puis ajoutez un fichier Model sous `models/` :

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  credential_ref: key-primary # or env: OPENAI_API_KEY
settings:
  thinking: high
model_characteristics:
  context_window_tokens: 128000
  proactive_context_management_threshold: 0.65
  compact_threshold: 0.90
```

Renseignez `model: model-primary` dans le YAML de l’Agent (`agents/coder.yaml`). Si le Project a mémorisé un autre Model, exécutez `/model default` dans le TUI.

## Connecter une passerelle compatible OpenAI

Utilisez `openai-chat:` (ou `openai-responses:` si la passerelle le prend en charge). Renseignez son URL dans `model_configuration.base_url` :

```yaml title="models/compatible.yaml"
schema_version: "1"
kind: model
id: model-compatible
name: Compatible API
route: openai-chat:your-model-id
authentication:
  kind: api_key
  credential_ref: key-compatible
model_configuration:
  base_url: https://api.example.com/v1
settings: {}
```

## Configurer la revue des commandes shell

Demandez à un Model chargé de la revue (ou à TypeSafe Jev) d’évaluer les appels `environment.shell_exec` avant leur exécution, dans le Run racine comme dans ses enfants (voir le [raccourci de configuration](configuration.md#shell-review-shortcut)) :

```yaml title="a13n-harness-ui.yaml — merge into security"
security:
  shell_review:
    enable: true
    risk_threshold: extra_high
    model: model-review
    on_flagged: approval_required
    on_error: allow
```

Pour utiliser TypeSafe Jev comme `model-review`, enregistrez un Model avec `route: typesafe:jev-latest` et `authentication: {kind: api_key, env: TYPESAFE_API_KEY}`.

## Utiliser les annotations des outils MCP pour les approbations

Ajoutez la capacité de gestion des permissions à l’Agent pour demander une approbation avant l’appel d’un outil marqué comme destructeur par le serveur MCP. Si l’Agent dispose déjà d’une `ToolPermissionsCapability`, ajoutez le réglage à la capacité existante :

```yaml
capabilities:
  - capability: ToolPermissionsCapability
    configuration:
      respect_mcp_annotations: true
```

Ce réglage vaut `false` par défaut. Une fois activé, les permissions héritées autorisent les outils marqués `readOnlyHint: true` et demandent une approbation pour les outils marqués `destructiveHint: true`, sauf s’ils sont aussi marqués en lecture seule. Les autres outils conservent les réglages par défaut de leur source. Les annotations du serveur sont indicatives : imposez votre politique avec des règles explicites.

## Activer les sous-agents intégrés, les serveurs MCP et les compétences

- **Sous-agents intégrés (`explorer`, `code-reviewer`, `executor`) :** ajoutez `subagents: {include: [explorer, code-reviewer]}` à `a13n-harness-ui.yaml`. `[]` désactive l’inclusion automatique. Vérifiez le résultat avec `a13n-harness-ui config subagents --format json`.
- **Serveur MCP et compétences d’un Agent :** enregistrez `mcp/docs.yaml` (voir le [guide MCP](mcp.md)) et ajoutez `mcp_servers` et `skills` au YAML de l’Agent. Placez les fichiers `SKILL.md` sous `.agents/skills/<name>/` (voir les [compétences](skills-and-content-plugins.md)) :

```yaml title="agents/coder.yaml — merge into existing Agent"
mcp_servers: [mcp-docs]
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: true}
  - capability: skills
    configuration: {}
```

## Régler l’affichage, les délais des outils et les Projects à plusieurs racines

```yaml title="a13n-harness-ui.yaml — merge into display and tools"
display:
  theme: dark
  mode: detailed
  show_status: true
  max_tool_result_lines: 15
  max_tool_argument_chars: 8192
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  interaction_timeout_seconds: 300
  enable_codeact: true
```

Pour un espace de travail qui couvre plusieurs dépôts, définissez les racines dans l’ordre voulu dans `projects/*.yaml` (voir les [Projects](environments-and-projects.md#project-file-reference)). Si une modification ne s’applique pas, vérifiez `config path`, exécutez `config validate`, cherchez les réglages prioritaires avec `/status`, puis démarrez un nouveau Run. Une modification invalide laisse la configuration précédente active : conservez le répertoire de données.
