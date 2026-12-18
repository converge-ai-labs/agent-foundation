---
title: Agentes y conversaciones
description: Descubre cómo se relacionan los agentes, hilos, ejecuciones, aprobaciones humanas y el estado persistente en Service, Harness y Harness UI.
---

Service, Harness UI y las aplicaciones que integran Harness comparten los mismos conceptos de ejecución. Como los tres utilizan Harness, lo que aprendas sobre cómo un agente procesa una conversación se aplica a los demás productos.

| Concepto      | Función en el ciclo de vida                                                                                                      |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| **Agente**    | Combina un modelo, instrucciones, herramientas y capacidades para definir cómo se realiza el trabajo.                            |
| **Hilo**      | Conserva el historial de mensajes ordenado y el estado portable de las funciones de una conversación.                            |
| **Ejecución** | Procesa una nueva entrada o se reanuda después de una decisión humana y hace avanzar el hilo.                                    |
| **Entorno**   | Proporciona el sistema de archivos, la shell, los procesos o el escritorio donde operan las herramientas de archivos y comandos. |
| **Memoria**   | Conserva conocimientos, preferencias y notas que se comparten entre hilos y sesiones.                                            |

## Elegir un agente

Toda conversación empieza al elegir o crear una definición de agente:

- **Service:** Elige un agente del espacio de trabajo en Console o pasa su `agent_id` a la API. Cada cambio de configuración guarda una revisión inmutable, de modo que las ejecuciones activas siguen siendo reproducibles. Consulta [Cómo funcionan las conversaciones en Service](../a13n-service/core-concepts.md#choose-an-agent).
- **Harness UI:** Selecciona un agente de la [configuración de tu instancia](../a13n-harness-ui/configuration.md) con `/agent` en la terminal o con el selector de agentes en WebUI.
- **Harness (SDK de Python):** Crea un `AgentSpec` o un `AgentDefinition` y construye un `ExecutableAgent` reutilizable con `HarnessBuilder` en tu proceso Python. Consulta [Agentes y ejecuciones](../a13n-harness/agents-and-runs.md).

## Iniciar una conversación

Al enviar un mensaje, la aplicación anfitriona inicia una ejecución en un hilo nuevo o existente:

- **Service:** Envía la entrada desde [Console](../a13n-service/core-concepts.md#start-a-conversation) o mediante el [SDK y la API HTTP de Service](../a13n-service/connect-application.md). Puedes recibir eventos en tiempo real o consultar periódicamente el estado de la ejecución.
- **Harness UI:** Trabaja desde la [TUI](../a13n-harness-ui/everyday-use.md) o [WebUI](../a13n-harness-ui/webui.md). Las dos interfaces comparten el mismo almacén local de conversaciones. Puedes empezar en la terminal e inspeccionar los archivos o los cambios desde el navegador.
- **Harness (SDK de Python):** Llama a `await executable.run(...)` para obtener el resultado final o usa `async with executable.stream(...)` para consumir eventos en directo mientras el modelo genera texto e invoca herramientas.

## Responder una pregunta o aprobar el uso de una herramienta

Los agentes pueden pausar la ejecución para pedir una aclaración, solicitar aprobación antes de ejecutar una herramienta sensible o esperar el resultado de una herramienta externa del cliente:

- **Service:** Console muestra tarjetas interactivas con [preguntas y aprobaciones pendientes](../a13n-service/core-concepts.md#answer-a-question-or-approve-a-tool-call). Los clientes de API leen las solicitudes `pending` de la ejecución y envían el conjunto completo de respuestas a `/resume`.
- **Harness UI:** Las tarjetas de decisión aparecen en el cuadro de redacción de la TUI o en el hilo de WebUI. Puedes aprobar solo esa vez, denegar con una explicación o editar los argumentos de la herramienta antes de continuar.
- **Harness (SDK de Python):** Configura el [gestor de interacciones](../a13n-harness/human-in-the-loop.md) y la [política de aprobación de herramientas gestionadas](../a13n-harness/managed-tools.md), o guarda el `HarnessState` suspendido y reanuda la ejecución más tarde con `DeferredToolResume`.

## Continuar más tarde

El estado de la conversación se mantiene separado de los recursos de cómputo activos, por lo que puedes reanudar los hilos después de un reinicio:

- **Service:** Guarda el [historial del hilo](../a13n-service/core-concepts.md#continue-later) en PostgreSQL y los puntos de control de ejecución en el almacenamiento de objetos. También vincula los hilos a [Memory Spaces](../a13n-service/memory.md) compartidos.
- **Harness UI:** Guarda las conversaciones y los puntos de control automáticamente en su base de datos SQLite local. Usa `/resume` en la TUI o elige un hilo guardado en WebUI.
- **Harness (SDK de Python):** Cada ejecución devuelve un `HarnessState` serializable. Pásalo en memoria como `previous_state` a la siguiente ejecución o serialízalo como JSON en tu base de datos para [reanudar tras un reinicio del proceso](../a13n-harness/state-and-resume.md).

## Consultar los detalles de ejecución

Para depurar llamadas a herramientas, revisar el consumo de tokens o entender cómo se recupera el trabajo tras un fallo:

- **Service:** Agrupa los hilos relacionados en una **sesión**, incluidas las delegaciones a subagentes, y registra cada **ejecución** y cada **intento** de procesarla por parte de un worker. Abre la vista de depuración de Console o consulta [Cómo funcionan las conversaciones en Service](../a13n-service/core-concepts.md#understand-execution-when-you-need-it).
- **Harness UI:** Usa `Ctrl+O` en la TUI para expandir los argumentos completos de las herramientas y los cambios. Ejecuta `/usage` y `/subagents` para inspeccionar los costos y el trabajo delegado, o consulta las trazas estructuradas.
- **Harness (SDK de Python):** Integra [OpenTelemetry y los enlaces de observación](../a13n-harness/observation.md) o convierte los flujos en eventos AG-UI listos para la interfaz web mediante [Stream Protocol](../a13n-stream-protocol/index.md).

Para conocer las máquinas de estados internas, la organización del almacenamiento, el control de las escrituras mediante concesiones y la recuperación de fallos por capas, consulta el [análisis de la arquitectura de la plataforma](architecture.md).
