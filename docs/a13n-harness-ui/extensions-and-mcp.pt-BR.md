---
title: Ferramentas e tipos de extensão
description: Compare Skills, Content Plugins, servidores MCP, conectores e plugins Python do Harness para escolher como ampliar sua bancada.
---

Para adicionar uma ferramenta a um agente, identifique quem fornece o recurso. A maioria dos recursos integrados são **capacidades** selecionadas no YAML do agente. Servidores externos usam **MCP**. O ambiente define onde as operações de arquivos e de shell são executadas.

| Para…                                           | Configure…                         | Consulte…                                                     |
| ----------------------------------------------- | ---------------------------------- | ------------------------------------------------------------- |
| Ler arquivos ou executar comandos               | `dynamic_environment` no agente    | [Arquivos e shell](#files-and-shell)                          |
| Buscar ou gerar imagens pelo provedor do modelo | Capacidades de ferramentas nativas | [Ferramentas nativas](native-and-web-tools.md)                |
| Conectar um servidor externo de ferramentas     | Um recurso MCP e sua seleção       | [Configuração de MCP](mcp.md)                                 |
| Adicionar instruções escritas reutilizáveis     | Skills ou subagentes em Markdown   | [Skills e Content Plugins](skills-and-content-plugins.md)     |
| Mudar a máquina de execução ou o isolamento     | Um perfil de ambiente              | [Ambientes](environments-and-projects.md)                     |
| Adicionar middleware Python instalado           | Um recurso de plugin do Harness    | [Arquivos de plugin](#harness-plugin-and-run-extension-files) |

Para contas que valem em toda a instância da WebUI, use [Conectores](connectors.md). Integrações específicas, como GitHub, têm configuração privada de conta e são incluídas automaticamente em novas execuções principais da WebUI. O SDK de conectores oferece suporte a MCP remoto para desenvolvedores. Para cadastrar um servidor MCP genérico, use a configuração própria de MCP. Servidores MCP definidos em arquivos continuam sendo recursos que você seleciona explicitamente no agente, inclusive no terminal.

## Capacidades do agente

Use um [Agente](agents-and-subagents.md#create-an-agent-from-files) existente. Execute `a13n-harness-ui config path` para localizar a árvore de configuração. Edite o arquivo correspondente em `agents/`, no mesmo diretório do YAML principal identificado como `configuration_path`.

1. Adicione a entrada necessária à lista `capabilities` do agente. Se a capacidade já estiver na lista, atualize a entrada existente e preserve as demais.
2. Coloque as opções dessa capacidade no bloco `configuration` da própria entrada.
3. Execute `a13n-harness-ui config validate`. Confira `capability_warnings` e `valid`. O Harness UI pode ignorar uma capacidade comum indisponível ou inválida e continuar usando o restante da configuração.
4. Inicie uma conversa com o agente e peça que use o recurso. Inspecione o resultado da ferramenta para confirmar a conectividade e a compatibilidade do modelo.

Cada capacidade instalada define o schema de suas opções. O YAML seleciona a implementação pela chave de catálogo; a instalação do código Python ocorre separadamente, sem importação de módulos arbitrários pelo YAML. Capacidades de permissão e revisão ficam fora do seletor comum. Configure a revisão de shell pelo atalho no YAML principal indicado abaixo. Políticas de permissão definidas explicitamente continuam compatíveis.

### Arquivos e shell

Acrescente este trecho ao arquivo do agente:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

Selecione um [Ambiente](environments-and-projects.md) com as operações de arquivo ou shell necessárias. Peça ao agente para listar o diretório de trabalho antes de solicitar alterações. As ferramentas exigem tanto a capacidade quanto um ambiente compatível com a operação. Os controles no YAML principal podem desativá-las globalmente.

A lista `tools` do agente também filtra ferramentas visíveis pelo nome exato. Use o [Exemplo de auxiliar somente leitura](agents-and-subagents.md#write-a-markdown-subagent) para expor apenas `glob`, `grep`, `ls` e `view`.

### Revisão de shell

Para revisar chamadas de shell, acrescente este trecho ao `a13n-harness-ui.yaml` **principal**. `model-review` precisa identificar um modelo existente:

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

Valide a configuração e inicie uma nova execução para testar a política. Os campos de revisão do YAML principal têm precedência sobre as opções correspondentes de revisão de shell e preservam as regras não relacionadas do agente. `enable: false` mantém as políticas definidas explicitamente no agente. A revisão avalia as chamadas; o isolamento depende do ambiente. Siga a [Receita de revisão de shell](configuration-recipes.md#configure-shell-review) para ver como funcionam as aprovações, a política de erros e a vinculação do Guardian.

### Gerenciamento de contexto

Adicione estas entradas ao agente para monitorar o contexto, produzir resumos de retomada e compactar históricos longos:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

Defina o limite de contexto uma vez em `model_characteristics` do modelo. Consulte [Limites dos modelos](models-and-authentication.md). Para substituir o limite informado ao agente, use `runtime_context.configuration.context_window_tokens`. Para mudar o momento da compactação do histórico, use `compaction.configuration.trigger_tokens`.

Há duas opções de lembrete em `handoff.configuration`. `summary_reminder_tokens` define a contagem de tokens que aciona lembretes após resultados de ferramentas (`0` para cada lote, `null` para desativar). `new_task_summary_reminder_threshold` sobrescreve o [Limiar da instância para novas tarefas](webui.md#organize-projects-and-work-in-a-conversation) com uma fração como `0.75`. `null` desativa lembretes de novas tarefas para aquele agente. Use `include_summary_reminder: false` para desativar os dois lembretes e manter `summarize` disponível.

### Ciclos de ações repetidas

A detecção de ciclos é opcional. Para ativá-la, adicione a capacidade nativa ao arquivo do agente:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge` pede ao modelo que mude de abordagem após chamadas repetidas, resultados idênticos, chamadas alternadas ou texto repetido. Use `action: error` para encerrar a execução com erro quando a detecção ocorrer. Se o fluxo requer consultas periódicas, aumente os limiares ou a janela, ou defina `repeated_call_threshold: null` e `repeated_result_threshold: null`. A detecção observa chamadas do modelo e não acompanha chamadas internas do CodeAct ao host. As contagens recomeçam a cada tentativa com um modelo nativo, inclusive em continuações e recuperações. Para impor um limite rígido, mantenha os limites de uso. Consulte [Detecção de ciclos no Harness](../a13n-harness/capabilities.md#detect-repeated-action-loops) para ver valores padrão e composição em Python.

### Tarefas, perguntas e CodeAct

O Harness UI adiciona `file_context` e `working_state` por padrão. Os controles do YAML principal acrescentam `user_interaction` e `codeact` quando ativados. Outros recursos, como Skills, acesso à Web, resumo de retomada e compactação preventiva, exigem seleção no agente. A [Recuperação de contexto](configuration.md#context-recovery) vem ativada, independentemente da compactação preventiva.

| Recurso                | Configuração                                                                       | Como verificar                                                                            |
| ---------------------- | ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- |
| Tarefas e notas        | `working_state` por padrão; `configuration: {notes_enabled: false}` desativa notas | Peça uma lista de tarefas. F2 mostra as informações salvas.                               |
| Perguntas estruturadas | `tools.enable_ask_user_question` no YAML principal                                 | Uma pergunta pode pausar a execução até você responder.                                   |
| CodeAct                | `tools.enable_codeact` no YAML principal                                           | O agente pode combinar chamadas de ferramentas elegíveis com `run_code` ou `run_program`. |

Os controles de perguntas e de CodeAct também se aplicam a seleções explícitas no agente. O CodeAct executa Python restrito e usa ferramentas para produzir efeitos externos, respeitando as permissões de cada uma. `store`, `load` e `forget` gerenciam o estado JSON explícito. Os nomes das chaves salvas aparecem no contexto. Para alterar os limites de estado, ajuste `max_state_bytes` e `max_state_entries` na capacidade `codeact`. Consulte [Configuração de ferramentas integradas](configuration.md#built-in-tools-and-subagents) e [Como responder a perguntas](everyday-use.md#approvals-and-questions).

## Busca nativa e geração de imagens

Siga a [Receita de busca nativa e geração de imagens](native-and-web-tools.md#native-search-and-image-generation) quando a ferramenta for fornecida pelo provedor do modelo. A seleção dessas capacidades no agente é independente da escolha dos provedores de busca e extração no host.

## Servidores MCP

Siga a [Configuração de MCP](mcp.md) para criar o recurso de servidor, selecionar o ID e testar uma chamada de ferramenta. Depois de criar o arquivo, selecione explicitamente o servidor.

### Referência dos campos MCP

Consulte a [Referência dos campos MCP](mcp.md#mcp-field-reference) para configurar comando, HTTP, autenticação e tempo de vida da conexão.

## Skills

Consulte [Skills e Content Plugins](skills-and-content-plugins.md) para adicionar um procedimento reutilizável ou material de referência. Selecione a capacidade `skills` e disponibilize a origem no ambiente. Ao descobrir a Skill, o agente recebe material para leitura e continua executando com as ferramentas e permissões configuradas.

## Content Plugins

Content Plugins reúnem Skills editáveis e subagentes em Markdown. [Instale um pacote](skills-and-content-plugins.md#install-a-content-plugin), selecione o conteúdo necessário e faça um teste em uma nova execução. [Desinstalar o plugin](skills-and-content-plugins.md#remove-a-content-plugin) remove o diretório instalado, inclusive edições locais. Para distribuir um pacote próprio, use o [Formato do repositório](skills-and-content-plugins.md#author-a-content-plugin-repository).

## Arquivos de plugin do Harness e de extensão de execução

Esses recursos selecionam integrações Python instaladas. Antes de criar o arquivo, instale a integração no mesmo ambiente Python do Harness UI e obtenha a chave da fábrica e o schema de configuração na documentação da integração.

1. Crie um arquivo de recurso em `extensions/`, no mesmo diretório do YAML principal selecionado.
2. Selecione o ID do recurso no agente, no projeto ou nos valores padrão do YAML principal, conforme o caso.
3. Execute `a13n-harness-ui config validate` e corrija erros de fábrica ausente ou de configuração inválida.
4. Inicie uma thread com essa seleção e teste o comportamento descrito pela integração.

Use o modelo abaixo. Troque `vendor.memory` pela chave da fábrica e `configuration` pelas opções da integração instalada:

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

Para usar esse recurso, acrescente `harness_plugins: [plugin-memory]` ao agente, preservando os demais IDs selecionados. As threads existentes mantêm os plugins salvos quando o padrão para novas threads muda.

| `kind` do recurso           | Prefixo de ID  | Chaves obrigatórias de implementação | Opções                                                                   | Seleção                                                                                |
| --------------------------- | -------------- | ------------------------------------ | ------------------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`      | `plugin_key`                         | `configuration`, padrão `{}`                                             | Agente ou `defaults.harness_plugins` no YAML principal                                 |
| `environment_run_extension` | `extension-`   | `extension_key`                      | `configuration`, padrão `{}`                                             | Projeto ou `defaults.environment_run_extensions` no YAML principal, para novas threads |
| `environment_profile`       | `environment-` | `provider_key`, `adapter_key`        | `provider_configuration`, `adapter_configuration`, ambas com padrão `{}` | Seleção de ambiente                                                                    |

Os três recursos também exigem `schema_version: "1"`, `kind`, `id` e `name`. Use os campos de referência de credenciais da integração para manter chaves em texto puro fora do YAML. Consulte [Perfis de ambiente personalizados](environments-and-projects.md#custom-environment-profiles) para configurar um provedor.
