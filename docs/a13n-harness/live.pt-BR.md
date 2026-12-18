---
title: Conversas Live
description: Conduza conversas bidirecionais de áudio e texto em tempo real no Harness, com execução de ferramentas, aprovações e retomada de estado portável.
---

Uma execução Live mantém uma sessão bidirecional aberta enquanto o usuário fala, o modelo responde e as ferramentas são executadas. A aplicação controla a captura e a reprodução de áudio do dispositivo. O Harness fornece as ferramentas do agente, as permissões, o contexto, os plugins e o estado portável.

| Integração                                                               | API                        | Responsabilidade da aplicação                          |
| ------------------------------------------------------------------------ | -------------------------- | ------------------------------------------------------ |
| Permitir que um modelo nativo em tempo real chame ferramentas do Harness | `ExecutableAgent.live()`   | Fornecer modelo, entrada de áudio e texto e reprodutor |
| Conectar a voz por assinatura ao trabalho gerenciado pelo Host           | `CodexLiveModel.connect()` | Fornecer um peer WebRTC e admitir tarefas delegadas    |

Se você já tiver uma interface de microfone no navegador, veja o [modo Live do Harness UI](../a13n-harness-ui/live-mode.md).

## Abra uma execução Live

Antes de conectar dispositivos de áudio, faça uma troca de mensagens de texto para verificar a conexão e a exportação do estado. Defina `OPENAI_API_KEY` e `OPENAI_REALTIME_MODEL`, salve `live_demo.py` e execute `uv run --locked python live_demo.py`:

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

Passe um `RealtimeModel` nativo explicitamente a `live()`. Cada execução Live cria vínculos de contexto e ambiente próprios. Você também pode verificar chamadas de ferramentas e consumo do áudio com `uv run --locked python dev/harness/live_smoke.py --model YOUR_REALTIME_MODEL`.

## Envie áudio e trate interrupções

Execute três tarefas concorrentes para manter a conversa de voz nos dois sentidos:

1. Envie blocos PCM compatíveis com o perfil de áudio do modelo a `live.send_audio(bytes_or_async_iterable)`.
2. Use `async for item in live` para receber transcrições, eventos de ferramentas e o `HarnessRunResultEvent` terminal.
3. Encaminhe a saída de `live.stream_audio()` ao reprodutor. Os bytes brutos da fala ficam fora dos eventos semânticos. Para exportar o histórico, `audio_retention` usa `"transcript_only"` por padrão e também aceita `"input_audio"`, `"output_audio"` ou `"all"`.

Quando houver suporte a limites manuais de turno, chame `commit_audio()`, `clear_audio()` e `create_response()`. Se o usuário interromper a fala, pare a reprodução local e escolha uma variante de interrupção:

| Chamada                       | Efeito                                                                                                 |
| ----------------------------- | ------------------------------------------------------------------------------------------------------ |
| `interrupt(played_ms=...)`    | Trunca na posição efetivamente reproduzida, em milissegundos                                           |
| `interrupt(played_bytes=...)` | Trunca pela contagem acumulada de bytes PCM reproduzidos (exige um único consumidor de `stream_audio`) |
| `interrupt()`                 | Cancela a geração atual sem truncar na posição de reprodução                                           |

## Ferramentas, aprovações inline, retomada e consumo

Os esquemas das ferramentas nativas são anunciados quando a conexão abre. Para aprovar chamadas sensíveis ou fornecer resultados externos sem fechar o socket de voz, registre `HandleDeferredToolCalls` nas capacidades do agente ou em `RunBindings`. Assim, as chamadas adiadas são resolvidas na própria conexão ativa. O Harness incorpora o contexto inicial às instruções da sessão e inclui o contexto atualizado depois que as chamadas de ferramentas terminam.

Nos modelos que aceitam mudanças de ferramentas durante a sessão, `load_capability` acrescenta ferramentas adiadas e seu resultado inclui o contexto atualizado. Modelos cujo conjunto de ferramentas é fixo rejeitam capacidades adiadas que fornecem ferramentas se elas ainda não tiverem sido carregadas na abertura da conexão.

Chame `close()` para concluir normalmente ou `cancel()` para abortar, termine a iteração após `HarnessRunResultEvent` e persista `await live.export_state()`. `result.output` é sempre `None` porque a fala fica nas mensagens. Passe `previous_state=restored` a `agent.live(...)` para continuar a thread em uma nova conexão.

Leia `live.usage` ou o `UsageSnapshot` terminal para contabilizar o consumo atribuído (`model_usage_coverage="responses_only"`, sem cobranças por transcrição ou duração contabilizadas apenas na sessão). Consulte `live.native_usage` somente para diagnósticos brutos. O modo Live rejeita `RunBindings.model_call_check` com `live_model_check_unsupported`.

## Conecte a voz do Codex

Use `CodexLiveModel` (`a13n_harness.models.codex_live`) quando a voz da assinatura delegar tarefas ao fluxo de agentes que o seu Host já usa:

1. Crie `CodexLiveModel` com `OpenAICodexCredentialSource` (veja [Autenticação de modelos](model-authentication.md)) e, se quiser, `CodexLiveVoice` (padrão `"cove"`).
2. Crie uma oferta WebRTC no peer de mídia e entre em `async with model.connect(offer_sdp, instructions=..., on_answer=..., initial_items=...) as session:`. Aplique `answer_sdp` em `on_answer` e aguarde a conexão entre os peers antes de retornar.
3. Consuma `session.events()` e encaminhe `SessionReady`, `Transcript(role, text, final)` e `Delegation(item_id, text, context)`.
4. Envie resultados destinados ao usuário com `await session.append_speech(text, delegation_id=...)` e atualizações de andamento com `await session.append_status(...)`. Mantenha o raciocínio privado fora dessas mensagens.
