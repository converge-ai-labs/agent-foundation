---
title: Inicio rápido de Harness
sidebarTitle: Inicio rápido
description: Crea tu primer agente Python con tipos seguros sin conexión, transmite eventos de tokens, conserva el estado de un hilo entre turnos y conecta proveedores de modelos externos.
---

Crea y ejecuta tu primer agente de **Harness** sin conexión ni claves de API. Después, incorpora el estado entre turnos, la transmisión de eventos en tiempo real y proveedores de modelos de lenguaje reales.

## Requisitos

Con Python 3.13 o posterior, instala Harness desde PyPI en tu proyecto de [`uv`](https://docs.astral.sh/uv/) o en un entorno virtual activo:

```bash tab="uv"
uv add a13n-harness
```

```bash tab="pip"
pip install a13n-harness
```

Si usas pip, ejecuta `python app.py` en lugar de `uv run python app.py` en los ejemplos siguientes.

> [!NOTE]
> Para trabajar con el código fuente, clona el repositorio con Git y sincroniza el espacio de trabajo:
>
> ```bash
> git clone https://github.com/converge-ai-labs/agent-foundation.git
> cd agent-foundation
> uv sync --locked --package a13n-harness
> ```

## Ejecutar un agente sin conexión y continuar un hilo

Guarda el ejemplo como `app.py` y ejecuta `uv run python app.py`:

```python title="app.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "Hello from Harness!"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="You are a helpful assistant."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("First turn")
    second = await executable.run("Second turn", previous_state=first.state)
    assert second.thread_id == first.thread_id and second.run_id != first.run_id
    print(second.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

| Concepto                      | Función                                                                                                 |
| ----------------------------- | ------------------------------------------------------------------------------------------------------- |
| `AgentSpec`                   | Define de forma declarativa el prompt, la ruta del modelo, los límites y las capacidades serializables. |
| `HarnessBuilder().build(...)` | Compila `AgentSpec`, `output_type` y las capacidades en un agente reutilizable.                         |
| `executable.run(...)`         | Realiza una ejecución lógica y devuelve un `HarnessRunResult`.                                          |
| `result.state`                | Punto de control portable de tipo `HarnessState` que se pasa mediante `previous_state=`.                |

## Transmitir eventos en tiempo real

Usa `async with executable.stream(...) as stream:` para mostrar los tokens a medida que llegan y garantizar que se liberen los recursos:

```python
from a13n_harness import HarnessEvent, HarnessRunResultEvent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

async with executable.stream("Stream a greeting") as stream:
    async for item in stream:
        if isinstance(item, HarnessRunResultEvent):
            item.result.raise_for_status()
        elif isinstance(item, HarnessEvent):
            ev = item.event
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                print(ev.part.content, end="", flush=True)
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                print(ev.delta.content_delta, end="", flush=True)
```

## Usar un modelo real y añadir capacidades

Define `model` en `AgentSpec`, omite `model=` al construir el agente y añade [capacidades](capabilities.md) modulares:

```python
import os
from a13n_harness.capabilities import RuntimeContextCapability, WorkingStateCapability

executable = HarnessBuilder().build(
    AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Provide concise, actionable answers.",
    ),
    output_type=str,
    capabilities=(RuntimeContextCapability(), WorkingStateCapability()),
)
```

```bash
export OPENAI_API_KEY="sk-..."
export HARNESS_MODEL="openai-responses:gpt-5"
uv run python app.py
```

## Próximos pasos

- [Agentes y ejecuciones](agents-and-runs.md): `RunBindings`, instrucciones durante la ejecución, límites y reintentos.
- [Herramientas y dependencias](tools-and-dependencies.md): herramientas Python personalizadas y dependencias por solicitud.
- [Estado y reanudación](state-and-resume.md): persistencia de puntos de control en JSON, bifurcaciones y reanudación con intervención humana.
- [Entornos](environments.md): herramientas de archivos, shell y escritorio en un sandbox.
