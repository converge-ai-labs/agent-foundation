---
title: Ejecuta y depura un agente en Console
description: Prueba los agentes de tu espacio de trabajo en Console, crea ramas en tus conversaciones, revisa las aprobaciones de herramientas pendientes y consulta trazas y costos de tokens.
---

Usa esta guía si tu equipo ya tiene un despliegue de Service. Necesitas la URL de Console, una cuenta y permiso para ejecutar un agente. Enviarás una solicitud, continuarás en el mismo hilo y verás dónde examinar la ejecución o crear una rama. Para desplegar Service por tu cuenta, empieza por el [inicio rápido](get-started.md). Console es la aplicación de Service; Harness UI es un entorno de trabajo independiente.

## Inicia sesión

1. Abre la URL de Console que te dio tu administrador.
2. Inicia sesión o acepta una invitación y crea tu cuenta.
3. Selecciona el espacio de trabajo de tu equipo.

El rol **runner** permite ejecutar agentes y el rol **builder** también permite crear recursos. Los permisos de organización y de espacio de trabajo se aplican al espacio seleccionado. Solicita a un administrador el acceso que necesites. Consulta [Roles](identity.md#roles).

Si el espacio de trabajo o el agente no aparecen, indica al administrador el correo electrónico con el que inicias sesión, el nombre del espacio y el agente que quieres ejecutar. Pídele que compruebe tus permisos en ese espacio de trabajo.

Para cambiar el idioma de la interfaz, abre el menú de usuario y selecciona **Language → Display language**. **System** usa el idioma del navegador si es compatible y, si no, usa el inglés. La selección se guarda en este navegador.

## Prueba un agente

1. Abre **Sessions → New session** y luego **Choose an agent**.
2. Envía una solicitud que encaje con su función. Si es un agente de propósito general, prueba con: `Turn these notes into two next steps: draft ready; review pending; release planned for Friday.`
3. Lee la respuesta a medida que llega. Junto a ella pueden aparecer las llamadas a herramientas y el razonamiento.
4. Continúa con `Make the first step more specific.` El historial se conserva en el mismo hilo.

Mientras trabaja el agente, puedes enviar indicaciones para la ejecución en curso o abrir **Run options**, junto al botón de adjuntar, para preparar la siguiente ejecución. Cuando termine la actual, envía un mensaje de seguimiento para aplicar esas opciones.

Para volver más adelante, abre **Sessions** y selecciona **Continue thread**. Si la sesión tiene varios hilos principales, elige uno. Si buscas por ID de hilo, se abrirá exactamente ese hilo. Usa Chat para continuar la conversación y Debug para examinar la ejecución.

### Habla con un agente

En **Sessions**, elige un agente cuyo modelo principal funcione en tiempo real o selecciona uno de esos modelos en las opciones de ejecución. Selecciona **Start voice chat** y concede acceso al micrófono. Durante la llamada puedes hablar, escribir, adjuntar imágenes si el modelo lo admite o responder a solicitudes de aprobación de herramientas. Selecciona **End call** para guardar la conversación y volver al hilo. Para seguir por texto después de terminar la llamada, selecciona un modelo que no sea de tiempo real. Para integrar esta función en una aplicación, consulta la [API Realtime (alfa)](realtime.md).

## Crea una rama de la conversación

Crea una rama para explorar otra dirección y conservar la conversación original:

1. Selecciona **Create branch from here** debajo de una respuesta o **Create branch** junto a una ejecución en Debug.
2. Escribe el primer mensaje de la rama nueva, por ejemplo: `Explore a plan that postpones the release by one week.`
3. Comprueba qué entorno está seleccionado y elige **Create branch and send**.

La rama se queda en la misma sesión y usa la versión del agente y las opciones de la ejecución seleccionada. Cambia de hilo desde el encabezado. El enlace de origen te lleva a la ejecución exacta cuyo historial heredó la rama.

Necesitas permiso para ejecutar agentes, y la ejecución elegida debe haberse detenido. Puedes crear una rama desde una ejecución en espera: en la rama nueva se deniegan las aprobaciones pendientes y se marcan como fallidas las llamadas sin respuesta; la ejecución original sigue en espera. Si la ejecución falló o se canceló, se usa su último punto de control guardado, de modo que el trabajo sin guardar puede quedar fuera.

De forma predeterminada, los dos hilos comparten los entornos de archivos y la memoria. Para empezar con un entorno de archivos nuevo, selecciona **Environment options → Use a new environment**. Se usa el entorno predeterminado del agente si está configurado, no se copian los archivos anteriores y la memoria sigue siendo compartida.

## Crea tu propio agente

Si tienes el rol `builder` o `admin`, usa [Agent Composer](agent-composer.md) para describir tu agente y revisar la configuración propuesta. Para configurarlo a mano:

1. Comprueba que **Models** tenga un modelo que puedas usar o [agrega uno](get-started.md#add-a-model).
2. Abre **Agents → Create manually**, ponle un nombre al agente, elige el modelo e ingresa `Turn project notes into short, concrete next steps.` como instrucciones.
3. Selecciona **Create agent** y luego **Try agent**.
4. Envía las notas de [Prueba un agente](#try-an-agent), lee la respuesta y ajusta las instrucciones si hace falta.

Después de editar, selecciona **Save changes**. Cada cambio de configuración crea una revisión en **Versions**. Por defecto, las nuevas ejecuciones usan la versión guardada. Las ejecuciones activas y las que se reanudan tras una aprobación conservan su versión original; los mensajes con una versión fijada explícitamente conservan esa selección. Consulta [Selección de la revisión](agents-and-runs.md#agents) antes de cambiar un agente que ya use una aplicación.

Para usar el agente desde una aplicación, abre **Connect to app** en su menú. Sigue la [guía de integración](connect-application.md) con el ID del agente y la URL de Service que se muestran.

Agrega [herramientas](tools.md), [Agent Skills](skills.md) o [subagentes](agent-configuration.md#subagents) conforme lo requiera la tarea.

## Orienta el trabajo

| Situación                                             | Qué hacer                                                                                                                                                                                                                                                                                           |
| ----------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| El agente hace preguntas o solicita aprobaciones      | Responde a cada pregunta y selecciona **Approve once** o **Deny** en cada aprobación. Completa todos los elementos pendientes y selecciona **Submit responses**. La ejecución continúa cuando se acepta el lote de respuestas; un mensaje normal no resuelve la espera.                             |
| Necesitas redirigir el trabajo en curso               | Envía otro mensaje mientras la ejecución esté activa o detén la ejecución.                                                                                                                                                                                                                          |
| La tarea necesita archivos o comandos                 | Selecciona un entorno en **Run options** o establece una [plantilla de entorno](environments.md#templates) como predeterminada para el agente.                                                                                                                                                      |
| Varias conversaciones necesitan el mismo conocimiento | Selecciona [Memory Spaces](memory.md#memory-spaces) en la configuración predeterminada del agente o en el control **Memory** de la sesión. Usa [montajes independientes](standalone-memory.md#mount-a-memory-on-a-thread) para los repositorios de archivos o las memorias de registros existentes. |

## Examina una respuesta

Selecciona **Inspect execution** en Sessions o cambia la conversación a Debug. Empieza por la pregunta que quieres resolver:

| Pregunta                                         | Dónde consultar                                                                                                                                                                                                                                                                                               |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ¿Por qué falló la ejecución?                     | Abre sus detalles y examina el fallo. Si hace falta, comparte el ID de la ejecución con el administrador. Consulta [Solución de problemas](monitoring.md#troubleshoot-a-request-or-run).                                                                                                                      |
| ¿Con qué configuración se generó esta respuesta? | Selecciona el modelo en Chat, o **Agent** o **Configuration** en Debug. La vista de solo lectura combina la versión del agente que usó la ejecución con las opciones que la modificaron. Las secciones modificadas se indican con **Overridden**. Las ediciones posteriores del agente no cambian esta vista. |
| ¿Cuánto costó la conversación?                   | Selecciona el costo de la sesión en el encabezado de Debug para ver el desglose por modelo y ejecución. En **Details** de cada ejecución puedes consultar su consumo, configuración, intentos y cadena de procedencia.                                                                                        |
| ¿Quién envió un mensaje?                         | Selecciona el nombre del remitente para ver o copiar su correo electrónico o ID de cuenta. Los mensajes muestran la hora de envío original y el perfil actual del remitente. Tus mensajes se marcan con **You** y los de cuentas de servicio con **Service account**.                                         |

Las métricas incluyen entrada, entrada en caché, tasa de aciertos de caché, salida, tiempo hasta el primer token (TTFT), velocidad de salida y costo. La entrada en caché se incluye en el total de entrada. Expande una llamada al modelo para ver sus tiempos. Cada respuesta indica también el modelo que usó y cuántas opciones se cambiaron. Los mensajes en cola, las indicaciones y el historial heredado al crear una rama conservan sus respectivos remitentes.

A continuación, usa [Agent Composer](agent-composer.md) para ajustar el agente, [conecta tu aplicación](connect-application.md) o lee [Conceptos básicos](core-concepts.md) para conocer el modelo de conversaciones.
