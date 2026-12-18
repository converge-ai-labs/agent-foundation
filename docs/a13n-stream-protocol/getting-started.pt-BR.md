---
title: Início rápido do Stream Protocol
sidebarTitle: Início rápido
description: Converta um fluxo de execução do Harness em tempo real em eventos AG-UI tipados em Python e examine deltas de texto, chamadas de ferramentas e resultados finais.
---

Este exemplo roda o Harness com um modelo de teste e imprime um objeto JSON por evento. Você verá onde termina a execução e onde começam o armazenamento ou o transporte da sua aplicação. Use Python 3.13 e `uv`. O modelo de teste dispensa credenciais.

## Prepare a cópia local do repositório

Clone o repositório e instale as dependências do Stream Protocol nas versões fixadas pelo projeto:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-stream-protocol
```

Execute as próximas etapas a partir desse diretório. Em uma aplicação existente, instale o pacote publicado `a13n-stream-protocol` e siga a documentação da versão instalada. O pacote fixa a versão correspondente do Harness.

## Converta uma execução

Salve o seguinte código como `stream_example.py`:

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent
from a13n_stream_protocol import HarnessAguiObserver
from ag_ui.core import Event
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(custom_output_text="Hello from the stream"),
    )
    observer = HarnessAguiObserver()
    adapter = TypeAdapter(Event)
    terminal = None

    # This example has no children: every item belongs to the same Run.
    async with executable.stream("Say hello") as stream:
        async for item in stream:
            for event in observer.observe(item):
                print(adapter.dump_json(event, by_alias=True).decode())
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None
    assert terminal.output_or_raise() == "Hello from the stream"
    assert observer.snapshot()


if __name__ == "__main__":
    asyncio.run(main())
```

Execute o exemplo:

```console
uv run python stream_example.py
```

O programa termina depois que as asserções passam. Na saída, procure `RUN_STARTED`, o texto que contém `Hello from the stream` e `RUN_FINISHED`. As observações públicas `CUSTOM` aparecem junto com esses eventos. Os IDs e os carimbos de data e hora variam entre execuções.

Veja como o loop funciona, em três etapas:

1. `executable.stream()` executa o agente e produz itens públicos do Harness. O gerenciador de contexto cuida da limpeza ao sair do bloco.
2. `observer.observe(item)` converte um item em zero ou mais eventos AG-UI tipados.
3. `dump_json(..., by_alias=True)` usa os nomes de campo do protocolo, como `messageId`. No ponto em que o exemplo imprime o evento, sua aplicação pode armazená-lo ou enviá-lo.

A saída usa JSON Lines. Um endpoint SSE encapsularia esses eventos no formato do próprio protocolo.

## Adicione execuções filhas ou simultâneas

Passe a usar `HarnessAguiStreamObserver` quando o fluxo raiz encaminhar observações de execuções filhas inline. Esse observador acompanha a saída de cada execução filha dentro do fluxo raiz. Use um observador separado para cada execução raiz independente ou execução filha assíncrona, inclusive para outra execução na mesma thread.

Ao adicionar delegação, siga o [exemplo de observador de fluxo](events.md#observe-a-harness-run). O observador deste início rápido aceita apenas observações da execução à qual está vinculado.

## Defina o transporte

Em uma integração em tempo real, substitua a impressão pela função de persistência e entrega da sua aplicação. Publique cada lote novo uma única vez e defina o que um consumidor pode recuperar ao se reconectar:

| Necessidade do consumidor                 | Configuração da aplicação                                                                           |
| ----------------------------------------- | --------------------------------------------------------------------------------------------------- |
| Eventos em tempo real armazenados à parte | Defina `retain_events=False` e persista os lotes que `observe()` retorna                            |
| Inspeção de eventos no próprio processo   | Mantenha o registro padrão de eventos e consulte `snapshot()`                                       |
| Restauração de mensagens e chamadas       | Use `DisplayFold` e salve [checkpoints de exibição](replay.md#restore-a-compact-display-checkpoint) |

No transporte, use IDs duráveis, defina a ordem e a retenção dos eventos e estabeleça o ponto de transição da reprodução para a entrega em tempo real. Defina como informar os clientes sobre lacunas na entrega. Aplique a política de visibilidade antes de publicar os eventos. Sua aplicação é responsável por essas decisões; o Stream Protocol fornece a conversão de eventos e o estado de exibição.

## Próximos passos

Consulte [Eventos e processadores](events.md) para conectar o fluxo em tempo real e filtrar conteúdo. Siga [Reprodução e recuperação](replay.md) para restaurar uma mensagem incompleta e confirmar que o conteúdo final é igual ao de uma entrega sem interrupções.
