---
title: Receba webhooks de ciclo de vida
description: Configure endpoints de webhook por workspace no Service, verifique assinaturas HMAC-SHA256 e processe eventos de execuções e agendamentos de forma idempotente.
---

Use webhooks quando seu servidor precisar receber notificações de ciclo de vida sem manter um stream aberto. Prepare um endpoint acessível que verifique assinaturas e registre de forma durável os eventos recebidos para evitar duplicatas. Com o receptor pronto, um administrador do workspace pode criar a assinatura e verificar a primeira entrega.

## Webhooks

Uma assinatura envia os eventos de ciclo de vida selecionados do workspace para o endpoint HTTPS da sua aplicação. Para gerenciar assinaturas e inspecionar entregas, você precisa da permissão `admin` no workspace. O endpoint precisa atender à [política de requisições de saída](configuration.md#outbound-requests) da implantação ao salvar a assinatura e a cada entrega.

Para testar, crie uma assinatura, verifique uma notificação no receptor e encontre o registro da entrega no Console. Antes de disparar o evento, configure o receptor para verificar os bytes brutos da requisição conforme descrito abaixo.

### Gerencie no Console

1. No workspace, abra **Settings → Webhooks** e selecione **Add Webhook**.
2. Informe um nome e a URL do endpoint receptor. Selecione **Common outcomes** para receber `run.waiting`, `run.completed`, `run.failed` e `run.cancelled`.
3. Se quiser, filtre os eventos por agente, sessão ou thread. O evento precisa corresponder a todas as condições informadas.
4. Selecione **Create Webhook**. Salve o segredo de assinatura no receptor antes de fechar a janela: ele só aparece uma vez.
5. Envie uma mensagem para um agente que corresponda aos filtros e aguarde até que a execução chegue a um dos estados selecionados.
6. Abra **Deliveries** no webhook, atualize a lista e confira o status e o payload. No receptor, confirme que a notificação com o mesmo `webhook-id` foi verificada e aceita.

Use **Configuration → Edit** para alterar o endpoint, os eventos, as condições ou o segredo de assinatura. Deixe o campo do segredo em branco para manter o valor atual. Também é possível habilitar, desabilitar ou excluir a assinatura. Alterações valem para notificações futuras; entregas na fila mantêm a URL, o payload e o segredo salvos. A exclusão descarta as entregas pendentes, mas requisições já enviadas ainda podem chegar ao receptor. Se outro administrador editar a assinatura antes de você salvar, carregue a versão atual e revise suas alterações, que continuam disponíveis.

### Crie pela API

Defina `AGENT` como o ID de um agente existente e `WEBHOOK_URL` como a URL HTTPS do receptor. Use uma chave com permissão de administrador nesta requisição:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/subscriptions" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{\"name\": \"Run outcomes\", \"url\": \"$WEBHOOK_URL\", \
       \"kinds\": [\"run.completed\", \"run.failed\", \"run.waiting\"], \
       \"filter\": {\"agent_id\": \"$AGENT\"}}"
```

Guarde o ID da assinatura e o segredo de assinatura retornados. Se você omitir `signing_secret`, o Service gera o segredo a partir de 32 bytes aleatórios. Para fornecer um segredo próprio, use o prefixo `whsec_` seguido de 24 a 64 bytes codificados em base64 padrão. Outros formatos retornam `invalid_argument`. A API retorna o segredo apenas na criação.

Selecione em `kinds` os eventos de que sua aplicação precisa:

| Família de eventos | Tipos                                                                                                                                                          |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Execução           | `run.accepted`, `run.running`, `run.waiting`, `run.completed`, `run.failed`, `run.cancelled`                                                                   |
| Tentativa          | `run_attempt.leased`, `run_attempt.running`, `run_attempt.succeeded`, `run_attempt.yielded`, `run_attempt.failed`, `run_attempt.cancelled`                     |
| Agendamento        | `schedule.enabled`, `schedule.paused`, `schedule.completed`, `schedule.archived`                                                                               |
| Ocorrência         | `schedule_occurrence.submitted`, `schedule_occurrence.skipped`, `schedule_occurrence.failed`, `schedule_occurrence.cancelled`, `schedule_occurrence.completed` |

`filter` aceita `agent_id`, `session_id`, `thread_id` e `schedule_id`. Todos os IDs informados precisam estar presentes no evento e corresponder aos valores do filtro. Um filtro de agendamento também seleciona as execuções e tentativas originadas nesse agendamento. Um evento exclusivo do agendamento não corresponde a um filtro por thread.

Para agendamentos, diferencie [os eventos do agendamento da conclusão da execução](schedules.md#read-the-result). Criar um agendamento pausado não emite evento; criá-lo habilitado emite `schedule.enabled`. Repetir um comando de agendamento sem alterações não duplica a notificação de transição. O Service não reenvia nem entrega retroativamente eventos do histórico.

`PATCH /api/v1/subscriptions/{id}` altera o nome, a URL, os tipos de evento, o filtro, `enabled` ou `signing_secret`. `DELETE` exclui a assinatura. Ambos exigem o valor atual de `If-Match`. O limite de assinaturas por workspace é definido por `control.subscriptions` e vale 32 por padrão.

### Alertas de orçamento

Em **Settings → Webhooks**, adicione **Budget warning** (`budget.warning`), **Budget exceeded** (`budget.exceeded`) ou os dois aos eventos selecionados. Se uma única atualização da contabilização levar o consumo acima dos dois limites de uma vez, o Service envia apenas o evento de orçamento excedido. O payload identifica o orçamento e a janela de renovação, e informa o valor apurado e a quantidade de requisições sem preço. Deixe o filtro de agente em branco para incluir alertas do workspace e das contas de serviço. Para configurar, consulte [orçamentos recorrentes](monitoring.md#set-a-recurring-budget).

### Payload e assinatura

Cada notificação é um `POST` com JSON. Um evento de execução tem o formato abaixo, com IDs ilustrativos:

```json
{
  "id": "obx_...",
  "type": "run.completed",
  "occurred_at": "2026-09-24T08:00:00+00:00",
  "workspace_id": "ws_...",
  "run": {"id": "run_...", "session_id": "sess_...", "thread_id": "thread_...", "agent_id": "ap_...",
          "agent_revision_id": "apr_...", "status": "completed", "trigger": "input", "wait_reason": null,
          "failure": null, "schedule_origin": null},
  "attempt": null
}
```

Use o evento para identificar a transição. Para obter o estado, as opções usadas na aceitação ou o resultado da execução, consulte a API com permissão de leitura no workspace. Os eventos de tentativa preenchem `attempt` com `id`, `number`, `status`, `start_reason`, `yield_reason` e `failure`. Quando uma tentativa falha e é repetida, a mesma execução volta a `accepted`. Isso gera uma nova entrega `run.accepted` com ID próprio e os dados da tentativa que falhou. Deduplicar pelo ID da execução e pelo tipo do evento apagaria a distinção entre essas transições.

Uma execução em `waiting` fica selada nesse estado no histórico. Retomá-la cria uma execução sucessora com outro ID. Antes de agir com base em uma notificação de espera, consulte a thread atual e sua execução mais recente.

Eventos de agendamento usam `schedule` no lugar de `run` e `attempt`, com `id`, `session_id`, `agent_id`, `name`, `state`, `pause_reason` e `version`. Eventos de ocorrência usam `occurrence`, um registro resumido do histórico com identificadores, status, motivo e campos de conclusão, sem o snapshot da entrada. A conclusão inclui `execution_outcome`, `completion_run_id` e `completed_at`. Todas as famílias incluem `id`, `type`, `occurred_at` e `workspace_id`. As execuções agendadas incluem `run.schedule_origin: {schedule_id, occurrence_id}`.

Verifique as notificações com uma biblioteca [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks). Passe ao verificador o corpo bruto, sem alterações, e estes cabeçalhos da requisição:

| Cabeçalho           | Significado                                                                                                                      |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `webhook-id`        | ID da entrega, igual ao `id` do payload. Use-o para evitar processamento duplicado.                                              |
| `webhook-timestamp` | Momento da assinatura, em segundos no formato Unix.                                                                              |
| `webhook-signature` | `v1,` seguido do HMAC-SHA256 de `{webhook-id}.{webhook-timestamp}.{body}` em base64. A chave é o segredo decodificado de base64. |

Em um receptor Python com o pacote `standardwebhooks` instalado, uma função curta basta para verificar a assinatura:

```python
from standardwebhooks import Webhook


def verify_event(secret: str, headers: dict[str, str], body: bytes) -> dict:
    return Webhook(secret).verify(body, headers)
```

Chame a função antes de processar o evento. No seu framework HTTP, converta `WebhookVerificationError` em uma resposta `4xx`. Depois de verificar a assinatura, deduplique pelo `webhook-id`, registre a aceitação do evento de forma durável para processamento e retorne `2xx`. Preserve o corpo original até concluir a verificação, sem serializá-lo novamente. Mantenha o relógio do receptor sincronizado: o verificador rejeita timestamps com diferença de mais de cinco minutos.

### Entrega e retentativas

O Service grava as entregas correspondentes na mesma transação da mudança de estado e limita o número de tentativas após falhas. As entregas podem chegar fora de ordem ou mais de uma vez. Uma entrega pode passar a `dead` sem chegar ao receptor. Qualquer resposta `2xx` dentro de `control.webhook_timeout` (10 segundos por padrão) marca a entrega como bem-sucedida. O Service não segue redirecionamentos. Um timeout pode ocorrer depois que o receptor já aceitou o evento. Por isso, aplique às retentativas a mesma lógica de deduplicação.

Requisições com falha são repetidas com backoff exponencial de até 2, 4, 8, … segundos, variação aleatória de 20% e limite de uma hora. O limite de tentativas vem de `outbox.by_kind.webhook.max_attempts` ou, se não estiver definido, de `outbox.defaults.max_attempts` (12 por padrão). Ao esgotar as tentativas, a entrega passa a `dead`.

Consulte `GET /api/v1/subscriptions/{subscription_id}/deliveries` ou **Deliveries** no Console. Os registros aparecem do mais recente ao mais antigo e incluem status (`pending`, `delivered`, `dead`), tentativas, último erro e payload. Para consultar uma única entrega, acrescente `/{delivery_id}` ao caminho da listagem.

Corrija o problema no receptor e selecione **Retry delivery** ou chame `POST /api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}/redeliver` para uma entrega elegível com status `dead`. A resposta `202` confirma que a entrega voltou para a fila com o limite de tentativas renovado e os mesmos ID, URL, payload e segredo. Consulte a entrega novamente para verificar o resultado.

Por padrão, os registros são mantidos por um dia após uma entrega bem-sucedida e por catorze dias após uma entrega passar a `dead`. A política da outbox de webhooks define esses prazos.

Se estiver atualizando uma implantação existente, consulte [Assinaturas de webhooks](upgrade-notes.md#webhook-signatures).
