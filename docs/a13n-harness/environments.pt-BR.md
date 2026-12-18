---
title: Ambientes
description: Monte workspaces em sandbox nas execuções do Harness, aplique limites de permissões para arquivos e shell e gerencie processos em segundo plano em destinos locais e na nuvem.
---

`DynamicEnvironmentCapability` disponibiliza ao Agente ferramentas de arquivos, shell e, opcionalmente, desktop, usando um `EnvironmentSource` fornecido pela aplicação hospedeira (o Host). Harness abre cada fonte no primeiro uso, aplica os limites de permissões da montagem e desvincula os recursos de execução quando a Execução termina. O Host gerencia a criação e a destruição do destino.

## Forneça uma fonte

Implemente `EnvironmentSource` (retornando um `EnvironmentConnector` em `async def ensure_ready()`) e passe a fonte para `run(environment=...)`:

```python title="environment_demo.py"
import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentDescriptor, EnvironmentState
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from pydantic_ai.models.test import TestModel


@dataclass(frozen=True)
class PreparedSource:
    connector: EnvironmentConnector

    @property
    def provider_key(self) -> str:
        return self.connector.provider_key

    @property
    def environment_id(self) -> str:
        return self.connector.environment_id

    @property
    def descriptor(self) -> EnvironmentDescriptor:
        return self.connector.descriptor

    @property
    def state(self) -> EnvironmentState | None:
        return self.connector.state

    async def ensure_ready(self) -> EnvironmentConnector:
        return self.connector


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=TestModel(),
        capabilities=(DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),),
    )
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / "message.txt").write_text("Hello from the workspace.\n", encoding="utf-8")
        connector = DIRECT_LOCAL.execution_connector(
            {"root": {"path": str(root)}}, environment_id="env-workspace"
        )
        result = await executable.run("Read message.txt.", environment=PreparedSource(connector))
        print(result.output_or_raise())


asyncio.run(main())
```

## Montagens, caminhos e limites de permissões

Passe `environment=source` para montar `/workspace`, ou passe um mapeamento para `environments=` com `EnvironmentMount` para combinar vários diretórios e restringir as ações permitidas:

```python
from a13n_harness import EnvironmentMount
from a13n_harness.environment import FILE_READ_ACTIONS, EnvironmentPermissionSet

result = await executable.run(
    "Build output from reference data",
    environments={
        "build": build_source,
        "data": EnvironmentMount(
            data_source,
            permission_ceiling=EnvironmentPermissionSet(operations=FILE_READ_ACTIONS),
            working_directory="/reference",
        ),
    },
    default_environment="build",
)
```

- **Caminhos de montagem:** a montagem padrão fica em `/workspace`. As montagens nomeadas ficam em `/environment/{name}`, salvo quando `mount_path` define outro caminho.
- **Conjuntos de permissões integrados:** `FILE_READ_ACTIONS` (`view`, `ls`, `glob`, `grep`), `FILE_ACTIONS` (acrescenta `write`, `edit`, `multi_edit`, `mkdir`, `move`, `copy`, `delete`), `FILE_EXECUTION_ACTIONS` (padrão; acrescenta `shell_exec` e controles de processos) e `COMPUTER_ACTIONS` (ferramentas de desktop, habilitadas explicitamente).
- **Isolamento no nível do sistema operacional:** os limites de permissões restringem as operações de ambiente que o modelo pode chamar. O backend selecionado fornece o isolamento no sistema operacional ([isolamento do Envd](../a13n-envd/isolation.md), Docker ou [sandboxes na nuvem](../environments/index.md)).

## Controle de processos de shell e gestão do estado

- **Shell em primeiro e segundo plano:** `shell_exec` aguarda até `ToolExecutionConfig.foreground_wait_seconds` (5 segundos por padrão) e retorna a saída concluída ou uma referência ao processo ativo (`exec-*` com `ToolExecutionRuntime` do Host, ou `process-*` local à Execução). O Agente acompanha o processo com `shell_info`, `shell_wait` (usando `next_offset` explícito), `shell_input` e `shell_signal`.
- **Ciclo de vida do estado no Host:** persista a versão de referência de `EnvironmentState` no armazenamento do Host antes de retornar um conector (consulte [Ciclo de vida e estado](../environments/lifecycle.md)). O contêiner ou diretório continua existindo após o encerramento da Execução.
