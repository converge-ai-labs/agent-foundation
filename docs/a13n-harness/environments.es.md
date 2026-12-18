---
title: Entornos
description: Monta espacios de trabajo aislados en ejecuciones de Harness, establece límites de permisos para archivos y comandos y gestiona procesos en segundo plano en entornos locales y en la nube.
---

`DynamicEnvironmentCapability` da al agente herramientas de archivos y shell y, de forma opcional, de escritorio, respaldadas por un `EnvironmentSource` que proporciona el anfitrión. Harness abre cada origen cuando se usa por primera vez, aplica los límites de permisos del montaje y desconecta los recursos de ejecución al cerrar la ejecución. El anfitrión crea y elimina los destinos.

## Proporcionar un origen de entorno

Implementa `EnvironmentSource` de modo que `async def ensure_ready()` devuelva un `EnvironmentConnector`. Pásalo a `run(environment=...)`:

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

## Montajes, rutas y límites de permisos

Pasa `environment=source` para montar el origen en `/workspace`. Para combinar varios directorios y restringir las acciones permitidas, pasa un mapa a `environments=` con `EnvironmentMount`:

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

- **Rutas de montaje:** El montaje predeterminado corresponde a `/workspace` y los montajes con nombre a `/environment/{name}`, salvo que indiques otra ruta con `mount_path`.
- **Conjuntos de permisos integrados:** `FILE_READ_ACTIONS` (`view`, `ls`, `glob`, `grep`), `FILE_ACTIONS` (añade `write`, `edit`, `multi_edit`, `mkdir`, `move`, `copy` y `delete`), `FILE_EXECUTION_ACTIONS` (predeterminado; añade `shell_exec` y controles de procesos) y `COMPUTER_ACTIONS` (herramientas de escritorio que se habilitan de forma explícita).
- **Límite del sistema operativo:** Los límites de permisos restringen las operaciones del entorno que puede invocar el modelo. El backend seleccionado se encarga del aislamiento a nivel del sistema operativo ([aislamiento con Envd](../a13n-envd/isolation.md), Docker o [sandboxes en la nube](../environments/index.md)).

## Control de procesos de shell y responsabilidad sobre el estado

- **Shell en primer y segundo plano:** `shell_exec` espera hasta `ToolExecutionConfig.foreground_wait_seconds` (5 segundos de forma predeterminada). Devuelve la salida completa si el proceso termina durante la espera. De lo contrario, devuelve un identificador de proceso activo (`exec-*` con un `ToolExecutionRuntime` del anfitrión o `process-*` limitado a la ejecución). El agente puede seguir el proceso con `shell_info`, `shell_wait` (con `next_offset` explícito), `shell_input` y `shell_signal`.
- **Ciclo de vida del estado en el anfitrión:** Guarda el `EnvironmentState` de referencia en el almacén del anfitrión antes de devolver un conector. Consulta [Ciclo de vida y estado](../environments/lifecycle.md). El contenedor o el directorio subyacente permanece disponible al cerrar la ejecución.
