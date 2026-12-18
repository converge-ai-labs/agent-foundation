---
title: 'Cómo funciona Harness: motor de ejecución, estado y recuperación'
sidebarTitle: Arquitectura en detalle
description: Conoce cómo Harness prepara flujos bajo demanda, coordina los intentos del modelo y los cambios inmediatos de rumbo, conserva prefijos en la caché de prompts y serializa HarnessState.
---

Esta página explica qué ocurre dentro de `a13n-harness` al construir un `ExecutableAgent` y llamar a `run()`, `stream()`, `live()` o `compact()`. Para usar la API, empieza por [Agentes y ejecuciones](agents-and-runs.md) y [Estado y reanudación](state-and-resume.md).

## Compilación inicial y preparación de la ejecución en nueve pasos

`HarnessBuilder.build()` compila un `AgentDefinition` inmutable una sola vez: resuelve las fábricas de los plugins habilitados, valida los tipos declarativos `Capability` personalizados, fija un `PricingCatalog` salvo que una capacidad de costos de la definición lo sustituya, y llama una vez a `Agent.from_spec()` de Pydantic AI. Las ejecuciones concurrentes comparten los esquemas estáticos sin tener que reconstruirlos.

Al entrar en `executable.stream(...)` o `run(...)`, Harness realiza nueve pasos deterministas de preparación antes de que el modelo o las herramientas accedan a la red:

1. **Validar las entradas del entorno:** normaliza `environment`, `environments` y `default_environment` (o `RunBindings.environment`) sin abrir conexiones.
2. **Asignar identificadores:** genera un `run_id` público de Harness y conserva `previous_state.thread_id`, o crea un identificador `thread-...` si hace falta.
3. **Registrar los montajes sin activarlos:** asigna identificadores de montaje opacos a los objetos `EnvironmentSource` y registra a qué hilo y ejecución pertenecen.
4. **Publicar la instantánea inicial de los montajes:** expone las rutas de montaje de forma atómica y deja cerrados los sandboxes hasta que una herramienta o `input_factory` los necesite (**activación bajo demanda**).
5. **Llamar a `input_factory`:** si se proporciona, ejecuta `RunInputFactory(RunPreparationContext)` una vez como máximo.
6. **Normalizar la entrada semántica:** reconstruye el contenido de texto y multimedia en orden y aplica cualquier `compaction_result` o `DeferredToolResume` pendiente.
7. **Construir `AgentContext`:** fija `thread_id`, `AgentContextState`, la interfaz vinculada de `Environment`, `RunConfiguration`, `RequestContext` y la `SubagentCollection` ya construida.
8. **Vincular los plugins a la ejecución:** fija `BoundPluginContext` y resuelve una sola vez los reemplazos de `ContextualMCP` para la ejecución lógica. Los reintentos internos reutilizan esas instancias MCP resueltas.
9. **Componer la cadena de middleware:** prepara los puntos de extensión externos `AbstractHarnessPlugin.wrap_run()`. La ejecución efectiva comienza cuando el consumidor pide el primer elemento del flujo.

## Ejecución lógica y bucle interno de `ModelAttempt`

Cada ejecución lógica de Harness tiene un solo `run_id` público, un `AgentContext`, un ámbito de entorno, una invocación de plugins y un registro `RunUsage`. Puede hacer **varios intentos `ModelAttempt` consecutivos** para recuperarse de un corte transitorio del flujo, compactar un contexto desbordado o aplicar un cambio inmediato de rumbo:

```mermaid
sequenceDiagram
    participant Caller as Solicitante
    participant Harness as Coordinador de Harness
    participant Plugins as Middleware de plugins
    participant PAI as Intento de Pydantic AI
    participant Model as Proveedor del modelo

    Caller->>Harness: async with executable.stream(...)
    Harness->>Harness: Preparación en nueve pasos (el modelo aún no accede a la red)
    Caller->>Harness: __anext__()
    Harness->>Plugins: wrap_run(exchange, call_next)
    loop Presupuesto de intentos ModelAttempt consecutivos
        Harness->>PAI: run_stream_events(attempt_id, conversation_id=thread_id)
        PAI->>Model: Solicitud en streaming y bucle de herramientas
        alt Salida validada o lote diferido nativo
            PAI-->>Harness: Estado final candidato
        else Corte transitorio del flujo o cambio inmediato de rumbo
            PAI-->>Harness: Mensajes parciales y resultados de herramientas completadas
            Harness->>Harness: Actualizar historial, esperar si hubo un error y conservar AgentContext y MCP
        end
    end
    Harness->>Plugins: Propagar el resultado final candidato al salir del middleware
    Harness->>Harness: Exportar HarnessState final y cerrar los montajes abiertos
    Harness-->>Caller: HarnessRunResultEvent (solo después de liberar recursos)
```

Cada `ModelAttempt` pasa a Pydantic AI un identificador de intento único, pero conserva `conversation_id=thread_id` para correlacionar la telemetría y mantener la afinidad de la caché de prompts en el gateway. Los anfitriones como Service asignan cada ejecución lógica de Harness a **un solo intento duradero del worker**. Los reintentos internos de `ModelAttempt` siguen dentro del mismo intento del anfitrión y reutilizan los resultados de las herramientas que ya terminaron.

## Cambios inmediatos de rumbo y herramientas gestionadas por el anfitrión

`steer(..., immediate=False)` pone las indicaciones del usuario en cola hasta el siguiente turno del modelo. Para redirigir de inmediato con `immediate=True`, se requiere `RunBindings.tool_execution` (`ToolExecutionRuntime`). En un margen de cinco segundos para que la ejecución esté lista, Harness decide de forma atómica cómo actuar según la fase activa:

| Fase activa al llamar a `steer(immediate=True)`         | Cómo se transfiere el control                                                                                                                                                                                                                                                                    |
| ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **El modelo principal está generando**                  | Cancela y agota la salida del `ModelAttempt` activo, incorpora al historial la respuesta parcial aprovechable del asistente e inicia otro `ModelAttempt` con la indicación nueva.                                                                                                                |
| **Revisión, validación o ejecución de una herramienta** | Mantiene activo el intento nativo, libera las esperas en primer plano de las llamadas compatibles (shell `exec-*` y CodeAct de nivel superior) y guarda los recibos de las ejecuciones retenidas. El modelo recibe la nueva indicación enseguida y los procesos en segundo plano siguen activos. |

El cambio inmediato de rumbo conserva intacto el presupuesto de fallos de `ModelRecoveryPolicy`. `export_state()` incluye las indicaciones aún no incorporadas en el espacio de nombres de la capacidad `steering`, para conservarlas durante los reinicios ordenados.

## Estabilidad del prefijo en caché y proyección del contexto

Los proveedores de LLM almacenan en caché los prefijos KV entre turnos de una conversación. Cambiar mensajes históricos o colocar marcas de tiempo variables al principio del prompt de sistema reduce la tasa de aciertos de caché. Harness mantiene estable el prefijo con tres mecanismos:

1. **Proyección de `ModelContextBlock` solo por anexado:** las capacidades que implementan `AbstractModelContextCapability` emiten bloques con claves, como `REQUEST_EPILOGUE`. `request.history.matches_latest(block)` suele permitir omitir guías o resúmenes del espacio de trabajo si no cambiaron.
2. **Filtros de salida sin mutaciones del historial:** el **filtro de arranque en frío** recorta resultados de herramientas grandes y antiguos tras un periodo de inactividad, salvo los `SKILL.md` ya leídos. El **filtro de preparación de imágenes** aplica los límites de bytes y cantidad de `image_input`. Ambos transforman solo la solicitud saliente y dejan intacto `message_history`.
3. **Volcado a disco y transporte por referencia a objetos:** `ToolOutputPolicy(overflow="spill")` escribe los resultados demasiado grandes en `.a13n/tmp/tool-results/` en montajes con permiso de escritura y guarda una vista previa acotada en el historial. Del mismo modo, `object_ref_tools` mantiene referencias compactas a `ObjectStore` en el historial y las tarjetas de aprobación. Los bytes en base64 solo se cargan dentro del ámbito de ejecución de la herramienta, después de verificar los permisos.

## `HarnessState` sin decodificación adicional y conciliación tras un fallo

`HarnessState` (`schema_version="1"`) es un objeto inmutable de Pydantic sin credenciales que contiene cinco campos:

| Campo                 | Contenido y optimización interna                                                                                                                                                                             |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `thread_id`           | Identidad inmutable de la conversación (`thread-<32-hex>` o `<prefix>_<id>` del anfitrión). Solo `state.fork()` crea un identificador de hilo nuevo y borra `environment_states`.                            |
| `message_history`     | Tupla independiente de `ModelMessage`. `state.to_json_bytes()` reutiliza directamente los bytes UTF-8 validados del historial sin volver a decodificarlos o codificarlos.                                    |
| `agent_context_state` | Mapa JSON con versiones, indexado por `capability_id` (`a13n.usage`, estado de trabajo, `store` de CodeAct y subagentes en línea). Las claves de plugins no reconocidas se conservan intactas al actualizar. |
| `environment_states`  | Mapa de nombres de montaje a valores `EnvironmentState` sin credenciales, capturados bajo el bloqueo de operaciones del montaje antes de liberar recursos.                                                   |
| `refs`                | Tupla de referencias `StoredRef` a un `StateStore` opcional del anfitrión, que permite guardar por separado puntos de control grandes de subagentes en línea o datos binarios.                               |

Al reanudar desde un punto de control interrumpido en mitad de un lote (`tool_recovery="declared"`), Harness inspecciona las entradas `ToolCallPart` de `message_history` que quedaron sin respuesta:

- Las llamadas marcadas de forma explícita con `recovery_retryable()` se repiten automáticamente con los permisos y las reglas de aprobación **vigentes** de `RunBindings`. Las aprobaciones de una sola ejecución se aplican únicamente a la ejecución que las concedió.
- Las llamadas con efectos secundarios y las de herramientas desconocidas generan registros `ToolReturnPart` que las marcan como interrumpidas. El modelo recibe el aviso de que el proceso anterior terminó en mitad de la llamada y de que debe inspeccionar el estado externo antes de volver a llamar a la herramienta.
