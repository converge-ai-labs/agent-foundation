---
title: Logging
description: Configure logs estruturados em JSON ou no console na inicialização da aplicação e associe campos de contexto para correlacionar registros com a13n-logging.
---

Use `a13n-logging` para enviar logs Python a um terminal, a um coletor de JSON ou a um arquivo JSON com rotação. Configure a saída no executável e use loggers organizados por namespace ao longo da aplicação.

## Execute um exemplo local

1. Em uma aplicação que use Python 3.13 ou superior, instale o pacote com `uv add a13n-logging`.
2. Salve o código abaixo como `logging_example.py`.
3. Execute `uv run python logging_example.py`.

```python
from a13n_logging import LogFormat, configure_logging, get_logger, log_context

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")

with log_context(job_id="job-example"):
    logger.info("job_started", extra={"attempt": 1})
```

A saída padrão recebe um registro JSON. O campo `message` contém `job_started`, `job_id` contém `job-example` e `attempt` vale `1`. O registro também inclui `timestamp` em UTC, `level` e `logger`. Para obter uma saída de terminal legível, formatada pelo Rich, use `LogFormat.pretty`.

## Configure os logs no executável

Chame `configure_logging()` uma vez no executável. Inclua cada namespace de loggers Python que você quer configurar, como `my_application` ou `a13n_harness`. Os módulos das bibliotecas usam `get_logger(__name__)` e deixam a configuração dos handlers a cargo do executável.

| Argumento nomeado             | Padrão             | Uso                                                                                                                  |
| ----------------------------- | ------------------ | -------------------------------------------------------------------------------------------------------------------- |
| `level: str`                  | `"INFO"`           | Define um nível padrão de log sem diferenciar maiúsculas de minúsculas. Um nível inválido faz a configuração falhar. |
| `log_format: LogFormat`       | `LogFormat.pretty` | Seleciona o membro `pretty` ou `json` do enum para a saída padrão.                                                   |
| `logger_names: Sequence[str]` | `()`               | Seleciona os namespaces. Por padrão, a lista vazia não configura nenhum.                                             |
| `stdout: bool`                | `True`             | Envia registros à saída padrão.                                                                                      |
| `file: LogFile \| None`       | `None`             | Adiciona um arquivo JSON com rotação, independentemente do formato da saída padrão.                                  |

A configuração entra em vigor imediatamente por meio de `logging.config.dictConfig()`. Os namespaces selecionados recebem handlers e `propagate=False`. Os demais loggers continuam habilitados.

Para reservar a saída padrão a um protocolo, como MCP via stdio, escreva os logs apenas em arquivo. Crie o diretório que vai conter o arquivo antes de configurar os logs:

`LogFile` define o caminho do arquivo com rotação, o limite em bytes e a quantidade de backups. Os registros em arquivo sempre usam JSON. `LogFormat` define o formato da saída padrão de forma independente.

```python
from pathlib import Path
from a13n_logging import LogFile, LogFormat, configure_logging

Path("logs").mkdir(exist_ok=True)
configure_logging(
    stdout=False,
    logger_names=("my_application",),
    file=LogFile(path=Path("logs/app.jsonl"), max_bytes=10_000_000, backups=5),
)
```

Quando o próximo registro faria o arquivo ativo ultrapassar `max_bytes`, a rotação renomeia o arquivo para `.1` e desloca os backups mais antigos. `backups` conta os arquivos salvos, sem incluir o ativo. Tanto o limite de bytes quanto a quantidade de backups precisam ser positivos. Use um caminho de log distinto por processo. Você pode ativar a saída padrão, o arquivo ou ambos. Para outros destinos, configure um handler da biblioteca padrão.

## Campos de contexto e exceções

Execute uma tarefa ou requisição dentro de `log_context(**fields)` para incluir os identificadores dela em cada registro processado pelos handlers configurados. No primeiro exemplo, o bloco adiciona `job_id`, e a chamada individual adiciona `attempt`.

Contextos aninhados substituem campos de mesmo nome no contexto pai. Campos passados explicitamente em `extra` e atributos padrão do registro têm prioridade sobre os campos de contexto. Tarefas simultâneas têm contextos separados. Tarefas iniciadas dentro de um bloco herdam os valores dele. Adicione `a13n_logging.context.ContextFilter` a um handler personalizado para incluir esses campos também nele.

`JsonFormatter` grava JSON compacto com os campos padrão acima e os campos extras que não são reservados. Valores que o JSON não consegue codificar passam por `str(value)`. `PrettyFormatter` usa o Rich para exibir o logger, a mensagem e os campos `key=value` em ordem.

### Escolha o nível de detalhe das exceções

Use `logger.exception(...)` para registrar a mensagem e o traceback da exceção. Para diagnosticar a falha pelo tipo e pelos pontos da pilha de chamadas sem incluir os dados da execução, use `exception_details(error)`:

```python
from a13n_logging import LogFormat, configure_logging, exception_details, get_logger

configure_logging(log_format=LogFormat.json, logger_names=("my_application",))
logger = get_logger("my_application.jobs")
try:
    raise ValueError("private execution payload")
except ValueError as error:
    logger.warning("job_failed", extra={"exceptions": exception_details(error)})
```

O registro inclui o tipo `ValueError` e os pontos da pilha, sem gravar a string `private execution payload`. A função percorre causas, contextos e grupos de exceções. Ela conserva os índices das exceções pai e, quando disponíveis, códigos de status inteiros ou `errno`. O limite é de 32 exceções e 64 frames por exceção. Mensagens, variáveis locais, linhas do código-fonte e corpos de resposta ficam de fora. Caminhos de arquivos e nomes de funções continuam visíveis. Escolha quais outros campos da aplicação deseja gravar: a função não oculta o conteúdo deles.

Para handlers personalizados, o pacote exporta `JsonFormatter` e `PrettyFormatter` além das funções de configuração e contexto usadas acima. Para traces e eventos semânticos do Harness, consulte [Observação](../a13n-harness/observation.md).

## Valide a configuração

Se estiver trabalhando com uma cópia do repositório, execute os testes de logging na raiz:

```console
uv run --locked pytest packages/a13n-logging/tests
```

O pacote Logging tem lançamentos independentes dos lançamentos do Harness e do Service. Consulte o [README do pacote](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-logging/README.md) e o [modelo de lançamento](https://github.com/converge-ai-labs/agent-foundation/blob/main/spec/repository-model.md).
