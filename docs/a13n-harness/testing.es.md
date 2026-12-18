---
title: Probar aplicaciones de Harness
sidebarTitle: Pruebas
description: Escribe pruebas unitarias y de integración rápidas y deterministas para agentes de Harness con FunctionModel, TestModel y tres niveles de verificación de entornos.
---

Empieza con tres pruebas rápidas sin conexión: devolver una respuesta, restaurar un hilo guardado y consumir un flujo. Añade después pruebas específicas para herramientas, entornos y plugins. Los modelos deterministas hacen reproducible la suite sin credenciales de red.

## Escribir la suite principal sin conexión con `FunctionModel`

Instala las dependencias de desarrollo (`uv sync --locked --package a13n-harness --group dev`), guarda `test_agent.py` y ejecuta `uv run python -m pytest -q test_agent.py`:

```python title="test_agent.py"
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessRunResultEvent, HarnessState
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turns = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turns}"


def build_agent():
    return HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )


async def test_agent_returns_expected_output() -> None:
    result = await build_agent().run("First turn")
    assert result.output_or_raise() == "turn-1"
    assert result.state is not None


async def test_saved_state_resumes_a_rebuilt_agent(tmp_path: Path) -> None:
    first = await build_agent().run("First turn")
    assert first.state is not None
    checkpoint = tmp_path / "thread.json"
    checkpoint.write_text(first.state.model_dump_json(), encoding="utf-8")

    restored = HarnessState.model_validate_json(checkpoint.read_text(encoding="utf-8"))
    second = await build_agent().run("Second turn", previous_state=restored)

    assert second.output_or_raise() == "turn-2"
    assert second.thread_id == first.thread_id and second.run_id != first.run_id


async def test_stream_delivers_a_terminal_result() -> None:
    terminal = None
    async with build_agent().stream("First turn") as stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                terminal = item.result

    assert terminal is not None and terminal.output_or_raise() == "turn-1"
```

Harness envía solicitudes al modelo en streaming. Pasa siempre `FunctionModel(stream_function=...)`, que emite fragmentos `str` o `DeltaToolCalls` como en [Herramientas y dependencias](tools-and-dependencies.md). Prueba también la lógica real del host para guardar y cargar puntos de control, de modo que los turnos fallidos o cancelados conserven el último punto confirmado, y comprueba el cierre anticipado del consumidor dentro de `async with executable.stream(...)`.

## Verificar capacidades, prefijos de prompt y vinculaciones

- **Estabilidad del prefijo del prompt:** Si una capacidad transforma los mensajes del modelo, ejecuta una prueba con varios pasos (una llamada a herramienta seguida de la respuesta final). Comprueba que los mensajes de la primera solicitud coincidan con el prefijo de igual longitud de la segunda y se conserven en el historial canónico. Así se preserva la caché de prompts del proveedor.
- **Definición y permisos de ejecución:** Incorpora las instrucciones y las herramientas estáticas al ejecutable y proporciona los componentes de cada solicitud con un `RunBindings` nuevo ([Herramientas y dependencias](tools-and-dependencies.md#supply-a-live-application-dependency)). Comprueba tanto el esquema visible para el modelo como los casos en los que la política deniega acceso.
- **Plugins instalados:** Prueba la detección de puntos de entrada en un entorno virtual aislado con tu paquete instalado (consulta [`examples/plugins`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)).

## Probar entornos en tres niveles y mantener una prueba básica

Elige el nivel de entorno más ligero que compruebe el contrato:

| Nivel                      | Configuración                                         | Qué verificar                                              |
| -------------------------- | ----------------------------------------------------- | ---------------------------------------------------------- |
| Unitario                   | Interfaces tipadas de entorno o componentes simulados | Argumentos, valores devueltos, políticas y errores         |
| Integración local          | Direct Local con `tmp_path`                           | Operaciones reales de archivos y procesos, y su limpieza   |
| Integración de aislamiento | Daemon Local Envd (`make local-envd-test`)            | Negociación EIP, aislamiento, ciclo de vida y recuperación |

Mantén las pruebas del daemon y una comprobación básica opcional con el proveedor real, que valide esquemas tipados e invariantes, separadas de la suite sin conexión predeterminada. Consulta ejemplos completos en [`examples/agent-app/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app/tests) y [`packages/a13n-harness/tests`](https://github.com/converge-ai-labs/agent-foundation/tree/main/packages/a13n-harness/tests).
