---
title: Arquitetura da plataforma e fontes de verdade
sidebarTitle: Arquitetura em detalhes
description: Veja como Harness, Stream Protocol, Ambientes, Envd, Harness UI e Service se organizam em camadas, atribuem a responsabilidade pelo estado persistente e coordenam a recuperação de falhas.
---

Os guias de uso mostram como configurar e executar agentes. Aqui, você vê como os componentes do Agent Foundation se encaixam em uma única direção, como cada informação persistente tem uma só fonte de verdade e como sete camadas se recuperam de falhas transitórias, estouros do limite de contexto e quedas de workers sem comprometer a consistência do estado nem repetir efeitos externos indevidamente.

## Dependências entre camadas em uma direção

As interfaces interativas e os runtimes distribuídos do Agent Foundation incorporam o mesmo núcleo de execução (`a13n-harness`). As dependências apontam sempre para as camadas inferiores. O `a13n-harness` independe do `a13n-harness-ui` e do `a13n-service`, não mantém conexões com bancos de dados e pode ser incorporado em diferentes topologias de implantação:

```mermaid
flowchart TB
    subgraph Hosts["Hospedagem e interfaces de produto"]
        Service["Service (control + worker)<br/>RBAC multi-tenant, Inbox, leases, S3/PG"]
        HUI["Harness UI (HarnessUiApp)<br/>YAML local, SQLite WAL, TUI e WebUI"]
        CustomHost["Aplicação Python própria"]
    end

    subgraph Core["Motor de agentes no processo local"]
        Harness["Harness (ExecutableAgent)<br/>AgentDefinition, RunBindings, AgentContext, HarnessState"]
        Protocol["Stream Protocol<br/>Conversão de HarnessEvent em AG-UI e reprodução"]
        EnvExec["Execução no ambiente<br/>EnvironmentConnector e EnvironmentExecution"]
    end

    subgraph Sandbox["Backends de execução e protocolo de comunicação"]
        Native["Adaptadores nativos<br/>Direct Local, Docker exec, SDKs de nuvem"]
        EIP["a13n-envd-client (EIP 0.5)<br/>ControlFrame em JSON-RPC + DataFrame binário"]
        Envd["a13n-envd (daemon em Rust)<br/>Namespaces do SO, Seatbelt, MXC, microVM, broker de saída"]
    end

    Service & HUI & CustomHost --> Harness
    Service & HUI --> Protocol
    Harness --> EnvExec
    EnvExec --> Native & EIP
    EIP --> Envd

    class Service,HUI,Harness,Protocol,EnvExec,EIP,Envd a13n
    class CustomHost app
    class Native ext
```

| Camada                       | Componente                                                                   | Regra principal                                                                                                                                                                     |
| ---------------------------- | ---------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Loop de execução**         | [Harness](../a13n-harness/architecture.md)                                   | A execução ocorre em memória. Recebe um `AgentDefinition` imutável, novos `RunBindings` e, opcionalmente, um `HarnessState`; retorna um único resultado final.                      |
| **Enquadramento de eventos** | [Stream Protocol](../a13n-stream-protocol/index.md)                          | Converte itens `HarnessEvent` em frames AG-UI padronizados (`TEXT_MESSAGE_*`, `TOOL_CALL_*`, `STATE_SNAPSHOT`) sem manter estado.                                                   |
| **Runtime do sandbox**       | [Ambientes](../environments/index.md) e [Envd](../a13n-envd/architecture.md) | Separa o **ciclo de vida do alvo** (criar e parar VMs ou contêineres) da **execução por run** (`connector.open()` via adaptador nativo ou EIP).                                     |
| **Host local**               | [Harness UI](../a13n-harness-ui/architecture.md)                             | Ambiente de trabalho local com um único proprietário. Combina YAML e Markdown editáveis, referências atuais de metadados no SQLite com WAL e checkpoints endereçados pelo conteúdo. |
| **Plataforma gerenciada**    | [Service](../a13n-service/architecture.md)                                   | Runtime distribuído multi-tenant que separa as APIs sem estado de `control` das tentativas de `worker` protegidas por leases, com PostgreSQL, S3 e Redis.                           |

## Uma fonte de verdade por informação

Em um sistema de agentes distribuído, cabe ao armazenamento transacional dizer se um turno foi concluído. O Agent Foundation atribui **uma fonte de verdade a cada informação**, enquanto caches, fluxos de eventos e pipelines de telemetria atendem a outras necessidades:

```mermaid
flowchart LR
    Accept["1. O host aceita a entrada<br/>(Inbox / recibo)"] --> Attempt["2. O Harness roda a execução<br/>(tentativas no processo local)"]
    Attempt --> Candidate["3. HarnessState candidato<br/>(saída e estado em memória)"]
    Candidate --> Commit["4. O host confirma o checkpoint<br/>(referência no PG ou SQLite)"]
    Commit --> Deliver["5. Entrega externa<br/>(Outbox / webhook / cliente)"]
    Attempt -. "Frames provisórios" .-> Stream["Fluxo em tempo real (Redis / WS)"]
    Attempt -. "Spans e métricas" .-> OTel["OpenTelemetry"]

    class Accept,Commit store
    class Attempt,Candidate a13n
    class Deliver,Stream,OTel ext
```

1. **Registros separados para aceite e consumo:** Gravar uma mensagem em `inbox_entries` no Service ou emitir um `RootRunReceipt` no Harness UI registra que o host aceitou a entrada. O checkpoint confirmado da execução registra quando o modelo incorpora essa entrada ao histórico da conversa.
2. **O histórico avança quando o checkpoint é confirmado:** `ExecutableAgent.run()` produz um `HarnessRunResult` e um `HarnessState` candidatos em memória. A conversa avança quando o host confirma a referência ao checkpoint em uma gravação que bloqueia escritores antigos.
3. **O fluxo em tempo real antecipa a saída:** Os WebSockets do navegador e os fluxos SSE do Service via Redis (`GET /api/v1/sessions/{id}/stream`) reduzem a latência de renderização. Ao reconectar ou recuperar de uma queda do worker, os clientes sincronizam com o estado confirmado no PostgreSQL ou no SQLite.
4. **Registros de uso dedicados mantêm a contabilização:** A coleta dos spans do OpenTelemetry pode usar amostragem ou descartar dados sob pressão. Por isso, os registros de uso (`usage_records` no Service e `UsageSnapshot` no Harness) mantêm o consumo de tokens e os preços vigentes no momento do envio em um caminho de armazenamento próprio.

## Três ciclos de vida e versões fixadas

Cada host separa o estado em três ciclos de vida: credenciais e conexões ativas ficam na memória de cada execução, e as execuções em andamento ficam isoladas de mudanças simultâneas na configuração.

| Ciclo de vida                    | Primitiva no Harness            | No Harness UI                                                       | No Service                                                                                           |
| -------------------------------- | ------------------------------- | ------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| **1. Definição na composição**   | `AgentDefinition` / `AgentSpec` | Versão aceita do YAML e snapshot resolvido da execução              | `agent_revisions` e `skill_revisions` imutáveis e numeradas                                          |
| **2. Acesso durante a execução** | `RunBindings` (`AgentContext`)  | Credenciais, conexões MCP e montagens resolvidas para esta execução | `Attempt` com lease no worker e segredos descriptografados de provedores e de acesso à rede de saída |
| **3. Continuação portátil**      | `HarnessState` (bytes JSON)     | Arquivo de checkpoint imutável referenciado pelo SQLite             | Objeto S3 compactado com zstd e referenciado por `runs.checkpoint`                                   |

Quando o Service aceita uma execução ou o Harness UI inicia uma operação, o host **fixa** os IDs das revisões resolvidas, a política de execução e a `RunConfiguration` (`allowed_hosts`, extensões). Ajustes no prompt de um agente ou a troca do modelo padrão valem para as próximas execuções. As que já começaram terminam com o snapshot fixado no início.

## Sete camadas de falha e recuperação

Cada falha é tratada na camada mais interna responsável por ela. Quando o estado externo é incerto, ele é preservado para inspeção antes de executar novamente uma ferramenta com efeitos colaterais:

| Camada (da mais interna à mais externa)                     | Responsável                        | Falha tratada                                                                               | Mecanismo e condição de segurança                                                                                                                                                                              |
| ----------------------------------------------------------- | ---------------------------------- | ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1. Nova tentativa no transporte HTTP**                    | SDK do provedor / `RetryConfig`    | Conexão TCP interrompida ou HTTP `429`, `502` ou `503` antes de confirmar o fluxo           | Aplica espera exponencial à requisição HTTP antes que qualquer ferramenta seja executada.                                                                                                                      |
| **2. Reparo do histórico para o provedor**                  | `SelfHealingModel` do Harness      | O provedor rejeita sequências de mensagens com chamadas de ferramentas malformadas ou órfãs | Normaliza o histórico de forma determinística uma vez por requisição para passar pela validação estrita do provedor.                                                                                           |
| **3. Nova tentativa semântica de `ModelAttempt`**           | Coordenador de execução do Harness | O provedor interrompe o fluxo durante a geração do modelo                                   | Faz novas tentativas até o limite definido por `ModelRecoveryPolicy`, na mesma execução do Harness e sem repetir ferramentas já concluídas.                                                                    |
| **4. Recuperação após exceder o limite de contexto**        | `ContextRecovery` do Harness       | O provedor retorna `context_length_exceeded`                                                | Compacta o histórico e tenta novamente. Se `context_recovery_pending` estiver definido, o host precisa primeiro confirmar um checkpoint.                                                                       |
| **5. Reconciliação de chamadas de ferramenta sem resposta** | `tool_recovery` do Harness         | Queda enquanto há chamadas de ferramentas em andamento                                      | Reexecuta apenas ferramentas com `idempotency="read_only"`, com permissões atualizadas. Marca como interrompidas as chamadas com efeitos colaterais para que o modelo inspecione o estado antes de prosseguir. |
| **6. Recuperação de operações e sessões EIP**               | `a13n-envd` e cliente              | Interrupção breve de rede entre o host e o daemon do sandbox                                | Os recibos `terminal_evidence` permitem recuperar resultados já concluídos por `operation_id`. `session.attach` incrementa `owner_epoch` para bloquear clientes antigos.                                       |
| **7. Substituição do worker distribuído**                   | `control` e `worker` do Service    | Pod do worker sem memória, preempção do nó ou lease expirado                                | Aloca um novo `Attempt` com lease em outro worker a partir do último `runs.checkpoint` confirmado e dos itens da Inbox ainda não incorporados.                                                                 |

## Arquitetura por componente

Veja o funcionamento interno de cada subsistema:

- **[Motor de execução do Harness](../a13n-harness/architecture.md):** Preparação do fluxo sob demanda, coordenação de `ModelAttempt`, redirecionamento imediato e execuções de ferramentas mantidas pelo host, estabilidade do prefixo em cache do prompt e serialização de `HarnessState` sem decodificar novamente o conteúdo.
- **[Aplicação e armazenamento do Harness UI](../a13n-harness-ui/architecture.md):** Persistência em cinco níveis, proteção do SQLite WAL por travas consultivas POSIX, referências persistentes das threads e composições imutáveis das execuções, e rascunhos colaborativos com CRDT.
- **[Runtime distribuído do Service](../a13n-service/architecture.md):** Máquina de estados `accept` → `claim` → `execute` → `seal`, publicação de checkpoints no S3 protegida pelo lease, coleta da Outbox pelo responsável e contabilização de uso por incrementos monotônicos.
- **[Envd e protocolo EIP](../a13n-envd/architecture.md):** Dois planos, com JSON-RPC e frames de dados binários, classes de reprodução de operações, backends de sandbox no sistema operacional (`bubblewrap`, `Seatbelt`, `MXC`, microVMs) e injeção de segredos HTTPS com roteamento pelo kernel.
