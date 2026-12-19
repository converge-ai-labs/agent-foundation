---
title: Execução de comandos e observação de processos
sidebarTitle: Comandos e processos
description: Execute comandos de shell pontuais ou inicie processos em segundo plano com leitura paginada de saída, envio de stdin e controle por sinais.
---

Use `environment.operations.shell` para obter um resultado em primeiro plano com saída limitada. Use `environment.operations.processes` para observar ou controlar um comando em várias chamadas. Esta página usa as APIs tipadas dos provedores. Ferramentas do Harness como `shell_exec` e `shell_wait` têm assinaturas próprias.

Antes de executar um comando com Direct Local, permita o executável ou configure um perfil de shell. O início rápido, voltado a arquivos, deixa comandos desabilitados. Os comandos usam a conta de usuário do Host e o diretório mapeado como raiz de trabalho. Use Local Envd ou Docker quando precisar de isolamento no nível do sistema operacional.

## Execute um executável autorizado

Com `a13n-harness` instalado no ambiente Python:

1. Salve o programa abaixo como `command_example.py`.
2. Execute `python command_example.py`.
3. Confira a saída `hello from command` e o término com sucesso. O programa verifica o código de saída e o stdout capturado.

O programa autoriza o executável Python resolvido, mapeia um diretório temporário para `/` e abre um escopo de execução. Ele roda localmente sem agente, rede, contêiner ou conta de modelo:

```python
import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.builtins import select_builtin_environment_providers
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy


async def main() -> None:
    (direct_local,) = select_builtin_environment_providers(("direct_local",))
    with TemporaryDirectory(prefix="a13n-command-") as temporary:
        executable = str(Path(sys.executable).resolve())
        connector = direct_local.execution_connector(
            {
                "root": {"path": str(Path(temporary).resolve())},
                "allowed_executables": [executable],
            },
            environment_id="command-example",
        )
        async with await connector.open() as environment:
            shell = environment.operations.shell
            if shell is None:
                raise RuntimeError("Shell operations are unavailable")
            result = await shell.exec(
                CommandRequest(
                    command=ArgvCommand(
                        executable=executable,
                        arguments=("-c", "print('hello from command')"),
                    ),
                    cwd="/",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=4096,
                        max_output_bytes=4096,
                        overflow="fail",
                    ),
                )
            )
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"hello from command\n"
            print(result.output.stdout.inline.decode(), end="")


asyncio.run(main())
```

Adote as mesmas três decisões no seu programa: autorize o executável, escolha o caminho de trabalho e defina uma política de saída finita. `ArgvCommand` passa a tupla de argumentos diretamente, sem interpretação pelo shell. Para usar pipes ou outra sintaxe de shell, configure um perfil e passe o ID a `ShellCommand(profile_id=..., script=..., login=...)`.

## Campos da requisição de comando

| Campo             | Padrão ou significado                                                                                                     |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `command`         | `ArgvCommand` ou `ShellCommand` obrigatório                                                                               |
| `cwd`             | Caminho lógico de trabalho opcional no ambiente                                                                           |
| `environment`     | `CommandEnvironment(set={}, unset=())`; alterações passam pela política do provedor                                       |
| `network`         | `configured`; `deny` solicita o bloqueio de rede. Provedores que não podem aplicá-lo rejeitam o comando                   |
| `limits`          | `CommandLimits()` com limites opcionais para tempo decorrido, bytes de stdin, número de processos, memória e tempo de CPU |
| `initial_stdin`   | Bytes opcionais fornecidos na inicialização                                                                               |
| `keep_stdin_open` | `False`; use `True` para poder escrever em stdin depois                                                                   |
| `output_policy`   | Limites finitos obrigatórios para saída inline e total, com uma política para excesso                                     |

Defina `keep_stdin_open=True` antes de iniciar se planeja escrever na entrada depois. Solicite apenas limites aceitos pelo provedor. Um limite incompatível causa falha antes do despacho. Por exemplo, E2B oferece timeouts por requisição e TTL do sandbox, mas rejeita um limite de tempo decorrido por comando. Quando aplicável, os limites numéricos devem ser positivos e finitos.

Mantenha os valores da requisição dentro dos limites comuns. Cada chave de ambiente deve ser não vazia, única entre as listas de definição e remoção e livre de NUL e `=`. Valores não podem conter NUL. Uma requisição aceita até 1.024 entradas de ambiente. Os valores de comando devem ser não vazios e livres de NUL, com até 1.025 valores e 1 MiB de bytes codificados. A política do provedor pode impor limites menores.

## Inicie, inspecione, aguarde e libere

Para um comando demorado, abra uma execução e obtenha sua interface opcional `processes`:

1. Chame `start(request)` uma vez e guarde o identificador retornado.
2. Use esse identificador para ler a saída e inspecionar o status. Use `wait` com prazo definido para observar a conclusão.
3. Se a aplicação precisar interromper o comando, envie explicitamente um sinal aceito ou chame `kill`.
4. Ao terminar, libere a observação. `release` desvincula a leitura da saída e deixa o processo em segundo plano rodando.

Use apenas ações anunciadas pela execução:

| Método                                               | Comportamento                                                                                                       |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `start(request)`                                     | Retorna `ProcessStartResult` com referência vinculada ao processo e comprovante                                     |
| `list(limit=...)`                                    | Descoberta limitada, se disponível, sem conectar a saída                                                            |
| `rebind(identity, output_policy=...)`                | Vincula explicitamente um processo nativo retido e elegível, quando disponível                                      |
| `inspect(handle)`                                    | Lê o status atual e os metadados disponíveis                                                                        |
| `wait(handle, condition=..., timeout_seconds=...)`   | Aguarda até `timeout_seconds` por `initial_terminal` ou `tree_cleaned`; deixa o processo rodando se o prazo expirar |
| `read_output(handle, ..., policy=...)`               | Observa uma parte de stdout/stderr com cursores ou offsets explícitos                                               |
| `write_stdin(handle, data, close_after_write=False)` | Escreve bytes e informa a quantidade aceita e o estado da entrada                                                   |
| `close_stdin(handle)`                                | Fecha a entrada sem ler a saída                                                                                     |
| `signal(handle, "interrupt" or "terminate")`         | Solicita interrupção cooperativa com um sinal aceito                                                                |
| `kill(handle)`                                       | Força a interrupção em uma operação separada                                                                        |
| `release(handle)`                                    | Desvincula a observação da saída e mantém o processo rodando                                                        |

Diferencie a conclusão do comando, o fim da saída e a liberação da árvore de processos. `initial_terminal` indica que o comando atingiu um status terminal; ainda pode ser necessário liberar a árvore. Quando disponíveis, examine a fase, o motivo do término, o código de saída ou sinal, os horários e o resultado da limpeza. Quando o status for `missing` ou `unknown`, inspecione o ambiente de destino antes de decidir se deve executar o comando outra vez.

Use sem alterações a referência devolvida pelo provedor. `ProcessIdentity` identifica o provedor, o ambiente, a geração e o processo nativo. O acesso ainda depende da execução atual. Use `list` e `rebind` somente quando anunciados. Não passe referências de processo locais a uma execução do Harness às APIs do provedor.

## Leia a saída retida

Defina `EnvironmentOutputPolicy` antes de iniciar. A política exige `max_inline_bytes` e `max_output_bytes` positivos, com limite inline menor ou igual ao total, além de `overflow="fail"`, `"truncate"` ou `"retain"`. Essa é a política para operações de ambiente. `ToolOutputPolicy` usa opções diferentes para excesso, entre elas `spill`.

Leia a saída do processo em páginas de tamanho limitado:

1. Chame `read_output()` com cursores ou offsets iniciais independentes para stdout e stderr e uma política. Defina `wait_seconds` se a leitura deve esperar por saída. O padrão é zero.
2. Posicione cada bloco retornado em seu `start_offset` e guarde o próximo cursor de cada fluxo. As leituras não consomem bytes; é seguro reler o mesmo intervalo.
3. Para confirmar que o fluxo inteiro ficou retido, verifique `available_start`, `available_end`, tipo de captura, cobertura, origem, contagens de bytes descartados e produzidos e indicadores de conclusão em `read_output()`.

Use a interface separada `outputs` para ler ou liberar uma referência de saída retida. Passe cada valor à sua API de origem: referências de processo, referências de saída e cursores de saída são distintos. `shell.exec` retorna saída inline limitada e libera seus próprios recursos de retenção antes de retornar.

Observações de texto via SDK podem ter históricos com lacunas ou totais de bytes produzidos desconhecidos. Esperar mais não recupera bytes descartados nem reinicia o limite de observação. Quando precisar da saída completa além desse limite, grave um log da aplicação com retenção explícita. Após uma desconexão ou a perda de uma observação, inspecione o desfecho antes de decidir se deve chamar novamente.

## Portas e ciclo de vida

Para aguardar até que um serviço comece a escutar, use a interface opcional `ports` quando anunciada pela execução. Chame `inspect(PortTarget(...))` para uma observação pontual ou `wait(target, desired="listening" or "not_listening", timeout_seconds=...)` para uma espera com prazo definido. `PortTarget` aceita uma porta de 1 a 65.535 e uma seleção de endereço: `loopback` por padrão ou `any` quando disponível.

Envd oferece observação de portas. Direct Local também a habilita se `allowed_ports` não estiver vazio, inclusive em execuções limitadas a arquivos. Direct Local verifica apenas portas permitidas em `127.0.0.1` e rejeita `address="any"`. Observar uma porta não expõe o serviço nem cria um túnel público.

Feche cada escopo de execução após o uso. O fechamento libera os recursos do escopo e mantém o destino subjacente. A sobrevivência dos processos depende do backend. Trate a [recuperação do ciclo de vida](lifecycle.md) separadamente da repetição de comandos.
