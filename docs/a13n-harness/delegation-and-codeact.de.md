---
title: Delegation und CodeAct
description: Orchestriere Multi-Agent-Workflows mit Sub-Agents oder nutze CodeAct für nebenläufige Python-Abläufe mit externen Tools.
---

Nutze **Delegation**, um spezialisierte Rollen auf eigene Prompt-Kontexte und Modelle aufzuteilen. Mit **CodeAct** kann ein Agent Tools in einer eingeschränkten Python-Umgebung durch Schleifen, Filter und `asyncio.gather` kombinieren, ohne zusätzliche Modell-Roundtrips.

| Anforderung                                                            | Mechanismus                                     |
| ---------------------------------------------------------------------- | ----------------------------------------------- |
| Getrennte Rollen oder eigene Prüf- und Fachrollen                      | Inline-`SubagentCapability` (`delegate`)        |
| Hintergrundarbeit eines Sub-Agents über den übergeordneten Turn hinaus | [Asynchrone Sub-Agents](#asynchronous-children) |
| Schleifen, Filter oder parallele Tool-Aufrufe                          | `CodeActCapability` (`run_code`, `run_program`) |

## Inline-Delegation

Deklariere eine `AgentDefinition` für den Sub-Agent und binde sie mit `SubagentCapability` und `SubagentDefinition` an den übergeordneten Agent an:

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

Der übergeordnete Agent startet mit `delegate(subagent="reviewer", prompt=...)` einen Sub-Agent-Thread und setzt genau diesen Thread mit `resume_subagent(execution_id=..., prompt=...)` fort. Die Zuordnung der Sub-Agent-Threads bleibt im `HarnessState` des übergeordneten Agents erhalten.

## CodeAct

Aktiviere `CodeActCapability` und kapsle geeignete Toolsets in `CodeActPolicyToolset`. Das Model kann sie dann in `run_code` oder `run_program` als asynchrone Python-Funktionen aufrufen:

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

In `run_code` kann das Model Aufrufe mit `await asyncio.gather(double(value=10), double(value=20))` parallel auffächern. Es kann `.codeact.py`-Skripte im Workspace über `run_program` ausführen und JSON-Werte mit `await store(key, value)`, `await load(key)` und `await forget(key)` über Turns hinweg im `HarnessState` verwalten.

### Strukturierte Ausgabe direkt übergeben

Setze `CodeActConfig(allow_final_output=True)`, damit CodeAct ein strukturiertes Ergebnis im selben Modell-Roundtrip abgeben kann. Konfiguriere den Agent zum Beispiel mit einem Pydantic-Ausgabemodell:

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

Bei Runs mit strukturierter Ausgabe außerhalb des Echtzeitmodus listet der CodeAct-Katalog die Ausgabefunktionen des Runs sowohl für `run_code` als auch für `run_program` auf. Für diesen Agent kann das Model ein Snippet mit `final_result(total=6 * 7)` beenden. Der Aufruf stoppt das Snippet an dieser Stelle und übergibt die Argumente zur Validierung. Lehnt das Schema oder ein Ausgabevalidator das Ergebnis ab, meldet Pydantic AI den Grund über seinen nativen Wiederholungsmechanismus an das Model. Für einfaches `output_type=str` und Echtzeit-Runs bleibt das Verhalten unverändert.

## Asynchrone Sub-Agents

Übergib einen Host-`SubagentOperator` für Sub-Agent-Runs, die über den übergeordneten Turn hinaus weiterlaufen sollen:

```python
capability = SubagentCapability(async_enabled=True, operator=host_operator)
```

Damit stehen `delegate`, `subagent_info`, `wait_subagent`, `steer_subagent`, `cancel_subagent` und `resume_subagent` zur Verfügung.

### Rückmeldungen durch den Host

Integrierte Inline-Sub-Agents setzen `RunBindings.deferred_tools_supported=False`, weil sie nicht eigenständig pausieren können. Trifft ein Sub-Agent mit asynchronem `SubagentOperator` auf eine zurückgestellte Rückfrage oder Freigabe, wechselt er zu `suspended` und speichert seinen `HarnessState`. Sobald der Host die Rückmeldung eingeholt hat, setzt er die Arbeit per `DeferredToolResume` fort.
