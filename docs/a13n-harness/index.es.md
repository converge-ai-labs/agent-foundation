---
title: Harness
sidebarTitle: Descripción general
description: Harness es la base de ejecución de código abierto para integrar agentes de IA en Python con tipos verificados, herramientas componibles, CodeAct, subagentes y estado persistente.
---

**Harness** (`a13n-harness`) es el SDK de Python que permite integrar agentes en aplicaciones y constituye el núcleo de Agent Foundation. Tú defines las instrucciones, el modelo, las herramientas tipadas y las capacidades. Harness ejecuta el bucle de razonamiento y llamadas a herramientas dentro de tu proceso Python y devuelve una salida validada junto con un `HarnessState` serializable para el siguiente turno.

Sigue el [inicio rápido](getting-started.md) para ejecutar un agente sin conexión, continuar un hilo de varios turnos, recibir eventos en directo y conectar un proveedor de modelos.

## Bucle de ejecución

Sigue estas cuatro guías para preparar tu primera integración para producción:

| Paso                                                        | Qué vas a crear                                                                                           | Resultado                                                                                              |
| ----------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| 1. [Inicio rápido](getting-started.md)                      | Un `ExecutableAgent` con un modelo determinista sin conexión                                              | Ejecutas dos turnos en el mismo hilo y recibes eventos de texto en directo.                            |
| 2. [Herramientas y dependencias](tools-and-dependencies.md) | Una herramienta implementada como función tipada de Python con acceso al `AgentContext` de cada ejecución | El agente invoca `double(4)` y usa los metadatos de la solicitud que recibe por inyección.             |
| 3. [Estado y reanudación](state-and-resume.md)              | Persistencia de puntos de control en JSON entre reinicios del proceso                                     | Cargas `HarnessState` desde el disco y continúas con el mismo identificador de hilo.                   |
| 4. [Pruebas](testing.md)                                    | Pruebas unitarias deterministas con `FunctionModel` y `TestModel`                                         | Verificas las llamadas a herramientas, las salidas estructuradas y las políticas sin acceder a la red. |

```mermaid
flowchart TB
    Spec["Definir AgentSpec y capacidades"] --> Build["Construir un ExecutableAgent reutilizable"]
    Build --> Run["Llamar a run() o stream() con RunBindings"]
    State["HarnessState anterior"] --> Run
    Run --> Result["Consultar el estado y la salida tipada"]
    Result --> Save["Guardar el HarnessState devuelto"]
    Save --> State

    class Spec,Build,Run a13n
    class State,Save store
    class Result success
```

Construye `ExecutableAgent` una vez con `HarnessBuilder`. Llama a `await executable.run(...)` para obtener el resultado final o a `async with executable.stream(...)` para recibir eventos en tiempo real. Pasa `previous_state` para continuar la conversación. Consulta [Agentes y ejecuciones](agents-and-runs.md) para ver el ciclo de vida completo.

## Arquitectura con tres ciclos de vida

Harness separa la definición del agente, los recursos y permisos de cada ejecución y el estado portable de la conversación. Tu aplicación conserva el control sobre el acceso de varios inquilinos, las credenciales y el almacenamiento:

| Ciclo de vida                       | Objetos principales                              | Qué incluye                                                                                                                                     |
| ----------------------------------- | ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| **Construcción (reutilizable)**     | `AgentSpec`, `AgentDefinition`, `HarnessBuilder` | Instrucciones, tipo de salida o JSON Schema, funciones de Python como herramientas, capacidades estáticas, definiciones de subagentes y plugins |
| **Ejecución (nuevo en cada turno)** | `RunBindings` y argumentos de invocación         | Identidad del solicitante, resolución activa del modelo, montajes de entornos autorizados, conexiones MCP y políticas de aprobación de llamadas |
| **Continuación (JSON portable)**    | `HarnessState`                                   | `thread_id` estable, historial de mensajes, estado de capacidades con versión y estado portable de los entornos                                 |

Tu aplicación administra las credenciales, la política de acceso y la persistencia en la base de datos. En cada turno, carga el `HarnessState` guardado y combínalo con un `RunBindings` que tenga los permisos vigentes.

## Añadir herramientas, contexto y capacidades

Amplía tu agente con las capacidades que necesites:

| Objetivo                                                                      | Guía                                                                                                               |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| Conectar OpenAI, Anthropic, Gemini, Bedrock, Vertex o gateways personalizados | [Modelos](models.md) y [Autenticación y clientes HTTP](model-authentication.md)                                    |
| Registrar funciones de Python e inyectar servicios de la aplicación           | [Herramientas y dependencias](tools-and-dependencies.md)                                                           |
| Pausar para hacer preguntas o pedir aprobación para herramientas sensibles    | [Intervención humana](human-in-the-loop.md) y [Herramientas gestionadas](managed-tools.md#select-tool-permissions) |
| Ejecutar herramientas en la interfaz del cliente o en un worker externo       | [Herramientas del cliente](client-tools.md)                                                                        |
| Validar salidas con Pydantic o pasar entradas multimodales                    | [Entradas y salidas](inputs-and-outputs.md) y [Comprensión multimodal](multimedia-understanding.md)                |
| Dar al agente herramientas de archivos, shell y escritorio en un sandbox      | [Entornos](environments.md)                                                                                        |
| Conectar servidores MCP y aplicaciones MCP Apps interactivas                  | [MCP](mcp.md)                                                                                                      |
| Cargar flujos de trabajo de `SKILL.md` bajo demanda                           | [Habilidades](skills.md)                                                                                           |
| Ampliar a cientos de herramientas con descubrimiento nativo o agrupado        | [ToolSearch](tool-search.md)                                                                                       |
| Delegar en subagentes u orquestar herramientas con CodeAct en Python          | [Delegación y CodeAct](delegation-and-codeact.md)                                                                  |
| Mantener sesiones de voz bidireccionales en tiempo real                       | [Live](live.md)                                                                                                    |
| Combinar capacidades integradas o personalizadas                              | [Capacidades](capabilities.md)                                                                                     |

## Gestionar conversaciones largas y operar en producción

| Objetivo                                                                                    | Guía                                                                                |
| ------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Guardar, restaurar o ramificar el estado, o recuperar llamadas a herramientas interrumpidas | [Estado y reanudación](state-and-resume.md)                                         |
| Compactar historiales largos, filtrar el contexto y gestionar notas y tareas de trabajo     | [Contexto](context.md)                                                              |
| Compartir memoria mediante archivos o registros entre hilos                                 | [Memoria](memory.md)                                                                |
| Diseñar una aplicación anfitriona multiinquilino con Harness                                | [Alojamiento](hosting.md) y [Plugins](plugins.md)                                   |
| Aplicar presupuestos de tokens y solicitudes, y calcular costos                             | [Uso y límites](usage-and-limits.md)                                                |
| Exportar trazas de OpenTelemetry o emitir eventos AG-UI a un navegador                      | [Observación](observation.md) y [Stream Protocol](../a13n-stream-protocol/index.md) |

Para trabajar desde la terminal o el navegador en un espacio interactivo basado en Harness y listo para usar, consulta [Harness UI](../a13n-harness-ui/index.md). Para desplegar una plataforma multiinquilino autohospedada con Console, RBAC y workers en segundo plano, consulta [Service](../a13n-service/index.md).

## Proyectos de ejemplo ejecutables

Explora aplicaciones de referencia completas, con todos sus archivos, en el directorio [`examples/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples) del repositorio:

| Ejemplo                                                                                                                 | Qué muestra                                                                                                  |
| ----------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| [Aplicación de agente](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/agent-app)               | Turnos sin conexión con salida en directo, persistencia de puntos de control y recuperación tras un reinicio |
| [Proveedores de entornos](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/environment-provider) | Ciclos de vida de ejecución con Direct Local, Local Envd y Docker                                            |
| [Plugins](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/plugins)                              | Capacidades personalizadas, plugins de middleware de Harness y extensiones de entornos                       |
| [Proveedor instalable](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/provider-plugin)         | Empaquetado y descubrimiento de un proveedor de entornos mediante puntos de entrada de Python                |
| [MCP App](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/mcp-apps)                             | Interfaz interactiva de una herramienta en el navegador con un servidor MCP por stdio                        |

## Versiones y especificaciones

Estas guías siguen la rama `main`. En el inicio rápido instalas el paquete de Harness publicado en PyPI. Cada ejemplo ejecutable de `examples/` usa su propio archivo de bloqueo. `a13n-harness` y `a13n-stream-protocol` siempre se publican juntos con la misma versión exacta. Consulta los contratos detallados de arquitectura en [`spec/a13n-harness/`](https://github.com/converge-ai-labs/agent-foundation/tree/main/spec/a13n-harness).
