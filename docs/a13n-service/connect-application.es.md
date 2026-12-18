---
title: Conecta tu aplicación
description: Integra en tu backend agentes gestionados por Service con claves de API del espacio de trabajo, los SDK oficiales o la API HTTP con claves de idempotencia y reanudación tras aprobación humana.
---

Conecta tu backend a un agente de Service que ya hayas probado. Necesitas la **URL de Service**, el **ID del agente** y una **clave de API** del espacio de trabajo (con el rol `runner` o superior). En producción, usa una [cuenta de servicio](identity.md#service-accounts) y guarda las claves en el servidor.

## Configura las credenciales

Abre el menú del agente en Console y selecciona **Connect to app**. Asigna la URL base del despliegue a `A13N_SERVICE_URL` y el ID del agente a `A13N_AGENT`. Crea o selecciona una clave de API del espacio de trabajo y pásala a tu backend como `A13N_API_KEY`.

Para voz en directo, usa la [API Realtime (alfa)](realtime.md). Tu backend canjea la clave de API del espacio de trabajo por un ticket de un solo uso y se lo pasa al cliente.

## Empieza con un SDK

Guarda el ejemplo en `call_agent.py` y ejecuta `uv run --python 3.13 --with 'a13n==0.9.0' call_agent.py`. Para TypeScript, Go y Rust, consulta las [guías de inicio rápido de los SDK](sdks.md#choose-a-client).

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

Guarda `run.thread_id` para encontrar la conversación en **Sessions** de Console. Pasa `thread=run.thread_id` en una llamada posterior a `agent.run(...)` para continuar la misma conversación.

## Gestiona una ejecución en espera

Cuando `run.status == "waiting"`, consulta `run.pending_approvals` y `run.pending_calls` en Python. Recopila las decisiones del usuario o los resultados de las herramientas del cliente. Pasa el conjunto completo de respuestas, indexado por `tool_call_id`, a `await client.runs(run.id).resume(answers)`. Luego llama a `await successor.result()` sobre el objeto devuelto.

Si haces llamadas HTTP directas, envía los mapas `approvals` y `calls` al [endpoint de reanudación](agents-and-runs.md#resume-a-waiting-run) con un nuevo `Idempotency-Key`.

## Integración directa por HTTP

Con las variables de entorno anteriores definidas, usa `curl`, `jq` y `uuidgen` para enviar un mensaje. Si se pierde la respuesta, vuelve a enviar exactamente el mismo `Idempotency-Key` y el mismo cuerpo.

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

Consulta periódicamente la entrada de la bandeja hasta que su estado sea `consumed`. Si pasa a `failed` o `withdrawn`, deja de consultarla y examina sus detalles.

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD_ID/inbox/$ENTRY_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, assigned_run_id}'
```

Cuando el estado de la entrada sea `consumed`, asigna su `assigned_run_id` a `RUN_ID`. Consulta periódicamente la ejecución mientras su estado sea `accepted` o `running`:

```sh
curl --fail-with-body -sS "${A13N_SERVICE_URL%/}/api/v1/runs/$RUN_ID" \
  -H "Authorization: Bearer $A13N_API_KEY" | jq '{status, output, pending, failure}'
```

Envía los mensajes de seguimiento a `POST /api/v1/threads/$THREAD_ID/inbox` con un nuevo `Idempotency-Key`. Para recibir eventos de progreso en directo, suscríbete a los [flujos SSE de la sesión](stream-and-read-results.md#follow-a-session-stream) (`$SESSION_ID`) o usa [webhooks](webhooks.md).

Usa los [eventos de conectores](connector-events.md) integrados para recibir eventos de cuentas de Composio e iniciar conversaciones con agentes directamente.
