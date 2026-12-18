---
title: Receitas comuns de configuração
sidebarTitle: Receitas comuns
description: Exemplos YAML para definir agentes padrão, ajustar raciocínio e limites de contexto, conectar gateways, configurar subagentes, revisão de shell, MCP e Skills no Harness UI.
---

Execute `a13n-harness-ui config path` para localizar o YAML principal (por padrão, `~/.a13n-harness-ui/a13n-harness-ui.yaml`). Aplique as receitas a seguir usando esse diretório como base e confira a configuração com `a13n-harness-ui config validate`.

## Mude o agente ou modelo padrão ou o limite de contexto

Defina em `a13n-harness-ui.yaml` o agente padrão para novas conversas (`defaults: {agent: agent-coder}`). Cadastre uma chave de API (`a13n-harness-ui auth key set key-primary`) e salve um arquivo de modelo em `models/`:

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

Defina `model: model-primary` no YAML do agente (`agents/coder.yaml`). Na TUI, execute `/model default` se o projeto tiver guardado uma escolha de modelo diferente.

## Conecte um gateway compatível com OpenAI

Use `openai-chat:` (ou `openai-responses:` se o gateway for compatível) e defina a URL do endpoint em `model_configuration.base_url`:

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

## Configure a revisão de shell

Use um modelo revisor (ou o TypeSafe Jev) para avaliar chamadas de `environment.shell_exec` antes da execução, tanto nas execuções principais quanto nas subordinadas. Consulte o [Atalho para revisão de shell](configuration.md#shell-review-shortcut):

```yaml title="a13n-harness-ui.yaml — merge into security"
security:
  shell_review:
    enable: true
    risk_threshold: extra_high
    model: model-review
    on_flagged: approval_required
    on_error: allow
```

Para usar TypeSafe Jev como `model-review`, salve um modelo com `route: typesafe:jev-latest` e `authentication: {kind: api_key, env: TYPESAFE_API_KEY}`.

## Use anotações de ferramentas MCP para aprovações

Adicione ao agente a capacidade de permissões para pedir aprovação quando o servidor MCP marcar uma ferramenta como destrutiva. Se o agente já tiver `ToolPermissionsCapability`, acrescente a opção à capacidade existente:

```yaml
capabilities:
  - capability: ToolPermissionsCapability
    configuration:
      respect_mcp_annotations: true
```

O padrão é `false`. Quando a opção está ativa, as permissões herdadas permitem ferramentas marcadas com `readOnlyHint: true` e pedem aprovação para ferramentas marcadas com `destructiveHint: true`, exceto quando também estão marcadas como somente leitura. As demais ferramentas mantêm os padrões da origem. As anotações do servidor servem como indicações; defina regras explícitas para impor sua política.

## Ative subagentes integrados, servidores MCP e Skills

- **Subagentes integrados (`explorer`, `code-reviewer`, `executor`):** acrescente `subagents: {include: [explorer, code-reviewer]}` a `a13n-harness-ui.yaml`. Use `[]` para desativar a inclusão automática e `a13n-harness-ui config subagents --format json` para conferir a lista efetiva.
- **Servidor MCP e Skills de um agente:** registre `mcp/docs.yaml` (consulte o [Guia de MCP](mcp.md)) e acrescente `mcp_servers` e `skills` ao YAML do agente. Salve os arquivos `SKILL.md` em `.agents/skills/<name>/`, conforme o [Guia de Skills](skills-and-content-plugins.md):

```yaml title="agents/coder.yaml — merge into existing Agent"
mcp_servers: [mcp-docs]
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: true}
  - capability: skills
    configuration: {}
```

## Ajuste a tela, os limites de tempo das ferramentas e os projetos com várias raízes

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

Para workspaces com vários repositórios, defina os diretórios raiz em ordem em `projects/*.yaml` (consulte [Projetos](environments-and-projects.md#project-file-reference)). Se uma edição não surtir efeito, confira `config path`, execute `config validate`, consulte `/status` para identificar sobrescritas e inicie uma nova execução. Edições inválidas mantêm a última configuração aceita; preserve o diretório de dados.
