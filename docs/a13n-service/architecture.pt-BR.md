---
title: 'Arquitetura interna: execução distribuída, controle por leases e registros duráveis'
sidebarTitle: Arquitetura interna
description: Entenda a arquitetura do Service, da máquina de estados accept/claim/execute/seal aos checkpoints no S3 protegidos por leases, à limpeza via outbox a cargo do proprietário, ao SSE provisório no Redis e à contabilização do uso por incrementos.
---

O `a13n-service` distribui a execução de agentes em uma infraestrutura multi-tenant que escala horizontalmente, com réplicas `control` sem estado e réplicas `worker` que executam tarefas sob concessões temporárias (*leases*). Essa arquitetura isola os tenants, recupera execuções após falhas e mantém as transações do banco curtas. Para comandos de operação e uso da API, veja [Operar o Service](operations.md) e [Agentes, conversas e execuções](agents-and-runs.md).

## Máquina de estados de quatro etapas da execução (`accept` → `claim` → `execute` → `seal`)

O Service executa os turnos dos agentes em réplicas `worker` com leases, fora dos handlers de requisições HTTP. Sessões e transações no PostgreSQL se restringem a quatro transições curtas e atômicas. Inferência do LLM, espera por ferramentas, uploads de objetos e streams SSE ocorrem fora das transações:

```mermaid
sequenceDiagram
    participant Client as Cliente
    participant Control as Réplica control
    participant PG as PostgreSQL (fonte oficial)
    participant Redis as Redis (sinais e SSE)
    participant Worker as Réplica worker
    participant S3 as Armazenamento de objetos (zstd)

    Client->>Control: POST /api/v1/threads/{id}/inbox (Idempotency-Key)
    Control->>PG: 1. ACEITAR: inserir inbox_entry e fixar execução (revisão, montagens, política)
    Control->>Redis: Publicar sinal para acordar o worker
    Control-->>Client: 201 {thread, entry, run}
    Worker->>PG: 2. ASSUMIR: obter lease da tentativa (renovado por heartbeat, com token)
    loop 3. EXECUTAR (fora de transações do banco)
        Worker->>Redis: Publicar frames provisórios do stream AG-UI
        Worker->>S3: Gravar estado, cauda e páginas de exibição imutáveis em zstd
        Worker->>PG: Transação curta com verificação do lease: atualizar ponteiro do checkpoint e enfileirar limpeza na outbox
    end
    Worker->>PG: 4. SELAR: fixar status terminal, saída e usage_at_seal da execução e enfileirar webhooks na outbox
```

1. **Aceitar:** valida o RBAC do solicitante (verbo `run`) e a idempotência por `(workspace_id, principal_id, request_key)`. Insere a linha em `inbox_entries` (`message`, `child_result`, `child_message`, `tool_result`, `browser_handback` ou `desktop_handback`). Se a thread puder iniciar uma execução, fixa `agent_revision_id`, `app_activation`, a política `execution`, `RunConfiguration` e `RequestContext` na nova linha de `runs`.
2. **Assumir:** uma réplica `worker` assume uma execução elegível criando uma linha `Attempt` numerada, com prazo renovável para o lease. Em seguida, libera a conexão com o banco antes de construir `ExecutableAgent`.
3. **Executar:** o worker executa o Harness em memória, transmite eventos provisórios ao Redis e envia objetos de checkpoint compactados com zstd ao S3 sob chaves aleatórias exclusivas de cada tentativa. As trocas de ponteiros ocorrem em transações de milissegundos no PostgreSQL, que verificam se o worker ainda detém o lease da tentativa ativa.
4. **Selar:** registra o resultado terminal imutável (`completed`, `waiting`, `failed` ou `cancelled`), marca as entradas incorporadas como `consumed` (`incorporated_checkpoint_seq`), fixa uma cópia de `usage_at_seal` e enfileira os webhooks de ciclo de vida na outbox transacional.

## `Run`, `Attempt` e bloqueio de workers com lease vencido

Separar a **execução** lógica das **tentativas** realizadas pelos workers permite que outro worker assuma o trabalho após uma falha, sem que workers concorrentes corrompam o estado:

- **Falha ou preempção do worker:** se um worker parar e o lease da tentativa expirar, uma varredura torna a execução elegível novamente (`attempts < max_attempts`). Outro worker assume `Attempt N+1`, baixa do S3 o último `runs.checkpoint` confirmado e reapresenta as entradas atribuídas ou decisões de `resume` ainda não registradas em `incorporated_checkpoint_seq`. A execução continua com o **mesmo** `run_id` e a revisão do agente fixada no início.
- **Verificação do lease antes do upload e proteção do ponteiro:** a tentativa deixa de iniciar um upload de checkpoint para o S3 se restarem menos de `objects.timeout` segundos no lease local. Mesmo que um atraso de rede faça o upload de um worker substituído chegar mais tarde, as chaves no S3 só são gravadas uma vez (`orgs/{org}/runs/{run}/state/{attempt}/{128-bit-random}`), e cada worker grava em chaves distintas. O PostgreSQL rejeita a transação posterior do worker substituído para atualizar o ponteiro, pois `runs.current_attempt_id` já aponta para a tentativa sucessora.

## Armazenamento vinculado ao proprietário e pools de limpeza isolados

O Service usa operações `PUT` incondicionais no S3, sem uma tabela mutável separada para o catálogo de objetos. Um objeto é alcançável exatamente quando há uma referência persistida no `checkpoint`, no `tail`, no catálogo de `pages` de exibição ou em uma linha de `compactions` da execução:

| Prefixo do objeto                                          | Conteúdo                                                                                                       | Quando ocorre a limpeza                                                                                                   |
| ---------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `orgs/{org}/runs/{run}/state/{attempt}/{random}`           | `HarnessState` compactado, sem `a13n.usage`                                                                    | Ao trocar o ponteiro, as chaves substituídas de estado ou cauda entram na outbox `checkpoint_cleanup`                     |
| `orgs/{org}/runs/{run}/tail/{attempt}/{random}` e `pages/` | Cauda da exibição ao vivo e páginas seladas da transcrição AG-UI                                               | Uma varredura remove as chaves de tentativas substituídas ou órfãs na troca de tentativa e no selamento final da execução |
| `orgs/{org}/runs/{run}/contents/` e `subagents/`           | Partes binárias grandes transferidas para o armazenamento de objetos e checkpoints finais de subagentes inline | O conjunto de retenção fixado ao selar a execução preserva essas chaves para ramificações e retomadas futuras             |
| `compactions/{workspace}/{hash}/{kind}.json`               | Entradas autocontidas, já com os dados resolvidos, e resumos produzidos pela compactação em segundo plano      | A limpeza passa por `checkpoint_cleanup` depois que `disposition` se estabiliza e os leases expiram                       |

Em implantações com S3, as réplicas `control` e `all` alocam um pool de conexões dedicado à limpeza (`objects.cleanup_max_pool_connections`, padrão `4`), separado do pool usado nas leituras em primeiro plano (`objects.max_pool_connections`, padrão `32`). Assim, a varredura por prefixo que descarta objetos não ocupa a capacidade de leitura da API.

## Observabilidade em dois planos, incrementos monotônicos de uso e busca textual

O Service separa **registros imutáveis do banco** de **projeções derivadas em tempo real**. Triggers `BEFORE UPDATE/DELETE` no PostgreSQL garantem a imutabilidade de `audit_events`, `agent_revisions`, `skill_revisions`, `uploads`, `usage_records` e das linhas seladas de `runs`:

- **Streams provisórios de sessão no Redis e páginas canônicas de exibição:** `GET /api/v1/sessions/{id}/stream` acompanha o Redis Streams para transmitir tokens imediatamente por qualquer réplica `control`. Clientes que se reconectam e a tela **Debug** do Console leem páginas de exibição e ponteiros da cauda já confirmados no PostgreSQL e no S3. Assim, convergem para o mesmo estado mesmo após uma reinicialização do Redis.
- **Reservas em `model_dispatches` e incrementos em `usage_records`:** antes de cada chamada ao LLM, o worker registra uma reserva `model_dispatches(call_id, ...)` que conta para `max_usage.requests`, em uma transação curta. A contabilização dos incrementos de uso avança de forma monotônica por escopo de escritor único (`after_sequence <= stored_sequence`) e mantém fixo o `price_snapshot` do momento do disparo. Relatos tardios de uso de uma tentativa com lease vencido continuam a ser registrados, mas essa tentativa já não pode alterar checkpoints.
- **Busca de execuções com Jieba e `tsvector`, sem extensões:** o filtro `text_query` em `/sessions`, `/threads` e `/runs` usa uma coluna interna `tsvector` do PostgreSQL (`runs.search_vector`) com índice GIN. A coluna é preenchida em Python, fora das sessões do banco, com uma versão fixa do tokenizador determinístico `jieba`. A indexação separa identificadores camelCase e snake_case e limita os trechos de início e fim a 8 KiB para mensagens do usuário e 16 KiB para as do assistente. O vetor tem teto de 512 KiB, mantido pelo descarte dos turnos intermediários mais antigos primeiro (FIFO). A busca dispensa extensões personalizadas em C para o PostgreSQL.
