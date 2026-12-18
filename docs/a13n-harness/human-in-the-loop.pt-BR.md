---
title: Ferramentas de participação humana
sidebarTitle: Participação humana
description: Pause agentes Python com ask_user_question, exiba formulários estruturados na aplicação e retome a execução com as respostas correlacionadas.
---

`UserInteractionCapability` oferece ao agente a ferramenta `ask_user_question` para pausar e pedir escolhas estruturadas a uma pessoa. A execução ativa termina de forma controlada com `status == "suspended"`, e `DeferredToolResume` inicia outra execução para continuar.

## Pause e retome com `ask_user_question`

Salve como `question_demo.py` e execute `uv run python question_demo.py`:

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

Defina `RunBindings.deferred_tools_supported=False` se a execução não puder pausar para receber uma resposta. Use `RunBindings(unattended=True)` para também filtrar ferramentas com requisitos estáticos de aprovação antes de expô-las ao modelo. Veja [Execuções sem supervisão](managed-tools.md#unattended-runs).

## Esquemas de solicitação e resposta

### Solicitação (`AskUserQuestionRequest`)

| Campo         | Tipo    | Restrição                                                    |
| ------------- | ------- | ------------------------------------------------------------ |
| `questions`   | Array   | De 1 a 4 objetos de pergunta                                 |
| `question`    | String  | De 1 a 8.192 caracteres; única na chamada                    |
| `header`      | String  | De 1 a 12 caracteres                                         |
| `options`     | Array   | De 2 a 4 objetos `{label, description}` por pergunta         |
| `multiSelect` | Boolean | Opcional (`false` por padrão; serialize com `by_alias=True`) |

### Resposta (`UserQuestionAnswers`)

Em `answers`, use como chave o texto normalizado exato de `question` (igual a `questions[i].question`). Como valor, passe o `label` da opção escolhida, um array de rótulos (quando `multiSelect` for `true`) ou uma ou mais strings de texto livre. Também é possível fornecer `response` no nível superior, junto com `answers` ou por conta própria:

```json
{
  "answers": {
    "Which scope should be used?": "Focused",
    "Which outputs do you need?": ["Code", "Docs"]
  }
}
```

Se o usuário recusar ou o prazo expirar, retorne uma falha explícita da ferramenta (`ToolFailed` no Harness integrado ou `"status": "failed"` no Service) para que o modelo receba a rejeição.

## Retome uma execução em espera no Service

No Service, envie a resposta a `POST /api/v1/runs/{run_id}/resume` com `Idempotency-Key`, incluindo todos os itens pendentes de `approvals` e `calls`:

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

Veja [Execuções em espera no Service](../a13n-service/agents-and-runs.md#resume-a-waiting-run) e os [guias de SDK](../a13n-service/sdks.md) para os fluxos completos no cliente.
