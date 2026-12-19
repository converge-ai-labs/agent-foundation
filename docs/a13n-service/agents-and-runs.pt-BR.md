---
title: Agentes, threads e execuções
description: 'Use a API de execução do Service: fixe revisões de agentes, envie mensagens idempotentes à caixa de entrada, responda a aprovações em lote e redirecione execuções ativas.'
---

Todos os endpoints de execução ficam em `/api/v1` e usam uma [chave de API do workspace](http.md#authentication) (`read` para consultar, `run` para executar, orientar ou interromper e `write` para editar agentes). Para começar com um script de shell pronto para copiar e colar, consulte [Conecte sua aplicação](connect-application.md#direct-http-integration).

- **Revisão do agente:** Configuração versionada e imutável (`ap_...` + revisão).
- **Sessão e thread:** Uma thread guarda o histórico de uma conversa; uma sessão agrupa threads relacionadas, como ramificações e threads filhas assíncronas.
- **Execução:** Uma etapa de processamento aceita para a caixa de entrada de uma thread.

## Agentes

Crie um agente no Console (**Agents → Create manually**) ou com `POST /api/v1/agents`, usando a chave de um modelo cadastrado que você obteve com `GET /api/v1/models`:

```json
{
  "name": "Support",
  "config": {
    "model": "your-model-key",
    "instructions": "Answer product questions precisely."
  }
}
```

Para editar, envie `POST /api/v1/agents/{agent_id}/revisions` com `{config, note?, make_default?}` e `If-Match`. Isso publica uma nova revisão numerada. As execuções sem revisão fixada usam a revisão padrão atual; as que já estão ativas mantêm a revisão selecionada ao serem aceitas. Valide os rascunhos com `POST /api/v1/agents/validate`.

<span id="set-approvals-and-automatic-review"></span> <span id="configuration-fields"></span> <span id="context-compaction"></span> <span id="tool-permissions"></span> <span id="client-tools-and-questions"></span> <span id="subagents"></span>

- [Configure um agente](agent-configuration.md)

## Inicie uma conversa

Chame `POST /api/v1/threads` com um cabeçalho `Idempotency-Key` único para criar uma thread junto com a primeira entrada na caixa de mensagens. Se você omitir `session_id`, a chamada também cria uma sessão. Salve `{thread.id, thread.session_id, entry.id}` do comprovante de envio e acompanhe `entry.assigned_run_id` ([leia ou acompanhe os resultados em streaming](stream-and-read-results.md#results)).

Busque conversas anteriores em `/sessions`, `/threads` e `/runs` com `?text_query=...`.

## Inicie uma conversa em tempo real a partir de uma aplicação

Use a [API em tempo real (alfa)](realtime.md) em uma réplica `control` ou `all`. Selecione um modelo principal em tempo real, solicite um tíquete de uso único no backend da aplicação e repasse-o ao cliente para estabelecer a conexão. Depois de `ready`, o cliente pode enviar texto, áudio ou imagens pelo transporte e nos formatos de entrada compatíveis com o modelo. Uma nova chamada pode retomar o histórico salvo na mesma thread ociosa.

## Envie uma mensagem

Envie mensagens adicionais para `POST /api/v1/threads/{thread_id}/inbox` com `agent_id`, `input`, `delivery` opcional e um novo `Idempotency-Key`:

- **`delivery: "steer"` (padrão):** Encaminha a mensagem a uma execução ativa compatível. Se o agente, a revisão ou as opções forem incompatíveis, a API retorna HTTP 409 com `reason: "steer_incompatible"`. Use `next_run` para iniciar uma execução separada. Em uma thread ociosa, uma mensagem de orientação pode iniciar uma execução.
- **`delivery: "next_run"`:** Mantém a mensagem na caixa de entrada para iniciar uma execução separada quando a atual terminar.

Uma entrada pendente com `blocked_by_run_id` identifica a execução que está em espera ou que pausou a thread. Para gerenciar entradas enfileiradas com status `pending`, use o `If-Match` da thread com `PATCH` / `DELETE /api/v1/threads/{thread_id}/inbox/{entry_id}` e `PUT .../inbox/order`. Passe ajustes válidos para uma única execução ou limites de solicitações em `options`:

```json
{
  "options": {
    "max_usage": { "requests": 40 },
    "overrides": { "instructions": "Answer in German." }
  }
}
```

<span id="caller-headers"></span> <span id="command-environment-variables"></span> <span id="retained-tool-executions"></span>

Consulte [Opções avançadas de execução](execution-options.md) para importar histórico, configurar cabeçalhos do solicitante e definir a política de execução.

### Arquivos anexados

Inclua de 1 a 32 partes (`text`, um [`asset` enviado para o workspace](files-and-webhooks.md#assets), uma URL HTTP(S) ou JSON):

```json
{"content": [{"type": "text", "text": "Summarize this report."}, {"type": "asset", "asset_id": "ast_..."}]}
```

O Service envia mídia de forma nativa quando o modelo declara compatibilidade, inclui texto de até 64 KiB diretamente na entrada ou grava os arquivos em `/workspace/.a13n/attachments/` quando há um ambiente montado como `workspace`.

## Esperas, aprovações e perguntas

Quando uma execução precisa de aprovação humana (`pending.approvals`) ou de uma resposta de ferramenta do cliente ou de `ask_user_question` (`pending.calls`), ela é encerrada com o status `waiting`.

```mermaid
sequenceDiagram
    participant App as Sua aplicação
    participant Service
    App->>Service: POST /threads ou /inbox
    Service-->>App: Execução 1 com status waiting (pending.approvals e pending.calls)
    App->>Service: POST /runs/{run_1}/resume (lote completo)
    Service-->>App: Saída da execução sucessora 2
```

### Retome uma execução em espera

Envie **os dois campos**, `approvals` e `calls`, com todos os IDs pendentes para `POST /api/v1/runs/{run_id}/resume`, usando um novo `Idempotency-Key` e, se necessário, um `input` complementar. O Service cria uma execução sucessora e mantém a execução pausada com o status final `waiting`:

```json
{
  "approvals": {"call_delete": {"action": "deny", "reason": "Keep the file"}},
  "calls": {
    "call_question": {
      "status": "returned",
      "value": {"answers": {"Which color?": "blue"}}
    }
  }
}
```

As ações de aprovação são `{"action": "approve"}` ou `{"action": "deny", "reason": "..."}`. Os resultados das chamadas são `{"status": "returned", "value": ...}` ou `{"status": "failed", "message": "..."}`.

<span id="interrupt-fork-and-archive"></span>

## Cancele, ramifique ou arquive

| Objetivo                                                 | Endpoint                                                            |
| -------------------------------------------------------- | ------------------------------------------------------------------- |
| Interromper uma execução ativa ou na fila                | `POST /api/v1/runs/{run_id}/cancel`                                 |
| Criar uma nova thread a partir de uma execução encerrada | `POST /api/v1/runs/{run_id}/fork` (`fresh_environments` opcional)   |
| Encerrar uma thread permanentemente                      | `POST /api/v1/threads/{thread_id}/archive` (`If-Match` obrigatório) |

<span id="follow-a-session-stream"></span> <span id="traces"></span> <span id="find-and-improve-execution-issues"></span> <span id="configure-plugins-in-console"></span>

- [Acompanhe e leia os resultados](stream-and-read-results.md)
- [Inspecione execuções e melhore os agentes](inspect-runs.md)
