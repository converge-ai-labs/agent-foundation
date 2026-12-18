---
title: Conversaciones Live
description: Ejecuta conversaciones bidireccionales de voz y texto en tiempo real con Harness, herramientas en directo, aprobaciones y continuidad mediante estado portable.
---

Una ejecución Live mantiene una sesión bidireccional abierta mientras el usuario habla, el modelo responde y las herramientas se ejecutan. Tu aplicación controla la captura y reproducción de audio del dispositivo. Harness proporciona las herramientas, permisos, contexto, plugins y estado portable del agente.

| Integración                                                                         | API                        | Responsabilidad de la aplicación                                     |
| ----------------------------------------------------------------------------------- | -------------------------- | -------------------------------------------------------------------- |
| Permitir que un modelo nativo de tiempo real invoque herramientas de Harness        | `ExecutableAgent.live()`   | Proporcionar el modelo, la entrada de audio o texto y el reproductor |
| Conectar la voz de una suscripción con el trabajo del agente gestionado por el host | `CodexLiveModel.connect()` | Proporcionar un par WebRTC y admitir tareas delegadas                |

Si necesitas una interfaz de micrófono ya preparada en el navegador, consulta el [modo Live de Harness UI](../a13n-harness-ui/live-mode.md).

## Abrir una ejecución Live

Empieza con un intercambio de texto para verificar la conexión y la exportación de estado antes de conectar dispositivos de audio. Establece `OPENAI_API_KEY` y `OPENAI_REALTIME_MODEL`, guarda `live_demo.py` y ejecuta `uv run --locked python live_demo.py`:

```python
import asyncio
import os

from a13n_harness import (
    AgentDefinition, AgentSpec, HarnessBuilder, HarnessEvent,
    HarnessRunResultEvent, HarnessState,
)
from pydantic_ai.messages import PartEndEvent, RealtimeTurnCompleteEvent, SpeechPart
from pydantic_ai.realtime.openai import OpenAIRealtimeModel


async def exchange(agent, model, prompt, previous_state=None):
    async with asyncio.timeout(60), agent.live(
        model=model, previous_state=previous_state,
    ) as live:
        await live.send(prompt, respond=True)
        async for item in live:
            if isinstance(item, HarnessEvent):
                event = item.event
                if isinstance(event, PartEndEvent) and isinstance(event.part, SpeechPart):
                    print(event.part.transcript or "")
                if isinstance(event, RealtimeTurnCompleteEvent):
                    await live.close()
            elif isinstance(item, HarnessRunResultEvent):
                assert item.result.status == "completed", item.result.failure
                assert item.result.output is None
        return await live.export_state()


async def main():
    agent = HarnessBuilder().build(
        AgentDefinition(output_type=str, agent=AgentSpec(instructions="Answer briefly."))
    )
    model = OpenAIRealtimeModel(os.environ["OPENAI_REALTIME_MODEL"])
    state = await exchange(agent, model, "Say hello.")
    restored = HarnessState.model_validate_json(state.model_dump_json())
    print(restored.thread_id)


if __name__ == "__main__":
    asyncio.run(main())
```

Pasa un `RealtimeModel` nativo de forma explícita a `live()`. Cada ejecución Live vincula un contexto y referencias de entorno nuevos. También puedes comprobar las llamadas a herramientas y el consumo del audio con `uv run --locked python dev/harness/live_smoke.py --model YOUR_REALTIME_MODEL`.

## Enviar audio y gestionar interrupciones

Ejecuta tres tareas concurrentes para una conversación de voz bidireccional simultánea:

1. Envía bloques PCM que coincidan con el perfil de audio del modelo a `live.send_audio(bytes_or_async_iterable)`.
2. Itera con `async for item in live` para recibir transcripciones, eventos de herramientas y el `HarnessRunResultEvent` final.
3. Envía todo el audio de `live.stream_audio()` a tu reproductor. Los eventos semánticos omiten los bytes de voz en bruto. `audio_retention` vale `"transcript_only"` por defecto y también admite `"input_audio"`, `"output_audio"` y `"all"` para el historial exportado.

Para delimitar turnos de forma manual cuando se admita, llama a `commit_audio()`, `clear_audio()` y `create_response()`. Cuando el usuario interrumpa hablando, detén la reproducción local y llama a una de estas variantes:

| Llamada                       | Significado                                                                                        |
| ----------------------------- | -------------------------------------------------------------------------------------------------- |
| `interrupt(played_ms=...)`    | Trunca en la posición real de reproducción en milisegundos                                         |
| `interrupt(played_bytes=...)` | Trunca según los bytes PCM reproducidos acumulados; requiere un único consumidor de `stream_audio` |
| `interrupt()`                 | Cancela la generación actual sin truncar en una posición de reproducción                           |

## Herramientas, aprobaciones en línea, continuidad y uso

Los esquemas de herramientas nativos se anuncian al abrir la conexión. Para aprobar llamadas sensibles o proporcionar resultados de herramientas externas sin cerrar el socket de voz, registra `HandleDeferredToolCalls` en las capacidades del agente o en `RunBindings`. Las llamadas aplazadas se resuelven en línea en la conexión activa. Harness proyecta el contexto inicial en las instrucciones de sesión y añade el contexto actualizado al finalizar las llamadas a herramientas.

En modelos compatibles con actualizaciones de herramientas en directo, `load_capability` añade herramientas aplazadas durante la sesión y su resultado sigue incluyendo el contexto actualizado. Los modelos con un conjunto fijo de herramientas rechazan las capacidades aplazadas que aporten herramientas si no se cargaron al abrir la conexión.

Llama a `close()` para finalizar normalmente o a `cancel()` para abortar. Termina de iterar hasta `HarnessRunResultEvent` y guarda `await live.export_state()`. `result.output` siempre es `None` porque la voz se conserva en los mensajes. Pasa `previous_state=restored` a `agent.live(...)` para continuar el hilo por otra conexión.

Lee `live.usage` o el `UsageSnapshot` terminal para contabilizar el uso atribuido (`model_usage_coverage="responses_only"`, que excluye cargos de transcripción o duración propios de la sesión). Consulta `live.native_usage` solo para diagnóstico en bruto. El modo Live rechaza `RunBindings.model_call_check` (`live_model_check_unsupported`).

## Conectar la voz de Codex

Usa `CodexLiveModel` (`a13n_harness.models.codex_live`) si la voz de suscripción delega tareas al flujo de agente existente en tu host:

1. Construye `CodexLiveModel` con `OpenAICodexCredentialSource` ([Autenticación de modelos](model-authentication.md)) y un `CodexLiveVoice` opcional (por defecto `"cove"`).
2. Genera una oferta WebRTC en tu par multimedia y entra en `async with model.connect(offer_sdp, instructions=..., on_answer=..., initial_items=...) as session:`. Aplica `answer_sdp` en `on_answer` y espera a que se conecte el par antes de devolver el control.
3. Consume `session.events()` y enruta `SessionReady`, `Transcript(role, text, final)` y `Delegation(item_id, text, context)`.
4. Devuelve al usuario los resultados con `await session.append_speech(text, delegation_id=...)` y los avances con `await session.append_status(...)`. Mantén privado el razonamiento.
