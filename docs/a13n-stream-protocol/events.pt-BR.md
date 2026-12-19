---
title: Eventos e processadores
description: Transforme, filtre e agrupe eventos AG-UI de execuções do Harness com processadores personalizados e projeções estruturadas para exibição.
---

Depois de testar o [início rápido offline](getting-started.md), substitua a saída no terminal pelo mecanismo de entrega da sua aplicação. Converta cada item público da origem na ordem em que chega, serialize o lote retornado e armazene ou envie os eventos pelo Host.

## Observe uma execução do Harness

Este trecho de integração pressupõe que você já tenha `executable`, `input_value`, `bindings` e um método `persist_and_publish()` implementado pelo Host:

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
async with executable.stream(input_value, bindings=bindings) as run_stream:
    async for item in run_stream:
        new_events = observer.observe(item)
        await host.persist_and_publish(new_events)
```

`new_events` contém apenas os eventos gerados pelo item atual. Uma parte de texto que já traz conteúdo pode gerar tanto um evento de início quanto um de conteúdo. Uma observação omitida pode gerar um lote vazio. Publique cada novo lote assim que ele chegar.

Crie um observador por execução raiz ou filha assíncrona que rode de forma independente. Na primeira observação bem-sucedida, o observador associa `thread_id` e `run_id` ao fluxo e acompanha separadamente os eventos encaminhados de filhas inline. Se a origem contém estritamente uma única execução, use `HarnessAguiObserver`.

A saída de uma filha inline inclui `subagentRunId` e preserva os IDs nativos das mensagens e das chamadas de ferramenta. Inclua essa atribuição nas chaves de exibição. A conclusão da filha acompanha o resultado de delegação aceito após a projeção da saída e a retenção do estado. Assim, a exibição da execução pai mostra o resultado que o Harness aceitou.

### Serialize os eventos

O observador retorna modelos AG-UI tipados. Serialize-os com os aliases do protocolo antes de enviar os dados compatíveis com JSON ao banco de dados ou ao transporte:

```python
from ag_ui.core import Event
from pydantic import TypeAdapter

EVENT_ADAPTER = TypeAdapter(Event)

payloads = [
    EVENT_ADAPTER.dump_python(event, mode="json", by_alias=True)
    for event in new_events
]
```

Guarde o ID durável de entrega e o cursor em um envelope do Host ao redor do evento. Assim, o consumidor tem uma posição estável para se reconectar sem perder a correlação de origem do protocolo.

### Mapeamento de eventos

Use os tipos padrão de evento para mensagens, chamadas de ferramenta e desfechos de execução. Trate eventos CUSTOM de acordo com o nome e o payload:

| Observação de origem                          | Saída AG-UI                                                                              |
| --------------------------------------------- | ---------------------------------------------------------------------------------------- |
| Início lógico da execução                     | `RUN_STARTED` com `protocolVersion: "1.0"`                                               |
| Início, conteúdo e fim do texto               | `TEXT_MESSAGE_START`, `TEXT_MESSAGE_CONTENT`, `TEXT_MESSAGE_END`                         |
| Conteúdo e assinatura de raciocínio           | Eventos de mensagem de raciocínio e `REASONING_ENCRYPTED_VALUE`                          |
| Argumentos completos da chamada de ferramenta | `TOOL_CALL_START`, `TOOL_CALL_ARGS`, `TOOL_CALL_END`                                     |
| Resultado bem-sucedido da ferramenta          | `TOOL_CALL_RESULT`                                                                       |
| Execução concluída, cancelada ou suspensa     | `RUN_FINISHED` com o desfecho correspondente                                             |
| Falha na execução                             | `RUN_ERROR`                                                                              |
| Delegação inline                              | `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR`                                |
| `CapabilityEvent` nativo                      | `CUSTOM` com seu `kind` nativo                                                           |
| Outra observação pública sem correspondência  | `CUSTOM` com namespace, como `a13n.harness.lifecycle` ou `a13n.pydantic_ai.final_result` |

`TOOL_CALL_END` marca o fim da transmissão dos argumentos de entrada. `TOOL_CALL_RESULT` ou um evento terminal informa o desfecho da execução. Veja [Eventos terminais](api-reference.md#terminal-events) para os desfechos e IDs de chamadas adiadas.

### Conteúdo e eventos personalizados grandes

Os payloads personalizados preservam seu significado: edições de arquivo incluem os dados antes e depois da mudança, resumos de compactação incluem o resumo e observações do shell incluem o status. Represente cada um de acordo com o tipo de observação. Um resumo de compactação pode chegar antes da publicação do checkpoint. Só mostre “checkpoint salvo” depois que o Host aceitar e persistir o resultado concluído.

Observações de entrada incluem o papel e o ID da mensagem em `value.event`; os metadados de apresentação ficam no nível superior. Respeite `display: false` na exibição normal. Resultados de ferramenta podem conter partes ordenadas de texto, imagem, áudio, vídeo ou documento. A projeção pública omite payloads binários e reserva mídia complementar de ferramentas para o modelo. Veja [Metadados de entrada e mídia](api-reference.md#input-metadata-and-media).

Um evento CUSTOM maior que 48 KiB é dividido em quadros `a13n.stream.fragment`. Mantenha um remontador por assinatura e passe a ele cada envelope CUSTOM serializado por inteiro:

```python
from a13n_stream_protocol import CustomEventAssembler

assembler = CustomEventAssembler()

# payload is a complete serialized CUSTOM event from this subscription.
complete = assembler.accept(payload)
if complete is not None:
    render_custom(complete["name"], complete["value"])
```

Interprete apenas o evento remontado por completo. Consulte `assembler.gap` para sinalizar fragmentos rejeitados ou ausentes e reinicie o remontador ao iniciar uma nova assinatura. Se o último quadro não chegar, o Host precisa tratar o encerramento ou o timeout. O [exemplo de fragmentação](api-reference.md#fragment-a-complete-custom-event) demonstra o ciclo completo offline e lista os limites.

## Aplique um processador do Host

Passe um processador síncrono quando o Host precisar ocultar um evento ou alterar um campo de conteúdo permitido. Este exemplo omite observações de diagnóstico e remove caracteres nulos do início e do fim dos deltas de texto:

```python
from typing import Any

from ag_ui.core import Event
from ag_ui.core.events import CustomEvent, TextMessageContentEvent
from a13n_harness import HarnessStreamEvent
from a13n_stream_protocol import HarnessAguiStreamObserver


def process_event(
    source: HarnessStreamEvent[Any],
    event: Event,
) -> Event | None:
    del source
    if isinstance(event, CustomEvent) and event.name == "a13n.harness.diagnostic":
        return None
    if isinstance(event, TextMessageContentEvent):
        return event.model_copy(update={"delta": event.delta.strip("\x00")})
    return event


observer = HarnessAguiStreamObserver(processor=process_event, retain_events=False)
```

O observador chama o processador antes da fragmentação e valida cada substituição. Preserve a identidade, a correlação e a estrutura do evento. A [tabela de substituições](api-reference.md#processor-replacement-limits) lista os campos que podem ser alterados. Para ocultar o conteúdo de um evento CUSTOM, omita o evento inteiro.

Implemente o processador como uma função pura dos seus argumentos e da configuração estável do Host. A reprodução da mesma origem deve gerar os mesmos eventos. Armazene e publique os eventos fora do processador, depois que `observe()` retornar. Assim, uma substituição inválida não deixa o item atual registrado pela metade.

## Leia o snapshot acumulado

Para depuração ou inspeção no mesmo processo, use o padrão `retain_events=True` ao criar o observador. Capture a contagem atual e leia em lotes o prefixo delimitado por ela:

```python
stop = observer.event_count
for start in range(0, stop, 100):
    events = observer.snapshot(start=start, stop=min(start + 100, stop))
    inspect_batch(events)
```

Os eventos retornados são cópias independentes. Alterá-los não afeta o observador. O registro em memória cresce sem limite e usa índices locais que começam em zero. Controle os cursores de reconexão no envelope de transporte do Host.

Com `retain_events=False`, `observe()` retorna os mesmos eventos convertidos, `event_count` permanece em zero e `snapshot()` lança `AguiObservationError`. Use [checkpoints de `DisplayFold`](replay.md#restore-a-compact-display-checkpoint) quando precisar acumular conteúdo para exibição sem reter cada evento de token.
