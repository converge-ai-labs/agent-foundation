---
title: Herramientas de intervención humana
sidebarTitle: Intervención humana
description: Suspende agentes Python con ask_user_question, muestra formularios de opciones estructuradas en tu aplicación y reanuda las ejecuciones con respuestas correlacionadas.
---

`UserInteractionCapability` ofrece al agente la herramienta `ask_user_question` para solicitar una decisión humana estructurada. Cierra ordenadamente la ejecución activa con `status == "suspended"` y permite reanudar en otra ejecución mediante `DeferredToolResume`.

## Suspender y reanudar con `ask_user_question`

Guarda el ejemplo como `question_demo.py` y ejecuta `uv run python question_demo.py`:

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

Establece `RunBindings.deferred_tools_supported=False` si una ejecución no puede suspenderse para recibir entradas. Usa `RunBindings(unattended=True)` para filtrar además las herramientas con requisitos estáticos de aprobación antes de exponerlas al modelo. Consulta [Ejecuciones desatendidas](managed-tools.md#unattended-runs).

## Esquemas de solicitud y respuesta

### Solicitud (`AskUserQuestionRequest`)

| Campo         | Tipo     | Restricción                                                   |
| ------------- | -------- | ------------------------------------------------------------- |
| `questions`   | Lista    | De uno a cuatro objetos de pregunta                           |
| `question`    | Cadena   | De 1 a 8192 caracteres, única dentro de la llamada            |
| `header`      | Cadena   | De 1 a 12 caracteres                                          |
| `options`     | Lista    | De dos a cuatro objetos `{label, description}` por pregunta   |
| `multiSelect` | Booleano | Opcional (`false` por defecto; serializa con `by_alias=True`) |

### Respuesta (`UserQuestionAnswers`)

Usa como clave de `answers` la cadena normalizada exacta `question` de cada pregunta, que debe coincidir con `questions[i].question`. Asígnale el `label` elegido, una lista de etiquetas si `multiSelect` es `true`, o una o varias cadenas de texto libre. También puedes proporcionar `response` en el nivel superior:

```json
{
  "answers": {
    "Which scope should be used?": "Focused",
    "Which outputs do you need?": ["Code", "Docs"]
  }
}
```

Si el usuario rechaza la solicitud o vence el tiempo de espera, devuelve un fallo explícito de la herramienta (`ToolFailed` si integras Harness, o `"status": "failed"` en Service) para que el modelo observe el rechazo.

## Reanudar en Service una ejecución en espera

En Service, envía la respuesta a `POST /api/v1/runs/{run_id}/resume` con `Idempotency-Key` y responde a todas las `approvals` y `calls` pendientes:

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

Consulta [Ejecuciones en espera de Service](../a13n-service/agents-and-runs.md#resume-a-waiting-run) y las [guías de SDK](../a13n-service/sdks.md) para ver el flujo completo del cliente.
