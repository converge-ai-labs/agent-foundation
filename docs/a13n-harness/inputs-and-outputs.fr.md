---
title: Entrées et sorties
description: Validez les sorties avec Pydantic ou JSON Schema, transmettez des entrées binaires multimodales, générez le prompt après l’ouverture de l’environnement et traitez chaque statut d’exécution.
---

Déclarez le contrat de sortie à la construction de l’Agent. Transmettez une entrée textuelle ou multimodale à chaque exécution, puis vérifiez son statut terminal avant de publier les résultats.

## Renvoyer une sortie typée ou validée par JSON Schema

Enregistrez cet exemple autonome dans `output_example.py`, puis lancez `uv run python output_example.py` :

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

Choisissez l’un des deux contrats de sortie à la construction (`output_type` ou `AgentSpec.output_schema`) :

- **Type Python ou `OutputSpec` (`output_type=ReviewSummary` ou `output_type=str`) :** renvoie une instance Python validée.
- **JSON Schema défini dans la configuration (`AgentSpec(output_schema=...)` avec `output_type=None`) :** valide et renvoie un `dict[str, JsonValue]`.

## Traiter tous les statuts terminaux

Dans un script, appelez `result.output_or_raise()` ou `result.raise_for_status()`. Dans un hôte interactif, traitez explicitement chaque valeur de `result.status` :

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

Consultez [État et reprise](state-and-resume.md) pour la sauvegarde des checkpoints (`result.all_messages()` et `result.new_messages()`), [Agents et exécutions](agents-and-runs.md#stream-events) pour `async with executable.stream(...)` et [Stream Protocol](../a13n-stream-protocol/index.md) pour la projection en événements AG-UI.

## Transmettre du contenu multimodal ou produire l’entrée après ouverture de l’environnement

Passez directement des chaînes de caractères ou combinez le texte à `BinaryContent` si le modèle accepte les images ou autres médias. Pour les fichiers que l’agent sélectionne dans l’espace de travail, consultez [Analyse multimédia](multimedia-understanding.md) :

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

Si le prompt dépend de l’environnement ouvert ou du `run_id` attribué, fournissez `input_factory` :

```python
from a13n_harness import RunPreparationContext


async def make_input(preparation: RunPreparationContext) -> str:
    return f"Return the review summary for Run {preparation.run_id}."


result = await executable.run(input_factory=make_input)
```
