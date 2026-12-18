---
title: Inicio rápido de entornos de ejecución
sidebarTitle: Inicio rápido
description: Abre un espacio de trabajo Direct Local en Python, usa la interfaz común EnvironmentExecution para leer y escribir archivos y libera los recursos de forma determinista.
---

Este ejemplo usa Direct Local para trabajar en un directorio temporal. Solo necesitas Python 3.13 y `uv`: no hace falta un modelo, un daemon, una instalación de Docker ni una cuenta en la nube.

## Instalar desde una copia del repositorio

Clona el repositorio e instala Harness con las versiones fijadas en el archivo de bloqueo. Si ya tienes una copia del repositorio, ejecuta el último comando desde su raíz:

```console
git clone https://github.com/converge-ai-labs/agent-foundation.git
cd agent-foundation
uv sync --locked --package a13n-harness
```

Las API de ejecución forman parte de `a13n-harness`. Los extras `docker`, `e2b` y `modal` incluyen los SDK opcionales de cada proveedor. Este ejemplo local no los necesita.

## Ejecutar un ejemplo completo con archivos

1. Guarda el siguiente programa como `environment_example.py` en la raíz del repositorio.
2. Ejecuta `uv run python environment_example.py`.
3. Comprueba que imprime `Hello from Environment` y termina sin errores.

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

El programa funciona en tres etapas:

1. `TemporaryDirectory` crea un directorio en el anfitrión. El conector lo describe sin realizar operaciones de E/S.
2. `await connector.open()` abre una ejecución lista para usar. Su operador de archivos asocia la ruta lógica `/hello.txt` con `workspace / "hello.txt"`.
3. Al salir del contexto asíncrono, se cierra la ejecución. La siguiente aserción comprueba que el archivo sigue ahí; el bloque externo `TemporaryDirectory` lo elimina al terminar.

Direct Local se ejecuta con la cuenta del anfitrión en el sistema operativo y resuelve las rutas lógicas dentro del directorio del espacio de trabajo. Si necesitas aislamiento mediante un sandbox del sistema operativo, consulta [Elegir un backend](index.md#choose-a-backend).

## Usar el conector con Harness

Para dar acceso a un agente a este espacio de trabajo, usa el [ejemplo completo de una fuente para Harness](../a13n-harness/environments.md#supply-a-source). El ejemplo proporciona un `PreparedSource` gestionado por el anfitrión y habilita `DynamicEnvironmentCapability` para las herramientas de archivos.

En una aplicación asíncrona que ya defina esos objetos, pasa la fuente a la ejecución:

```python
result = await executable.run("Inspect the workspace", environment=PreparedSource(connector))
```

Conserva el directorio de destino hasta que termine la ejecución del agente. En el programa anterior, ejecuta el agente dentro del bloque `TemporaryDirectory`. Harness abre una nueva ejecución del entorno cuando se usa por primera vez y la cierra cuando termina la ejecución del agente. La capacidad proporciona las herramientas que puede invocar el modelo.

Consulta [Operaciones](operations.md) para las API de archivos, [Ciclo de vida y estado](lifecycle.md) para reutilizar destinos o [Integración con Harness](../a13n-harness/environments.md) para ver el flujo de trabajo completo con un agente.
