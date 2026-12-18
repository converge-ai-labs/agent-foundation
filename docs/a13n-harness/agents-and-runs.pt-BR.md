---
title: Agentes e execuções
description: Crie instâncias reutilizáveis de ExecutableAgent em Python, execute turnos ou acompanhe eventos com RunBindings próprios e configure intervenções, limites e recuperação.
---

Crie um `ExecutableAgent` reutilizável a partir de um `AgentSpec`. Use `run()` para obter o resultado final ou `stream()` para receber eventos ao vivo. Cada chamada inicia uma nova execução. Passe `previous_state=first.state` para continuar a mesma thread.

## Crie e execute um agente

Salve o exemplo offline como `runs.py` e execute `uv run python runs.py`:

```python title="runs.py"
import asyncio
from collections.abc import AsyncIterator

from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessRunResultEvent,
    RunBindings,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel


async def respond(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str]:
    del info
    turn = 1 + sum(isinstance(message, ModelResponse) for message in messages)
    yield f"turn-{turn}"


async def main() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(system_prompt="Answer concisely."),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    first = await executable.run("Draft a plan")
    print(first.output_or_raise())

    async with executable.stream(
        "Review the plan",
        previous_state=first.state,
        bindings=RunBindings.embedded(metadata={"stage": "review"}),
    ) as stream:
        async for item in stream:
            if isinstance(item, HarnessEvent):
                print(f"event {item.sequence}")
            elif isinstance(item, HarnessRunResultEvent):
                print(item.result.output_or_raise())


if __name__ == "__main__":
    asyncio.run(main())
```

### Parâmetros de construção

| Entrada                                                 | Onde configurar                              |
| ------------------------------------------------------- | -------------------------------------------- |
| Prompt, ID do modelo, configurações e limites           | `AgentSpec`                                  |
| Contrato de saída tipada                                | `output_type` (ou `AgentSpec.output_schema`) |
| Instância concreta de modelo                            | `model` (com `AgentSpec.model=None`)         |
| Ferramentas e comportamento dos recursos                | `capabilities`                               |
| Middleware e subagentes                                 | `plugins`, `subagents`                       |
| Política de novas tentativas após interrupção do modelo | `model_recovery`                             |

## Execute e obtenha o resultado

No fluxo normal de sucesso, chame `result.output_or_raise()`. Para tratar cada desfecho, consulte `result.status`:

| Status      | Próximo passo                                                              | Campos principais                     |
| ----------- | -------------------------------------------------------------------------- | ------------------------------------- |
| `completed` | Use `output` e persista `state` se for continuar                           | `output`, `state`, `usage`            |
| `suspended` | Colete resultados ou aprovações de ferramentas adiadas e retome a execução | `state`, `deferred`, `suspend_reason` |
| `failed`    | Examine `failure` e decida se deve guardar `state`                         | `failure`, `state` opcional           |
| `cancelled` | Trate o cancelamento e examine o `state` parcial, se houver                | `state` opcional                      |

Use `all_messages()` para obter o histórico completo ou `new_messages()` para ler as mensagens adicionadas nesta execução. Veja [Estado e retomada](state-and-resume.md) para persistir checkpoints e [Ferramentas do cliente](client-tools.md) para chamadas adiadas.

## Receba eventos em tempo real

`executable.stream(...)` produz dois tipos de item. Cada um contém `thread_id`, `run_id` e um valor `sequence` monotonicamente crescente:

- `HarnessEvent`: eventos nativos do agente e eventos de extensão do Harness.
- `HarnessRunResultEvent`: resultado terminal, emitido depois do fechamento dos recursos da execução.

Consuma todo o fluxo dentro de `async with`. Use o [Stream Protocol](../a13n-stream-protocol/index.md) para projetar esses eventos em AG-UI.

### Operações com o fluxo ativo

| Operação                                   | Finalidade                                                               |
| ------------------------------------------ | ------------------------------------------------------------------------ |
| `stream.context` / `stream.usage`          | Consulta o `AgentContext` ativo ou o consumo atual                       |
| `await stream.export_state()`              | Exporta o checkpoint portável seguro mais recente                        |
| `await stream.steer(input, input_id=None)` | Enfileira instruções de direcionamento enquanto a execução estiver ativa |
| `stream.cancel()`                          | Solicita o cancelamento                                                  |
| `stream.result`                            | Lê o resultado final após a chegada do evento terminal                   |

## Vínculos próprios para cada execução

Crie um novo `RunBindings` para cada execução raiz, retomada ou filha. Forneça dependências específicas da requisição, identidade, permissões no ambiente e metadados:

```python
from a13n_harness import HarnessObservationContext

bindings = RunBindings.embedded(
    metadata={"request_kind": "interactive"},
    observation=HarnessObservationContext(
        name="interactive-agent-run",
        labels=("interactive",),
        metadata={"channel": "web"},
    ),
)
result = await executable.run("Summarize the change", bindings=bindings)
```

Mantenha os vínculos ativos fora do `HarnessState` salvo. Se a criação da entrada depender de um ambiente já aberto, passe `input_factory=make_input`.

## Configure a definição

### Carregue e ajuste predefinições

Carregue uma predefinição YAML e crie uma variante imutável com `with_updates()`:

```python
preset = AgentSpec.from_file("research-agent.yaml")
local = preset.with_updates(
    model_settings={"temperature": 0.1, "max_tokens": 8_000},
    toolset_instructions=False,
)
```

- `system_prompt` define blocos estáticos do prompt, atualizados automaticamente nas próximas execuções sobre o histórico salvo.
- `instructions` fornece instruções para cada requisição. Defina `toolset_instructions=False` para omitir as instruções automáticas dos conjuntos de ferramentas.

### Limites de consumo e novas tentativas

```python
from pydantic_ai.usage import UsageLimits

spec = AgentSpec(
    usage_limits=UsageLimits(request_limit=100, total_tokens_limit=200_000),
    retries={"tools": 2, "output": 1},
)
```

- Por padrão, o Harness permite `1,000` requisições ao modelo por execução. Passe `UsageLimits(request_limit=None)` para remover o teto. Passar `usage_limits=` a `run()` substitui todos os limites da definição.
- Os padrões de `AgentSpec.retries` são `5` para falhas de ferramenta e `3` para falhas de validação da saída.
- Para fluxos interrompidos pelo modelo, configure `model_recovery=ModelRecoveryPolicy(...)` em `HarnessBuilder().build(...)`.

### Retenção após períodos de inatividade

Uma hora após a última resposta do modelo, o Harness encurta automaticamente strings muito grandes em resultados antigos de ferramentas que já foram consumidos. Leituras de `SKILL.md` ficam de fora. Personalize ou desative esse comportamento em `AgentSpec`:

```python
from a13n_harness.filters import ColdStartFilterConfiguration

spec = AgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=3_600))
disabled = spec.with_updates(cold_start_filter=None)
```

## Guias relacionados

- [Modelos](models.md): seleção, aliases, características e afinidade de requisições.
- [Consumo e limites](usage-and-limits.md): contagem de tokens e acompanhamento de custos.
- [Observação](observation.md): IDs de correlação e rastreamento com OpenTelemetry.
- [Hospedagem](hosting.md): composição e liberação de recursos em produção.
