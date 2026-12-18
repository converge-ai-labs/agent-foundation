---
title: Entradas e saídas
description: Valide saídas com Pydantic ou JSON Schema, passe entradas binárias multimodais, monte prompts com o ambiente aberto e trate todos os desfechos da execução.
---

Declare o contrato de saída ao construir o agente. Passe texto ou conteúdo multimodal a cada execução e verifique seu desfecho antes de publicar o resultado.

## Retorne saídas tipadas ou validadas por JSON Schema

Salve o exemplo offline como `output_example.py` e execute `uv run python output_example.py`:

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

Na construção do agente, escolha um único contrato de saída (`output_type` ou `AgentSpec.output_schema`):

- **Tipo Python ou `OutputSpec` (`output_type=ReviewSummary` ou `output_type=str`):** retorna uma instância Python validada.
- **JSON Schema definido na configuração (`AgentSpec(output_schema=...)` com `output_type=None`):** valida e retorna um `dict[str, JsonValue]`.

## Trate todos os estados terminais

Scripts podem chamar `result.output_or_raise()` ou `result.raise_for_status()`. Hosts interativos devem tratar explicitamente cada `result.status`:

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

Veja [Estado e retomada](state-and-resume.md) para a persistência de checkpoints (`result.all_messages()` / `result.new_messages()`), [Agentes e execuções](agents-and-runs.md#stream-events) para `async with executable.stream(...)` e [Stream Protocol](../a13n-stream-protocol/index.md) para a projeção em eventos AG-UI.

## Passe conteúdo multimodal ou gere a entrada com o ambiente aberto

Passe strings diretamente ou combine texto com `BinaryContent` quando o modelo aceitar imagens ou outros tipos de mídia. Para arquivos do workspace escolhidos pelo agente, veja [Análise multimídia](multimedia-understanding.md):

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

Quando o prompt depender do ambiente já aberto ou do `run_id` atribuído, forneça `input_factory`:

```python
from a13n_harness import RunPreparationContext


async def make_input(preparation: RunPreparationContext) -> str:
    return f"Return the review summary for Run {preparation.run_id}."


result = await executable.run(input_factory=make_input)
```
