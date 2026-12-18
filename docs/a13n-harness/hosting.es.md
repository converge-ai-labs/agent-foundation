---
title: Integrar Harness en un host
description: Diseña un host Python multiinquilino con Harness, puntos de control duraderos, ejecución de herramientas retenida, permisos actualizados y transmisión de eventos.
---

El **host** es la aplicación que integra Harness. Reconstruye definiciones de agentes de confianza, proporciona credenciales y orígenes de entorno por ejecución con `RunBindings`, transmite eventos y guarda los puntos de control `HarnessState` aceptados. Consulta [`examples/agent-app`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app) para ver un ejemplo completo y ejecutable.

```mermaid
sequenceDiagram
    participant Client as Cliente
    participant Host as Host
    participant Harness
    Client->>Host: Enviar entrada
    Host->>Harness: stream(input, previous_state, con un RunBindings nuevo)
    Harness-->>Host: HarnessEvent ... y luego HarnessRunResultEvent
    Host->>Host: Validar estado y guardarlo de forma atómica
    Host-->>Client: Confirmar el resultado guardado
```

## Reconstruir definiciones de confianza

Guarda tu configuración o revisión serializable en la base de datos. Resuelve modelos, capacidades, plugins y subagentes mediante fábricas de Python de confianza y conserva en caché el ejecutable de `HarnessBuilder().build(...)` mientras no cambie la revisión. Para catálogos de herramientas grandes, compón los orígenes con [ToolSearch](tool-search.md#host-integration).

## Mantener la ejecución de herramientas entre turnos

Mantén un `ToolExecutionRuntime` durante toda la vida del proceso host y, si usas estado de CodeAct, un `CodeActStateOwner` por hilo. Así, las llamadas de shell y de ejecutor compatibles pueden seguir en segundo plano entre turnos:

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

Los agentes vinculados reciben `tool_execution_info`, `tool_execution_result`, `tool_execution_wait` y `tool_execution_cancel`. Para intervenir durante un flujo activo, usa `await stream.steer(msg)` (en cola), `immediate=True` (entrega inmediata estricta) o `immediate=True, best_effort=True`.

## Permisos actuales y comprobaciones antes del envío

Reconstruye identidad, credenciales, `RequestContext(headers={...})` y montajes `EnvironmentSource` con un `RunBindings` nuevo para cada ejecución. `HarnessState` guarda solo el historial de conversación y el estado serializable de las capacidades.

### Comprobar llamadas al modelo antes de enviarlas

Añade `RunBindings(model_call_check=...)` (`check(ModelCall)`) si el host debe admitir o limitar la tasa de cada solicitud saliente al modelo antes de enviarla. Correlaciona los cargos con los [registros de uso](usage-and-limits.md#usage).

## Eventos y transmisión

Consume todos los elementos `HarnessEvent` dentro de `async with executable.stream(...) as stream:`. Espera el `HarnessRunResultEvent` final, que se emite tras limpiar los recursos de ejecución. Comprueba `result.status` y guarda de forma atómica el `HarnessState` aceptado con el estado de entorno, las llamadas aplazadas pendientes y la concesión o barrera del worker. Consulta [Puntos de control en el host](state-and-resume.md#host-checkpointing).
