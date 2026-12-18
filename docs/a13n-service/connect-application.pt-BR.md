---
title: Conecte sua aplicação
description: Integre agentes gerenciados do Service ao seu backend com chaves de API do workspace, SDKs oficiais ou a API HTTP com chaves de idempotência e retomada após aprovação humana.
---

Para conectar seu backend a um agente do Service já testado, use a **URL do Service**, o **ID do agente** e uma **chave de API** do workspace (com papel `runner` ou superior). Em aplicações de produção, use uma [conta de serviço](identity.md#service-accounts) e mantenha as chaves no servidor.

## Configure as credenciais

No Console, abra o menu do agente e clique em **Connect to app**. Defina `A13N_SERVICE_URL` como a URL base da implantação e `A13N_AGENT` como o ID do agente. Crie ou selecione uma chave de API do workspace e forneça-a ao backend como `A13N_API_KEY`.

Para voz ao vivo, use a [API em tempo real (alfa)](realtime.md). O backend troca a chave de API do workspace por um tíquete de uso único e o repassa ao cliente.

## Comece com um SDK

Salve o exemplo como `call_agent.py` e execute `uv run --python 3.13 --with 'a13n==0.9.0' call_agent.py`. Para TypeScript, Go e Rust, consulte os [guias de início rápido dos SDKs](sdks.md#choose-a-client).

```python title="call_agent.py"
import asyncio
import os
from a13n import Client

async def main():
    async with Client() as client:
        run = await client.agents(os.environ["A13N_AGENT"]).run("Name two colors.")
        print(run.output if run.status == "completed" else run.status)

asyncio.run(main())
```

Guarde `run.thread_id` para localizar a conversa em **Sessions** no Console. Para continuar na mesma conversa, passe `thread=run.thread_id` em uma chamada posterior a `agent.run(...)`.

## Trate uma execução em espera

Quando `run.status == "waiting"`, consulte `run.pending_approvals` e `run.pending_calls` em Python. Colete as decisões do usuário ou os resultados das ferramentas do cliente. Passe o mapa completo de respostas, indexado por `tool_call_id`, para `await client.runs(run.id).resume(answers)`. Depois, chame `await successor.result()` na referência retornada.

Se estiver usando HTTP diretamente, envie os mapas `approvals` e `calls` ao [endpoint de retomada](agents-and-runs.md#resume-a-waiting-run) com uma nova `Idempotency-Key`.

## Integração direta via HTTP

Com as variáveis de ambiente acima definidas, use `curl`, `jq` e `uuidgen` para enviar uma mensagem. Se precisar repetir a requisição após perder a resposta, reenvie exatamente a mesma `Idempotency-Key` e o mesmo corpo.

```sh
MESSAGE_KEY=$(uuidgen)

curl --fail-with-body -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads" \
  -H "Authorization: Bearer $A13N_API_KEY" -H "Content-Type: application/json" \
  -H "Idempotency-Key: $MESSAGE_KEY" \
  -d "{\"agent_id\":\"$A13N_AGENT\",\"input\":{\"content\":[{\"type\":\"text\",\"text\":\"Name two colors.\"}]}}" \
  > submitted.json

THREAD_ID=$(jq -r '.thread.id' submitted.json)
SESSION_ID=$(jq -r '.thread.session_id' submitted.json)
ENTRY_ID=$(jq -r '.entry.id' submitted.json)
```

Consulte periodicamente o item da caixa de entrada até que o status seja `consumed`. Se o status mudar para `failed` ou `withdrawn`, encerre as consultas e inspecione o item.

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

Quando a entrada chegar a `consumed`, defina `RUN_ID` com o valor de `assigned_run_id`. Consulte a execução periodicamente enquanto o status for `accepted` ou `running`:

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

Envie mensagens de acompanhamento para `POST /api/v1/threads/$THREAD_ID/inbox` com uma nova `Idempotency-Key`. Para acompanhar o andamento em tempo real, assine os [streams SSE da sessão](stream-and-read-results.md#follow-a-session-stream) (`$SESSION_ID`) ou use [webhooks](webhooks.md).

Use os [eventos de conectores](connector-events.md) integrados para receber eventos de contas do Composio e iniciar conversas com agentes diretamente.
