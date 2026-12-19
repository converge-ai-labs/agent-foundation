---
title: Entradas y salidas
description: Valida salidas tipadas con Pydantic o JSON Schema, pasa entradas binarias multimodales, genera prompts tras abrir el entorno y gestiona todos los estados de ejecución.
---

Declara el contrato de salida al construir el agente, pasa texto o entradas multimodales a cada ejecución y comprueba su estado terminal antes de publicar resultados.

## Devolver salidas tipadas o con JSON Schema

Guarda el siguiente ejemplo sin conexión como `output_example.py` y ejecuta `uv run python output_example.py`:

```python
import asyncio

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic import BaseModel, Field
from pydantic_ai.models.test import TestModel


class ReviewSummary(BaseModel):
    summary: str
    files_checked: int = Field(ge=0)


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="Return a bounded review summary."),
        output_type=ReviewSummary,
        model=TestModel(
            custom_output_args={"summary": "No findings", "files_checked": 3}
        ),
    )
    result = await executable.run("Review the supplied changes.")
    output = result.output_or_raise()
    print(output.model_dump_json())  # {"summary":"No findings","files_checked":3}


if __name__ == "__main__":
    asyncio.run(main())
```

Al construir, elige un solo contrato de salida: `output_type` o `AgentSpec.output_schema`.

- **Tipo de Python u `OutputSpec` (`output_type=ReviewSummary` o `output_type=str`):** Devuelve una instancia de Python validada.
- **JSON Schema definido por configuración (`AgentSpec(output_schema=...)` con `output_type=None`):** Valida y devuelve un `dict[str, JsonValue]`.

## Gestionar todos los estados terminales

Los scripts pueden llamar a `result.output_or_raise()` o `result.raise_for_status()`. Los hosts interactivos deben decidir explícitamente qué hacer según `result.status`:

```python
result = await executable.run("Complete the task")

if result.status == "completed":
    output = result.output_or_raise()
elif result.status == "suspended":
    pending = result.deferred  # Save result.state and resume via DeferredToolResume
elif result.status == "failed":
    failure = result.failure
else:
    pass  # "cancelled": discard partial text as a business result
```

Consulta [Estado y reanudación](state-and-resume.md) para guardar puntos de control (`result.all_messages()` / `result.new_messages()`), [Agentes y ejecuciones](agents-and-runs.md#stream-events) para `async with executable.stream(...)` y [Stream Protocol](../a13n-stream-protocol/index.md) para proyectar eventos a AG-UI.

## Pasar contenido multimodal o generar la entrada tras abrir el entorno

Pasa cadenas directamente o combina texto con `BinaryContent` si usas un modelo que admita imágenes o contenido multimedia. Para archivos del espacio de trabajo que seleccione el agente, consulta [Análisis de contenido multimedia](multimedia-understanding.md):

```python
from pathlib import Path
from pydantic_ai import BinaryContent

result = await executable.run(
    [
        "Describe this screenshot.",
        BinaryContent(data=Path("screenshot.png").read_bytes(), media_type="image/png"),
    ]
)
```

Si el prompt depende del entorno ya abierto o del `run_id` asignado, proporciona `input_factory`:

```python
from a13n_harness import RunPreparationContext


async def make_input(preparation: RunPreparationContext) -> str:
    return f"Return the review summary for Run {preparation.run_id}."


result = await executable.run(input_factory=make_input)
```
