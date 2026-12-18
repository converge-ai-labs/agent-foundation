---
title: Cómo funcionan las conversaciones en Service
description: Descubre cómo los espacios de trabajo, las revisiones inmutables de los agentes, las sesiones, los hilos, las ejecuciones y los intentos de los workers se coordinan para ofrecer ejecución duradera en Service.
---

Sigue una conversación en **Service**: envía a un agente las notas de un proyecto, lee su respuesta y vuelve con una pregunta de seguimiento. Necesitas acceso a un despliegue de Service mediante **Console** o un SDK. Para ejecutar agentes desde Python o usar el entorno de trabajo interactivo, consulta [Elige tu ruta](../overview/choose-your-path.md).

## Elige un agente

Selecciona el **espacio de trabajo** de tu equipo y elige un agente que tengas permiso para ejecutar. El espacio de trabajo agrupa agentes, recursos y conversaciones. Un administrador asigna los roles de organización y de espacio de trabajo que determinan tu acceso.

La configuración del **agente** indica al modelo cómo trabajar y qué herramientas puede usar. Por ejemplo, para un agente que informa sobre el avance de un proyecto, las instrucciones podrían ser: «Resume las notas proporcionadas y enumera dos próximos pasos». Agrega los recursos que requiera la tarea:

| Componente      | Función en el trabajo del agente                                                                              |
| --------------- | ------------------------------------------------------------------------------------------------------------- |
| **Modelo**      | Interpreta las solicitudes y genera respuestas o llamadas a herramientas                                      |
| **Herramienta** | Busca una tarea, lee un archivo o realiza otra acción configurada                                             |
| **Conexión**    | Da acceso a herramientas externas mediante MCP o una cuenta de una aplicación                                 |
| **Entorno**     | Proporciona los archivos y permite ejecutar los comandos que usan las herramientas                            |
| **Memoria**     | Guarda las decisiones del proyecto para que el agente pueda consultarlas y actualizarlas entre conversaciones |

Con un modelo e instrucciones basta para resumir las notas que envíes. Para consultar el avance en un sistema de gestión de proyectos, configura [una herramienta o conexión](tools.md) que pueda leer sus datos.

## Inicia una conversación

1. En Console, abre **Sessions → New session** y elige el agente.
2. Envía: «Resume estas notas y enumera dos próximos pasos: borrador listo; revisión pendiente; publicación prevista para el viernes».
3. Lee la respuesta a medida que llega. La actividad de las herramientas configuradas aparece junto a la respuesta.
4. Continúa con «Concreta el primer paso».

Una aplicación puede seguir el mismo intercambio mediante un [SDK de Service](connect-application.md). Mientras el agente trabaja, puedes enviar indicaciones o detener la ejecución. Las indicaciones compatibles se incorporan a la siguiente solicitud al modelo; los demás mensajes quedan en cola.

## Responde una pregunta o aprueba una llamada a una herramienta

Cuando la ejecución se pause a la espera de tu intervención, completa cada tarjeta de pregunta o de aprobación. Elige **Approve once** o **Deny** para las llamadas a herramientas y selecciona **Submit responses** cuando hayas completado todos los elementos pendientes. Una vez aceptado el lote, el trabajo continúa. Las aplicaciones [recopilan y envían el mismo lote completo](agents-and-runs.md#waits-approvals-and-questions).

## Retoma la conversación más tarde

Vuelve a **Sessions**, elige **Continue thread** y haz otra pregunta. Service guarda el historial de la conversación y la ejecución continúa aunque te desconectes. Una aplicación envía los mensajes de seguimiento a la referencia del hilo que devuelve Service.

Elige dónde guardar cada tipo de información:

| Información          | Para qué sirve                                                             |
| -------------------- | -------------------------------------------------------------------------- |
| Historial del hilo   | Continuar este hilo                                                        |
| Memoria              | Guardar y recuperar información entre conversaciones                       |
| Archivos del entorno | Almacenar documentos y otros archivos de trabajo que usan las herramientas |

Vincula una [memoria](memory.md) al hilo o a la configuración predeterminada del agente para compartir decisiones entre conversaciones. Elige el [almacenamiento y el ciclo de vida del entorno](environments.md) para determinar cuánto tiempo estarán disponibles los archivos de trabajo.

## Cómo funciona la ejecución

La conversación se desarrolla en un **hilo**, que tiene su propio historial y su bandeja de entrada. Los hilos relacionados pertenecen a una **sesión**. Service procesa la entrada en una **ejecución** con el modelo y las herramientas del agente. Cada vez que se lleva a cabo la ejecución se registra un **intento**; la recuperación inicia otro intento.

```mermaid
flowchart TB
    Session["Sesión"] --> Main["Hilo de conversación"]
    Session --> Child["Hilo de tarea delegada"]
    Main --> Runs["Ejecuciones: procesan las entradas"]
    Runs --> Attempts["Intentos: ejecutan o recuperan el trabajo"]

    class Session,Main,Child store
    class Runs,Attempts a13n
```

Selecciona **Inspect execution** para abrir la vista Debug de Console. Allí puedes distinguir si una indicación se incorporó a una ejecución activa o si un lote de respuestas enviado dio lugar a una ejecución sucesora.

Los cambios en la configuración del agente generan **revisiones** inmutables que se muestran en **Versions**. Los mensajes nuevos usan la revisión predeterminada, salvo que indiquen otra. Las ejecuciones activas y las que se reanudan tras una aprobación conservan su revisión original.

Continúa con la [guía de uso de Console](use-platform.md) o la [guía de integración de aplicaciones](connect-application.md). Consulta [Agentes, hilos y ejecuciones](agents-and-runs.md) para seleccionar revisiones o examinar el comportamiento de una ejecución.
