---
title: De los editores de flujos de trabajo a los agentes definidos en código
description: Decide qué pasos mantener en n8n o Dify y cuándo un ciclo de llamadas a herramientas necesita un harness en Python, un sandbox o un sistema autohospedado con ejecución duradera.
date: '2026-12-18'
authors: [a13n team]
---

Un fallo en una tarea de CI activa un flujo de trabajo. El flujo obtiene el registro, busca al responsable del paquete afectado y publica un enlace en el canal del equipo. Alguien pide agregar un paso más: «Encuentra el cambio mínimo que reproduzca el fallo». ¿Qué parte del flujo reescribirías?

Conserva el disparador, la búsqueda del responsable y la notificación. Delimita la investigación como una tarea independiente. El flujo de trabajo sabe qué paso sigue. El agente que investiga tiene que leer el primer error antes de decidir si conviene examinar un cambio en una dependencia, ejecutar una prueba más específica o pedir un fixture que falta.

## ¿Qué quieres reemplazar?

La búsqueda de una alternativa a n8n o Dify suele empezar por un nodo problemático. Antes de migrar el grafo, traza un esquema del trabajo que se hace antes y después de ese nodo. ¿Quién lo modifica, quién lo ejecuta y a quién le toca restablecerlo a las dos de la mañana?

| Tarea que quieres mantener sencilla                                               | Un buen punto de partida         | Motivo para replantear el reparto de responsabilidades                                                                                          |
| --------------------------------------------------------------------------------- | -------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Enrutar eventos entre sistemas                                                    | Un flujo de n8n                  | Un solo paso ya mantiene su propio ciclo de llamadas a herramientas y su registro de recuperación                                               |
| Ajustar una secuencia de búsqueda de información, generación y revisión           | Un flujo de Dify                 | Los cambios en la secuencia deben publicarse junto con herramientas personalizadas y pruebas de integración                                     |
| Ayudar a un operador a investigar desde el chat                                   | Un agente personal como OpenClaw | Cada equipo necesita sus propias credenciales y políticas de ejecución                                                                          |
| Incorporar al código de la aplicación las decisiones sobre modelos y herramientas | Un framework como LangChain      | El equipo de la aplicación empieza a gestionar las asignaciones temporales de los workers, el estado persistente y la administración de tenants |

Estas decisiones definen quién se hace cargo de cada cosa. Un equipo que busca una alternativa a LangChain ya dispone de una opción basada en código. Si el código de los modelos y las herramientas funciona bien, conviene estimar por separado el costo de operar el sistema que aloja al agente y el de reescribir el ciclo. Del mismo modo, un equipo que evalúa alternativas a OpenClaw debería decidir primero si quiere un asistente personal o un servicio de ejecución al que llamen otras aplicaciones.

Si un operador puede corregir el flujo original cambiando la regla de enrutamiento y volviendo a procesar una entrada conocida, deja la regla donde está. Pasarla a Python añade una revisión de código y un despliegue a un cambio que el operador ya podía hacer sin riesgo.

## Identifica el paso en el que los datos determinan la siguiente acción

Imagina dos fallos con la misma última línea: `test_export failed`. En el primero, un cambio en el formato de fecha hace que el resultado ya no coincida con la instantánea de referencia. En el segundo, la prueba ni siquiera llega a la aserción porque se agota el tiempo de espera al descargar un fixture. Repetir por sistema toda la batería de pruebas resulta costoso en ambos casos y puede ocultar el segundo fallo.

El agente que investiga necesita un ciclo: examinar la causa inicial, elegir una herramienta, ejecutarla, revisar la hipótesis y decidir si vale la pena reunir más datos. Durante el diseño aún no se sabe cuántos pasos harán falta. Define un límite de solicitudes y un criterio de parada. En este caso, tanto obtener un ejemplo mínimo que reproduzca el fallo como identificar un requisito previo que falta o constatar que se agotó el presupuesto son resultados útiles.

Escribe el contrato antes de elegir dónde ejecutar el agente. Por ejemplo, el paso de notificación podría recibir este resultado definido por la aplicación:

```json
{
  "commit": "c18",
  "test": "test_export",
  "outcome": "blocked",
  "evidence": ["build 82: fixture download timed out"],
  "next_action": "Check access to the fixture host"
}
```

El flujo puede dirigir los casos con estado `blocked` al responsable de infraestructura y los fallos que se hayan logrado reproducir al responsable del paquete. Reserva para el flujo el permiso de publicar en el canal del equipo. Así, el agente puede investigar en paralelo con la lógica de enrutamiento anterior sin duplicar las notificaciones.

## Decide cuánto del sistema de ejecución quieres gestionar

Con [Harness](/docs/a13n-harness/), una aplicación en Python puede definir el agente en `AgentSpec`, proporcionar las dependencias de cada ejecución mediante `RunBindings` y conservar el estado en un formato portátil con `HarnessState`. Es una buena opción si la aplicación ya gestiona la autenticación, la programación de tareas y la persistencia. Para trabajar directamente en un repositorio de confianza, [Harness UI](/docs/a13n-harness-ui/) ofrece a los desarrolladores un espacio interactivo donde examinar un diff y orientar la investigación.

Elige [Service](/docs/a13n-service/) cuando las aplicaciones necesiten enviar tareas a un sistema de ejecución autohospedado que gestione los permisos del espacio de trabajo, las credenciales, las revisiones de los agentes y la recuperación ante fallos de los workers. Tú te encargas del despliegue, las actualizaciones y la operación de los sistemas de almacenamiento subyacentes. La [comparación de las tres opciones](/docs/overview/choose-your-path/) detalla quién se encarga de cada parte.

### Revisa el cambio que realmente se va a desplegar

Guarda en Git el código de las herramientas, la configuración del agente y un pequeño conjunto de casos de fallo. En CI, verifica que al agotarse el tiempo de espera del fixture se obtenga `blocked`, que el resultado incluya la aserción fallida si cambia una instantánea y que la investigación se detenga si falta un commit. Comprueba los datos que respaldan el resultado y los efectos permitidos: dos investigaciones correctas pueden seguir caminos distintos.

En Service, valida la configuración y publica una [revisión numerada del agente](/docs/a13n-service/agents-and-runs/). Anota juntos el commit de Git y la revisión en el registro de despliegue. Fija la revisión para un lote de prueba. Cambiar la revisión predeterminada afecta a las tareas futuras que no tengan una revisión fija. Las ejecuciones activas conservan la revisión que tenían al inicio. Si la herramienta es un servicio que se despliega por separado, registra también su versión. Revertir las instrucciones no revierte ese servicio.

### Ejecuta el código del repositorio con una identidad independiente

Un comando de prueba ejecuta código de la copia de trabajo. Incluso una consulta de solo lectura sobre una compilación puede dar paso a una prueba que lea variables de entorno o abra una conexión de red. Evalúa por separado estas tres decisiones:

- **¿Quién puede iniciar la investigación?** Usa el [control de acceso basado en roles (RBAC) del espacio de trabajo](/docs/a13n-service/identity/): un `runner` puede ejecutar agentes y un `builder` también puede cambiar su configuración.
- **¿Dónde se ejecuta el comando?** Un [entorno de ejecución](/docs/environments/) local directo usa la identidad del host. Para cambios que no sean de confianza, usa un entorno aislado con una copia de trabajo desechable, montajes limitados y sin credenciales de despliegue.
- **¿A qué destinos puede acceder el comando?** Con una [política de tráfico saliente de Envd](/docs/a13n-envd/egress/) compatible, permite el acceso al host del fixture y comprueba que se deniegue el acceso a un destino ajeno a la tarea. Haz la comprobación desde el mismo sandbox donde se ejecutará el comando de prueba.

El caso en que se agota el tiempo de espera sirve para probar la política. Si se excluyó deliberadamente el host del fixture, devuelve `blocked` e indica qué requisito previo falta. Ampliar el acceso a la red es decisión del operador. En [Cómo los sandbox de agentes controlan el tráfico saliente](/blog/es/how-agent-sandboxes-control-outbound-network-access/) seguimos el recorrido de una solicitud a través del proxy.

## Migra un paso y ensaya cómo revertir el cambio

1. **Reproduce fallos anteriores sin conexión.** Dale al agente los datos de entrada guardados y ninguna credencial de publicación. Compara el responsable que propone, los datos que aporta y las preguntas pendientes con el incidente original.
2. **Ejecuta el agente en paralelo sin que intervenga en el resultado.** Mantén el flujo original al mando. Si [integras Service](/docs/a13n-service/connect-application/), crea un hilo con una `Idempotency-Key` y conserva los identificadores del hilo y de la entrada en la bandeja de recepción. Si se pierde la respuesta, vuelve a usar la misma clave y el mismo cuerpo de la solicitud. Registra qué ejecución consumió la entrada.
3. **Interrumpe la ejecución.** Desconecta el observador y, en una prueba aparte, detén un worker en un despliegue de prueba. Al volver a conectarte, verifica el resultado guardado. Tras la recuperación, examina los intentos de ejecución. Usa el identificador de la tarea de CI original para deduplicar las notificaciones. Comprueba que el flujo publique una sola vez aunque lea dos veces el mismo resultado final. [Del agent harness a una plataforma de agentes gestionados](/blog/es/from-harness-to-agent-app/) explica cómo gestionar la recuperación cuando hay efectos externos.
4. **Aplica el cambio a un solo repositorio.** Envía los resultados verificados al paso de notificación existente. Conserva el enlace al registro que usabas antes como alternativa si la investigación se bloquea o falla. Para revertir el cambio, desvía las tareas nuevas para que omitan la investigación y concilia el estado de las que ya se aceptaron.

Un criterio útil para decidir si dar el paso es comprobar que el ingeniero de guardia pueda responder tres preguntas a partir de los registros guardados: ¿qué revisión investigó este commit?, ¿qué datos reunió?, ¿alguien avisó ya al responsable? Si el flujo puede responderlas con un solo paso nuevo, vale la pena conservar el resto del grafo.
