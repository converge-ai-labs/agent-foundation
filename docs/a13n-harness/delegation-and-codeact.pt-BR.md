---
title: Delegação e CodeAct
description: Coordene fluxos multiagente com subagentes ou use CodeAct para compor chamadas concorrentes a ferramentas externas em Python.
---

Use **delegação** para separar papéis especializados em seus próprios contextos de prompt e modelos. Com **CodeAct**, o agente pode combinar loops, filtros e chamadas concorrentes a ferramentas via `asyncio.gather` em Python restrito, sem novas idas e voltas ao modelo.

| Necessidade                                                   | Mecanismo                                              |
| ------------------------------------------------------------- | ------------------------------------------------------ |
| Separação de papéis ou revisor ou especialista dedicado       | `SubagentCapability` inline (`delegate`)               |
| Trabalho filho em segundo plano que continua após o turno pai | [Execuções filhas assíncronas](#asynchronous-children) |
| Loops, filtros ou chamadas paralelas a ferramentas            | `CodeActCapability` (`run_code`, `run_program`)        |

## Delegação inline

Declare uma `AgentDefinition` para o subagente e conecte-a ao agente pai com `SubagentCapability` e `SubagentDefinition`:

```python title="delegation_demo.py"
import os
from a13n_harness import AgentDefinition, AgentSpec, HarnessBuilder, SubagentDefinition
from a13n_harness.capabilities import SubagentCapability

reviewer = AgentDefinition(
    agent=AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Analyze the plan and report concrete architectural risks.",
    ),
    output_type=str,
    definition_id="plan-reviewer-v1",
)

parent = HarnessBuilder().build(
    AgentDefinition(
        agent=AgentSpec(
            model=os.environ["HARNESS_MODEL"],
            instructions="Delegate deep reviews to 'reviewer', then synthesize.",
        ),
        output_type=str,
        definition_id="coordinator-v1",
        capabilities=(SubagentCapability(),),
        subagents=(
            SubagentDefinition(
                name="reviewer",
                description="Reviews plans for architectural and security risks.",
                agent=reviewer,
            ),
        ),
    )
)
```

O agente pai chama `delegate(subagent="reviewer", prompt=...)` para iniciar uma thread filha e `resume_subagent(execution_id=..., prompt=...)` para continuar a mesma thread. As linhagens das threads filhas persistem no `HarnessState` do agente pai.

## CodeAct

Habilite `CodeActCapability` e envolva os conjuntos de ferramentas elegíveis em `CodeActPolicyToolset`. Assim, o modelo pode chamá-los como funções Python assíncronas em `run_code` ou `run_program`:

```python title="codeact_demo.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from pydantic_ai.capabilities import Capability
from pydantic_ai.toolsets import FunctionToolset


def double(value: int) -> int:
    return value * 2


math_tools = Capability(
    id="math-tools",
    toolsets=[
        CodeActPolicyToolset(
            wrapped=FunctionToolset([double], id="math-functions"),
            policy=CodeActToolPolicy(tools={"double": True}),
            reject_unknown_tools=True,
        )
    ],
)

calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
    capabilities=(
        math_tools,
        CodeActCapability(CodeActConfig(max_tool_calls=32, max_concurrency=8, timeout_seconds=60)),
    ),
)
```

Em `run_code`, o modelo pode distribuir chamadas com `await asyncio.gather(double(value=10), double(value=20))`, executar scripts `.codeact.py` do workspace com `run_program` e guardar valores JSON entre turnos em `HarnessState` usando `await store(key, value)`, `await load(key)` e `await forget(key)`.

### Envie a saída estruturada diretamente

Defina `CodeActConfig(allow_final_output=True)` para que o CodeAct possa enviar um resultado estruturado na mesma interação com o modelo. Por exemplo, configure a saída do agente com um modelo Pydantic:

```python
import os

from a13n_harness import AgentSpec, HarnessBuilder
from a13n_harness.capabilities import CodeActCapability, CodeActConfig
from pydantic import BaseModel


class Answer(BaseModel):
    total: int


calculator = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=Answer,
    capabilities=(CodeActCapability(CodeActConfig(allow_final_output=True)),),
)
```

Em execuções sem modo em tempo real e com saída estruturada, o catálogo do CodeAct lista as funções de saída da execução tanto para `run_code` quanto para `run_program`. Neste agente, o modelo pode encerrar um trecho com `final_result(total=6 * 7)`. A chamada interrompe o trecho nesse ponto e envia os argumentos para validação. Se o esquema ou um validador de saída rejeitar o resultado, o Pydantic AI informa o modelo pelo seu mecanismo nativo de nova tentativa de saída. `output_type=str` simples e execuções em tempo real mantêm o mesmo comportamento.

## Execuções filhas assíncronas

Para execuções filhas que precisam continuar após o turno pai, forneça um `SubagentOperator` no Host:

```python
capability = SubagentCapability(async_enabled=True, operator=host_operator)
```

Isso disponibiliza `delegate`, `subagent_info`, `wait_subagent`, `steer_subagent`, `cancel_subagent` e `resume_subagent`.

### Respostas gerenciadas pelo Host

Subagentes inline integrados definem `RunBindings.deferred_tools_supported=False`, pois não podem pausar de forma independente. Com um `SubagentOperator` assíncrono, se uma execução filha encontrar uma pergunta ou aprovação adiada, ela passa a `suspended`, salva o `HarnessState` e retoma com `DeferredToolResume` assim que o Host coleta a resposta do usuário.
