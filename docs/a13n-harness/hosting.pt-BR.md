---
title: Integração com um Host
description: Estruture um Host Python multi-inquilino com o Harness para publicar checkpoints duráveis, manter ferramentas em execução, renovar as permissões por execução e transmitir eventos.
---

O **Host** é a aplicação que integra o Harness. Ele reconstitui definições confiáveis de agentes, fornece credenciais e fontes de ambientes por execução via `RunBindings`, transmite eventos e persiste checkpoints `HarnessState` aceitos. Veja [`examples/agent-app`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app) para um exemplo completo e executável.

```mermaid
sequenceDiagram
    participant Client as Cliente
    participant Host
    participant Harness
    Client->>Host: Envia a entrada
    Host->>Harness: stream(input, previous_state, novo RunBindings)
    Harness-->>Host: HarnessEvent ..., depois HarnessRunResultEvent
    Host->>Host: Valida o status e persiste o estado atomicamente
    Host-->>Client: Confirma o resultado persistido
```

## Reconstitua definições confiáveis

Armazene sua configuração serializável ou sua revisão no banco de dados. Carregue modelos, capacidades, plugins e subagentes por meio de fábricas Python confiáveis e mantenha o executável criado por `HarnessBuilder().build(...)` em cache enquanto a revisão não mudar. Para catálogos grandes, componha as fontes com [ToolSearch](tool-search.md#host-integration).

## Mantenha ferramentas em execução entre turnos

Mantenha um `ToolExecutionRuntime` por toda a vida do processo do Host. Se usar estado do CodeAct, mantenha também um `CodeActStateOwner` por thread. Assim, as chamadas compatíveis de shell e de executores podem continuar em segundo plano entre turnos:

```python
from a13n_harness import (
    AgentSpec,
    CodeActStateOwner,
    HarnessBuilder,
    RunBindings,
    ToolExecutionConfig,
    ToolExecutionRuntime,
)
from a13n_harness.capabilities import ToolExecutionCapability


async def run_host(model) -> None:
    runtime = ToolExecutionRuntime()
    thread_values = CodeActStateOwner()
    try:
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            capabilities=(
                ToolExecutionCapability(
                    ToolExecutionConfig(mode="auto", foreground_wait_seconds=5.0)
                ),
            ),
        )
        result = await executable.run(
            "Start the task",
            bindings=RunBindings.embedded(tool_execution=runtime, codeact_state=thread_values),
        )
        print(result.output_or_raise())
    finally:
        await runtime.close(timeout_seconds=5.0)
        await runtime.join()
```

Agentes vinculados recebem `tool_execution_info`, `tool_execution_result`, `tool_execution_wait` e `tool_execution_cancel`. Em fluxos ativos, direcione a execução com `await stream.steer(msg)` (entra na fila), `immediate=True` (transferência imediata estrita) ou `immediate=True, best_effort=True`.

## Renove as permissões e verifique antes do envio

Reconstitua a identidade, as credenciais, `RequestContext(headers={...})` e as montagens de `EnvironmentSource` em um novo `RunBindings` a cada execução. `HarnessState` guarda apenas o histórico da conversa e o estado serializável das capacidades.

### Verifique chamadas ao modelo antes do envio

Adicione `RunBindings(model_call_check=...)` (`check(ModelCall)`) quando o Host precisar autorizar ou limitar a frequência de cada requisição ao modelo antes do envio. Correlacione as cobranças pelos [registros de consumo](usage-and-limits.md#usage).

## Eventos e transmissão

Consuma todos os itens `HarnessEvent` dentro de `async with executable.stream(...) as stream:`. Aguarde `HarnessRunResultEvent`, emitido depois que os recursos da execução forem liberados, e confira `result.status`. Grave atomicamente o `HarnessState` aceito junto com o estado do ambiente, as chamadas adiadas pendentes e a concessão ou o token de exclusividade do worker (veja [Checkpoints do Host](state-and-resume.md#host-checkpointing)).
