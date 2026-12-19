---
title: Reprodução e recuperação
description: Exporte checkpoints compactos de exibição com o fluxo ativo e restaure o estado AG-UI do frontend de forma determinística quando o cliente se reconectar.
---

Quando um consumidor do fluxo reinicia no meio de um turno, um checkpoint permite continuar a mensagem do ponto em que parou. Salve o conteúdo de exibição e o estado do analisador na mesma posição; depois, forneça o restante do fluxo sem alterações. Os exemplos mostram como restaurar a exibição, reproduzir o histórico de origem e distinguir essas operações da recuperação da execução do agente.

## Escolha a forma de recuperação

Use os dados que o seu Host reteve:

| Dados salvos                                | API                                                              | Resultado                                                         |
| ------------------------------------------- | ---------------------------------------------------------------- | ----------------------------------------------------------------- |
| Itens de exibição e estado de continuação   | `DisplayFold.restore(snapshot)`                                  | Restaura mensagens, chamadas de ferramenta e estado do analisador |
| Estado de continuação do observador         | `HarnessAguiStreamObserver.restore(continuation, processor=...)` | Continua a conversão do mesmo fluxo raiz                          |
| Prefixo finito e exato da origem do Harness | `await observer.resume(history)`                                 | Reconstitui a conversão ao reproduzir as observações de origem    |
| `HarnessState`                              | Inicie uma nova execução do Harness                              | Continua a execução do agente                                     |

Armazene o checkpoint junto com a posição que o Host usa para selecionar o sufixo. Retome imediatamente após essa posição, sem lacunas nem sobreposição. Use a mesma versão do Harness e do Stream Protocol e mantenha a política do processador ao reconstruir o estado.

## Restaure um checkpoint compacto de exibição

Execute este exemplo completo no [ambiente do início rápido](getting-started.md). Ele interrompe uma mensagem logo após `Hello`, serializa o checkpoint e o restaura antes de receber ` world`:

```python
from a13n_stream_protocol.display import DisplayFold, DisplaySnapshot

prefix = [
    {"type": "TEXT_MESSAGE_START", "messageId": "message-1", "role": "assistant", "timestamp": 1000},
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": "Hello", "timestamp": 1001},
]
suffix = [
    {"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": " world", "timestamp": 1002},
    {"type": "TEXT_MESSAGE_END", "messageId": "message-1", "timestamp": 1003},
]
fold = DisplayFold("run-example")
fold.fold(prefix)
checkpoint_json = fold.export().model_dump_json()

restored = DisplayFold.restore(DisplaySnapshot.model_validate_json(checkpoint_json))
restored.fold(suffix)

uninterrupted = DisplayFold("run-example")
uninterrupted.fold(prefix + suffix)
assert restored.export() == uninterrupted.export()
item = next(iter(restored.items.values()))
assert item.content["text"] == "Hello world"
assert item.state == "completed"
```

As asserções verificam todo o snapshot restaurado, o texto final e o status de conclusão. `export()` retorna uma cópia independente e deixa abertas as mensagens e chamadas de ferramenta em andamento. No Host, persista `checkpoint_json` junto com a posição de entrega correspondente. Se o acumulador usar um processador, forneça o mesmo `processor=` ao criá-lo e ao restaurá-lo.

Para um fluxo nativo do Harness, use o conversor integrado ao acumulador. Este trecho de integração pressupõe `run_id`, `run_stream` e o método de armazenamento e entrega implementado pelo Host:

```python
fold = DisplayFold(run_id)
async for source in run_stream:
    observed = fold.fold(fold.events(source), source)
    await host.persist_and_publish(observed)
```

Passe `source` para que o acumulador também marque falhas em resultados de ferramenta, além de normalizar eventos convertidos. Exporte depois de processar um item de origem. O checkpoint contém o estado da conversão nativa, então o acumulador restaurado pode receber o próximo item no mesmo loop.

Quando uma exportação completa ficar cara, use `capture_delta()`:

1. Guarde os itens de capturas anteriores.
2. Incorpore as mudanças capturadas pelo ID do item. Uma correção mantém o ID existente.
3. Salve os itens combinados com o estado de continuação da nova captura e a posição correspondente no Host.

O delta contém apenas os itens alterados e precisa do prefixo anterior para formar um checkpoint completo. A captura do checkpoint e o acompanhamento da entrega ao vivo são independentes. Ao paginar, retire apenas itens imutáveis e preserve o próximo número de ordem. Consulte a [referência da API](api-reference.md#display-apis) para os tipos de exibição e limites de conteúdo.

## Retome a partir do histórico de origem

Use a reprodução da origem se o Host armazenar as observações brutas do Harness. Crie um novo observador, reconstitua seu estado com um prefixo finito e continue a partir do próximo item. Neste exemplo, `source_journal`, `cursor` e `host` pertencem à aplicação:

```python
from a13n_stream_protocol import HarnessAguiStreamObserver

observer = HarnessAguiStreamObserver(retain_events=False)
await observer.resume(source_journal.read_prefix(run_id=run_id, through=cursor))

async for item in source_journal.tail(run_id=run_id, after=cursor):
    await host.persist_and_publish(observer.observe(item))
```

`resume()` consome um iterável assíncrono e retorna `None`. O método reconstitui o estado sem publicar eventos históricos. Com `retain_events=True`, esses eventos também aparecem em `snapshot()`; o exemplo dispensa esse registro adicional.

### O que o Host precisa garantir

Forneça o prefixo exato, em ordem, de um fluxo raiz e suas filhas inline. Decodifique cada observação em um item público de origem do Harness para `observer.resume()`. Passe os registros serializados de eventos AG-UI a `DisplayFold.fold()`.

Use o mesmo cursor do Host para delimitar o prefixo e selecionar o sufixo ao vivo. Elimine entregas duplicadas e detecte lacunas antes da conversão. Espere a reprodução terminar antes de fornecer observações ao vivo: cada observador aceita chamadas em sequência.

Se você salvou `observer.export()`, restaure o estado diretamente com `HarnessAguiStreamObserver.restore(saved, processor=process_event)`. A restauração cria um observador sem retenção de eventos. Forneça o processador novamente: o estado salvo não inclui callbacks executáveis.

### Falhas e novas tentativas

Se `resume()` falhar ou for cancelado, o observador volta ao estado inicial. Corrija a origem do histórico e tente novamente com o prefixo completo. Depois de uma observação ou reprodução bem-sucedida, continue com `observe()`; o mesmo observador rejeita outra chamada a `resume()`.

## Retomada do observador e recuperação do agente

Use [Estado do Harness e retomada](../a13n-harness/state-and-resume.md) para continuar a execução do modelo ou de ferramentas. Isso cria uma nova execução com um novo observador. Guarde separadamente a exibição da execução anterior. A mesma separação vale para uma execução de compactação disparada pelo Host: salve em valores distintos o checkpoint de execução e a exibição do resumo.

## Erros e atomicidade

`AguiObservationError` sinaliza correlação, uso da reprodução ou substituição do processador inválidos. `TypeError` indica um tipo de entrada Python inválido. Se `observe()` falhar, o observador não registra o item de origem, o que permite ao Host corrigir a causa antes de tentar convertê-lo novamente.

Depois de uma conversão bem-sucedida, a persistência e a entrega obedecem ao contrato de transação do Host. Se uma delas falhar, o estado da conversão já terá avançado. Recupere a entrega com o lote de saída retido ou com um checkpoint salvo e seu sufixo, de modo que cada item de origem seja observado uma só vez.
