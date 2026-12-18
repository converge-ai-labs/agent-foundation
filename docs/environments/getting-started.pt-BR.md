---
title: Início rápido de ambientes
sidebarTitle: Início rápido
description: Abra um workspace Direct Local em Python, grave e leia arquivos pela interface unificada EnvironmentExecution e libere os recursos de forma determinística.
---

Este exemplo usa o Direct Local para trabalhar em um diretório temporário. Você só precisa de Python 3.13 e `uv`: o exemplo dispensa modelo, daemon, instalação do Docker e conta na nuvem.

## Instalar a partir do repositório

Clone o repositório e instale o Harness com as versões fixadas no lockfile. Se você já tem uma cópia do repositório, execute o último comando a partir da raiz:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-harness
```

As APIs de execução fazem parte de `a13n-harness`. Os SDKs opcionais dos provedores estão nos extras `docker`, `e2b` e `modal`. O exemplo local usa apenas a instalação base.

## Executar um exemplo completo com arquivos

1. Salve o programa abaixo como `environment_example.py` na raiz do repositório.
2. Execute `uv run python environment_example.py`.
3. Confira se o programa imprime `Hello from Environment` e termina com sucesso.

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL


async def main() -> None:
    with TemporaryDirectory(prefix="a13n-workspace-") as temporary:
        workspace = Path(temporary).resolve()
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(workspace)}},
            environment_id="env-example",
        )
        async with await connector.open() as execution:
            files = execution.operations.files
            assert files is not None
            await files.write_text("/hello.txt", "Hello from Environment", mode="upsert")
            assert (await files.read_text("/hello.txt")).text == "Hello from Environment"
            print("Hello from Environment")
        assert (workspace / "hello.txt").is_file()
        assert connector.state is None


asyncio.run(main())
```

O programa funciona em três etapas:

1. `TemporaryDirectory` cria o diretório no Host. O conector descreve o diretório sem realizar E/S.
2. `await connector.open()` abre uma execução pronta para uso. A interface de operações com arquivos mapeia o caminho lógico `/hello.txt` para `workspace / "hello.txt"`.
3. Sair do contexto assíncrono encerra a execução. O `assert` seguinte confirma que o arquivo continua no disco. Ao sair do bloco externo, `TemporaryDirectory` remove o diretório e seu conteúdo.

O Direct Local executa com a conta do sistema operacional do Host e mapeia os caminhos lógicos para o diretório do workspace. Se precisar de isolamento por sandbox no nível do sistema operacional, consulte [Escolher um backend](index.md#choose-a-backend).

## Usar o conector com Harness

Para disponibilizar esse workspace a um agente, siga o [exemplo completo de origem de ambiente no Harness](../a13n-harness/environments.md#supply-a-source). Ele fornece um `PreparedSource` gerenciado pelo Host e ativa `DynamicEnvironmentCapability` para disponibilizar ferramentas de arquivos.

Em um aplicativo assíncrono que já defina esses objetos, passe a origem para a execução:

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Mantenha o diretório de destino disponível até o fim da execução do agente. No programa acima, execute o agente dentro do bloco `TemporaryDirectory`. O Harness abre uma nova execução de ambiente no primeiro uso e a encerra ao término da execução do agente. A capability fornece as ferramentas que o modelo pode chamar.

Veja [Operações](operations.md) para as APIs de arquivos, [Ciclo de vida e estado](lifecycle.md) para reutilizar destinos ou [Integração com Harness](../a13n-harness/environments.md) para o fluxo completo de uso com agentes.
