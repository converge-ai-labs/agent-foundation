---
title: Referência da API pública e dos payloads
sidebarTitle: API e payloads
description: Consulte os observadores do Stream Protocol, as APIs de checkpoint de exibição, os esquemas de eventos AG-UI personalizados e as regras de substituição dos processadores.
---

Consulte esta página ao implementar um consumidor. Para um exemplo executável, veja o [início rápido](getting-started.md). A ordem da integração e o uso de checkpoints estão em [Eventos e processadores](events.md) e [Reprodução e recuperação](replay.md).

## Nomes públicos

Importe estes nomes de `a13n_stream_protocol`:

| Nome                         | Para que serve                                                                                        |
| ---------------------------- | ----------------------------------------------------------------------------------------------------- |
| `HarnessAguiObserver`        | Converter uma origem que contém uma única execução                                                    |
| `HarnessAguiStreamObserver`  | Converter um fluxo raiz e atribuir eventos às filhas inline correspondentes                           |
| `AguiEventProcessor`         | Tipar um callback síncrono `(source, event) -> event or None`                                         |
| `AguiObservationError`       | Tratar observações, correlações, reproduções ou substituições inválidas                               |
| `AUTHORED_INPUT_EVENT_NAMES` | Selecionar entradas escritas pelo usuário e instruções de direcionamento                              |
| `ContentMetadata`            | Ler metadados de exibição, origem, mídia e aplicação                                                  |
| `tool_result_content`        | Projetar valores públicos de ferramentas como texto ou partes ordenadas de conteúdo, sem E/S de mídia |
| `fragment_custom_event`      | Dividir um evento CUSTOM que excede o limite de tamanho                                               |
| `CustomEventAssembler`       | Remontar eventos CUSTOM completos a partir de quadros ordenados                                       |
| `__version__`                | Ler a versão da distribuição instalada                                                                |

As duas classes de observador aceitam `processor=None` e `retain_events=True`:

| Membro                                 | Comportamento                                                                       |
| -------------------------------------- | ----------------------------------------------------------------------------------- |
| `observe(item)`                        | Retorna os novos eventos convertidos em uma tupla independente                      |
| `event_count`                          | Conta os quadros retidos após a aplicação do processador                            |
| `snapshot(*, start=0, stop=None)`      | Lê cópias dos quadros no intervalo semiaberto `[start, stop)`                       |
| `await resume(history)`                | Reconstitui um observador novo a partir de um prefixo finito e assíncrono da origem |
| `export()`                             | Retorna uma cópia do estado de continuação da conversão, sem o registro de eventos  |
| `restore(continuation, processor=...)` | Cria um observador sem retenção de eventos a partir do estado de conversão salvo    |
| `thread_id`, `run_id`                  | Identificam a origem associada; ambos começam como `None`                           |

### APIs de exibição

Importe `DisplayFold`, `DisplaySnapshot`, `DisplayContinuation`, `Item` e `StreamPosition` de `a13n_stream_protocol.display`.

| Operação                                                                | Resultado                                                                       |
| ----------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| `DisplayFold(run_id, *, attempt=0, full_content=False, processor=None)` | Cria um acumulador que converte eventos e reúne conteúdo para exibição          |
| `fold.events(source)`                                                   | Converte um item nativo da origem em eventos AG-UI serializados                 |
| `fold.fold(events, source=None)`                                        | Acumula eventos e retorna a sequência e as alterações nos itens                 |
| `fold.export()`                                                         | Copia todos os itens com seu estado de continuação                              |
| `DisplayFold.restore(snapshot, processor=None)`                         | Restaura o checkpoint                                                           |
| `fold.capture_delta()`                                                  | Copia os itens alterados desde a última captura e o estado atual de continuação |
| `fold.export_continuation()`                                            | Copia separadamente o estado do analisador                                      |

Por padrão, a prévia limita cada campo de texto, argumentos ou resultado a 262.144 caracteres e indica truncamento. Se o payload de uma observação for grande, a prévia padrão registra apenas o nome do evento. `full_content=True` mantém todo o conteúdo de exibição. O tamanho da conversa retida continua crescendo com a quantidade e o tamanho dos itens. Use o [procedimento de checkpoint](replay.md#restore-a-compact-display-checkpoint) para manter juntos o conteúdo, a continuação e a seleção do sufixo.

## Fragmente um evento personalizado completo

Execute este ciclo em memória para testar o tratamento de quadros no consumidor:

```python
from ag_ui.core.events import CustomEvent
from a13n_stream_protocol import CustomEventAssembler, fragment_custom_event

original = CustomEvent(name="example.document", value={"text": "x" * 60_000})
frames = fragment_custom_event(original, identity="document-1")
assembler = CustomEventAssembler()
complete = None
for frame in frames:
    complete = assembler.accept(frame.model_dump(mode="json", by_alias=True))
assert complete is not None
assert complete["name"] == "example.document"
assert complete["value"] == original.value
assert not assembler.gap
```

Passe a `accept()` o envelope CUSTOM serializado por inteiro. Eventos cujo JSON em UTF-8 ocupa até 48 KiB permanecem intactos. Eventos maiores são divididos em quadros `a13n.stream.fragment`, com `id`, `index`, `count` e a string `data`. Use identidades distintas para eventos que podem chegar intercalados.

Por padrão, o remontador aceita até 64 MiB de dados pendentes e oito identidades pendentes. Os dois limites precisam ser positivos. `accept()` retorna um evento completo ou `None` quando aguarda ou rejeita uma sequência. Fragmentos inválidos, inconsistentes, fora de ordem, aninhados ou acima do limite ativam `gap`, que permanece ativo naquela instância.

Crie um novo remontador ao iniciar outra assinatura. Para continuar de um checkpoint, use `export()` e `restore(state)` para preservar os fragmentos pendentes. `DisplayFold` inclui esse estado no checkpoint. Cabe ao Host tratar o encerramento do transporte e os timeouts: o remontador não consegue inferir pela ausência de novos dados que o quadro final não chegou.

## Metadados de entrada e mídia

Leia os papéis e IDs das mensagens de entrada em `value.event.role` e `value.event.message_id` de eventos CUSTOM. Os metadados ficam no nível superior. Os padrões de `ContentMetadata` são `display=True`, `source_id=None` e `media=False`. `from_native()` lê um dicionário; para outros tipos, retorna os valores padrão. Metadados adicionais da aplicação são preservados como dados de apresentação.

Na exibição normal, oculte o conteúdo com `display=False`. Use `AUTHORED_INPUT_EVENT_NAMES` para textos do usuário e instruções de direcionamento. Marcadores de cache não incluem conteúdo para exibição. Observações de mídia usam `a13n.input.media` e `media=True`:

| Entrada nativa         | Descritor público                                          |
| ---------------------- | ---------------------------------------------------------- |
| Bytes binários         | Categoria, tipo de mídia, tamanho e `payload_omitted=True` |
| URL HTTP(S) de arquivo | URL e tipo de mídia, quando disponível                     |
| Outros esquemas de URL | Payload omitido                                            |
| Arquivo enviado        | ID do arquivo, nome do provedor e tipo de mídia            |

Resolva as referências segundo a política de acesso atual do Host. A projeção não busca a mídia nem concede acesso ao arquivo. Guarde separadamente a entrada original do modelo se sua aplicação precisar restaurá-la.

## Eventos terminais

Use o desfecho para decidir o que mostrar na interface:

| Evento                                                    | Interpretação                                                            |
| --------------------------------------------------------- | ------------------------------------------------------------------------ |
| `RUN_FINISHED`, sucesso                                   | Exiba o resultado concluído e o consumo                                  |
| `RUN_FINISHED`, `outcome.type="interrupt"`                | Encaminhe as chamadas adiadas ou aprovações ao fluxo de resposta do Host |
| `RUN_FINISHED`, `outcome.type="cancelled"`                | Mostre o cancelamento                                                    |
| `RUN_ERROR`                                               | Mostre a mensagem e o código de falha seguros, além do consumo           |
| `SUBAGENT_STARTED`, `SUBAGENT_FINISHED`, `SUBAGENT_ERROR` | Atualize a exibição da filha inline identificada pelo evento             |

Em uma interrupção, `id` identifica o destino da resposta adiada; `toolCallId` identifica a chamada do modelo para correlacioná-la com a transcrição. Chamadas diretas usam o mesmo ID nos dois campos. O Host é responsável por validar as respostas. Um resultado concluído que não possa ser representado em JSON é omitido e recebe a marca `result_omitted` em `rawEvent`.

Os metadados da origem preservam a thread, a execução, a sequência e o momento do evento. Eventos terminais determinam o que a interface exibe. Os registros no banco de dados do Host são a fonte de verdade para armazenamento durável e cobrança.

## Limites de substituição do processador

O processador recebe o evento completo antes da fragmentação. Retorne `None` para omiti-lo ou substitua um dos campos de conteúdo abaixo, preservando todos os campos estruturais:

| Família de eventos                                     | Campo editável    |
| ------------------------------------------------------ | ----------------- |
| Deltas de texto, raciocínio e argumentos de ferramenta | `delta`           |
| Raciocínio criptografado                               | `encrypted_value` |
| Resultado de ferramenta                                | `content`         |
| Execução concluída                                     | `result`          |
| Erro de execução                                       | `message`         |
| Eventos CUSTOM e outros não listados                   | Nenhum            |

Preserve o tipo, os IDs, os timestamps, o ciclo de vida e a correlação com a origem. Se a política exigir ocultar um payload CUSTOM, omita o evento inteiro. A validação termina antes de o observador registrar o item de origem. Use processadores determinísticos e sem efeitos colaterais. Persista ou publique o lote só depois que `observe()` retornar.
