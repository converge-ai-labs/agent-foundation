---
title: Início rápido do Harness
sidebarTitle: Início rápido
description: Crie seu primeiro agente Python offline com segurança de tipos, transmita eventos de tokens, mantenha o estado de uma thread entre turnos e conecte provedores de modelos externos.
---

Crie e execute seu primeiro agente **Harness** offline, sem precisar de chaves de API. Depois, mantenha o estado entre turnos, receba eventos em tempo real e conecte provedores de LLM.

## Pré-requisitos

Com Python 3.13 ou superior, instale o Harness do PyPI no seu projeto [`uv`](https://docs.astral.sh/uv/) ou em um ambiente virtual ativo:

```bash tab="uv"
uv add a13n-harness
```

```bash tab="pip"
pip install a13n-harness
```

Se você instalou com pip, use `python app.py` no lugar de `uv run python app.py` nos exemplos a seguir.

> [!NOTE]
> Para trabalhar com o código-fonte, clone o repositório com Git e sincronize o workspace:
>
> ```bash
> git clone https://github.com/converge-ai-labs/agent-foundation.git
> cd agent-foundation
> uv sync --locked --package a13n-harness
> ```

## Execute um Agente offline e continue uma Thread

Salve o código como `app.py` e execute `uv run python app.py`:

```python title="app.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import AgentSpec, HarnessBuilder
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "Hello from Harness!"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(instructions="You are a helpful assistant."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("First turn")
    second = await executable.run("Second turn", previous_state=first.state)
    assert second.thread_id == first.thread_id and second.run_id != first.run_id
    print(second.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

| Conceito                      | Função                                                                        |
| ----------------------------- | ----------------------------------------------------------------------------- |
| `AgentSpec`                   | Define o prompt, a rota do modelo, os limites e as Capacidades serializáveis  |
| `HarnessBuilder().build(...)` | Compila `AgentSpec`, `output_type` e as Capacidades em um Agente reutilizável |
| `executable.run(...)`         | Inicia uma Execução lógica e retorna `HarnessRunResult`                       |
| `result.state`                | Checkpoint portátil de `HarnessState`, passado via `previous_state=`          |

## Receba eventos em tempo real

Use `async with executable.stream(...) as stream:` para exibir os tokens assim que chegarem e garantir a liberação dos recursos:

```python
from a13n_harness import HarnessEvent, HarnessRunResultEvent
from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

async with executable.stream("Stream a greeting") as stream:
    async for item in stream:
        if isinstance(item, HarnessRunResultEvent):
            item.result.raise_for_status()
        elif isinstance(item, HarnessEvent):
            ev = item.event
            if isinstance(ev, PartStartEvent) and isinstance(ev.part, TextPart):
                print(ev.part.content, end="", flush=True)
            elif isinstance(ev, PartDeltaEvent) and isinstance(ev.delta, TextPartDelta):
                print(ev.delta.content_delta, end="", flush=True)
```

## Conecte um Modelo real e adicione Capacidades

Defina `model` em `AgentSpec` (omita `model=` no builder) e adicione [Capacidades](capabilities.md) modulares:

```python
import os
from a13n_harness.capabilities import RuntimeContextCapability, WorkingStateCapability

executable = HarnessBuilder().build(
    AgentSpec(
        model=os.environ["HARNESS_MODEL"],
        instructions="Provide concise, actionable answers.",
    ),
    output_type=str,
    capabilities=(RuntimeContextCapability(), WorkingStateCapability()),
)
```

```bash
export OPENAI_API_KEY="sk-..."
export HARNESS_MODEL="openai-responses:gpt-5"
uv run python app.py
```

## Próximos passos

- [Agentes e execuções](agents-and-runs.md) — `RunBindings`, redirecionamento, limites e novas tentativas
- [Ferramentas e dependências](tools-and-dependencies.md) — ferramentas Python personalizadas e dependências por solicitação
- [Estado e retomada](state-and-resume.md) — persistência de checkpoints em JSON, bifurcações e retomada após intervenção humana
- [Ambientes](environments.md) — ferramentas de arquivos, shell e desktop em sandbox
