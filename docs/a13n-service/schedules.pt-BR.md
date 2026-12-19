---
title: Agendamentos
description: Automatize execuções de agentes em segundo plano com agendamentos cron, gatilhos únicos, prevenção de sobreposição e auditoria dedicada de ocorrências.
---

Os **agendamentos** (`Schedules`) permitem que o Service envie prompts ou payloads estruturados para agentes automaticamente — seja em uma data e hora futura específica ou de forma recorrente em uma tabela de horários. Seja para gerar resumos diários de engenharia, auditar logs de sistema durante a madrugada ou disparar relatórios para clientes, os agendamentos operam de forma independente em segundo plano nos seus workers distribuídos.

## Criar e gerenciar um agendamento

Você pode criar e testar um agendamento recorrente diretamente no Console:

1. Acesse **Schedules → Create schedule**.
2. Dê um nome ao agendamento (por exemplo, `Daily Morning Standup Report`).
3. Selecione **Recurring** e informe uma expressão cron de 5 campos (por exemplo, `0 9 * * 1-5` para 09:00 de segunda a sexta) junto com o fuso horário IANA desejado (por exemplo, `America/New_York` ou `Asia/Shanghai`).
4. Clique em **Preview next times** para inspecionar os próximos 5 instantes calculados nos horários local e UTC.
5. Selecione o agente de destino, escolha se deseja fixar uma revisão específica ou acompanhar o padrão mais recente e informe as instruções do prompt (por exemplo, *"Sintetize os commits git e PRs abertos do dia anterior em destaques para o time."*).
6. Em **Delivery target**, escolha se cada ocorrência cria uma **New thread each time** (recomendado para relatórios independentes) ou **Reuses one thread** (para registros contínuos de longo prazo).
7. Salve o agendamento. Novos agendamentos começam no estado `paused`.
8. Clique em **Run once** para disparar um teste manual imediato. Inspecione a saída para verificar as chamadas de ferramentas e respostas.
9. Clique em **Enable** para ativar a execução automática pelo cron.

Os agendamentos do Service aplicam **prevenção estrita de sobreposição**: se uma ocorrência anterior ainda tiver trabalho pendente ou inacabado quando chegar o próximo ciclo do cron, o Service ignora a nova ocorrência com o motivo `overlap`.

## Agendamentos únicos

Para tarefas que precisam executar exatamente uma vez em um horário futuro definido (por exemplo, implantar uma alteração de esquema aprovada durante uma janela de manutenção programada):

1. Escolha **One time** no modal de criação de agendamento.
2. Selecione a data futura e o horário desejado.
3. Salve o agendamento e habilite-o.
4. Quando o horário definido chegar, o Service despacha a tarefa, marca o estado do agendamento como `completed` e registra o resultado da execução.

Falhas temporárias de envio podem ser repetidas dentro da janela máxima de atraso (padrão de 300 segundos). O prazo limite e o limite de tentativas delimitam essas repetições, mas não garantem a execução.

## Ler o resultado

Cada vez que um agendamento é disparado, o Service cria um registro de **Ocorrência** (`Occurrence`) que acompanha o ciclo de vida daquele disparo específico:

| Status da ocorrência | Significado                                                        |
| :------------------- | :----------------------------------------------------------------- |
| `pending`            | Intenção salva; o envio ainda não foi concluído                    |
| `submitted`          | Mensagem salva na Inbox, possivelmente na fila ou em execução      |
| `completed`          | A Run do gatilho terminou; inspecione o resultado da execução      |
| `failed`             | O envio foi rejeitado ou esgotou suas tentativas                   |
| `skipped`            | Sobreposição ou o prazo máximo de atraso impediu o envio           |
| `cancelled`          | A intenção pendente foi cancelada por uma alteração no agendamento |

Clique em qualquer linha de ocorrência na tabela de histórico do agendamento para inspecionar a saída gerada, revisar os argumentos exatos das ferramentas ou acompanhar o rastreamento completo da execução na visualização Debug.

## Falhas de envio

Falhas temporárias de envio são repetidas com backoff exponencial limitado e respeitam `Retry-After`, até atingir o prazo limite da ocorrência ou o limite de tentativas. Ocorrências expiradas tornam-se `skipped`; tentativas esgotadas tornam-se `failed`. Falhas persistentes de autoridade ou destino podem pausar o agendamento automaticamente. Entradas inválidas e erros internos inesperados falham apenas a ocorrência atual, mantendo futuros disparos habilitados. Inspecione `reason` e `last_error` no histórico de ocorrências.

Uma ocorrência `submitted` significa que a mensagem chegou à Inbox, inclusive quando fica na fila atrás de uma Run ativa. Falhas durante a execução não reenviam essa mensagem.

## Usar a API HTTP

Agendamentos podem ser criados, atualizados e disparados programaticamente pela API do Service.

Envie `POST /api/v1/schedules` com uma chave de idempotência:

```json title="create_schedule.json"
{
  "name": "Daily Morning Standup Report",
  "schedule": {
    "type": "cron",
    "expression": "0 9 * * 1-5",
    "timezone": "America/New_York"
  },
  "target": {
    "mode": "new_thread",
    "session_id": null
  },
  "invocation": {
    "agent_id": "agent_reporter_123",
    "agent_revision_id": null,
    "payload": {
      "content": [
        {
          "type": "text",
          "text": "Generate the morning engineering summary."
        }
      ]
    }
  }
}
```

A resposta retorna o ID do agendamento e seu ETag atual:

```json
{
  "id": "sched_abc123",
  "name": "Daily Morning Standup Report",
  "state": "paused",
  "created_at": "2026-11-20T10:00:00Z"
}
```

Para disparar um teste manual imediatamente pela API:

```bash
curl -X POST "${A13N_SERVICE_URL%/}/api/v1/schedules/sched_abc123/dispatch" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "If-Match: $SCHEDULE_ETAG" \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{}'
```

Endpoints comuns de gerenciamento de agendamentos:

| Ação                              | Requisição HTTP                                          |
| :-------------------------------- | :------------------------------------------------------- |
| **Obter detalhes do agendamento** | `GET /api/v1/schedules/{id}`                             |
| **Atualizar configuração**        | `PATCH /api/v1/schedules/{id}` (exige `If-Match`)        |
| **Habilitar agendamento**         | `POST /api/v1/schedules/{id}/enable`                     |
| **Pausar agendamento**            | `POST /api/v1/schedules/{id}/pause`                      |
| **Arquivar agendamento**          | `POST /api/v1/schedules/{id}/archive` (exige `If-Match`) |
| **Listar ocorrências**            | `GET /api/v1/schedules/{id}/occurrences`                 |

### Reutilizar um ambiente e um navegador entre disparos

Reutilize os mesmos arquivos do workspace e a sessão autenticada do navegador mantendo separado o histórico de conversa de cada disparo. Defina `target.mode` como `new_thread` e mescle estes campos em `invocation` na requisição de criação. Substitua os IDs de exemplo por recursos existentes no mesmo workspace. Você pode selecionar qualquer um dos dois recursos isoladamente.

```json
{
  "environments": [{"name": "workspace", "environment_id": "env_0123456789abcdef01234567"}],
  "browser_binding": {"browser_id": "browser_0123456789abcdef01234567"}
}
```

Faça um disparo manual e abra a primeira Run da ocorrência. Verifique `environment_mounts` e `browser_binding` para conferir os IDs de recurso selecionados. O Service valida os IDs, o status e o acesso aos recursos no momento do disparo. Se o ID não puder ser resolvido, o recurso tiver sido liberado ou o acesso tiver sido revogado, consulte o motivo da falha na ocorrência.

Por padrão, as threads compartilham o perfil do navegador e o estado de login, e cada thread gerencia suas próprias abas. Para `target.mode: "thread"`, vincule os recursos na thread de destino e omita esses dois campos iniciais.

## Observar estado ao vivo e carregar histórico

Para acompanhar o progresso da execução em tempo real enquanto tarefas agendadas são disparadas, conecte-se ao stream da sessão:

```text
GET /api/v1/sessions/{session_id}/stream
```

O stream SSE transmite atualizações de ciclo de vida de `schedule` e `occurrence` junto com os fragmentos de tokens ao vivo. Para alertas automatizados, configure um [Webhook](webhooks.md) inscrito no evento `schedule_occurrence.completed` para entregar relatórios diretamente ao Slack, e-mail ou sistemas internos de monitoramento.
