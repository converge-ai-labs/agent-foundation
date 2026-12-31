---
title: Agentes e subagentes
description: Defina Agentes personalizados em YAML e funções simples para subagentes em Markdown, com instruções específicas, modelos herdados ou próprios e filtros de acesso às ferramentas.
---

Um **Agente** (`agents/*.yaml`) combina um Modelo com instruções, recursos e, se necessário, subagentes. Comece com um Agente raiz e adicione subagentes integrados, dinâmicos ou personalizados quando quiser delegar tarefas específicas.

## Criar um Agente a partir de arquivos

Execute `a13n-harness-ui config path` para localizar o diretório de configuração (geralmente `~/.a13n-harness-ui/`).

1. **Crie um Modelo** (ou reutilize o ID de um Modelo da [configuração inicial](setup.md)):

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

2. **Crie o Agente raiz** em `agents/coder.yaml`:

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

3. **Valide a configuração e execute o Agente:**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

Para usá-lo como Agente padrão, defina `defaults: {agent: agent-coder}` em `a13n-harness-ui.yaml`.

## Adicionar um Agente ACP externo

No assistente de configuração da WebUI, abra **Agentes de CLI externos (ACP)** e escolha Antigravity, Claude Code, Codex ou outra predefinição. Você também pode adicionar um Agente ACP em **Configurações → Agentes** ou executar `a13n-harness-ui setup` no terminal. Para usar `agy acp`, instale a [CLI do Antigravity](https://antigravity.google/docs/getting-started?tab=cli) no host do Harness UI.

Para o Claude Code e o Codex, o adaptador instalado no `PATH` do host tem prioridade. Quando aparecer **Pode ser executado com npx**, selecione **Verificar conexão** para iniciar o adaptador. A primeira verificação pode levar alguns minutos se for preciso baixar o pacote. Cada adaptador inclui a respectiva CLI. O adaptador do Claude Code requer Node.js 22 ou posterior.

| Predefinição                                                           | Instalação do adaptador no host do Harness UI          | Executável ACP     |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

Se você instalou um adaptador antigo de `@zed-industries`, substitua-o pelo pacote correspondente da tabela. Como os dois executáveis mantiveram os nomes, um adaptador antigo no `PATH` ainda tem prioridade sobre o `npx`. Se o recurso definir um comando personalizado para o pacote antigo, atualize o comando ou remova-o para voltar à detecção automática da predefinição. Siga as instruções de login da verificação de conexão. Se a verificação ou o login demorar demais, selecione **Cancelar** e depois **Verificar novamente** para consultar o estado atual da CLI. Execute os comandos de login no terminal do host do Harness UI. No Windows, use o PowerShell. Se o login pelo terminal exigir outras variáveis de ambiente, consulte as instruções de login do adaptador.

A versão atual do adaptador do Claude Code segue as configurações do próprio Claude para as instruções do projeto. Se o projeto tiver os dois arquivos e você quiser que o Claude use `AGENTS.md` junto com `CLAUDE.md`, adicione `@AGENTS.md` a `CLAUDE.md`.

## Definir opções padrão para um Agente ACP externo

Na WebUI, abra **Configurações → Agentes**, selecione o Agente ACP salvo e, em **Opções padrão**, escolha **Carregar opções**. O catálogo usa o workspace do projeto padrão, que pode fornecer credenciais próprias mesmo quando a verificação no host solicita login. Ao mudar de modelo, a WebUI atualiza as opções que dependem dele, como os níveis de raciocínio. Para remover uma configuração, escolha **Padrão do Agente** e salve as alterações.

Você também pode editar `default_options` no arquivo do recurso em `acp_agents/`. Use os IDs e valores informados pelo Agente. Por exemplo:

```yaml
default_options:
  mode: plan
```

Esses valores padrão são aplicados no início de novas sessões na WebUI e no terminal, inclusive nas sessões de workers. As opções específicas de cada conversa têm prioridade. As conversas em que você já enviou uma mensagem mantêm as opções salvas. Se o Agente deixar de oferecer um dos valores padrão, as novas sessões usarão o valor atual dessa opção no agente remoto.

## Subagentes integrados

O Harness UI inclui três subagentes que você pode configurar no **arquivo YAML raiz** (`a13n-harness-ui.yaml`):

| Nome            | Função                                                                        |
| --------------- | ----------------------------------------------------------------------------- |
| `explorer`      | Localizar implementações e indicar os arquivos correspondentes                |
| `code-reviewer` | Revisar alterações e relatar problemas relevantes                             |
| `executor`      | Concluir uma tarefa de escopo limitado com um resultado esperado bem definido |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

Os subagentes integrados herdam o Modelo, os recursos e as ferramentas visíveis do Agente pai. Para consultá-los, execute `a13n-harness-ui config subagents`. Para vincular um único subagente integrado a apenas um Agente, adicione `- markdown: subagent-builtin-explorer` à lista `subagents` desse Agente.

## Subagentes dinâmicos e entrega de resultados

Ative `spawn_subagent` para que as conversas raiz possam criar sob demanda subagentes específicos para cada tarefa. Esses subagentes usam o Modelo da conversa atual e não criam outros subagentes:

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- Tanto os subagentes declarados quanto os dinâmicos podem usar o Modelo em uso pelo Agente pai mesmo quando `agent_creation.allowed_models` está vazio. Para disponibilizar outros Modelos, adicione os IDs deles a `allowed_models`. Para usar outro Modelo quando a chamada a `spawn_subagent` omitir `model`, defina `agent_creation.default_model` com um desses IDs.
- No campo **Quando usar** de um Modelo ou Agente, descreva as tarefas para as quais ele é indicado. O Agente pai vê essas orientações ao escolher um Modelo para um subagente dinâmico ou ao delegar uma tarefa a um Agente declarado.
- Os subagentes dinâmicos herdam as ferramentas e o Ambiente do Agente pai, começam com o histórico vazio e retornam os resultados finais automaticamente.
- Os Agentes gerenciam os subagentes em execução com `subagent_info`, `wait_subagent`, `steer_subagent` e `resume_subagent`.

## Criar um subagente em Markdown

Use um arquivo Markdown em `subagents/` quando o subagente compartilhar o Modelo e os recursos do Agente pai, mas precisar de instruções específicas ou de uma lista restrita de ferramentas:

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

Adicione uma referência ao subagente em `agents/coder.yaml`:

```yaml
subagents:
  - markdown: subagent-investigator
```

## Usar um Agente existente como subagente

Se o subagente precisar de Modelo, recursos ou servidores MCP próprios, defina-o como qualquer outro Agente em um arquivo `agents/*.yaml` e faça referência a ele pelo ID. Os valores de `name` e `instructions` vêm do arquivo desse Agente:

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## Instruções e orientações

- **`instructions`:** campo definido no arquivo YAML do Agente.
- **`AGENTS.md` global:** fica no diretório de configuração do Harness UI. Seu conteúdo é incluído nas conversas raiz e nas dos subagentes.
- **`AGENTS.md` do projeto:** o Harness UI localiza esse arquivo automaticamente a partir da raiz do workspace ativo.

## Grupos de busca de ferramentas

Quando um Agente tem muitas ferramentas, como as oferecidas por grandes servidores MCP, configure grupos em `tool_search` no Agente. Assim, os esquemas das ferramentas só são carregados quando o Agente as procura. Isso reduz o consumo de tokens do prompt sem alterar as permissões das ferramentas.

Para agrupar ferramentas do host, escolha **Navegador** ou **Agendamentos** em **Ferramentas do host**. Cada domínio precisa de um grupo próprio, sem outras fontes. O grupo aparece apenas em execuções raiz nas quais essas ferramentas estão disponíveis. Por exemplo, `tool_search.groups.web: {description: Browser automation, host: browser}` agrupa as ferramentas de navegação em `web`. Em uma lista `tools` explícita, use nomes como `web__browser_observe`.

## Referência do arquivo do Agente

| Campo                            | Padrão       | Finalidade                                                                          |
| -------------------------------- | ------------ | ----------------------------------------------------------------------------------- |
| `id`, `name`                     | Obrigatórios | ID exclusivo com o prefixo `agent-` e nome de exibição                              |
| `model`                          | Obrigatório  | ID do Modelo salvo                                                                  |
| `instructions`                   | `""`         | Prompt que define a função do Agente                                                |
| `capabilities`                   | `[]`         | Recursos ativados (`dynamic_environment`, `web`, `skills` etc.)                     |
| `tools`                          | `null`       | Lista opcional que restringe as ferramentas visíveis aos nomes exatos especificados |
| `subagents`                      | `[]`         | Lista de subagentes com entradas do tipo `markdown:` ou `agent:`                    |
| `mcp_servers`, `harness_plugins` | `null`       | IDs dos servidores MCP selecionados (`null` herda os padrões) e dos plugins         |
| `tool_search`                    | `null`       | Plano opcional de descoberta de ferramentas por grupo                               |
