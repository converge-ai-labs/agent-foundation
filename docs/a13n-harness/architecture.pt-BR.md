---
title: 'Por dentro do Harness: execução, estado e recuperação'
sidebarTitle: Arquitetura
description: Entenda o motor do Harness em detalhe, incluindo a preparação sob demanda de streams, o ciclo de ModelAttempt, o redirecionamento imediato, a estabilidade do cache de prompts e a serialização de HarnessState.
---

Esta página explica o que acontece dentro de `a13n-harness` quando você constrói um `ExecutableAgent` e usa `run()`, `stream()`, `live()` ou `compact()`. Para aprender a usar a API, comece por [Agentes e execuções](agents-and-runs.md) e [Estado e retomada](state-and-resume.md).

## Compilação inicial e preparação da Execução em nove etapas

`HarnessBuilder.build()` compila um `AgentDefinition` imutável uma única vez. Resolve as fábricas dos plugins habilitados, valida tipos declarativos de `Capability` personalizados, fixa um `PricingCatalog` (a menos que uma Capacidade de custos personalizada o substitua) e chama `Agent.from_spec()` do Pydantic AI uma única vez. Assim, Execuções concorrentes compartilham os esquemas estáticos sem reconstruí-los.

Ao entrar em `executable.stream(...)` (ou chamar `run(...)`), a preparação segue nove etapas determinísticas **antes de qualquer E/S de rede** com o modelo ou as ferramentas:

1. **Validar as entradas de ambiente:** normaliza `environment`, `environments` e `default_environment` (ou `RunBindings.environment`) sem abrir conexões.
2. **Atribuir identidades:** gera um `run_id` público do Harness e mantém `previous_state.thread_id` (ou cria um novo ID `thread-...`).
3. **Registrar montagens inativas:** atribui IDs de montagem opacos a objetos `EnvironmentSource` com metadados de origem da Execução e da Thread.
4. **Publicar o snapshot inicial das montagens:** disponibiliza as rotas de montagem de forma atômica. Os sandboxes só abrem quando uma ferramenta ou `input_factory` os acessa (**ativação sob demanda**).
5. **Executar `input_factory`:** chama `RunInputFactory(RunPreparationContext)` no máximo uma vez, se fornecido.
6. **Normalizar a entrada semântica:** materializa o conteúdo de texto e mídia na ordem definida e aplica qualquer `compaction_result` ou `DeferredToolResume` pendente.
7. **Construir `AgentContext`:** fixa `thread_id`, `AgentContextState`, a fachada `Environment` vinculada, `RunConfiguration`, `RequestContext` e a `SubagentCollection` já construída.
8. **Vincular plugins à Execução:** fixa `BoundPluginContext` e resolve uma vez as substituições de `ContextualMCP` por Execução lógica. As novas tentativas internas reutilizam as instâncias MCP já resolvidas.
9. **Montar a cadeia de middleware:** prepara os hooks externos de `AbstractHarnessPlugin.wrap_run()`. A execução propriamente dita começa sob demanda, quando quem fez a chamada inicia a primeira iteração do stream.

## Execução lógica e ciclo interno de `ModelAttempt`

Uma Execução lógica do Harness tem um único `run_id` público, um `AgentContext`, um escopo de Ambiente, uma invocação de plugins e um registro de uso `RunUsage`. Internamente, pode passar por **várias iterações sequenciais de `ModelAttempt`** para lidar com interrupções transitórias do stream, compactação por excesso de contexto ou redirecionamento imediato:

```mermaid
sequenceDiagram
    participant Caller as Aplicação cliente
    participant Harness as Coordenador do Harness
    participant Plugins as Middleware de plugins
    participant PAI as Tentativa do Pydantic AI
    participant Model as Provedor de LLM

    Caller->>Harness: async with executable.stream(...)
    Harness->>Harness: Preparação em 9 etapas (sem E/S com o modelo)
    Caller->>Harness: __anext__()
    Harness->>Plugins: wrap_run(exchange, call_next)
    loop ModelAttempt em sequência, até o limite
        Harness->>PAI: run_stream_events(attempt_id, conversation_id=thread_id)
        PAI->>Model: Solicitação em streaming e ciclo de ferramentas
        alt Saída validada ou lote adiado pelo mecanismo nativo
            PAI-->>Harness: Estado final candidato
        else Interrupção transitória do stream ou redirecionamento imediato
            PAI-->>Harness: Mensagens parciais e retornos de ferramentas concluídas
            Harness->>Harness: Consolida o histórico, aguarda se houver erro e mantém AgentContext e MCP
        end
    end
    Harness->>Plugins: Encerra o middleware com o estado final candidato
    Harness->>Harness: Exporta HarnessState final e fecha as montagens abertas
    Harness-->>Caller: HarnessRunResultEvent (somente após a liberação dos recursos)
```

Cada `ModelAttempt` passa um ID de tentativa exclusivo ao Pydantic AI e mantém `conversation_id=thread_id` constante para correlacionar a telemetria e preservar a afinidade com o cache de prompts do gateway. Cada Execução lógica do Harness corresponde a **uma** tentativa durável do worker no Host (como Service). As novas tentativas internas de `ModelAttempt` ficam dentro dessa tentativa do Host e reutilizam os resultados das ferramentas já concluídas.

## Redirecionamento imediato e ferramentas sob controle do Host

`steer(..., immediate=False)` enfileira a orientação do usuário para a próxima transição de turno do modelo. O redirecionamento imediato estrito (`immediate=True`) exige `RunBindings.tool_execution` (`ToolExecutionRuntime`). Dentro de uma janela de prontidão de 5 segundos, a operação decide de forma atômica como proceder conforme a fase ativa da execução:

| Fase ativa durante `steer(immediate=True)`        | Transição interna                                                                                                                                                                                                                                                            |
| ------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Geração pelo modelo principal**                 | Cancela o `ModelAttempt` ativo e aguarda seu encerramento, incorpora ao histórico a saída parcial aproveitável do assistente e inicia o próximo `ModelAttempt` com a nova orientação.                                                                                        |
| **Revisão, validação ou execução de ferramentas** | Mantém a tentativa nativa ativa, encerra a espera em primeiro plano das chamadas compatíveis (shell `exec-*` e CodeAct de nível superior) e guarda os comprovantes de execução. O modelo recebe a orientação imediatamente e os processos em segundo plano continuam ativos. |

O redirecionamento imediato não consome o limite de falhas de `ModelRecoveryPolicy`. Ao chamar `export_state()`, as orientações ainda não incorporadas ficam registradas no namespace `steering` da Capacidade e sobrevivem a reinícios ordenados.

## Estabilidade do prefixo do cache de prompts e projeção de contexto

Provedores de LLM modernos reutilizam os prefixos do cache KV entre turnos de uma mesma conversa. Alterar mensagens do histórico ou inserir timestamps que variam no início das instruções de sistema reduz a taxa de acertos no cache. Harness mantém o prefixo estável com três mecanismos:

1. **Projeção de `ModelContextBlock` somente por acréscimo:** Capacidades que implementam `AbstractModelContextCapability` emitem blocos identificados por chave, como `REQUEST_EPILOGUE`. A chamada a `request.history.matches_latest(block)` evita reenviar descrições do workspace ou guias que não mudaram.
2. **Filtros que preservam o histórico:** o **filtro de início a frio** reduz saídas antigas e volumosas de ferramentas após períodos de inatividade, preservando os arquivos `SKILL.md` lidos. O **filtro de preparação de imagens** aplica os limites de bytes e de quantidade de `image_input`. Os dois alteram apenas a versão da solicitação enviada ao modelo e mantêm `message_history` intacto.
3. **Gravação em disco e transporte por referência a objetos:** `ToolOutputPolicy(overflow="spill")` grava saídas grandes demais em `.a13n/tmp/tool-results/` nas montagens com permissão de escrita e mantém uma prévia de tamanho limitado no histórico. Da mesma forma, `object_ref_tools` guarda referências compactas de `ObjectStore` no histórico de mensagens e nos cartões de aprovação. Os bytes em base64 só são carregados no escopo da execução da ferramenta, após a verificação de permissões.

## `HarnessState` sem nova decodificação e recuperação após falhas

`HarnessState` (`schema_version="1"`) é uma estrutura Pydantic imutável, sem credenciais, com cinco campos:

| Campo                 | Conteúdo e otimização interna                                                                                                                                                                 |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread_id`           | Identidade imutável da conversa (`thread-<32-hex>` ou `<prefix>_<id>` do Host). Só `state.fork()` gera um novo ID de Thread e limpa `environment_states`.                                     |
| `message_history`     | Tupla independente de `ModelMessage`. `state.to_json_bytes()` reutiliza diretamente os bytes UTF-8 já validados do histórico, sem decodificar ou codificar novamente.                         |
| `agent_context_state` | Mapa JSON versionado por `capability_id` (`a13n.usage`, estado de trabalho, `store` do CodeAct, subagentes inline). Chaves de plugins desconhecidas são mantidas intactas nas atualizações.   |
| `environment_states`  | Mapa de nomes de montagem para valores `EnvironmentState` sem credenciais, capturados sob a barreira de operações de montagem antes do encerramento.                                          |
| `refs`                | Tupla de referências `StoredRef` para um `StateStore` opcional do Host, usado para guardar separadamente checkpoints grandes de subagentes que seriam incluídos no estado, ou blobs binários. |

Ao retomar de um checkpoint interrompido no meio de um lote (`tool_recovery="declared"`), Harness verifica as entradas `ToolCallPart` sem resposta em `message_history`:

- Chamadas marcadas explicitamente com `recovery_retryable()` são refeitas automaticamente com permissões e regras de aprovação **atualizadas** de `RunBindings`. Aprovações de uma única Execução só valem para a Execução em que foram concedidas.
- Para chamadas com efeitos colaterais ou de ferramentas desconhecidas, Harness gera registros `ToolReturnPart` que indicam a interrupção. Esses registros informam ao modelo que o processo anterior terminou no meio da chamada e que ele deve inspecionar o estado externo antes de tentar novamente.
