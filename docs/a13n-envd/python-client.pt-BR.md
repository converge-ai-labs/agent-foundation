---
title: Cliente EIP em Python
description: Use a13n-envd-client em Python para conectar dispositivos Envd, negociar sessões EIP, transferir arquivos e saídas de processos e chamar métodos RPC gerados.
---

Use `a13n-envd-client` ao implementar um provedor de ambientes ou outra integração EIP confiável. O cliente gerencia a conexão com o dispositivo, os escopos das sessões e as operações do protocolo. Em aplicações com agentes, comece pelos [provedores de ambientes](../environments/index.md), que adaptam essas operações para o Harness.

O Host prepara o destino: instala e inicia o Envd, fornece credenciais e retém o estado do destino. Com WebSocket reverso, o Host também aceita e autentica a conexão. O cliente de baixo nível assume quando o transporte fica disponível.

## Instalação

Use Python 3.13 ou posterior:

```console
uv add a13n-envd-client
```

Use versões correspondentes do cliente e do daemon nativo para imagens personalizadas e endpoints remotos. Para os exemplos do código-fonte, use o lockfile do repositório e o daemon compilado a partir da mesma revisão.

Na inicialização, o cliente e o daemon informam um ao outro os recursos que oferecem. A interoperabilidade depende dos esquemas usados na comunicação e dos métodos anunciados pelo daemon. O cliente usa o namespace Python gerado `eip.v1` e o perfil de quadros de dados binários `1`. EIP `1.0` identifica o esquema de origem. O cliente e o daemon não negociam nem comparam esse identificador. No Linux, `sandbox.mode: filesystem` exige Landlock ABI 3 ou superior no destino.

## Conecte-se a um daemon HTTP existente

Com o daemon HTTP em execução, defina `ENVD_ENDPOINT` como a origem raiz (por exemplo, `https://sandbox.example:8080`; o cliente acrescenta `/eip/control` automaticamente), `ENVD_CREDENTIAL` como a credencial emitida pelo Host e `ENVD_DEVICE_ID` como a identidade esperada. Em seguida, execute:

```python
import asyncio
import os

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import SessionConfiguration


async def main() -> None:
    transport = HttpTransport(
        endpoint=os.environ["ENVD_ENDPOINT"],
        credential=os.environ["ENVD_CREDENTIAL"],
    )
    device = await EIPDeviceConnection.initialize(
        transport, expected_device_id=os.environ["ENVD_DEVICE_ID"],
    )
    async with device:
        info = await device.describe()  # Discovery does not open a Session.
        print(info.device_id, info.default_working_directory)
        async with await device.open_session(
            configuration=SessionConfiguration(
                working_directory=info.default_working_directory,
            ),
            required_methods=("file.read_text",),
        ) as session:
            print(session.session_id, session.descriptor.working_directory)



if __name__ == "__main__":
    asyncio.run(main())
```

O exemplo inicializa o dispositivo, consulta o diretório padrão e abre uma sessão nele. A inicialização confere a identidade e lê o descritor do dispositivo sem abrir uma sessão. `open_session()` cria um escopo independente com diretório de trabalho fixo e verifica a prontidão antes de retornar.

Ao sair do contexto interno, a sessão fecha. Ao sair do contexto do dispositivo, fecham-se as sessões sob seu controle e o transporte. O daemon externo e os arquivos do dispositivo continuam disponíveis ao Host que os gerencia.

## Escolha um transporte

Use o transporte que seu Host preparou:

| Transporte                                    | O que fornecer                                                          | Responsabilidades e restrições                                                                                 |
| --------------------------------------------- | ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `StdioTransport(reader, writer, process=...)` | Fluxos asyncio do processo pai                                          | Controle EIP multiplexado e quadros binários sobre pipes confiáveis                                            |
| `StdioTransport.from_process(process)`        | Subprocesso asyncio já iniciado com stdin e stdout conectados por pipes | Política de inicialização, diretório de runtime obrigatório, consumo de stderr e isolamento ficam com o Host   |
| `HttpTransport(endpoint, credential, ...)`    | URL base do daemon e credencial de conexão                              | Requisições autenticadas e fluxos brutos de transferência; o cliente gerencia seu pool HTTP interno            |
| `AcceptedWebSocketTransport(connection, ...)` | `WebSocketConnection` já aceita e autenticada                           | Exige `eip.v1` negociado. A escuta, a conexão de saída e a autenticação do upgrade ficam fora desse transporte |

HTTP e stdio têm limite padrão de 16 MiB por requisição e resposta de controle (`max_request_bytes` e `max_response_bytes`). `AcceptedWebSocketTransport` usa 1 MiB para cada uma. Nos três transportes, o padrão de `max_transfer_frame_bytes` é 1 MiB. Defina valores positivos. A negociação pode reduzi-los aos limites do descritor. A disponibilidade de métodos é verificada à parte.

### Opções de HTTP

| Opção                                     | Padrão                | Significado                                                                                                                     |
| ----------------------------------------- | --------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `verify`                                  | `True`                | Verifica TLS; aceita contexto SSL ou caminho de CA. `False` explícito desabilita a verificação do certificado e do nome de host |
| `request_timeout`                         | `30.0` segundos       | Timeouts de conexão e requisição; o prazo para ler respostas de controle considera os limites de cada operação                  |
| `allow_plaintext_private_link`            | `False`               | Permite explicitamente HTTP sem TLS em conexões privadas compatíveis do provedor                                                |
| `max_request_bytes`, `max_response_bytes` | `16777216` bytes cada | Limites de requisição e resposta de controle                                                                                    |
| `max_transfer_frame_bytes`                | `1048576` bytes       | Limite do quadro de transferência                                                                                               |

Conexões HTTPS respeitam `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY` e seus equivalentes em minúsculas por `httpx2`. Considere o proxy do operador da implantação parte da infraestrutura confiável de roteamento. Conexões sem TLS em loopback ou em links privados compatíveis do provedor são diretas para manter as credenciais no enlace escolhido. Redirecionamentos ficam desativados.

Configure o TLS com `verify`. `SSL_CERT_FILE` e `SSL_CERT_DIR` não selecionam as raízes de confiança desse transporte. `normalize_http_endpoint()` verifica a mesma política de URL sem se conectar. Veja em [Envd remoto](../environments/remote-envd.md) as origens permitidas, o TLS e quem gerencia as credenciais.

Em um adaptador personalizado de WebSocket já aceito, forneça `subprotocol` e os métodos assíncronos `send`, `recv`, `close` e `wait_closed`. Autentique a conexão antes de entregá-la ao transporte. Converta desconexões do framework em `EOFError` ou `OSError` e implemente `wait_closed` sem consumir mensagens necessárias ao loop de `recv` do transporte.

## Responsabilidades do dispositivo e da sessão

Mantenha uma `EIPDeviceConnection` ativa enquanto os adaptadores usarem suas sessões. Inicialize-a com o transporte e `expected_device_id`. Use `expected_device_id=None` somente em um primeiro contato explícito para cadastro. Guarde a identidade retornada e confira-a nas próximas conexões.

A inicialização também aceita nome e versão do cliente, `initialization_timeout=10.0`, `request_timeout=None` e `max_in_flight=32` por sessão. Os métodos do dispositivo separam descoberta e execução:

- `descriptor` lê informações do dispositivo em cache; `describe()` busca uma visão atualizada. Ambos informam dados do sistema, estilo de caminhos, diretório padrão e disponibilidade da descoberta de diretórios.
- `metrics()` lê a última amostra em cache quando `device.metrics` é anunciado. Ele não abre sessão nem inicia coleta; `sample` fica como `None` até a primeira coleta terminar. Veja [Monitoramento e interpretação das amostras](monitoring.md#system-information-and-resource-monitoring).
- `list_directories(DirectoryListParams(...))` lista um nível de diretórios com caminho absoluto, offset, limite, ID esperado do dispositivo e geração. A chamada não abre uma sessão.
- `open_session(configuration=None, required_methods=(), readiness_timeout=10.0)` cria uma nova sessão. Sem configuração explícita, o cliente envia uma configuração vazia que herda os padrões de inicialização. Use `SessionConfiguration` para selecionar diretório de trabalho, sandbox, modo de saída de rede, ciclo de vida e disponibilidade de comandos, dentro das permissões da implantação. Forneça `configuration.egress` quando o modo efetivo da sessão for controlado. Os modos herdado e negado rejeitam o campo. `required_methods` verifica se o daemon anuncia os métodos; as permissões efetivas seguem o limite da execução.
- `attach_session(descriptor, owner_epoch=None)` assume a sessão existente exata, antes da expiração e na mesma geração do dispositivo. A época padrão é a do descritor salvo mais um. Se houver vários responsáveis concorrentes pela recuperação, o Host deve alocar e persistir uma época mais recente sob o lock de execução. A operação não repete nem retoma transferências ou chamadas.
- `close()` fecha as sessões sob controle local e depois a conexão física.

A sessão mantém seu `client` gerado, suas transferências, comandos, saídas e namespace de comprovantes. Identidade, geração e diretório de trabalho permanecem fixos. Em qualquer transporte, sessões podem rodar em paralelo. O mesmo ID de operação em sessões diferentes se refere a registros distintos.

Com `EIPSession.describe()` e `readiness(timeout=10.0)` você inspeciona a sessão. Para trabalhar com recursos, use `open_reader()`, `open_writer()`, `open_output()` ou `observe_computer()`. O cliente mantém o keepalive enquanto a sessão estiver aberta. `close()` e `abort()` mantêm as demais sessões e o transporte emprestado intactos. `abort()` tenta fechar dentro de um prazo; operações de desfecho incerto ainda precisam ser reconciliadas.

Passe `SessionLifecyclePolicy(idle_timeout_ms=3600000, max_lifetime_ms=None)` em `SessionConfiguration.lifecycle` para selecionar a política de retenção imutável da sessão. O padrão do dispositivo é uma hora de inatividade, sem duração máxima. `EIPSession.detach()` interrompe o keepalive, desvincula o cliente e atualiza o prazo de inatividade, mantendo comandos nativos, saída e comprovantes. Salve o descritor antes de desvincular para poder reconectar. O fechamento explícito remove esses recursos. Reiniciar o daemon ou deixar a sessão expirar torna os recursos antigos indisponíveis.

Se a resposta de `process.start` ficar incerta, use o método gerado `process_resolve_start` com `ProcessResolveStartParams(context=..., target_operation_id=...)`. A consulta observa a inicialização original sem executar o comando de novo. Se for bem-sucedida, retorna a referência e o comprovante originais com o status atual do processo. Se faltarem registros, o desfecho continua desconhecido.

Atualizar o descritor pode restringir métodos e limites. Uma resposta de que a sessão não está pronta ou uma falha de protocolo local bloqueia essa sessão. A corrupção ou perda do transporte encerra todos os escopos locais da conexão.

## Leia e grave arquivos binários

Passe caminhos absolutos no **namespace de sistema de arquivos do dispositivo**, como `/work/report.txt` em POSIX ou `/C:/work/report.txt` e `/UNC/server/share/report.txt` no Windows. Aliases de montagem e caminhos virtuais agregados pertencem à camada de ambientes do Harness. O diretório de trabalho fornece um padrão; a conta de execução e o limite configurado determinam o acesso.

Com uma sessão pronta, os métodos necessários e acesso ao sistema de arquivos, grave e leia um arquivo:

```python
from a13n_envd_client.eip.v1 import EIPPath

path = EIPPath(path="/work/report.txt")

async with session.open_writer(path, mode="upsert") as writer:
    await writer.write(b"Hello from EIP\n")
    committed = await writer.commit()

async with session.open_reader(path) as reader:
    async for chunk in reader:
        print(chunk.decode("utf-8"), end="")
    completion = reader.completion
```

O exemplo grava bytes ASCII. Para fluxos UTF-8 arbitrários, use um decodificador incremental, pois um bloco pode terminar no meio de um caractere. Em transferências grandes, use um destino com capacidade limitada para manter o consumo de memória previsível.

### Leitor

`open_reader(path, byte_range=None, transfer_timeout_ms=None)` retorna um contexto `EIPFileReader` que só pode ser aberto uma vez. Ele vincula a transferência, valida offsets e digests e fecha o leitor com um resultado tipado de conclusão. Consulte `opened` para o resultado da abertura e `open_context` para o contexto da operação. `completion` fica disponível após a confirmação do desfecho terminal.

### Gravador

`open_writer(path, mode=..., executable=None, transfer_timeout_ms=None)` retorna um contexto `EIPFileWriter` para gravação em etapas, que só pode ser aberto uma vez. Passe um `FileWriteMode` gerado ou seu valor em string. `write()` aceita bytes, bytearray ou memoryview, aplica limites de transferência e divide blocos de acordo com o tamanho de quadro negociado.

> [!IMPORTANT]
> Chame `await writer.commit()` para publicar o arquivo. Sair do contexto sem um commit bem-sucedido descarta os dados preparados. O commit fecha o fluxo, confere SHA-256 e contagens de bytes e então chama a operação de commit do daemon.

Para verificar o que ocorreu, inspecione `opened`, `transferred_bytes`, `open_context`, `commit_context` e `result` após o commit. Guarde o ID da operação de commit se precisar recuperá-la depois. Um commit já enviado pode terminar após um timeout local. Nesse caso, o aborto pode indicar que ele está em andamento ou já terminou.

## Leia a saída retida de um processo

Use `open_output(reference, start_offset=0, observed=None)` para ler saída retida sem depender de uma referência ativa de processo. A referência aceita o tipo gerado ou uma string. Em `observed`, você pode fornecer um `OutputInfo` anterior correspondente.

```python
reader = session.open_output(output_reference)
while not reader.eof:
    page = await reader.read_page(wait_ms=1000)
    consume_bytes(page.data)
    # Persist offsets only under the Host's own output-retention policy.
```

Forneça `output_reference` e `consume_bytes` da aplicação nesse trecho. Cada `EIPOutputPage` contém `start_offset`, `next_offset`, `data`, `output` e `eof`. O leitor expõe sua referência, o offset, as informações de saída mais recentes e o estado de EOF. A iteração assíncrona produz blocos não vazios e aguarda em páginas de um segundo.

O leitor confere a identidade da referência, a continuidade dos offsets, a monotonicidade dos contadores e do estado de conclusão, a imutabilidade dos prefixos da prévia e a contagem final de bytes. Dados inconsistentes bloqueiam a sessão com um erro de protocolo. EOF indica que o produtor terminou e que a leitura chegou ao fim do conteúdo retido. Para saber se todos os bytes gerados foram retidos, consulte `OutputInfo.content_complete` e os contadores de produção e retenção.

## Transmita a tela

Use `session.open_screen_stream()` em uma sessão que anuncia os dois métodos de transmissão de tela. Por padrão, o fluxo captura a tela principal. Passe `target_id` para selecionar outra. Itere sobre `ScreenFrame` para ler os bytes `jpeg`, `width`, `height`, `sequence` e `captured_at_ms` de cada quadro. Ao sair do contexto, a captura para e o leitor é liberado.

```python
async with session.open_screen_stream(max_dimension=1280, min_interval_ms=1000) as stream:
    async for frame in stream:
        print(frame.sequence, frame.width, frame.height)
```

Por padrão, o fluxo pula capturas sem alterações entre atualizações periódicas. Passe `diff_skip=False` para emitir todas as capturas.

## Timeouts, cancelamento e comprovantes

Forneça um `EIPCallContext` a cada operação lógica. O ID da operação contém entre 1 e 128 caracteres e é separado do ID da requisição JSON-RPC. O `timeout_ms` opcional é um uint64 positivo. Preserve a identidade original ao reconciliar uma operação conforme as regras de comprovantes e reprodução do método.

`timeout_ms` explícito define o prazo da operação. A admissão local tem seu próprio prazo. A espera pela resposta permite o prazo da operação mais a tolerância do coordenador, de 30 segundos quando o timeout da requisição não estiver configurado. Uma operação com prazo de 60 segundos pode, assim, esperar 90 segundos pela resposta. Sem prazo próprio da operação, vale o timeout configurado da requisição. A inicialização e a prontidão mantêm os prazos dos escopos que as contêm.

Após cancelamento, perda de conexão ou timeout local, inspecione qualquer alteração já enviada antes de escolher o próximo passo. Use `receipt.get`, uma reprodução aceita pelo método e pela janela de evidências retidas ou a inspeção do estado nativo. O cliente não repete automaticamente operações de desfecho ambíguo. `operation.cancel` solicita o encerramento; inspecione o recurso de destino para confirmar o estado final.

Integrações de transporte personalizadas usam `RequestCoordinator` para centralizar a leitura do dispositivo, correlacionar requisições e limitar a admissão. Usam `SessionRequester` para operações e transferências com escopo. Requisições já enviadas que o chamador abandona mantêm a correlação e ocupam capacidade até uma resposta ou o encerramento do transporte. Cancelar no chamador mantém uma escrita stdio compartilhada em andamento. Integrações comuns usam `EIPSession` e seu cliente gerado sobre essas primitivas.

## Referência de erros

Use a exceção e seus detalhes para distinguir estado local inválido, falha de transporte e erro do daemon correlacionado à requisição:

| Exceção                   | Significado ou evidência                                                                    |
| ------------------------- | ------------------------------------------------------------------------------------------- |
| `EIPClientError`          | Falha base do cliente                                                                       |
| `EIPProtocolError`        | Enquadramento, correlação ou dados de protocolo inválidos                                   |
| `EIPTransportError`       | Falha de transporte antes de uma resposta correlacionada válida                             |
| `EIPTransportClosedError` | Transporte fechado, possivelmente com requisições em andamento                              |
| `EIPConnectionError`      | Falha de conexão ou troca de mensagens; verifique os comprovantes antes de tentar novamente |
| `EIPRequestTimeoutError`  | Prazo de espera local expirado; inspecione `dispatched`                                     |
| `EIPMethodError`          | Erro EIP correlacionado válido; inspecione `error` tipado                                   |
| `EIPSessionStateError`    | Estado local inválido da sessão ou do auxiliar, ou método indisponível                      |
| `EIPTransferError`        | Reinicialização ou falha da transferência, com `status` e `offset` opcionais                |

Transportes personalizados implementam `EIPTransport` e trocam valores `ControlFrame` ou `DataFrame` binários gerados por meio de `EIPTransportFrame`. Preserve o enquadramento, os limites de tamanho, a serialização e a semântica do ciclo de vida. O Host continua responsável pelo provisionamento.

## Referência dos métodos gerados

Importe modelos de parâmetros e resultados, enums, codecs, `EIP_PROTOCOL_VERSION` e o `EIPClient` de baixo nível de `a13n_envd_client.eip.v1`. A tabela segue os metadados `METHODS` desse módulo. A IDL e o gerador definem o protocolo. Quando os esquemas mudarem, atualize o código-fonte da IDL e gere os módulos de cliente novamente.

Confira o descritor inicializado antes de chamar um método. Verifique tanto a disponibilidade no código Python gerado quanto a lista anunciada pelo daemon configurado.

As leituras de acessibilidade nativas da tabela usam a classe de reprodução `active_only`. Alterações nativas usam os métodos exatos `computer.ax_*`, `computer.uia_*` e `computer.atspi_*`, com parâmetros tipados e `AccessibilityMutationResult`. Todas usam `terminal_evidence`. O mapa `METHODS` gerado lista cada operação exata, incluindo 19 alterações AX, 32 UIA e 30 AT-SPI. Confira a lista de métodos negociados antes de chamar.

| Método EIP                     | Método Python                  | Parâmetros                        | Resultado                         | Classe de reprodução |
| ------------------------------ | ------------------------------ | --------------------------------- | --------------------------------- | -------------------- |
| `browser.describe`             | `browser_describe`             | `BrowserDescribeParams`           | `BrowserState`                    | `ledger_external`    |
| `browser.open_cdp`             | `browser_open_cdp`             | `BrowserOpenCdpParams`            | `BrowserState`                    | `ledger_external`    |
| `browser.prepare`              | `browser_prepare`              | `BrowserPrepareParams`            | `BrowserState`                    | `ledger_external`    |
| `browser.stop`                 | `browser_stop`                 | `BrowserStopParams`               | `BrowserState`                    | `ledger_external`    |
| `computer.a11y_describe`       | `computer_a11y_describe`       | `ComputerA11yDescribeParams`      | `AccessibilityDescription`        | `active_only`        |
| `computer.a11y_find`           | `computer_a11y_find`           | `ComputerA11yFindParams`          | `AccessibilityTree`               | `active_only`        |
| `computer.a11y_inspect`        | `computer_a11y_inspect`        | `ComputerA11yInspectParams`       | `AccessibilityTree`               | `active_only`        |
| `computer.a11y_range`          | `computer_a11y_range`          | `ComputerA11yRangeParams`         | `AccessibilityRangeResult`        | `active_only`        |
| `computer.a11y_range_read`     | `computer_a11y_range_read`     | `ComputerA11yRangeReadParams`     | `AccessibilityRangeResult`        | `active_only`        |
| `computer.a11y_read`           | `computer_a11y_read`           | `ComputerA11yReadParams`          | `AccessibilityContent`            | `active_only`        |
| `computer.a11y_roots`          | `computer_a11y_roots`          | `ComputerA11yRootsParams`         | `AccessibilityTree`               | `active_only`        |
| `computer.read_clipboard`      | `computer_read_clipboard`      | `ComputerReadClipboardParams`     | `ComputerReadClipboardResult`     | `active_only`        |
| `computer.write_clipboard`     | `computer_write_clipboard`     | `ComputerWriteClipboardParams`    | `ComputerWriteClipboardResult`    | `terminal_evidence`  |
| `computer.describe`            | `computer_describe`            | `ComputerDescribeParams`          | `ComputerDescribeResult`          | `active_only`        |
| `computer.observe`             | `computer_observe`             | `ComputerObserveParams`           | `ComputerObserveResult`           | `active_only`        |
| `computer.zoom`                | `computer_zoom`                | `ComputerZoomParams`              | `ComputerZoomResult`              | `active_only`        |
| `computer.close_observation`   | `computer_close_observation`   | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`        |
| `computer.open_screen_stream`  | `computer_open_screen_stream`  | `ComputerOpenScreenStreamParams`  | `ComputerOpenScreenStreamResult`  | `active_only`        |
| `computer.close_screen_stream` | `computer_close_screen_stream` | `ComputerCloseScreenStreamParams` | `ComputerCloseScreenStreamResult` | `active_only`        |
| `computer.click`               | `computer_click`               | `ComputerClickParams`             | `ComputerActionResult`            | `terminal_evidence`  |
| `computer.move`                | `computer_move`                | `ComputerMoveParams`              | `ComputerActionResult`            | `terminal_evidence`  |
| `computer.drag`                | `computer_drag`                | `ComputerDragParams`              | `ComputerActionResult`            | `terminal_evidence`  |
| `computer.scroll`              | `computer_scroll`              | `ComputerScrollParams`            | `ComputerActionResult`            | `terminal_evidence`  |
| `computer.type_text`           | `computer_type_text`           | `ComputerTypeTextParams`          | `ComputerActionResult`            | `terminal_evidence`  |
| `computer.press_keys`          | `computer_press_keys`          | `ComputerPressKeysParams`         | `ComputerActionResult`            | `terminal_evidence`  |
| `device.describe`              | `device_describe`              | `DeviceDescribeParams`            | `DeviceDescribeResult`            | `ledger_external`    |
| `device.metrics`               | `device_metrics`               | `DeviceMetricsParams`             | `DeviceMetricsResult`             | `ledger_external`    |
| `directory.list`               | `directory_list`               | `DirectoryListParams`             | `DirectoryListResult`             | `ledger_external`    |
| `egress.update`                | `egress_update`                | `EgressUpdateParams`              | `EgressUpdateResult`              | `ledger_external`    |
| `environment.describe`         | `environment_describe`         | `EnvironmentDescribeParams`       | `EnvironmentDescribeResult`       | `active_only`        |
| `environment.readiness`        | `environment_readiness`        | `EnvironmentReadinessParams`      | `EnvironmentReadinessResult`      | `active_only`        |
| `file.abort_writer`            | `file_abort_writer`            | `FileWriterAbortParams`           | `FileWriterAbortResult`           | `active_only`        |
| `file.close_reader`            | `file_close_reader`            | `FileReaderCloseParams`           | `FileReaderCloseResult`           | `active_only`        |
| `file.commit_writer`           | `file_commit_writer`           | `FileWriterCommitParams`          | `FileWriterCommitResult`          | `terminal_evidence`  |
| `file.copy`                    | `file_copy`                    | `FileCopyParams`                  | `FileCopyResult`                  | `terminal_evidence`  |
| `file.discover_documents`      | `file_discover_documents`      | `FileDiscoverDocumentsParams`     | `FileDiscoverDocumentsResult`     | `active_only`        |
| `file.find`                    | `file_find`                    | `FileFindParams`                  | `FileFindResult`                  | `active_only`        |
| `file.list`                    | `file_list`                    | `FileListParams`                  | `FileListResult`                  | `active_only`        |
| `file.mkdir`                   | `file_mkdir`                   | `FileMkdirParams`                 | `FileMkdirResult`                 | `terminal_evidence`  |
| `file.move`                    | `file_move`                    | `FileMoveParams`                  | `FileMoveResult`                  | `terminal_evidence`  |
| `file.open_reader`             | `file_open_reader`             | `FileReaderOpenParams`            | `FileReaderOpenResult`            | `active_only`        |
| `file.open_writer`             | `file_open_writer`             | `FileWriterOpenParams`            | `FileWriterOpenResult`            | `active_only`        |
| `file.patch_text`              | `file_patch_text`              | `FilePatchTextParams`             | `FilePatchTextResult`             | `terminal_evidence`  |
| `file.read_text`               | `file_read_text`               | `FileReadTextParams`              | `FileReadTextResult`              | `active_only`        |
| `file.remove`                  | `file_remove`                  | `FileRemoveParams`                | `FileRemoveResult`                | `terminal_evidence`  |
| `file.search`                  | `file_search`                  | `FileSearchParams`                | `FileSearchResult`                | `active_only`        |
| `file.stat`                    | `file_stat`                    | `FileStatParams`                  | `FileStatResult`                  | `active_only`        |
| `file.tree`                    | `file_tree`                    | `FileTreeParams`                  | `FileTreeResult`                  | `active_only`        |
| `file.write_text`              | `file_write_text`              | `FileWriteTextParams`             | `FileWriteTextResult`             | `terminal_evidence`  |
| `initialize`                   | `initialize`                   | `InitializeParams`                | `InitializeResult`                | `ledger_external`    |
| `operation.cancel`             | `operation_cancel`             | `OperationCancelParams`           | `OperationCancelResult`           | `active_only`        |
| `output.read`                  | `output_read`                  | `OutputReadParams`                | `OutputReadResult`                | `active_only`        |
| `output.release`               | `output_release`               | `OutputReleaseParams`             | `OutputReleaseResult`             | `terminal_evidence`  |
| `port.inspect`                 | `port_inspect`                 | `PortInspectParams`               | `PortInspectResult`               | `active_only`        |
| `port.wait`                    | `port_wait`                    | `PortWaitParams`                  | `PortWaitResult`                  | `active_only`        |
| `process.close_stdin`          | `process_close_stdin`          | `ProcessCloseStdinParams`         | `ProcessCloseStdinResult`         | `terminal_evidence`  |
| `process.inspect`              | `process_inspect`              | `ProcessInspectParams`            | `ProcessInspectResult`            | `active_only`        |
| `process.kill`                 | `process_kill`                 | `ProcessKillParams`               | `ProcessKillResult`               | `terminal_evidence`  |
| `process.release`              | `process_release`              | `ProcessReleaseParams`            | `ProcessReleaseResult`            | `terminal_evidence`  |
| `process.resolve_start`        | `process_resolve_start`        | `ProcessResolveStartParams`       | `ProcessStartResult`              | `active_only`        |
| `process.signal`               | `process_signal`               | `ProcessSignalParams`             | `ProcessSignalResult`             | `terminal_evidence`  |
| `process.start`                | `process_start`                | `ProcessStartParams`              | `ProcessStartResult`              | `terminal_evidence`  |
| `process.wait`                 | `process_wait`                 | `ProcessWaitParams`               | `ProcessWaitResult`               | `active_only`        |
| `process.write_stdin`          | `process_write_stdin`          | `ProcessWriteStdinParams`         | `ProcessWriteStdinResult`         | `terminal_evidence`  |
| `receipt.get`                  | `receipt_get`                  | `ReceiptGetParams`                | `ReceiptGetResult`                | `active_only`        |
| `session.attach`               | `session_attach`               | `SessionAttachParams`             | `SessionOpenResult`               | `ledger_external`    |
| `session.close`                | `session_close`                | `SessionCloseParams`              | `SessionCloseResult`              | `ledger_external`    |
| `session.detach`               | `session_detach`               | `SessionDetachParams`             | `SessionDetachResult`             | `ledger_external`    |
| `session.keepalive`            | `session_keepalive`            | `SessionKeepaliveParams`          | `SessionKeepaliveResult`          | `ledger_external`    |
| `session.open`                 | `session_open`                 | `SessionOpenParams`               | `SessionOpenResult`               | `ledger_external`    |
| `shell.exec`                   | `shell_exec`                   | `ShellExecParams`                 | `ShellExecResult`                 | `terminal_evidence`  |

Consulte o esquema do modelo da requisição para ver os campos exatos e as restrições de validação:

```python
from a13n_envd_client.eip.v1 import FileReadTextParams, METHODS

schema = FileReadTextParams.model_json_schema()
assert "context" in schema["properties"]
assert "file.read_text" in METHODS
```

O [contrato EIP](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-envd) explica os desfechos, as janelas de retenção de comprovantes, a integridade das transferências e a compatibilidade. Aplique suas regras de reprodução ao recuperar uma alteração de desfecho incerto. Um novo ID de operação representa um novo trabalho.

## Valide e escolha uma API de nível mais alto

No checkout do repositório, execute a suíte do cliente com cenários do protocolo:

```console
uv run --locked pytest packages/a13n-envd-client/tests
```

Esses testes cobrem enquadramento, sessões, erros, transferências e saída. Use os testes de integração do Envd para verificar a limpeza nativa e a disponibilidade do daemon. O Host define o sandbox externo. Veja [Local Envd](index.md#try-local-envd) para inicialização de processos e configuração de runtime sob controle do Host ou [Operações de ambiente](../environments/operations.md) para ferramentas de aplicação.
