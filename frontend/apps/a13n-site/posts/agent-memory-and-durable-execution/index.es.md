---
title: Memoria de agentes y ejecución duradera
description: Recupera una ejecución desde el último punto de control tras la caída de un worker, reconstruye la vista en vivo y decide qué guardar en el contexto, las notas de sesión o la memoria compartida.
date: '2026-12-18'
authors: [a13n team]
---

Un agente lleva dos horas investigando por qué falla una compilación. Registra una incidencia y el worker se detiene antes de guardar el número. Cuando arranca el worker de reemplazo, en la conversación se lee «Voy a registrar la incidencia». Según el sistema de seguimiento, la incidencia ya existe. ¿A quién debe creer el agente?

El sistema de seguimiento tiene la respuesta. Un punto de control (checkpoint) le indica al worker desde dónde puede reanudar la ejecución. La memoria del agente puede indicarle cómo registra las incidencias el equipo. Cada registro es útil porque responde a una pregunta distinta y puede estar al día aunque los demás estén desactualizados.

## Qué ocurre con el punto de control cuando falla un worker

En [Service](/docs/a13n-service/), una ejecución (run) representa un trabajo aceptado en un hilo. Cada intento corresponde al turno de un worker para llevarlo a cabo. Supongamos que el worker recibe una concesión renovable y ocurre lo siguiente:

1. El worker A confirma un punto de control con las pruebas del fallo. Después, el sistema de seguimiento acepta su solicitud para abrir una incidencia.
2. A sube otro objeto de estado con el resultado, pero pierde la concesión antes de confirmar el nuevo puntero al punto de control.
3. Una vez recuperado el intento vencido, el worker B puede hacerse cargo de la misma ejecución si quedan intentos y no se ha solicitado la cancelación. B lee el último punto de control **confirmado**. Encuentra las pruebas, pero no el número de incidencia.
4. A vuelve e intenta publicar su estado más reciente. La base de datos rechaza la escritura porque la concesión de A ya no es válida.

Este mecanismo se conoce como [lease fencing](/docs/a13n-service/architecture/). En cada intento, el worker sube el estado con una clave de objeto nueva. Una transacción breve de PostgreSQL comprueba que la concesión siga activa antes de cambiar el puntero. El worker anterior puede terminar de subir el objeto sin sobrescribir el estado de B. Buscar el archivo más reciente en el almacenamiento de objetos anularía esa protección.

El sistema de seguimiento queda fuera de esta transacción. Asigna un identificador estable a la operación de registro de la incidencia. Por ejemplo, combina el repositorio, el commit que falla y el nombre de la prueba. Si el sistema de destino admite claves de idempotencia, usa una. De lo contrario, incluye el identificador en la incidencia y búscalo antes de reintentar la operación. Si la búsqueda ofrece consistencia eventual y no devuelve resultados justo después de agotarse el tiempo de espera, aún no sabes qué ocurrió. Verifica el resultado en el sistema de seguimiento o solicita una revisión antes de volver a escribir.

El [mecanismo de recuperación de herramientas de Harness](/docs/a13n-harness/state-and-resume/) puede reintentar las llamadas sin respuesta declaradas seguras, según la política de recuperación elegida y tras volver a comprobar los permisos. Para decidir si puedes declarar segura una llamada, simula un fallo **después** de que la escritura remota se complete con éxito y **antes** de que se guarde el resultado. Es justo en ese intervalo cuando puede generarse un duplicado.

## Recupera la vista por separado

Supongamos ahora que solo se desconectó el navegador. Volver a enviar el mensaje original supondría solicitar más trabajo. Quien observa la ejecución necesita reconstruir la vista de un trabajo que pudo continuar durante toda la desconexión.

| ¿Qué se interrumpió?                    | Qué recuperar                                     | Qué revisar                                             |
| --------------------------------------- | ------------------------------------------------- | ------------------------------------------------------- |
| La conexión del navegador               | La vista actual y los elementos guardados         | El flujo de la sesión y el estado de la ejecución       |
| El proceso del worker                   | La ejecución desde el punto de control confirmado | Los intentos con el mismo ID de ejecución               |
| Una ejecución en espera de una decisión | Una ejecución sucesora con las respuestas         | Las llamadas pendientes y el comprobante de reanudación |

Una aplicación que use [Stream Protocol](/docs/a13n-stream-protocol/) directamente puede guardar los elementos de la vista y el estado de reanudación del analizador en la misma posición. [`DisplayFold.restore(snapshot)`](/docs/a13n-stream-protocol/replay/) reconstruye esa vista. Pásale exactamente la parte del flujo que sigue a la posición guardada. Basta con repetir un solo fragmento de texto incremental para duplicar parte de una frase. Si omites uno, puedes dejar incompleto un argumento de una herramienta.

El [flujo de sesión de Service](/docs/a13n-service/stream-and-read-results/) gestiona la reconexión de otra forma. Cada conexión parte del estado actual. Descarta las vistas incompletas, reemplaza el intervalo correspondiente al recibir `items` y deja que una nueva trama `items` repare cualquier `gap`. Recupera los elementos guardados de las ejecuciones que terminaron durante la desconexión. Para averiguar el número de incidencia, consulta la salida de la ejecución y el sistema de seguimiento. Incluso una vista perfectamente reconstruida puede terminar en «Voy a registrar la incidencia».

## Elige qué necesita el modelo en la próxima solicitud

Dos horas de registros de compilación pueden ocultar las pocas líneas que importan. Al iniciar una nueva solicitud al modelo, el contexto útil podría limitarse al commit que falla, un ejemplo mínimo para reproducir el fallo, un enlace al registro y una nota que indique que falta confirmar la creación de la incidencia. Guarda el registro original donde el siguiente worker pueda consultarlo. El worker de reemplazo podría usar otro [entorno de ejecución](/docs/environments/) y no tener acceso al disco local de A.

Aquí la ingeniería de contexto consta de dos partes. La **proyección** selecciona qué mostrarle al modelo en esta solicitud. La **compactación** sustituye parte del historial de la conversación por una versión más breve. Harness puede conservar tareas y notas estructuradas en `HarnessState` durante la compactación. Mantén «Verificar el número de incidencia» en la lista de pendientes hasta que alguien pueda proporcionar el número.

### ¿Qué pasa si el resumen llega tarde?

Supongamos que un proceso en segundo plano empieza a resumir los mensajes del 1 al 40. Mientras tanto, una desarrolladora añade el mensaje 41: «En la rama de lanzamiento, el fallo se reproduce de otra manera». Si se sustituyera todo el historial por el resumen, se perdería la corrección.

Harness registra la longitud y el hash del tramo inicial que se va a resumir. Si el resultado es compatible, sustituye ese tramo y conserva los mensajes posteriores. Si el tramo cambió, Harness descarta el resumen desactualizado. La [guía de contexto](/docs/a13n-harness/context/) explica cómo debe devolver el host un resumen ya terminado. Para los procedimientos que solo hacen falta al invocar una herramienta concreta, la [inyección de habilidades bajo demanda](/blog/es/just-in-time-skill-injection/) permite omitir por completo la guía operativa en las solicitudes anteriores.

## Decide quién debe recordar el resultado

«La compilación 82 falló» y «Las compilaciones de lanzamiento usan el conjunto de pruebas de compatibilidad» tienen públicos distintos. El primer dato forma parte de la investigación. El segundo podría ahorrarle una hora a quien se encargue de la próxima, siempre que alguien verifique a qué ramas se aplica.

### File Memory y Session Memory

[File Memory](/docs/a13n-harness/memory/) ofrece al agente un árbol de archivos de texto con nombre propio y comprobación de versiones al editar. Una aplicación puede montar el mismo árbol en varios hilos. En Service, puedes vincular una memoria de archivos independiente a los hilos que elijas. Si alguien modifica un archivo después de que lo leas, lee la nueva versión e integra los cambios.

La opción **Session memory** de Service permite elegir qué [Memory Spaces](/docs/a13n-service/memory/) usa una sesión y con qué permisos. Cada espacio se basa en una memoria de archivos. Una ejecución normal puede ver `global/` y su propio subárbol `sessions/{session_id}/`. Una bifurcación dentro de la misma sesión puede trabajar con esas notas. Otra sesión que use el mismo espacio verá las instrucciones compartidas y sus propias notas.

Para esta investigación, guarda en las notas de sesión los pasos para reproducir el fallo y la URL confirmada de la incidencia. Mantén breve `global/MEMORY.md`: incluye un enlace a una guía de pruebas de lanzamiento que detalle la regla sobre las ramas y cite su fuente. Un organizador de memoria puede examinar notas de varias sesiones y proponer cambios en un árbol provisional. Revisa las diferencias antes de aplicarlos. Un solo fallo intermitente no basta para establecer una regla permanente.

## Delega una decisión y aporta pruebas

El [coordinador de Harness UI](/docs/a13n-harness-ui/webui/) puede repartir una investigación larga entre varios hilos de trabajo independientes. En este caso, los workers son agentes con conversaciones separadas. En Service, el worker que se hace cargo de un intento mediante una concesión es un proceso de ejecución. La distinción importa al asignar la responsabilidad de registrar la incidencia.

Encarga a un agente que reproduzca el fallo y a otro que compare las ramas. Deja el registro de la incidencia en manos de un solo responsable. Pide que cada worker devuelva un resultado que el coordinador pueda contrastar con una fuente:

> En la rama de lanzamiento, la prueba `test_export` falla en el commit c18. La misma prueba pasa en c17. La compilación 82 contiene el registro del fallo. El sistema de seguimiento aceptó una solicitud, pero no pude confirmar el número de incidencia. Comprueba si la incidencia ya existe antes de registrarla.

El coordinador ya puede despejar la única incógnita sin repetir dos horas de investigación. [Cómo distribuir la atención en un mismo repositorio](/blog/es/partitioning-attention-in-one-repository/) explica en detalle este reparto del trabajo.

Un buen simulacro de recuperación termina con tres comprobaciones independientes: que haya una sola incidencia en el sistema de seguimiento, que el resultado guardado de la ejecución remita a ella y que una sesión nueva conozca la regla de lanzamiento sin heredar las tareas pendientes del incidente anterior.
