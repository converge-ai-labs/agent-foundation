---
title: Rendimiento de los agentes de larga duración
description: Cómo limitamos el coste de leer y guardar conversaciones largas en Agent Foundation, compartimos bases de datos y conexiones remotas entre tareas y aprovechamos la espera de las herramientas para compactar el contexto.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

En cada paso, un agente suele añadir unas pocas entradas al final de la conversación. La forma más sencilla de guardarlas es volver a escribir todo el historial. Si en cada paso se añade más o menos la misma cantidad de datos, al duplicar el número de pasos de la tarea casi se cuadruplica el volumen total de datos escritos.

En Agent Foundation podemos resumir la primera parte de la conversación para hacer sitio a la siguiente petición al modelo. Pero el usuario aún necesita consultar los resultados originales de las herramientas. Y para reanudar la ejecución hay que saber qué llamadas ya han devuelto un resultado y cuáles siguen pendientes de confirmación. El contexto del modelo tiene un límite. El historial que debe conservar el entorno de ejecución puede ser mucho más largo.

Últimamente hemos dedicado bastante tiempo a limitar la cantidad de historial que hay que procesar en cada paso. Cuando varias tareas se ejecutan a la vez, también importa cómo se afectan entre sí. Guardar un punto de control ocupa una conexión a la base de datos durante muy poco tiempo. Si decenas de tareas guardan a la vez, otra puede quedarse sin tiempo para renovar su concesión. Y cuando varios flujos de archivos comparten una conexión, también cambia el tiempo que debe esperar un mensaje de control de apenas unos bytes.

## Cómo guardamos y leemos las conversaciones largas

Un [punto de control](/blog/es/agent-memory-and-durable-execution/) indica desde dónde puede continuar el agente. En Harness UI, que se ejecuta en local, el mismo punto de control contiene referencias separadas al estado de ejecución y al historial que se muestra en pantalla. Al abrir una conversación, la interfaz lee directamente este último y se ahorra cargar todos los mensajes del modelo y el estado de las herramientas necesarios para reanudar la ejecución.

El historial que se muestra en pantalla se presta a la paginación. Los turnos terminados rara vez cambian, así que podemos guardarlos en páginas inmutables. En el turno actual siguen llegando resultados de herramientas y la respuesta que se veía al final puede cambiar a medida que avanza la ejecución. Dejamos ese tramo aparte y volvemos a paginarlo cada vez que guardamos. Los resultados voluminosos se almacenan por separado. La página conserva una vista previa y una referencia, y el original se lee cuando el usuario lo expande.

Una vez paginado el contenido, comparamos el tiempo de lectura de los últimos 64 elementos en dos conversaciones. Ambas tenían 50 000 elementos, con exactamente el mismo texto en cada posición y solo dos elementos en el último turno. Cambiamos únicamente qué entradas se consideraban mensajes del usuario. Así obtuvimos una conversación de 250 turnos y otra de 25 000.

En ambos casos leímos solo dos páginas de contenido, unos 64 KB en total. La primera lectura llevó 17 milisegundos. La segunda, 3,8 segundos.

La diferencia estaba en el directorio. Para que la interfaz pueda saltar a un turno concreto, anotamos dónde empieza y termina cada turno y guardamos una vista previa de la entrada y la respuesta. Así podemos mostrar un esquema de la conversación sin recorrer todo el contenido. Con pocos turnos, resulta práctico guardar el directorio entero en un solo objeto. Con 25 000 turnos, solo el manifiesto y el directorio ya ocupaban 22,4 MB una vez descomprimidos.

Cada vez que abríamos la conversación teníamos que leer el directorio completo. Al guardar, volvíamos a escribirlo junto con el último turno. Medimos por separado las etapas de la lectura. En las dos mediciones, la descompresión llevó 6 y 15 milisegundos, respectivamente. La mayor parte del tiempo se iba en codificar dos veces el mismo JSON en su forma canónica: una para comprobar el formato almacenado y otra para calcular el hash del contenido. Hasta para sustituir los cuatro últimos caracteres de la respuesta final había que volver a procesar las vistas previas de más de veinte mil turnos anteriores.

![En dos conversaciones de 50 000 elementos se leen unos 64 KB de contenido, pero el manifiesto y el directorio crecen con el número de turnos](display-v2-results.svg "Figura 1. Al leer los últimos 64 elementos, el volumen de contenido apenas varía. Al pasar de 250 a 25 000 turnos, el manifiesto y el directorio originales pasan de 0,31 MB a 22,40 MB.")

Así que aplicamos al directorio la misma solución que al contenido. Ahora basta con que la raíz del historial visible registre los intervalos que cubren las páginas del directorio y el tramo final que sigue cambiando. Cada página de directorio admite hasta 128 turnos y ocupa como máximo 256 KiB una vez codificada. Para leer, primero localizamos las páginas de directorio por sus intervalos y después recuperamos el contenido. Al guardar, reutilizamos los turnos cerrados junto con sus páginas de directorio.

![El estado de ejecución y el historial visible se guardan por separado. El historial localiza el contenido cerrado a través del directorio y apunta directamente a la página final que sigue cambiando](display-layers.svg "Figura 2. En la conversación de 25 000 turnos, los últimos 64 elementos se reparten entre una página de contenido cerrada y la página del tramo activo. Para localizarlos basta con leer una página del directorio.")

En la misma conversación de 25 000 turnos, el volumen de datos descomprimidos al leer bajó de 22,46 MB a 0,27 MB. Añadimos una tercera conversación con una sola entrada del usuario seguida de 5000 elementos de salida. Estas son las medianas antes y después de paginar el directorio.

| Historial                       | Lectura de los últimos 64 elementos | Guardado del punto de control |
| ------------------------------- | ----------------------------------: | ----------------------------: |
| 50,000 elementos, 250 turnos    |                    16.85 → 12.06 ms |               38.78 → 5.60 ms |
| 50,000 elementos, 25,000 turnos |                 3,811.83 → 11.06 ms |           2,951.29 → 21.11 ms |
| 5,001 elementos, un solo turno  |                      9.78 → 7.91 ms |            310.98 → 331.82 ms |

Tras paginar el directorio, la conversación con menos elementos fue la que más tardó en guardarse. Como todo el turno sigue sujeto a cambios, al guardar aún hay que recorrer los 5001 elementos y volver a distribuirlos en páginas. Aunque al final se reutilicen casi todas, averiguar cuáles siguen intactas lleva tiempo.

## Reutilizar y recuperar páginas entre puntos de control

La paginación también cambió la forma de guardar los puntos de control. De un guardado al siguiente, casi todo el contenido es idéntico. Cuando una conversación se bifurca, las dos ramas también comparten buena parte del historial. Si cada punto de control guardara su propia copia, añadir unas líneas supondría duplicar una gran cantidad de datos anteriores.

Usamos el hash del contenido como nombre del archivo de cada página. Si dos puntos de control comparten una página, basta una copia en disco. Guardamos en dos pasos. Primero escribimos los objetos nuevos. Después, en una transacción muy breve de SQLite, movemos el punto de recuperación de la conversación del punto de control anterior al nuevo. Al confirmar la transacción, comprobamos que el punto de recuperación siga donde esperábamos para no sobrescribir los avances que otro proceso acaba de guardar.

Entre esos dos pasos hay un intervalo en el que el archivo ya está en disco, pero la referencia nueva aún no aparece en la base de datos. Al limpiar archivos en segundo plano, el caso más fácil de pasar por alto es el de **una página antigua que se acaba de reutilizar**.

Supongamos que ningún punto de control hace ya referencia a una página y el recolector la incluye en la lista de archivos que puede borrar. Otro proceso genera justo el mismo contenido, ve que el archivo sigue ahí y se ahorra escribirlo. Aunque el recolector vuelva a consultar la base de datos antes de borrar el archivo, seguirá sin ver referencias mientras no se haya confirmado el nuevo punto de control.

Podríamos proteger la publicación y la limpieza con un mismo bloqueo. El problema es que el recolector debe partir de los puntos de recuperación de todas las conversaciones y recorrer las referencias nivel por nivel para localizar los objetos en uso. Un guardado que solo cambia unas pocas páginas podría tener que esperar a que terminara el recorrido de todo el directorio de datos.

Limitamos el bloqueo a dos acciones. Al reutilizar un archivo antiguo, el escritor actualiza su fecha de modificación. Antes de borrarlo, el recolector comprueba esa fecha y efectúa el borrado bajo el mismo bloqueo. Si se adelanta la reutilización, el recolector ve que la fecha ha cambiado y omite el archivo. Si se adelanta el borrado, el escritor descubre que el archivo ya no existe y vuelve a crearlo.

Así, el recorrido puede hacerse fuera del bloqueo. Para borrar un archivo deben cumplirse dos condiciones: que hayan pasado al menos 24 horas desde la última escritura o reutilización y que dos recorridos separados por una hora como mínimo no encuentren referencias al archivo, sin que haya cambiado su fecha de modificación. Antes de procesar cada lote de candidatos, el recolector también comprueba si han cambiado los puntos de recuperación en la base de datos. Tardamos algo más en liberar espacio, pero podemos seguir leyendo el historial y escribiendo páginas nuevas durante el recorrido.

![Tras dos recorridos, un proceso reutiliza la página y actualiza su fecha de modificación. El recolector detecta el cambio y conserva la página.](gc-aba-and-contention.svg "Figura 3. El recorrido genera una lista de candidatos. El recolector procesa lotes de hasta 64 archivos y vuelve a comprobar la fecha de modificación bajo el bloqueo antes de borrar cada archivo.")

Probamos este orden con dos procesos. Uno se ocupó de limpiar 4096 archivos candidatos. El otro hizo 320 guardados seguidos y en uno de cada cuatro reutilizó una página de la lista. Hicimos dos rondas de limpieza de unos tres segundos cada una. En ambas, los 320 guardados terminaron antes de que acabara la limpieza. En cada ronda se conservaron las 80 páginas reutilizadas y se eliminaron las 4016 restantes. Al agrupar las escrituras de las dos rondas, el percentil 99 del tiempo de guardado pasó de 10,21 milisegundos con el recolector en reposo a 14,11 milisegundos con el recolector activo.

## La cola de escritura de SQLite

Al sacar la escritura de archivos de la transacción, redujimos mucho el trabajo de SQLite. Una transacción puede limitarse a cambiar una referencia a un punto de control o a actualizar un registro de consumo. Con varias tareas en marcha, estas pequeñas transacciones pueden llegar muy seguidas.

SQLite solo admite un escritor a la vez. Si cada corrutina obtiene primero una conexión y luego espera en la base de datos a que se libere el bloqueo de escritura, las que estén al final de la cola retendrán conexiones mientras esperan. Aunque SQLite permita lecturas simultáneas, la interfaz podría quedarse sin conexión para leer.

En Harness UI usamos un hilo de ejecución dedicado a estas escrituras breves. Las peticiones esperan primero en la aplicación y solo cuando les toca el turno se abre una transacción con la conexión de escritura. Las lecturas ordinarias usan otro pool de conexiones. Mientras el hilo escritor está ocupado, se van acumulando peticiones en la cola. Ahí tenemos la oportunidad de agruparlas.

No usamos un temporizador para esperar la siguiente escritura. Si el hilo está libre y llega una petición, la ejecuta. Cuando termina, si ya hay varias escrituras compatibles en la cola, las reúne en una sola transacción, hasta un máximo de 32 por lote.

Lo que se comparte es la confirmación de la transacción. Cada petición conserva su propio resultado. Si la segunda de tres inserciones infringe una restricción de unicidad, por ejemplo, podemos volver al punto de guardado justo anterior a esa inserción y confirmar la primera y la tercera juntas. Los solicitantes reciben el resultado al terminar la transacción externa. También queda claro cuándo se puede cancelar una petición. Mientras sigue en la cola puede retirarse. Una vez que el hilo escritor la ha aceptado, el solicitante espera a conocer el resultado de la transacción antes de devolver el control.

![Tres escrituras comparten una transacción. La segunda se revierte hasta su punto de guardado y la primera y la tercera se confirman juntas](sqlite-group-commit.svg "Figura 4. Los puntos de guardado aíslan el fallo de una escritura. El hilo escritor comunica el resultado a los solicitantes una vez confirmada la transacción externa.")

En la prueba, 32 corrutinas actualizaban filas distintas mientras otra leía sin parar. Al agrupar las escrituras, bastaron 155 confirmaciones para las mismas 3072 actualizaciones. Las escrituras se aceleraron, pero las lecturas simultáneas tardaron más.

| 32 corrutinas de escritura                      | Confirmación individual | Confirmación por lotes |
| ----------------------------------------------- | ----------------------: | ---------------------: |
| Actualizaciones por segundo                     |                   1,498 |                  2,848 |
| Tiempo hasta la confirmación de escritura (P95) |                29.47 ms |               18.19 ms |
| Tiempo de lectura (P95)                         |                3.365 ms |               7.443 ms |

Al desglosar el tiempo de escritura, vimos que la espera en la cola por lote bajó de unos 20 milisegundos a 5. En cambio, el tiempo de procesamiento del lote una vez adquirido el bloqueo de escritura subió de unos 0,3 milisegundos a 5,8. La cola se acortó y las transacciones se alargaron. Al elegir el tamaño de lote para una aplicación interactiva, también miramos la latencia de las lecturas que se ejecutan a la vez.

## Asignación de tareas y renovación de concesiones en PostgreSQL

En [a13n Service](/blog/es/self-hosted-ai-agent-platform/), que gestiona las ejecuciones alojadas, varios procesos de trabajo pueden tomar tareas de PostgreSQL al mismo tiempo. Si aquí también formáramos una sola cola, bastaría con bloquear la primera tarea para que los demás procesos se quedaran esperando, aunque hubiera muchas tareas listas justo detrás.

Para tomar una tarea usamos `FOR UPDATE SKIP LOCKED`, que permite saltarse las filas bloqueadas por otras transacciones. Dentro de la transacción, el proceso registra quién se hace cargo de la ejecución y cuándo vence la concesión. Al confirmar, devuelve la conexión al pool. Después puede esperar al modelo, ejecutar comandos y subir los objetos del punto de control fuera de la transacción.

El bloqueo de fila solo protege la asignación. Una ejecución puede durar horas. Durante ese tiempo, el proceso envía latidos periódicos para comprobar las solicitudes de cancelación y los permisos vigentes y, si hace falta, prorrogar la concesión. Si el proceso se interrumpe, otro puede tomar el relevo al vencer la concesión. Aunque el proceso original reciba más tarde el resultado de una herramienta, ya no puede guardar avances con la concesión caducada.

Hay una dependencia fácil de pasar por alto. Cuanto más ocupado está el sistema, más probable es que muchas tareas guarden resultados a la vez. Si agotan las conexiones a la base de datos, el latido ni siquiera puede enviar su primera consulta. Las tareas siguen ejecutándose con normalidad mientras la petición encargada de comprobar que siguen activas espera al final de la cola.

Un latido puede comprobar varias tareas a la vez. Probamos con 1, 64 y 128 tareas activas. Comprobar y renovar las concesiones de cada lote requirió 6 sentencias SQL en los tres casos. Agrupar las operaciones reduce los viajes de ida y vuelta a la base de datos, pero queda la espera de una conexión. Para la supervisión de cada proceso reservamos dos conexiones de PostgreSQL, separadas de las 32 que atienden las peticiones ordinarias.

![Aunque las 32 conexiones del pool principal estén ocupadas, los latidos disponen de dos conexiones propias a PostgreSQL.](postgres-pools-and-locks.svg "Figura 5. Una transacción breve protege la asignación de la tarea y la concesión protege las confirmaciones posteriores. Con un pool independiente, la renovación puede empezar aunque el principal esté ocupado.")

Hicimos que 48 tareas se disputaran el pool principal y retuvieran cada conexión durante 200 milisegundos, al tiempo que renovábamos las concesiones de 128 ejecuciones. Con el pool compartido, 8 de las 25 renovaciones tardaron más de 200 milisegundos. Con el pool independiente, la más lenta tardó 105 milisegundos. Al mantener ocupadas las 32 conexiones principales, la diferencia fue aún más clara. Con un plazo de 500 milisegundos, las 5 renovaciones del pool compartido agotaron el plazo y las 10 del independiente terminaron a tiempo.

## Compactar el contexto durante la ejecución

En una tarea larga, el agente pasa mucho tiempo esperando a que respondan las herramientas. Durante esa espera podemos dejar las conexiones a la base de datos a otras tareas. El propio agente también puede adelantar trabajo, como generar un resumen del contexto.

El momento para una compactación síncrona es evidente. Si la siguiente petición al modelo necesita más espacio, primero resumimos los mensajes antiguos y después enviamos la petición. Cada vez que compactamos, la tarea espera todo lo que tarda en generarse el resumen. Sin embargo, cuando la ventana está casi llena, la parte del historial que vamos a resumir suele llevar mucho tiempo sin cambiar.

Con la compactación en segundo plano separamos el momento en que empezamos a preparar el resumen del momento en que necesitamos liberar espacio. Con los umbrales predeterminados, a partir del 90 % de uso del contexto, el entorno puede seleccionar un tramo completo al inicio del historial y enviarlo a resumir en segundo plano. El trabajo en primer plano continúa. Al llegar al 95 %, si ya se está generando un resumen que corresponde a ese historial, se espera a que termine. Si no hay una tarea de fondo aprovechable, se compacta de forma síncrona.

Al trabajar en paralelo, generar el resumen y modificar el historial deben ser responsabilidades de tareas distintas. Mientras se genera el resumen, en primer plano se siguen añadiendo mensajes. Puede incluso que la ejecución ya haya terminado cuando llegue el resumen. Si la tarea de fondo escribiera directamente la versión del historial con la que empezó, sobrescribiría todo lo añadido después.

La tarea de fondo guarda el resumen, la posición del último mensaje que abarca y una huella de ese tramo del historial. El entorno decide si lo usa justo antes de llamar al modelo o al reanudar la ejecución desde un punto de control. Si la huella coincide, sustituye ese tramo por el resumen y deja intactos los mensajes posteriores. Si ha cambiado una entrada del usuario o el resultado de una herramienta dentro de ese tramo, descarta el resumen. Excluimos del cálculo de la huella las instrucciones del sistema. Así, la siguiente ejecución puede actualizar las instrucciones y seguir usando el resumen anterior.

En local, un bloqueo de archivo indica quién está generando el resumen. En Service se usa una concesión independiente. Si el responsable desaparece a mitad del proceso, quien tome el relevo no repetirá automáticamente la misma petición al modelo. Cuando el resumen ya está listo, su uso se confirma junto con el punto de control. Si al guardar descubrimos que otro proceso ha adelantado el punto de recuperación, la transacción se revierte y el resumen se conserva. Al volver a intentarlo, podemos reutilizar el resumen siempre que el tramo inicial del historial siga coincidiendo.

![Mientras se genera el resumen se siguen añadiendo mensajes en primer plano. Al aplicarlo solo se sustituye el tramo inicial](compaction-overlap.svg "Figura 6. Al empezar a generar el resumen se fija hasta dónde llega. Los resultados de herramientas añadidos después se conservan a continuación del resumen.")

Fijamos en un segundo el tiempo de generación del resumen e hicimos que el trabajo en primer plano durara medio segundo, un segundo y un segundo y medio. Tras descontar el tiempo del propio trabajo en primer plano, la compactación añadió 492, 28 y 18 milisegundos de espera, respectivamente. También puede ocurrir que un solo resultado de herramienta haga saltar el uso del contexto de menos del 90 % a más del 95 %. En ese caso no hay tiempo para trabajar en paralelo y tanto el modo de fondo como el síncrono requieren alrededor de un segundo de espera.

## Mensajes de control durante la transferencia de archivos grandes

Un [entorno de ejecución remoto](/blog/es/how-an-execution-environment-runs-a-command/) puede conectarse al host mediante un WebSocket inverso. Varios flujos de archivos comparten esa conexión. Las respuestas a las consultas de estado del entorno y a las órdenes de detener procesos viajan en el mismo sentido.

Dar prioridad a un mensaje de control permite adelantarlo a los bloques de archivo pendientes de envío. Pero una vez entregados los datos a TCP, la respuesta que llegue después tendrá que ir detrás de esos bytes. Para que la prioridad sirva de algo, el emisor debe reservar parte de los datos para la próxima vez que decida el orden de envío.

El protocolo de transferencia ya limita cada flujo a 8 bloques de 64 KiB pendientes de confirmación. Eso acota el espacio que ocupa un flujo, pero cuatro flujos juntos pueden poner 2 MiB de datos en cola. En una conexión que transmite 4 MiB por segundo, solo enviar esos datos lleva medio segundo.

Por eso añadimos otro límite para toda la conexión. Tras enviar unos 64 KiB de datos, el demonio insertaba un `Ping` y esperaba el `Pong` del otro extremo antes de enviar el siguiente lote. La respuesta indicaba que el WebSocket del otro extremo ya había leído hasta ese punto. Mientras tanto, podían salir los mensajes de control.

El sistema funcionaba bien cuando el tiempo de ida y vuelta era muy corto. En un enlace con 50 milisegundos de ida y vuelta, enviar un lote llevaba unos 16 milisegundos, pero después había que esperar otros 50 para enviar el siguiente. Abrir más flujos de archivos tampoco ayudaba: todos esperaban el mismo `Pong`.

Mantuvimos la confirmación por lote, pero permitimos que hubiera varios lotes en tránsito. Al principio se pueden enviar dos seguidos. Aunque el otro extremo solo responda al segundo `Ping`, la respuesta confirma que ha recibido ambos lotes. El emisor estima la espera en cola a partir del tiempo extra que ha llevado esa ida y vuelta respecto a lo habitual. Si la ventana está llena y la espera estimada no supera los 20 milisegundos, deja pasar un lote más. Si supera los 35 milisegundos, admite uno menos. El margen entre los dos umbrales evita que la ventana cambie de tamaño constantemente. Todos los flujos de archivos comparten esa ventana, que varía entre 1 y 16 lotes. Los mensajes de control aún pueden intercalarse entre las tramas de datos.

![Comparación del envío con espera tras cada lote y el envío encadenado. El segundo Pong puede confirmar los dos primeros lotes](websocket-backpressure.svg "Figura 7. Al encadenar los envíos, el emisor puede enviar el segundo lote antes de recibir el primer Pong. Los mensajes de control siguen pudiendo salir entre ambos lotes.")

Limitamos el ancho de banda a 4 MiB/s e hicimos que cuatro flujos leyeran archivos sin parar mientras consultábamos repetidamente si el entorno estaba listo. La tabla compara el caudal total de los cuatro flujos y la mediana del tiempo de respuesta a la consulta, primero con espera tras cada lote y después con envíos encadenados.

| Tiempo de ida y vuelta | Caudal de archivos | Tiempo de la consulta de disponibilidad |
| ---------------------- | -----------------: | --------------------------------------: |
| 2 ms                   |  2.93 → 3.36 MiB/s |                        11.51 → 45.71 ms |
| 50 ms                  |  0.86 → 2.30 MiB/s |                        53.33 → 77.17 ms |

Las transferencias de larga distancia fueron las que más se beneficiaron. Ahora podemos seguir enviando datos durante el tiempo que antes dedicábamos a esperar la confirmación. En el enlace con solo 2 milisegundos de ida y vuelta, el caudal mejoró menos y las consultas tardaron unos 34 milisegundos más. Si solo midiéramos la velocidad de copia de archivos, sería fácil pasar por alto ese coste.

## Cómo medimos ahora las tareas largas

Cuando empezamos a paginar el historial visible, nos fijábamos en cuántas páginas había que leer al abrir una conversación. Las dos conversaciones que nos llevaron a cambiar la estructura del directorio requerían exactamente dos páginas cada una. Pasar de cinco mil a cincuenta mil elementos en una conversación y repartir los mismos cincuenta mil elementos en más turnos pone a prueba dos cosas distintas.

También cambiamos la forma de elegir los casos de prueba para tareas largas. Al medir el guardado, dejamos que otro proceso recoja páginas antiguas al mismo tiempo. Al medir el ritmo de escritura local, mantenemos una corrutina leyendo continuamente. Para probar la renovación de las concesiones de tareas alojadas, primero ocupamos todo el pool principal con peticiones ordinarias. Y al probar los resúmenes, además de dejar tiempo de sobra para generarlos, hacemos que una sola llamada a una herramienta agote el espacio disponible.

Una tarea larga puede durar horas. Durante esas horas, el usuario seguirá abriendo la conversación, los procesos de trabajo tendrán que renovar sus concesiones y en cualquier momento habrá que poder detener un comando en ejecución. Ahora medimos esas operaciones breves dentro de la tarea larga, mientras sigue en marcha.

<details><summary>Método de prueba y actualización del almacenamiento</summary>

Ejecutamos las pruebas por separado en la misma máquina Linux. Las conversaciones usaron datos sintéticos. El tiempo de lectura incluye el acceso al almacenamiento, la verificación y la codificación de la respuesta en JSON. Tras dos rondas de calentamiento medimos 11 veces cada lectura y cada guardado y tomamos la mediana. El tiempo de guardado va desde la publicación de los objetos hasta la confirmación del punto de recuperación. Para probar la recolección usamos el formato de visualización v2 y medimos 640 guardados en cada caso, con el recolector en reposo y durante la limpieza. SQLite funcionaba en modo WAL. Para las concesiones usamos PostgreSQL 17. Un modelo controlado por un script generó los resúmenes en un tiempo fijo. Para las transferencias de archivos usamos el demonio y el cliente reales del entorno de ejecución, con un proxy entre ambos para regular el ancho de banda y la latencia. Las consultas se hicieron con `environment.readiness`.

Al actualizar el historial visible local de v2 a v3 se pueden reutilizar las páginas de contenido existentes. Si varias instancias de Harness UI comparten un directorio de datos, hay que detenerlas y actualizarlas todas antes de que cualquiera escriba puntos de control de v3.

</details>
