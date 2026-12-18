---
title: Stream Protocol
sidebarTitle: Descripción general
description: Convierte las observaciones de ejecución de Harness en eventos AG-UI tipados para interfaces que muestran resultados en tiempo real.
---

**Stream Protocol** convierte las observaciones internas de ejecución de Harness en los eventos estandarizados y tipados del protocolo AG-UI. Conecta el bucle de ejecución del agente con la interfaz de usuario, que puede mostrar texto token a token, fragmentos de razonamiento, una cronología de llamadas a herramientas y resultados finales estructurados.

## Por dónde empezar

Para crear una interfaz de chat, un panel con datos en directo o un cliente de escritorio personalizado, sigue este recorrido:

1. [Inicio rápido de Stream Protocol](getting-started.md): conecta una ejecución de Harness a un `HarnessAguiObserver` y consume los eventos AG-UI resultantes.
2. [Referencia de eventos](events.md): consulta todos los tipos de eventos, desde fragmentos de texto y de razonamiento hasta llamadas a herramientas y cambios de estado.
3. [Reproducción y recuperación](replay.md): reproduce secuencias históricas de eventos desde puntos de control para poner al día a los navegadores que se reconectan.
4. [Referencia de la API](api-reference.md): consulta los modelos de eventos de Pydantic, las firmas de los serializadores y las restricciones de los esquemas.

| Objetivo                       | Qué vas a crear                     | Cómo comprobarlo                                                                         |
| :----------------------------- | :---------------------------------- | :--------------------------------------------------------------------------------------- |
| **Flujo básico**               | Flujo de un solo turno de un agente | Comprueba que llegan los eventos `RUN_STARTED`, `TEXT_MESSAGE_CONTENT` y `RUN_FINISHED`. |
| **Cronología de herramientas** | Flujo de llamadas a funciones       | Observa `TOOL_CALL_START`, los fragmentos de argumentos y `TOOL_CALL_END`.               |
| **Reproducción del estado**    | Reconexión del cliente              | Reanuda la recepción de eventos desde un número de secuencia determinado.                |

## Instalación

Stream Protocol se publica como `a13n-stream-protocol` junto con Harness:

```bash
uv add a13n-stream-protocol
```

Stream Protocol requiere exactamente la misma versión de `a13n-harness` para garantizar la compatibilidad de los esquemas binarios.

## Un observador por ejecución

Crea una instancia de observador para cada ejecución lógica. El observador se vincula al ciclo de vida de la ejecución, convierte los eventos de forma determinista y en orden monotónico, y finaliza cuando la ejecución emite su resultado terminal.

## Responsabilidades por capa

Stream Protocol separa la ejecución de la serialización:

| Capa                                 | Responsabilidad                                                                                     |
| :----------------------------------- | :-------------------------------------------------------------------------------------------------- |
| **Motor de Harness**                 | Ejecuta la lógica del agente, coordina los modelos y gestiona las llamadas a herramientas.          |
| **Observador de Stream Protocol**    | Intercepta las observaciones internas y las convierte en eventos AG-UI estándar.                    |
| **Capa de transporte del anfitrión** | Serializa los eventos mediante Server-Sent Events (SSE), WebSockets o gRPC.                         |
| **Cliente de la interfaz**           | Interpreta las tramas de eventos y muestra el texto, los bloques de razonamiento y las diferencias. |

## Próximos pasos

- Sigue la guía de [inicio rápido](getting-started.md) para implementar tu primer observador de flujos.
- Consulta los [esquemas de eventos](events.md) para crear componentes web que muestren el progreso de las herramientas.

## Actualizar a AG-UI 1.0

Si migras desde un borrador anterior del protocolo, revisa estos cambios de AG-UI 1.0:

- **Fragmentos de contenido uniformes:** el texto, los tokens de razonamiento interno y los argumentos de herramientas comparten una misma forma de representar los datos que llegan por partes.
- **Secuencias estrictamente monotónicas:** cada evento emitido lleva un contador `seq` creciente, lo que permite al cliente conciliar el flujo recibido.
- **Atribución auditable de ejecuciones:** las ejecuciones de subagentes incluyen referencias explícitas a la ejecución principal, lo que facilita visualizar los hilos anidados.

## Referencias

- [Especificación de la API](api-reference.md)
- [Ciclo de vida de la secuencia de eventos](events.md)
- [Protocolo de reconexión y reproducción](replay.md)
