---
title: Tools für menschliche Interaktion
sidebarTitle: Menschliche Interaktion
description: Pausiere Python-Agent-Ausführung mit ask_user_question, zeige strukturierte Auswahlformulare an und setze Runs mit zugeordneten Antworten fort.
---

`UserInteractionCapability` gibt einem Agent das Tool `ask_user_question`, um die Ausführung für strukturierte Nutzerauswahlen zu pausieren. Der aktive Run endet sauber mit `status == "suspended"`. Die Fortsetzung startet über `DeferredToolResume` als neuer Run.

## Mit `ask_user_question` pausieren und fortsetzen

Speichere das Beispiel als `question_demo.py` und führe `uv run python question_demo.py` aus:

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

Setze `RunBindings.deferred_tools_supported=False`, wenn ein Run nicht für Eingaben pausieren kann. Mit `RunBindings(unattended=True)` filterst du zusätzlich Tools mit statischen Freigabeanforderungen, bevor sie das Modell sieht. Siehe [Unbeaufsichtigte Runs](managed-tools.md#unattended-runs).

## Anfrage- und Antwortschemata

### Anfrage (`AskUserQuestionRequest`)

| Feld          | Typ     | Einschränkung                                                      |
| ------------- | ------- | ------------------------------------------------------------------ |
| `questions`   | Array   | 1–4 Frageobjekte                                                   |
| `question`    | String  | 1–8.192 Zeichen, eindeutig innerhalb des Aufrufs                   |
| `header`      | String  | 1–12 Zeichen                                                       |
| `options`     | Array   | 2–4 `{label, description}`-Objekte pro Frage                       |
| `multiSelect` | Boolean | Optional (`false` als Standard; mit `by_alias=True` serialisieren) |

### Antwort (`UserQuestionAnswers`)

Verwende in `answers` den exakten normalisierten `question`-String jeder Frage als Schlüssel (entsprechend `questions[i].question`). Ordne ihm das `label` einer ausgewählten Option, bei `multiSelect` gleich `true` ein Array von Labels oder Freitext-Strings zu. Zusätzlich oder alternativ kannst du `response` auf oberster Ebene liefern:

```json
{
  "answers": {
    "Which scope should be used?": "Focused",
    "Which outputs do you need?": ["Code", "Docs"]
  }
}
```

Wenn der Nutzer ablehnt oder die Frist abläuft, gib einen expliziten Tool-Fehler zurück (`ToolFailed` in eingebettetem Harness oder `"status": "failed"` in Service), damit das Modell die Ablehnung verarbeiten kann.

## Wartenden Run in Service fortsetzen

Sende in Service die Antwort an `POST /api/v1/runs/{run_id}/resume` (mit `Idempotency-Key`) und berücksichtige dabei alle ausstehenden `approvals` und `calls`:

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

Vollständige Client-Abläufe findest du unter [Wartende Runs in Service](../a13n-service/agents-and-runs.md#resume-a-waiting-run) und in den [SDK-Anleitungen](../a13n-service/sdks.md).
