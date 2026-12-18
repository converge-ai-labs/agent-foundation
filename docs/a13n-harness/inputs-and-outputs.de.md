---
title: Eingaben und Ausgaben
description: Erzwinge typsichere Python- oder JSON-Schema-Ausgaben, übergib multimodale Binäreingaben, erstelle Prompts nach Öffnen der Ausführungsumgebung und behandle alle Run-Statuswerte.
---

Deklariere den Ausgabevertrag beim Erstellen des Agents. Übergib jedem Run Text oder multimodale Eingaben und prüfe seinen Endstatus, bevor du Ergebnisse veröffentlichst.

## Typisierte Ausgaben oder JSON-Schema-Ausgaben zurückgeben

Speichere das folgende Offline-Beispiel als `output_example.py` und führe `uv run python output_example.py` aus:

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

Wähle beim Erstellen genau einen Ausgabevertrag: `output_type` oder `AgentSpec.output_schema`.

- **Python-Typ oder `OutputSpec` (`output_type=ReviewSummary` oder `output_type=str`):** Gibt eine validierte Python-Instanz zurück.
- **JSON-Schema aus der Konfiguration (`AgentSpec(output_schema=...)` mit `output_type=None`):** Validiert und liefert ein `dict[str, JsonValue]`.

## Alle Endstatuswerte behandeln

Skripte können `result.output_or_raise()` oder `result.raise_for_status()` aufrufen. Interaktive Hosts sollten ausdrücklich nach `result.status` verzweigen:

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

Siehe [Zustand und Fortsetzung](state-and-resume.md) zum Speichern von Checkpoints (`result.all_messages()` und `result.new_messages()`), [Agents und Runs](agents-and-runs.md#stream-events) zu `async with executable.stream(...)` sowie [Stream Protocol](../a13n-stream-protocol/index.md) zur Ereignisprojektion für AG-UI.

## Multimodale Inhalte übergeben oder Eingaben nach Öffnen der Ausführungsumgebung erstellen

Übergib Strings direkt oder kombiniere Text mit `BinaryContent`, wenn das Model Bilder oder andere Medien akzeptiert. Für Workspace-Dateien, die der Agent selbst auswählt, siehe [Multimodales Verstehen](multimedia-understanding.md):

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

Wenn der Prompt von der geöffneten Ausführungsumgebung oder der zugewiesenen `run_id` abhängt, übergib `input_factory`:

```python
from a13n_harness import RunPreparationContext


async def make_input(preparation: RunPreparationContext) -> str:
    return f"Return the review summary for Run {preparation.run_id}."


result = await executable.run(input_factory=make_input)
```
