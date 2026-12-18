---
title: Outils d’intervention humaine
sidebarTitle: Intervention humaine
description: Suspendez l’exécution d’un agent Python avec ask_user_question, affichez des formulaires à choix dans votre application et reprenez l’exécution avec les réponses correspondantes.
---

`UserInteractionCapability` fournit à un Agent l’outil `ask_user_question` pour soumettre des choix structurés à l’utilisateur. Harness clôt proprement l’exécution en cours avec `status == "suspended"`. La reprise ouvre une nouvelle exécution via `DeferredToolResume`.

## Suspendre et reprendre avec `ask_user_question`

Enregistrez l’exemple dans `question_demo.py`, puis lancez `uv run python question_demo.py` :

```python title="question_demo.py"
import asyncio
import json
from a13n_harness import AgentSpec, DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.capabilities import AskUserQuestionRequest, UserInteractionCapability
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

question = {
    "questions": [{
        "question": "Which scope should be used?",
        "header": "Scope",
        "options": [
            {"label": "Focused", "description": "Change only the selected component."},
            {"label": "Broad", "description": "Change the whole repository."},
        ],
        "multiSelect": False,
    }]
}


async def respond(messages, info):
    returns = [
        p for m in messages if isinstance(m, ModelRequest)
        for p in m.parts if isinstance(p, ToolReturnPart)
    ]
    if not returns:
        yield {0: DeltaToolCall(name="ask_user_question", json_args=json.dumps(question), tool_call_id="q-1")}
    else:
        yield "Proceeding with the focused scope."


executable = HarnessBuilder().build(
    AgentSpec(),
    output_type=str,
    model=FunctionModel(stream_function=respond),
    capabilities=(UserInteractionCapability(),),
)


async def main() -> None:
    first = await executable.run("Clarify the scope.", bindings=RunBindings.embedded())
    assert first.status == "suspended" and first.state is not None and first.deferred is not None
    call = first.deferred.calls[0].target_call
    pending = AskUserQuestionRequest.model_validate(call.args_as_dict())

    answer = {"answers": {pending.questions[0].question: "Focused"}}
    second = await executable.run(
        bindings=RunBindings.embedded(),
        previous_state=first.state,
        deferred_resume=DeferredToolResume(
            first.deferred,
            first.deferred.build_results(calls={call.tool_call_id: answer}),
        ),
    )
    print(second.output_or_raise())


asyncio.run(main())
```

Définissez `RunBindings.deferred_tools_supported=False` pour une exécution qui ne peut pas attendre une réponse. Avec `RunBindings(unattended=True)`, les outils soumis à une approbation statique sont en plus filtrés avant leur exposition au modèle. Consultez [Exécutions sans intervention](managed-tools.md#unattended-runs).

## Schémas de la demande et de la réponse

### Demande (`AskUserQuestionRequest`)

| Champ         | Type    | Contrainte                                                        |
| ------------- | ------- | ----------------------------------------------------------------- |
| `questions`   | Tableau | 1 à 4 objets de question                                          |
| `question`    | Chaîne  | 1 à 8 192 caractères, unique dans l’appel                         |
| `header`      | Chaîne  | 1 à 12 caractères                                                 |
| `options`     | Tableau | 2 à 4 objets `{label, description}` par question                  |
| `multiSelect` | Booléen | Facultatif (`false` par défaut ; sérialisez avec `by_alias=True`) |

### Réponse (`UserQuestionAnswers`)

Dans `answers`, utilisez pour clé la chaîne `question` normalisée exacte (celle de `questions[i].question`). Associez-lui le `label` de l’option choisie, un tableau de libellés si `multiSelect` vaut `true`, ou une ou plusieurs chaînes de texte libre. Vous pouvez aussi fournir `response` au premier niveau, seul ou en complément :

```json
{
  "answers": {
    "Which scope should be used?": "Focused",
    "Which outputs do you need?": ["Code", "Docs"]
  }
}
```

Si l’utilisateur refuse ou ne répond pas à temps, renvoyez un échec explicite de l’outil (`ToolFailed` dans Harness embarqué ou `"status": "failed"` dans Service) afin que le modèle prenne connaissance du refus.

## Reprendre une exécution en attente dans Service

Dans Service, envoyez la réponse à `POST /api/v1/runs/{run_id}/resume` (avec `Idempotency-Key`) en traitant tous les éléments `approvals` et `calls` en attente :

```json
{
  "approvals": {},
  "calls": {
    "q-1": {
      "status": "returned",
      "value": {
        "answers": {
          "Which scope should be used?": "Focused"
        }
      }
    }
  }
}
```

Consultez [Reprendre une exécution en attente](../a13n-service/agents-and-runs.md#resume-a-waiting-run) et les [guides des SDK](../a13n-service/sdks.md) pour des workflows clients complets.
