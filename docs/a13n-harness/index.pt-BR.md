---
title: Harness
sidebarTitle: Visão geral
description: Harness é um agent harness de código aberto que você pode incorporar a aplicações Python. Execute agentes de IA com segurança de tipos, ferramentas componíveis, CodeAct, subagentes e estado durável.
---

**Harness** (`a13n-harness`) é o SDK Python para agentes que serve de base à Agent Foundation e pode ser incorporado à sua aplicação. Você define as instruções, o modelo, as ferramentas tipadas e as capacidades. Harness executa o ciclo de raciocínio e chamadas de ferramentas no seu processo Python e retorna uma saída validada e um `HarnessState` serializável para o próximo turno.

Comece pelo [início rápido](getting-started.md) para executar um Agente offline, continuar uma Thread com vários turnos, transmitir eventos incrementais e conectar um provedor de modelos real.

## Ciclo de execução

Siga estes quatro guias, na ordem, para construir sua primeira integração pronta para produção:

| Etapa                                                      | O que você constrói                                                                     | Resultado                                                                             |
| ---------------------------------------------------------- | --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| 1. [Início rápido](getting-started.md)                     | Um `ExecutableAgent` com um modelo offline determinístico                               | Execute dois turnos na mesma Thread e transmita eventos de texto em tempo real        |
| 2. [Ferramentas e dependências](tools-and-dependencies.md) | Uma função Python tipada como ferramenta, com acesso ao `AgentContext` de cada Execução | O Agente chama `double(4)` e usa os metadados injetados da solicitação                |
| 3. [Estado e retomada](state-and-resume.md)                | Persistência de checkpoints em JSON entre reinícios do processo                         | Recarregue `HarnessState` do disco e continue com o mesmo ID de Thread                |
| 4. [Testes](testing.md)                                    | Testes unitários determinísticos com `FunctionModel` e `TestModel`                      | Verifique chamadas de ferramentas, saídas estruturadas e políticas sem acessar a rede |

```mermaid
flowchart TB
    Spec["Defina AgentSpec e capacidades"] --> Build["Construa um ExecutableAgent reutilizável"]
    Build --> Run["Chame run() ou stream() com RunBindings"]
    State["HarnessState anterior"] --> Run
    Run --> Result["Confira o status e a saída tipada"]
    Result --> Save["Persista o HarnessState retornado"]
    Save --> State

    class Spec,Build,Run a13n
    class State,Save store
    class Result success
```

Construa o `ExecutableAgent` uma vez com `HarnessBuilder`. Em seguida, chame `await executable.run(...)` para obter o resultado final ou use `async with executable.stream(...)` para receber eventos em tempo real. Passe `previous_state` para continuar a conversa. Consulte [Agentes e execuções](agents-and-runs.md) para ver o ciclo de execução completo.

## Arquitetura em três ciclos de vida

Harness separa as definições feitas na construção do Agente, as permissões em vigor durante a Execução e o estado portátil da conversa. Assim, sua aplicação mantém o controle sobre tenants, credenciais e armazenamento:

| Ciclo de vida                        | Objetos principais                               | O que contém                                                                                                                                                   |
| ------------------------------------ | ------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Construção (reutilizável)**        | `AgentSpec`, `AgentDefinition`, `HarnessBuilder` | Instruções, tipo de saída ou JSON Schema, funções Python como ferramentas, Capacidades estáticas, definições de subagentes e plugins                           |
| **Execução (renovada a cada turno)** | `RunBindings`, argumentos da chamada             | Identidade atual de quem faz a chamada, resolvedor de modelos ativo, montagens de `Environment` autorizadas, conexões MCP e políticas de aprovação de chamadas |
| **Continuação (JSON portátil)**      | `HarnessState`                                   | `thread_id` estável, histórico de mensagens, estado versionado das Capacidades e estado portátil do ambiente                                                   |

Sua aplicação gerencia as credenciais, a política de acesso e o armazenamento em banco de dados. A cada turno, carregue o `HarnessState` salvo e combine-o com `RunBindings` recém-autorizados.

## Adicione ferramentas, contexto e capacidades

Amplie seu Agente com uma capacidade de cada vez:

| Objetivo                                                                               | Guia                                                                                                             |
| -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Conectar OpenAI, Anthropic, Gemini, Bedrock, Vertex ou gateways próprios               | [Modelos](models.md) e [Autenticação e clientes HTTP](model-authentication.md)                                   |
| Registrar funções Python e injetar serviços ativos da aplicação                        | [Ferramentas e dependências](tools-and-dependencies.md)                                                          |
| Pausar para fazer perguntas a uma pessoa ou obter aprovação para ferramentas sensíveis | [Intervenção humana](human-in-the-loop.md) e [Ferramentas gerenciadas](managed-tools.md#select-tool-permissions) |
| Executar ferramentas no frontend de quem fez a chamada ou em um worker externo         | [Ferramentas do cliente](client-tools.md)                                                                        |
| Validar saídas com Pydantic ou enviar entradas multimodais                             | [Entradas e saídas](inputs-and-outputs.md) e [Compreensão multimídia](multimedia-understanding.md)               |
| Dar ao Agente acesso a ferramentas de arquivos, shell e desktop em sandbox             | [Ambientes](environments.md)                                                                                     |
| Conectar servidores MCP e MCP Apps interativos                                         | [MCP](mcp.md)                                                                                                    |
| Carregar fluxos de trabalho de `SKILL.md` sob demanda                                  | [Skills](skills.md)                                                                                              |
| Trabalhar com centenas de ferramentas usando descoberta nativa ou por grupos           | [ToolSearch](tool-search.md)                                                                                     |
| Delegar a subagentes ou orquestrar ferramentas com CodeAct em Python                   | [Delegação e CodeAct](delegation-and-codeact.md)                                                                 |
| Manter sessões de voz bidirecionais em tempo real                                      | [Live](live.md)                                                                                                  |
| Combinar capacidades integradas ou personalizadas                                      | [Capacidades](capabilities.md)                                                                                   |

## Gerencie conversas longas e operações em produção

| Objetivo                                                                                   | Guia                                                                                    |
| ------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------- |
| Salvar, restaurar ou bifurcar o estado, ou recuperar chamadas de ferramentas interrompidas | [Estado e retomada](state-and-resume.md)                                                |
| Compactar históricos longos, filtrar contexto e gerenciar notas e tarefas de trabalho      | [Contexto](context.md)                                                                  |
| Compartilhar memórias em arquivos ou registros entre Threads                               | [Memória](memory.md)                                                                    |
| Projetar uma aplicação hospedeira com suporte a vários tenants usando Harness              | [Hospedagem](hosting.md) e [Plugins](plugins.md)                                        |
| Aplicar limites de tokens e solicitações e calcular custos                                 | [Uso e limites](usage-and-limits.md)                                                    |
| Exportar traces do OpenTelemetry ou transmitir eventos AG-UI para um navegador             | [Observabilidade](observation.md) e [Stream Protocol](../a13n-stream-protocol/index.md) |

Para trabalhar no terminal ou no navegador com uma interface interativa pronta para uso, veja [Harness UI](../a13n-harness-ui/index.md). Para operar uma plataforma auto-hospedada com suporte a vários tenants, Console, RBAC e workers em segundo plano, veja [Service](../a13n-service/index.md).

## Projetos de exemplo completos e executáveis

Explore aplicações de referência completas, com vários arquivos, no diretório [`examples/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples) do repositório:

| Exemplo                                                                                                                | O que demonstra                                                                        |
| ---------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| [Aplicação com agente](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)              | Turnos offline com streaming, checkpoints persistidos e recuperação após reinício      |
| [Provedores de ambiente](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) | Ciclos de execução com Direct Local, Local Envd e Docker                               |
| [Plugins](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)                             | Capacidades personalizadas, plugins de middleware do Harness e extensões de ambiente   |
| [Provedor instalado](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/provider-plugin)          | Empacotamento e descoberta de um provedor de ambiente via pontos de entrada do Python  |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/mcp-apps)                            | Interface interativa de ferramenta no navegador, conectada a um servidor MCP via stdio |

## Versionamento e especificações

Estes guias acompanham a branch `main`. No início rápido, você instala o pacote do Harness publicado no PyPI. Cada exemplo executável em `examples/` usa seu próprio lockfile. Os pacotes `a13n-harness` e `a13n-stream-protocol` são publicados juntos, sempre com a mesma versão. Os contratos detalhados da arquitetura estão em [`spec/a13n-harness/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-harness).
