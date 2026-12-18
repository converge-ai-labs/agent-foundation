---
title: Estado y reanudación
description: Guarda puntos de control de la conversación, serializa HarnessState en JSON, bifurca hilos y reanuda ejecuciones de agentes tras aprobaciones humanas.
---

`HarnessState` es un punto de control portable de Pydantic. Contiene el `thread_id` del hilo, el historial de mensajes y el estado de cada capacidad, como notas de trabajo, valores de `store` de CodeAct y linajes de subagentes. Las credenciales, los sockets activos y las políticas del host quedan en `RunBindings`.

## Continuar, serializar y bifurcar un hilo

```python title="continue_thread.py"
import os
from a13n_harness import AgentSpec, HarnessBuilder, HarnessState

executable = HarnessBuilder().build(
    AgentSpec(model=os.environ["HARNESS_MODEL"]),
    output_type=str,
)

# Turn 1 -> serialize to JSON for PostgreSQL / SQLite / disk
first = await executable.run("Remember code 8492.")
saved_json = first.state.model_dump_json()

# Turn 2 -> restore and continue the same thread_id in a new run_id
restored = HarnessState.model_validate_json(saved_json)
second = await executable.run("What code did I give you?", previous_state=restored)

# Or fork into an independent branch with a fresh thread_id
branch = restored.fork()
forked_result = await executable.run("Try an alternate approach.", previous_state=branch)
```

Durante la transmisión (`async with executable.stream(...) as stream:`), llama a `await stream.export_state()` para obtener un punto de control intermedio seguro o lee `HarnessRunResultEvent.result.state` cuando termine la limpieza de la ejecución.

## Suspensión estructurada

Si una herramienta solicita aprobación (`ask`) o una entrada humana o externa (`ask_user_question` o herramientas de cliente), la ejecución se cierra de forma ordenada con `result.status == "suspended"`, `result.state` y `result.deferred` (`deferred.approvals` y `deferred.calls`).

### Recuperar una reanudación aplazada que se interrumpió

Guarda `result.state` y `result.deferred` juntos. Una vez reunidas las respuestas o aprobaciones, reanuda en otra ejecución con `DeferredToolResume`. Si una reanudación en streaming se interrumpe antes de confirmar el primer paso del modelo, asocia el punto de control exportado con `stream.pending_deferred_input`:

```python
from a13n_harness import DeferredToolResume

answers = first.deferred.build_results(
    approvals={approval_call_id: True},
    calls={question_call_id: {"answers": {"Which scope?": "Focused"}}},
)
resumed = await executable.run(
    previous_state=first.state,
    deferred_resume=DeferredToolResume(first.deferred, answers),
)
```

## Reanudar llamadas a herramientas sin respuesta

Si el proceso falla a mitad de un lote de herramientas y reanudas desde un punto de control interrumpido, Harness concilia las llamadas sin respuesta según su declaración explícita `recovery_retryable()` y tu política de reanudación. Solo repite las llamadas declaradas seguras, con permisos nuevos, y marca las no idempotentes como interrumpidas para que el modelo inspeccione primero el estado externo.

## Puntos de control en el host

En hosts de producción con varios workers:

1. Protege las escrituras de puntos de control con una concesión o barrera por hilo para que un worker desactualizado no sobrescriba el avance posterior.
2. Guarda de forma atómica `result.state` junto con el estado de entorno, `MemoryCursors` y cualquier envoltorio `deferred` pendiente antes de confirmar la finalización al cliente.
3. Si falla (`result.status == "failed"`), inspecciona `result.failure` y decide si conservas `result.state` o vuelves al punto de control del turno anterior.
