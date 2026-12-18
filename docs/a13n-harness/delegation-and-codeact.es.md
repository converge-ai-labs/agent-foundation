---
title: Delegación y CodeAct
description: Orquesta flujos multiagente con subagentes o usa CodeAct para controlar herramientas externas de forma concurrente con Python.
---

Usa la **delegación** para separar roles especializados con sus propios contextos de prompt y modelos. Usa **CodeAct** para que un agente combine bucles, filtros y concurrencia con `asyncio.gather` al invocar herramientas en Python restringido, sin llamadas adicionales al modelo.

| Necesidad                                                                             | Mecanismo                                       |
| ------------------------------------------------------------------------------------- | ----------------------------------------------- |
| Separar roles o usar un especialista o revisor dedicado                               | `SubagentCapability` en línea (`delegate`)      |
| Trabajo de un subagente en segundo plano que se prolonga más allá del turno principal | [Subagentes asíncronos](#asynchronous-children) |
| Bucles, filtrado o llamadas paralelas a varias herramientas                           | `CodeActCapability` (`run_code`, `run_program`) |

## Delegación en línea

Declara un `AgentDefinition` hijo y añádelo al principal con `SubagentCapability` y `SubagentDefinition`:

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

El agente principal llama a `delegate(subagent="reviewer", prompt=...)` para iniciar un hilo hijo y a `resume_subagent(execution_id=..., prompt=...)` para continuar ese mismo hilo. Los linajes de los subagentes se conservan en el `HarnessState` del agente principal.

## CodeAct

Habilita `CodeActCapability` y envuelve con `CodeActPolicyToolset` los conjuntos de herramientas aptos para que el modelo pueda llamarlos como funciones Python asíncronas dentro de `run_code` o `run_program`:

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

En `run_code`, el modelo puede hacer llamadas en paralelo con `await asyncio.gather(double(value=10), double(value=20))`, ejecutar scripts `.codeact.py` del espacio de trabajo con `run_program` y conservar valores JSON entre turnos en `HarnessState` mediante `await store(key, value)`, `await load(key)` y `await forget(key)`.

### Entregar directamente una salida estructurada

Establece `CodeActConfig(allow_final_output=True)` para que CodeAct entregue un resultado estructurado en el mismo intercambio con el modelo. Por ejemplo, configura el agente con un modelo de salida Pydantic:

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

En ejecuciones que no son de tiempo real y tienen salida estructurada, el catálogo de CodeAct enumera las funciones de salida de la ejecución tanto para `run_code` como para `run_program`. Para este agente, el modelo puede terminar un fragmento de código con `final_result(total=6 * 7)`. La llamada detiene el fragmento en ese punto y entrega los argumentos para validación. Si el esquema o un validador de salida rechaza el resultado, Pydantic AI envía la observación al modelo mediante su mecanismo nativo de reintento de salida. `output_type=str` y las ejecuciones en tiempo real conservan su comportamiento habitual.

## Subagentes asíncronos

Para que las ejecuciones de los subagentes puedan continuar después del turno principal, proporciona un `SubagentOperator` del host:

```python
capability = SubagentCapability(async_enabled=True, operator=host_operator)
```

Esto expone `delegate`, `subagent_info`, `wait_subagent`, `steer_subagent`, `cancel_subagent` y `resume_subagent`.

### Respuestas gestionadas por el host

Los subagentes en línea integrados usan `RunBindings.deferred_tools_supported=False` porque no se pueden suspender de forma independiente. Con un `SubagentOperator` asíncrono, un subagente que solicita una pregunta o aprobación aplazada pasa a `suspended`, guarda su `HarnessState` y reanuda con `DeferredToolResume` cuando el host recibe la respuesta del usuario.
