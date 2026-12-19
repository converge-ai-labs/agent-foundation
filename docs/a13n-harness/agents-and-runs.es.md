---
title: Agentes y ejecuciones
description: Construye instancias ExecutableAgent reutilizables en Python, ejecuta o transmite turnos con RunBindings nuevos, interviene en ejecuciones activas y configura límites y recuperación.
---

Construye un `ExecutableAgent` reutilizable a partir de un `AgentSpec`. Llama a `run()` para recibir el resultado final o a `stream()` para recibir eventos en directo. Cada llamada comienza una ejecución nueva; pasa `previous_state=first.state` para continuar en el mismo hilo.

## Construir y ejecutar un agente

Guarda este ejemplo sin conexión como `runs.py` y ejecuta `uv run python runs.py`:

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

### Entradas de construcción

| Entrada                                                 | Dónde configurarla                          |
| ------------------------------------------------------- | ------------------------------------------- |
| Prompt, ID de modelo, ajustes y presupuestos            | `AgentSpec`                                 |
| Contrato de salida tipada                               | `output_type` (o `AgentSpec.output_schema`) |
| Instancia concreta del modelo                           | `model` (con `AgentSpec.model=None`)        |
| Herramientas y comportamiento de las funciones          | `capabilities`                              |
| Middleware y subagentes                                 | `plugins`, `subagents`                      |
| Política de reintentos tras una interrupción del modelo | `model_recovery`                            |

## Ejecutar hasta obtener un resultado

Llama a `result.output_or_raise()` para el caso habitual de éxito o decide según `result.status`:

| Estado      | Siguiente paso                                                                 | Campos clave                          |
| ----------- | ------------------------------------------------------------------------------ | ------------------------------------- |
| `completed` | Usa `output` y guarda `state` si vas a continuar                               | `output`, `state`, `usage`            |
| `suspended` | Recopila los resultados o las aprobaciones de herramientas aplazadas y reanuda | `state`, `deferred`, `suspend_reason` |
| `failed`    | Examina `failure` y decide si conservas `state`                                | `failure`, `state` opcional           |
| `cancelled` | Gestiona la cancelación y revisa cualquier `state` parcial                     | `state` opcional                      |

Usa `all_messages()` para obtener todo el historial y `new_messages()` para los mensajes añadidos por la ejecución. Consulta [Estado y reanudación](state-and-resume.md) para guardar puntos de control y [Herramientas de cliente](client-tools.md) para herramientas aplazadas.

## Recibir un flujo de eventos

`executable.stream(...)` emite dos tipos de elementos, cada uno con `thread_id`, `run_id` y un `sequence` que aumenta de forma monótona:

- `HarnessEvent`: eventos nativos del agente y eventos de extensiones de Harness.
- `HarnessRunResultEvent`: resultado terminal que se emite después de cerrar los recursos de ejecución.

Consume todo el flujo dentro de `async with`. Usa [Stream Protocol](../a13n-stream-protocol/index.md) para proyectar esos eventos a AG-UI.

### Operaciones sobre el flujo activo

| Operación                                  | Finalidad                                                       |
| ------------------------------------------ | --------------------------------------------------------------- |
| `stream.context` / `stream.usage`          | Consultar el `AgentContext` activo o el uso actual              |
| `await stream.export_state()`              | Exportar el punto de control portable seguro más reciente       |
| `await stream.steer(input, input_id=None)` | Poner en cola una instrucción mientras la ejecución está activa |
| `stream.cancel()`                          | Solicitar la cancelación                                        |
| `stream.result`                            | Leer el resultado final tras recibir el evento terminal         |

## Vinculaciones nuevas por ejecución

Crea un `RunBindings` nuevo por cada ejecución raíz, reanudada o hija. Proporciona allí los componentes de la solicitud, la identidad, los permisos sobre entornos y los metadatos:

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

Mantén las vinculaciones activas fuera del `HarnessState` guardado. Si necesitas abrir el entorno antes de construir la entrada, pasa `input_factory=make_input`.

## Configurar la definición

### Cargar y adaptar configuraciones predefinidas

Carga una configuración predefinida en YAML y crea una variante inmutable con `with_updates()`:

```python
preset = AgentSpec.from_file("research-agent.yaml")
local = preset.with_updates(
    model_settings={"temperature": 0.1, "max_tokens": 8_000},
    toolset_instructions=False,
)
```

- `system_prompt` fija bloques de prompt estáticos, que se actualizan automáticamente en ejecuciones posteriores sobre el historial guardado.
- `instructions` proporciona instrucciones por solicitud. Establece `toolset_instructions=False` para omitir las indicaciones automáticas de los conjuntos de herramientas.

### Límites de uso y reintentos

```python
from pydantic_ai.usage import UsageLimits

spec = AgentSpec(
    usage_limits=UsageLimits(request_limit=100, total_tokens_limit=200_000),
    retries={"tools": 2, "output": 1},
)
```

- Harness permite `1,000` solicitudes al modelo por ejecución de forma predeterminada. Pasa `UsageLimits(request_limit=None)` para quitar ese tope. Pasar `usage_limits=` a `run()` sustituye todo el presupuesto de la definición.
- `AgentSpec.retries` usa por defecto `5` para fallos de herramientas y `3` para fallos de validación de salida.
- Para flujos del modelo interrumpidos, configura `model_recovery=ModelRecoveryPolicy(...)` en `HarnessBuilder().build(...)`.

### Retención tras un arranque en frío

Después de una hora de inactividad desde la última respuesta del modelo, Harness recorta automáticamente las cadenas muy largas de resultados antiguos de herramientas ya consumidos. No recorta el contenido de archivos `SKILL.md` leídos. Personaliza o desactiva el ajuste en `AgentSpec`:

```python
from a13n_harness.filters import ColdStartFilterConfiguration

spec = AgentSpec(cold_start_filter=ColdStartFilterConfiguration(idle_seconds=3_600))
disabled = spec.with_updates(cold_start_filter=None)
```

## Guías relacionadas

- [Modelos](models.md): selección, alias, características y afinidad de solicitudes.
- [Uso y límites](usage-and-limits.md): contabilización de tokens y seguimiento de costos.
- [Observación](observation.md): ID de correlación y trazas con OpenTelemetry.
- [Integración en un host](hosting.md): composición para producción y limpieza.
