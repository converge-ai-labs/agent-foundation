---
title: Del agent harness a una plataforma de agentes gestionados
description: Si tu aplicación de agentes necesita ejecución duradera, permisos delimitados y trazas, descubre qué responsabilidades pasan del agent harness a una plataforma de agentes gestionados.
date: '2026-11-06'
authors: [a13n team]
---

Si estás creando una aplicación de agentes, quizá quieras incorporar un agente a un producto existente o dar a un equipo interno una forma de delegar trabajo. Un agent harness como [a13n Harness](/docs/a13n-harness/) es un buen punto de partida. Se encarga del ciclo de llamadas al modelo y a las herramientas para que puedas dedicarte a las instrucciones, las herramientas y las habilidades que necesita el agente.

Un harness también puede admitir puntos de control (checkpoints), aprobaciones humanas, conexiones MCP y trazas. Según lo que quieras crear, es posible que ya exista buena parte del código de ejecución.

La aplicación también tiene responsabilidades en torno a esa ejecución. Cuando acepta una tarea, debe hacer un seguimiento del trabajo. Cuando un agente usa una conexión, debe actuar con los permisos adecuados. Cuando un usuario informa de un mal resultado, el equipo necesita averiguar qué pasó. Estos requisitos afectan tanto al harness como al almacenamiento, el despliegue, la gestión de identidades y el frontend. Si solo usas un harness, es posible que te toque conectar todas esas piezas y mantenerlas en funcionamiento.

## El trabajo aceptado necesita un ciclo de vida

Algunas funciones de un agente encajan bien en una solicitud convencional: quien la envía espera, recibe el resultado y continúa. Al delegar trabajos más largos, la situación cambia. La aplicación puede aceptar una tarea que tarde varios minutos, que requiera aprobación a mitad del proceso o cuyo resultado el usuario vaya a consultar más tarde. La tarea adquiere un ciclo de vida propio.

Esto impone varias obligaciones concretas a la aplicación:

- **Aceptación:** una vez que la aplicación confirma la tarea, los datos de entrada quedan guardados y otro proceso puede hacerse cargo aunque termine el que la aceptó.
- **Progreso:** la aplicación distingue entre tareas en cola, en ejecución, en espera de información y finalizadas.
- **Interacción:** cada aprobación, cancelación o mensaje de seguimiento llega a la ejecución correspondiente.
- **Resultados:** el trabajo terminado y sus resultados siguen disponibles una vez concluida la ejecución.

Un harness puede ofrecer eventos y callbacks para todo esto. El backend debe convertirlos en estado persistente e interfaces en las que pueda confiar el resto de la aplicación. Por ejemplo, un callback que solicita una aprobación debe traducirse en una acción pendiente a la que una persona autorizada pueda responder más tarde.

Cada ejecución, conocida también como **run**, necesita una identidad estable durante todo su ciclo de vida. Una conversación puede contener varias ejecuciones y cada ejecución puede incluir varias acciones pendientes. Estas distinciones importan cuando los datos llegan de forma asíncrona. También hay que evitar solicitudes duplicadas: si se pierde una respuesta, al reintentar la solicitud con la misma clave de idempotencia se debe obtener la ejecución existente en lugar de iniciar la tarea de nuevo.

Este contrato define a su vez el funcionamiento del frontend. Puede suscribirse a eventos en vivo y cargar el historial guardado mientras el backend sigue ejecutando la tarea de forma independiente. La interfaz ya no tiene que deducir el estado del trabajo a partir de si la conexión sigue abierta.

## Una ejecución fiable requiere más que puntos de control

Una vez que la aplicación acepta una tarea, un despliegue rutinario no debería hacer que se pierda sin dejar rastro. Esto vale incluso si hay un solo worker. Los procesos se reinician, los hosts fallan y las herramientas tardan más de lo previsto. El backend necesita un registro del trabajo pendiente y una forma de decidir qué se puede reanudar sin riesgo.

### Cómo reanudar el trabajo en otro worker

Un punto de control conserva el progreso del agente dentro del ciclo. Para recuperarlo también se necesita almacenamiento persistente, un proceso que detecte las ejecuciones interrumpidas y acceso a los recursos que utilizaban.

En un despliegue distribuido hay otro requisito: solo el worker que esté a cargo de una ejecución en ese momento debe poder guardar los avances. Un worker que parece haber dejado de funcionar quizá solo esté desconectado. Si otro toma el relevo y el anterior vuelve a conectarse, ambos pueden intentar avanzar en la misma ejecución. La capa de almacenamiento y coordinación debe rechazar las actualizaciones del worker anterior.

Distinguir la ejecución de los intentos de llevarla a cabo facilita la representación de este proceso. La aplicación sigue una sola ejecución mientras el backend registra qué workers lo intentaron y dónde se detuvo cada uno.

![La ejecución conserva su identidad al pasar del worker interrumpido a su sustituto](execution.svg "Figura 1. Otro worker retoma la misma ejecución a partir del progreso guardado. Cuando cambia el responsable de la ejecución, los workers anteriores deben perder la capacidad de guardar actualizaciones.")

### Cómo recuperarse tras una operación con efectos externos

**Un punto de control no siempre permite determinar si una llamada a una herramienta surtió efecto.** El sistema externo pudo haber aceptado una escritura justo antes de que el worker perdiera la respuesta. Repetir la llamada podría duplicar la acción.

La recuperación depende del contrato de la herramienta. Una clave de idempotencia puede permitir un reintento seguro. Con el identificador de una operación externa, el backend podría consultar el resultado. Algunas operaciones no ofrecen ninguna de las dos opciones y hay que detener la ejecución para revisarla. Volver a ejecutar todo el ciclo del agente no despeja esa duda.

Esta responsabilidad sigue recayendo en la integración de la herramienta incluso cuando un servicio gestionado se encarga de la ejecución. El servicio puede conservar la operación pendiente y aplicar una política de reintentos, pero la falta de respuesta no le permite deducir el estado del sistema externo.

### Cómo mantener disponibles los recursos de ejecución

Además del estado de la conversación, una ejecución utiliza otros recursos. Puede haber archivos en un sandbox y el estado del navegador puede depender de otro proveedor. La recuperación falla si se conserva el punto de control pero desaparece el directorio de trabajo o la sesión del navegador a los que hace referencia. La conservación, la restauración y la limpieza de recursos deben ajustarse al ciclo de vida de la ejecución.

Esos recursos también limitan la capacidad de procesamiento. Además de CPU disponible, un worker puede necesitar un sandbox y margen en la cuota del proveedor del modelo. Cuando varios usuarios comparten el despliegue, el planificador debe tener en cuenta esos límites y evitar que unas pocas tareas costosas acaparen toda la capacidad disponible. Escalar la capa HTTP no resuelve ese problema.

## Gestión de los agentes y sus dependencias

El agente al que llama una aplicación cambiará después del lanzamiento. Las instrucciones se revisan, las habilidades se actualizan y las conexiones se agregan o se retiran. La aplicación debe poder seguir llamando al agente mientras se prueban y se publican esos cambios.

### La configuración necesita un historial

Mantener las definiciones de los agentes en el código puede funcionar muy bien. Lo importante es poder identificar qué configuración usó cada ejecución y controlar cuándo entra en vigor una nueva. El registro de ejecución debe incluir las instrucciones seleccionadas, las versiones de las habilidades y los ajustes pertinentes del modelo. La configuración de hoy puede ser distinta de la que produjo el resultado de ayer.

Las actualizaciones tienen mayor alcance cuando hay recursos compartidos. Si varios agentes usan una habilidad, todos dependen de ella. Para actualizarla hay que saber qué agentes incorporarán el cambio. Una conexión MCP requiere su propio mantenimiento: cambian las definiciones de las herramientas, vencen las credenciales y los servidores dejan de estar disponibles. Cargar las herramientas en un harness permite ejecutarlas. Mantener la conexión y los componentes que la usan es una tarea continua.

Con una interfaz de administración, el equipo puede examinar esas dependencias, probar un agente y publicar un cambio. La interfaz debe usar la misma configuración que la API para que las pruebas reflejen lo que ejecutará la aplicación.

### Los permisos deben aplicarse en cada llamada a una herramienta

Un agente compartido puede actuar en nombre de usuarios con distintos permisos. El backend debe decidir de quién son las credenciales que usará y aplicar sus restricciones al llamar a herramientas, acceder a archivos y asignar entornos. Autenticar la solicitud HTTP inicial no extiende automáticamente esas restricciones a todas las herramientas que invoca el agente.

La autorización también cambia independientemente de las versiones del agente. Una ejecución puede conservar sus instrucciones originales y a la vez perder el permiso para usar una conexión. Fijar todos los ajustes al inicio podría mantener un acceso que un administrador quiso revocar. Recargarlos todos en cada paso podría cambiar las instrucciones a mitad de la tarea. La configuración y la autorización necesitan reglas distintas.

![La ejecución conserva la configuración elegida y cada llamada a una herramienta verifica la autorización vigente](configuration.svg "Figura 2. Una ejecución puede conservar las instrucciones seleccionadas mientras las llamadas posteriores a herramientas se rigen por los permisos vigentes.")

Las mismas reglas de propiedad se aplican a los entornos reutilizables. Un sandbox o una sesión del navegador pueden contener datos de trabajos anteriores. Antes de reutilizarlos, el backend debe saber a quién pertenecen esos datos y si la siguiente ejecución puede acceder a ellos.

## Trazas de comportamiento y medición de resultados

La infraestructura puede indicar que una ejecución terminó aunque el resultado sea incorrecto. Quizá el agente recibió datos incompletos, interpretó mal la respuesta de una herramienta o repitió una secuencia de acciones que no daba resultado. La respuesta final y el código de estado HTTP ayudan poco a explicar esos fallos.

### Las trazas deben servir para investigar

Una **traza de ejecución** registra las solicitudes al modelo, las llamadas a herramientas y los subagentes que intervinieron en una ejecución. Entre los datos útiles se encuentran:

- la configuración y los datos de entrada de la ejecución;
- los argumentos y resultados de las herramientas, junto con las acciones posteriores del modelo;
- los errores, los reintentos y los intentos de ejecución;
- el tiempo de ejecución, en cola o en espera de una persona;
- el consumo de tokens y el costo atribuible a la ejecución.

Un harness puede emitir segmentos de traza (spans) sin cubrir todo el proceso de investigación. Aún hay que almacenarlos y vincularlos a los registros de ejecuciones y usuarios de la aplicación. Cuando un usuario informa de un problema, el desarrollador debería poder abrir esa ejecución y seguir la pista de lo ocurrido en una interfaz clara. Volver a enviar el prompt es una alternativa poco fiable: los datos, la configuración o las decisiones del modelo pueden haber cambiado.

![Esquema de una traza que vincula solicitudes al modelo, una llamada a una herramienta y un subagente con una misma ejecución](trace.svg "Figura 3. Cada operación forma parte de una ejecución que se puede examinar. El ancho de los segmentos es ilustrativo y no representa duraciones medidas.")

El almacenamiento de trazas también está sujeto a las reglas de acceso y conservación de datos de la aplicación. Los resultados de las herramientas pueden contener la misma información privada que la aplicación maneja en otras partes.

### Los datos de producción pueden orientar las mejoras

Una vez que el consumo y el costo se vinculan con las ejecuciones, el equipo puede comparar versiones de los agentes, investigar tareas costosas y detectar fallos recurrentes de las herramientas. Las estadísticas agregadas revelan patrones y las trazas explican los casos individuales que hay detrás de ellos.

Los datos de ejecución son más útiles cuando la aplicación recoge información sobre el resultado. Que una ejecución termine, que el usuario acepte el resultado y que alguien tenga que corregirlo son observaciones distintas. Registrar esas diferencias da al equipo una base para evaluar cambios en las instrucciones, las habilidades o las herramientas.

También aporta material de análisis a los agentes. Un agente puede revisar los fallos de las ejecuciones de muchos usuarios, detectar patrones comunes y proponer mejoras, bajo los mismos controles de acceso que cualquier otro análisis. Antes de publicar los cambios, el equipo puede probar las propuestas con casos que fallaron en el pasado y con tareas nuevas. Los registros de ejecución compartidos permiten hacerlo a una escala que supera la de las conversaciones de prueba de un solo desarrollador.

## De qué se encargan los agentes gestionados

Buena parte de este trabajo corresponde a tareas habituales de ingeniería de backend. Quizá el equipo ya cuente con una cola de trabajos, un sistema de identidad y una plataforma de trazas. Tiene sentido aprovecharlos. Aun así, la integración debe vincular cada tarea aceptada con sus permisos, su configuración, su estado de ejecución y sus resultados, incluso cuando falla un worker o cambia un recurso.

Los agentes gestionados ofrecen un backend para ese trabajo. Las aplicaciones llaman a los agentes mediante una API y el servicio asume, según el caso, funciones de ejecución, persistencia, recuperación, gestión de recursos e inspección. La ventaja es que esas funciones se implementan y mantienen en conjunto. Así, el equipo de la aplicación puede dedicar menos tiempo a integrar la infraestructura de ejecución y más a definir el comportamiento y la experiencia que quiere ofrecer.

Importa conocer los límites del servicio. Puede incluir un harness específico, restringir los entornos disponibles o imponer un modelo de acceso que no encaje con la aplicación. Las operaciones con efectos externos siguen requiriendo contratos seguros para las herramientas. La aplicación sigue siendo responsable de sus reglas de negocio y de definir qué hace útil un resultado. Si una aplicación pequeña ya cubre estas necesidades con su backend, incorporar otro servicio quizá aporte poco.

En a13n, Service proporciona el backend de los agentes y se ejecuta en tu infraestructura. Console es el frontend para administrar y probar agentes, examinar trazas de ejecución y revisar el consumo y los costos. Las aplicaciones llaman a esos agentes mediante una API o un SDK. La [documentación de Service](/docs/a13n-service/) explica este flujo de trabajo y los requisitos de despliegue.
