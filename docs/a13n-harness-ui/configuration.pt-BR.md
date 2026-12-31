---
title: Referência de configuração
description: Consulte o a13n-harness-ui.yaml principal, os diretórios de recursos, a ordem de precedência, as ferramentas integradas, a memória e as opções do servidor WebUI.
---

O Harness UI lê um arquivo de configuração principal (`a13n-harness-ui.yaml`) e os diretórios de recursos ao lado dele (`models/`, `agents/`, `projects/`, `devices/`, `mcp_servers/`, `subagents/`, `web_providers/`).

## Localize e valide seus arquivos

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

Caminho padrão: `~/.a13n-harness-ui/a13n-harness-ui.yaml`. Passe `--config /path/to/a13n-harness-ui.yaml` antes do subcomando para usar outra árvore de configuração.

`config path` resolve os caminhos sem ler o YAML. `config validate` verifica os arquivos selecionados e as extensões instaladas. Nenhum dos comandos inicia o App, importa credenciais ou altera o diretório de dados. `config show` e `config subagents` iniciam o App e leem a configuração aceita.

| Diretório ou arquivo         | Configura                                                                                                            |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `models/*.yaml`              | [Conexões com provedores, credenciais e parâmetros de requisição](models-and-authentication.md#model-file-reference) |
| `agents/*.yaml`              | [Instruções, seleção de modelo, capacidades e subagentes](agents-and-subagents.md#agent-file-reference)              |
| `web_providers/*.yaml`       | [Contas reutilizáveis para busca e extração no host](native-and-web-tools.md#web-provider-accounts)                  |
| `subscription_groups/*.yaml` | [Grupos ordenados de contas de assinatura](models-and-authentication.md#account-store-locations)                     |
| `projects/*.yaml`            | [Diretórios de trabalho, vínculos com dispositivos e padrões](environments-and-projects.md#project-file-reference)   |
| `devices/*.yaml`             | [Conexões com dispositivos Envd remotos](environments-and-projects.md#add-device-bindings)                           |
| `mcp/*.yaml`                 | [Definições de servidores MCP](mcp.md#mcp-field-reference)                                                           |
| `subagents/*.md`             | [Subagentes simples em Markdown](agents-and-subagents.md#write-a-markdown-subagent)                                  |
| `AGENTS.md`                  | [Instruções globais para agentes](agents-and-subagents.md#instructions-and-guidance)                                 |

## Precedência e aplicação das alterações

Novas conversas escolhem os valores na seguinte ordem: **escolha explícita na CLI ou na interface → padrões do projeto → padrões do agente → `defaults` no YAML principal**. Cada execução usa a configuração que recebeu ao iniciar. Alterações valem a partir da próxima execução.

O Harness UI usa `run_configuration.private_network_access: allow_local` por padrão para que os chats nativos acessem modelos e ferramentas locais. Defina o valor raiz como `deny` para limitar conexões diretas a endereços públicos. Um recurso YAML de Agent pode definir `private_network_access` no nível superior. O mesmo campo na configuração da Thread tem prioridade; use `null` para herdar o valor. As alterações valem para Runs posteriores.

## Arquivo principal mínimo

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## Ferramentas e subagentes integrados

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact`: controles globais que afetam tanto a seleção automática quanto a seleção explícita do agente.
- `tools.ask_user_question_mode`: `async` (padrão) permite que agentes interativos continuem trabalhando enquanto você responde na [WebUI](webui.md#pending-questions-approvals-and-external-results) ou [no terminal](everyday-use.md#approvals-and-questions). Use `sync` para pausar a execução ao fazer uma pergunta. Na WebUI, altere o modo em **Configurações → Conversas**.
- `tools.execution`: Com `mode: auto` (padrão), ferramentas compatíveis do host, como CodeAct e chamadas MCP posteriores, passam para segundo plano após cinco segundos. Isso vale para agentes nativos e ACP. Com `mode: inline`, o agente continua aguardando; comandos Shell baseados em processos ainda passam para segundo plano após `foreground_wait_seconds`.
- `input.steering_mode`: `immediate` (padrão) interrompe a geração do modelo ou libera esperas de ferramentas compatíveis; `queued` entrega a orientação no próximo ponto seguro.
- `agent_creation`: controla agentes e modelos permitidos ou padrão para criações iniciadas por agentes. Ao carregar a configuração, as chaves legadas `subagents.dynamic.{allowed_models, default_model}` continuam a ser incorporadas em `agent_creation`, com verificação de conflitos. Ao salvar pela WebUI, a configuração é migrada automaticamente.

O YAML de modelos, agentes nativos e agentes ACP aceita `description` opcional de até 2048 caracteres. Descreva as tarefas para as quais o recurso é indicado. Coloque as instruções de execução do agente no campo `instructions`.

## Atalho para revisão de shell

Ative a revisão automática por LLM de chamadas de `environment.shell_exec` nas execuções principais e subordinadas:

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

Consulte [Configure a revisão de shell](configuration-recipes.md#configure-shell-review) para ver os limiares de aprovação e como vincular o Codex Guardian.

## Recuperação de contexto

A recuperação automática de contexto vem ativada. Quando o limite da janela de contexto do provedor é excedido, ela pode atuar sem depender da compactação preventiva.

## Configurações de exibição

Ajuste as preferências de exibição e os sons de notificação da instância em `a13n-harness-ui.yaml` ou em **Configurações → Geral**.

Defina as opções da caixa de entrada da instância (`inbox.enabled` e `inbox.auto_mark_read`, ambas `true` por padrão) em `a13n-harness-ui.yaml` ou em **Configurações → Conversas → Caixa de entrada**. Veja o que cada controle faz em [Leia sua caixa de entrada](webui.md#read-your-inbox).

## Sugestões de próximas mensagens

Abra **Configurações → Conversas → Contexto e sugestões** e ative **Sugerir próximas mensagens**. Depois de uma resposta, pode aparecer uma sugestão no campo de mensagem vazio. Pressione Tab para inseri-la ou Esc para descartá-la. Você decide se quer enviá-la.

As conversas nativas usam o modelo e o contexto da última resposta. Para conversas ACP, escolha um **Modelo de sugestões ACP**. O Harness UI envia ao modelo um trecho curto da conversa, um resumo do tópico e das tarefas e trechos selecionados da memória ativada. Se a conversa não tiver texto escrito pelo usuário, o modelo também recebe um trecho curto das orientações globais para ajudar na escolha do idioma. Ative **Sugerir próximas mensagens nos workers do coordenador** para receber sugestões nessas conversas também. Essas opções correspondem a `input_prediction.enabled`, `input_prediction.model` e `input_prediction.include_workers` em `a13n-harness-ui.yaml`.

## Títulos de conversas

Abra **Configurações → Conversas → Títulos de conversas** para escolher o modelo de títulos ou dar instruções, como “Use inglês e escreva títulos de até quatro palavras”. As mesmas instruções (`chat_title_instructions` em `a13n-harness-ui.yaml`) valem para novas conversas e **Renomear conversa → Gerar título**. A opção **Gerar título** continua disponível quando a geração automática está desativada.

Ao gerar um título, o Harness UI envia ao modelo até 4.000 caracteres do `AGENTS.md` global como referência. Sem instruções personalizadas, o título segue o idioma das mensagens. A preferência global de idioma só é usada quando não é possível identificar o idioma, como no envio de uma imagem sem texto.

As sugestões de URL para títulos de chat usam apenas destinos públicos e respeitam as regras de host do Run, mesmo quando ele permite acesso à rede privada.

## Retenção de chats

O Harness UI arquiva chats elegíveis após 30 dias de inatividade e exclui permanentemente chats arquivados elegíveis após 7 dias. Altere esses prazos em **Settings → Chats → Chat retention** ou use `thread_retention.archive_after_days` e `thread_retention.delete_after_archive_days` no YAML raiz. Cada opção aceita um número inteiro positivo de dias ou `never`. A política salva passa a valer no próximo ciclo de manutenção.

Chats fixados ou marcados com estrela, itens em aberto em **Needs you**, compartilhamentos diretos ativos, rascunhos não enviados, chats associados a agendamentos e trabalhos em andamento ficam protegidos. Confira o prazo restante em **Archived chats**. Restaurar um chat reinicia seu prazo de inatividade.

## Memória em arquivos

Ative a memória persistente global e de projeto em Markdown em `memory/`:

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

Consulte os arquivos de memória e o histórico de organização no painel **Memória** da WebUI.

## Análise de mídia e entrada por voz

- `media_understanding` (`image`, `audio`, `video`): IDs de modelos cadastrados para uso alternativo quando o modelo ativo não aceita aquele tipo de mídia nativamente. Consulte [Padrões de análise de mídia](models-and-authentication.md#media-understanding-defaults).
- `dictation`: configure o ditado com assinatura Codex ou um modelo com entrada de áudio em **Configurações → Conversas → Ditado**. Consulte [Entrada por voz](webui.md#voice-input).

## Runtime local do Envd

Em `envd:` no `a13n-harness-ui.yaml`, configure o executável `a13n-envd` gerenciado ou personalizado, o Computer Use local (`computer_use: true`) e o intervalo de monitoramento de recursos (`monitoring_interval_seconds: 60`, faixa de 10 a 60). Consulte [Gerencie o Envd local](environments-and-projects.md#manage-local-envd).

## Navegador do host

Altere o caminho do executável Chromium ou as opções de sandbox em `browser:` no `a13n-harness-ui.yaml`. Consulte [Navegador do host](host-browser.md).

## Origens permitidas da WebUI

Defina os endereços `Host` e `Origin` aceitos quando a WebUI rodar atrás de um proxy reverso:

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

O padrão `[]` aceita apenas o endereço em que o servidor escuta; `["*"]` permite qualquer origem. Consulte [Proxies reversos](running-webui.md#reverse-proxies-and-public-addresses).

## Bot da WebUI

Configure o Bot opcional de funcionamento contínuo em `webui.bot:` no `a13n-harness-ui.yaml`. Consulte [Bot](bot.md).

## Sessões MCP gerenciadas pelo host

- `mcp.host_owned_servers`: lista de IDs de servidores MCP cujos clientes permanecem ativos entre execuções.
- `mcp.protocol_overrides`: mapeamento de IDs de servidores para `auto`, `legacy` ou `2026-07-28`.

## Armazenamento de objetos

O Harness UI mantém automaticamente um armazenamento local de objetos por thread (`ObjectStoreSettings` em `HarnessUiSettings` quando incorporado a outro aplicativo). Assim, mídias e saídas grandes podem ser reutilizadas entre chamadas de ferramenta com `object_ref_tools`, sem repetir dados em base64 no histórico enviado ao modelo.

## Retenção de detalhes dos subagentes

Por padrão, o Harness UI mantém por sete dias o histórico detalhado e o ponto de retomada de um subagente cuja execução já terminou. Depois desse prazo, ainda é possível consultar o status, eventuais falhas e a resposta final salva. Para continuar o trabalho, delegue a um novo subagente e forneça a resposta salva como contexto.

No arquivo YAML raiz, defina um número inteiro positivo de dias ou use `"never"` para desativar a expiração. Reinicie o Harness UI para aplicar a alteração.

```yaml
process:
  subagent_detail_retention_days: "never"
```
