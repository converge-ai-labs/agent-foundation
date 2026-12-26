---
title: Almacenamiento, bloqueos, compactación y contrapresión en un entorno de ejecución de agentes
description: En Agent Foundation medimos el efecto de paginar los índices del historial, el coste de renovar concesiones bajo carga y el equilibrio entre caudal y latencia de control en WebSocket.
date: '2026-12-26'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

Abres un hilo en el que llevas tres semanas trabajando. Detrás de la última respuesta hay decenas de miles de mensajes y registros de herramientas. Buscas una compilación que falló. Otras ejecuciones están guardando puntos de control en el mismo archivo SQLite local y el agente que corrige el fallo ya ha usado el 90 % de su ventana de contexto. Justo cuando te desplazas hacia arriba llega otro resultado de una herramienta.

En una instalación alojada, un proceso de trabajo de Service puede tener 128 ejecuciones a su cargo y 32 conexiones a la base de datos en su pool principal. Un sandbox está enviando megabytes de salida por un WebSocket inverso. Pulsas Detener. La petición ocupa unos cientos de bytes. ¿Cuánto del registro de compilación tendrá que pasar por la conexión antes de que veas la respuesta?

En ambos casos, una operación pequeña puede acabar detrás de toda una cola de trabajo ajeno. A veces cuesta localizar esa cola. En una de nuestras pruebas, leer apenas dos páginas de mensajes del historial llevó casi cuatro segundos. El 99,7 % restante de los bytes estaba en los metadatos.

Partimos de [Agent Foundation en el commit `74eebcdb9`](https://github.com/converge-ai-labs/agent-foundation/tree/74eebcdb9). Repetimos las pruebas de almacenamiento y recolección con los cambios de [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) (integrados en `05f1d7a92`) y las de transporte con los de [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) (integrados en `491cae7d1`). Usamos Linux, un i5-12450H y Python 3.13.7, con historiales y cargas de trabajo sintéticos, almacenes locales temporales en ZFS y una instancia local de PostgreSQL. Cuando importaba el tiempo de respuesta del modelo, lo controlamos con un script. La prueba anterior de puntos de control tiene su propia referencia.

## Dos páginas de mensajes y un directorio de 22 MB

En la [prueba original de puntos de control](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/dev/harness-ui/README.md#long-history-performance-benchmark), codificar y publicar un punto de control con 50 000 elementos del historial visible llevó 4,46 ms. Con 5001 elementos llevó 826 ms. La conversación más pequeña consistía en un único turno largo aún sin terminar.

La primera versión del archivo de visualización, que introdujimos en [#1019](https://github.com/converge-ai-labs/agent-foundation/pull/1019), cerraba los turnos anteriores en segmentos inmutables. En el caso más grande, cerrar el historial costó 12,08 segundos una sola vez. Solo quedaron dos elementos en el tramo activo. Publicarlos junto con los demás objetos de uso frecuente requirió procesar 20 000 bytes de JSON sin comprimir, frente a los 66,21 MB de un guardado completo. En la conversación de un solo turno seguía habiendo que codificar 5,98 MB cada vez que se guardaba. No había ningún turno anterior que cerrar.

### Lo que sigue en pantalla cuando el modelo ya lo ha olvidado

Un agente puede resumir el trabajo de ayer y continuar a partir del resumen. Quien busque la aserción que falló ayer sigue necesitando el resultado original de la herramienta. En [Memoria de agentes y ejecución duradera](/blog/es/agent-memory-and-durable-execution/) explicamos la diferencia entre ambos historiales. En local, el manifiesto del punto de control vincula el estado nativo de ejecución y un historial de visualización independiente al mismo punto de recuperación. Podemos leer lo que se muestra en pantalla sin reconstruir la conversación del modelo.

En [Display v2](https://github.com/converge-ai-labs/agent-foundation/pull/2451), cada elemento recibe un ordinal. Hasta el tramo final, que aún se puede modificar, [se divide en páginas](https://github.com/converge-ai-labs/agent-foundation/pull/2453) de hasta 128 elementos y 256 KiB de datos codificados cada una. Una llamada a una herramienta que sigue sin respuesta puede mantener miles de elementos posteriores en ese tramo. El lector puede ir directamente a la página de la llamada. El escritor aún recorre el tramo y vuelve a paginarlo, reutilizando los objetos de contenido idéntico.

Si un campo admite almacenamiento externo y supera los 16 KiB, la página incluye una vista previa y una referencia `ContentRef`. Harness UI conserva el valor completo hasta el límite predeterminado de 256 MiB por objeto sin comprimir. Si un objeto lo supera, falla la publicación y queda seleccionado el punto de control anterior. Service almacena por separado los campos visibles al público de más de 32 KiB y conserva como máximo 16 MiB de cada uno, sin cortar ningún carácter UTF-8. Si se trunca un valor JSON, se devuelve como texto con `truncated=true`. Al expandirlo se recupera el prefijo conservado. En ambos sistemas, el agente reanuda el trabajo a partir del estado nativo.

### Cambiar quién habla sin cambiar el texto

Mantuvimos el estado nativo en unos 14 KiB y medimos cuánto tardaba el propietario en obtener una ventana `raw` con los últimos 64 elementos, incluida la codificación en JSON. En cada guardado cambiamos los cuatro últimos caracteres de la última respuesta, publicamos los objetos y seleccionamos el nuevo punto de control en SQLite si se cumplía la condición. Preparamos el prefijo inmutable antes de cronometrar. Cada mediana corresponde a 11 pruebas tras dos de calentamiento. En otra pasada contamos los bytes descomprimidos que devolvía el lector de objetos.

Con 250 turnos, al pasar de 5000 a 50 000 elementos, la mediana de apertura en v2 pasó de 15,31 a 16,85 ms. Después conservamos el texto de los 50 000 elementos y solo cambiamos cuáles eran entradas del usuario. Ahora empezaba un turno cada dos elementos. En el tramo activo seguía habiendo dos elementos. Ambas lecturas accedieron a dos páginas de contenido, unos 64 KB. Abrir el historial de 25 000 turnos llevó 3811,83 ms. Guardar el cambio de cuatro caracteres llevó 2951,29 ms.

Para localizar esas páginas había que decodificar el directorio entero. El lector descomprimió 22,46 MB, de los que 22 399 622 bytes correspondían al manifiesto y al directorio. La respuesta ocupaba solo 66 072 bytes. El array `turns` por sí solo ocupaba 21,93 MB, incluidas las vistas previas. En otra medición con un perfilador, dos recorridos del objeto grande en [`objects.py`](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/a13n_harness_ui/storage/objects.py#L787-L822) consumieron entre el 92 y el 97 % del tiempo: uno para cotejar el JSON canónico con los bytes almacenados y otro para recalcular el hash del contenido.

En [#2591](https://github.com/converge-ai-labs/agent-foundation/pull/2591) paginamos el propio directorio. La raíz `ContinuationDisplay` de v3 contiene intervalos que apuntan a un único nivel de páginas inmutables de tipo `display_directory`. Cada página admite hasta 128 turnos y 256 KiB de datos codificados. El lector busca los intervalos que se solapan con la ventana. Si solo cambia el tramo activo, el escritor reutiliza el directorio de los turnos cerrados. Se mantienen las páginas de contenido y las referencias a campos de v2, así como el contrato OpenAPI de la WebUI.

![El punto de control separa el estado nativo de la raíz de visualización de v3, que enlaza a través de las páginas del directorio con las páginas de contenido y los campos grandes](display-layers.svg "Figura 1. La ventana lee los intervalos del directorio que necesita. Al expandir el resultado de una herramienta se sigue una referencia más hasta el campo.")

| Elementos | Turnos | Elementos activos | P50 de apertura (ms), v2 → v3 | P50 de guardado (ms), v2 → v3 | Bytes descomprimidos al abrir, v2 → v3 |
| --------: | -----: | ----------------: | ----------------------------: | ----------------------------: | -------------------------------------: |
|     5,000 |    250 |                 2 |                 15.31 → 12.48 |                  24.06 → 7.68 |                      341,413 → 225,675 |
|    50,000 |    250 |                 2 |                 16.85 → 12.06 |                  38.78 → 5.60 |                      378,557 → 221,577 |
|     5,000 |  2,500 |                 2 |                679.13 → 11.75 |                 192.73 → 8.33 |                    2,342,112 → 188,291 |
|    50,000 | 25,000 |                 2 |              3,811.83 → 11.06 |              2,951.29 → 21.11 |                   22,463,620 → 270,192 |
|     5,001 |      1 |             5,001 |                   9.78 → 7.91 |               310.98 → 331.82 |                      150,703 → 150,809 |

Con 25 000 turnos, v3 leyó una página de directorio y dos de contenido. La ventana adaptativa `conversation` de la interfaz devolvió solo ocho elementos en ambas versiones. Su mediana bajó de 3043,43 a 11,11 ms. En el caso de un solo turno aún se podían modificar los 5001 elementos. El escritor tuvo que volver a paginar todo el tramo activo y la mediana de guardado subió de 310,98 a 331,82 ms.

![Medianas de apertura y guardado de los mismos historiales con el directorio integrado de v2 y el directorio paginado de v3](display-v2-results.svg "Figura 2. Con 25 000 turnos, abrir los últimos 64 elementos pasó de llevar 3811,83 ms a llevar 11,06 ms. Un único turno sin terminar aún obliga a reescribir todo el tramo activo.")

También colocamos un resultado de herramienta de 150 KiB en el antepenúltimo elemento de un historial de 5000. Ninguna versión leyó el campo al abrir la ventana. Al expandirlo, bastó una lectura del campo para recuperar los bytes originales. La mediana de esa petición independiente bajó de 12,39 a 9,87 ms con 250 turnos y de 320,57 a 8,77 ms con 2500 turnos.

<details><summary>Cómo se actualizan los archivos antiguos y se interpretan los tiempos</summary>

En la prueba de 50 000 elementos y 25 000 turnos, el proceso en segundo plano creó 196 páginas de directorio y redujo el contenido de la raíz de visualización de 22 398 327 a 169 080 bytes. Se conservaron las 392 referencias a páginas de contenido y las fechas de modificación de los archivos. El proceso tardó 7,51 segundos, incluido el arranque y la selección del archivo auxiliar para el mismo origen. El primer punto de control persistente que lo incorporó dedicó 2,65 segundos a verificar el grafo. Medimos estos costes puntuales aparte de las medianas de guardado. Durante la conversión de los primeros archivos de v2 hace falta una lectura para recuperar los recuentos de filas que faltan en el tramo activo.

Compartíamos la máquina con otros procesos y las cachés del sistema de archivos se mantuvieron calientes. En dos pruebas independientes de 5000 elementos y 2500 turnos, las medianas de apertura fueron de 679,13 y 313,93 ms en v2 y de 11,75 y 11,14 ms en v3. En ambas pruebas se descomprimieron exactamente 2 342 112 bytes en v2 y 188 291 en v3. Esas cifras miden el trabajo de decodificación con independencia del tráfico físico del disco.

</details>

La ventana también tiene que indicar por dónde continuar la lectura. Si al recorrer los elementos 81–100 un filtro oculta los elementos 81–85, retroceder desde el primer elemento visible, el 86, obliga a revisar esos cinco de nuevo. El cursor combina `source_id` con el `ordinal` del límite ya recorrido, en este caso 81. En pantalla, el navegador mantiene la posición de un elemento visible al incorporar filas anteriores por encima. La salida nueva que llega por debajo puede cambiar la altura del documento sin mover ese elemento. Si cambia el origen seleccionado, la interfaz localiza el elemento en el nuevo origen antes de pedir otra página.

## El recolector está a punto de borrar una página que acabamos de reutilizar

Ayer se podía llegar a la página A desde una raíz. Sustituimos el punto de control y un barrido detectó que A ya no era accesible. Ahora un escritor prepara otro punto de control y genera exactamente los mismos bytes de A. Encuentra el archivo existente y lo reutiliza. Antes de que el escritor confirme la nueva referencia, el recolector vuelve a consultar la base de datos. A sigue sin ser accesible. Si el recolector elimina el archivo en ese momento, la siguiente transacción puede confirmarse y apuntar a una página que ya no existe.

Es el problema ABA en un almacén con direccionamiento por contenido. Reaparece el mismo nombre. El archivo tiene un nuevo usuario que el recorrido desde las raíces aún no detecta. En [#2446](https://github.com/converge-ai-labs/agent-foundation/pull/2446) implementamos un mecanismo de exclusión en SQLite entre la publicación y el barrido, bloqueos del sistema operativo para fijar los orígenes y una caché de referencias a objetos en SQLite. Retiramos los tres en ese mismo cambio. Las dos operaciones que hay que coordinar son la reutilización de un archivo antiguo y su eliminación.

### Publicar los bytes antes de elegir el punto de control vigente

El escritor local calcula el hash SHA-256 del contenido canónico. `ContinuationState` llama a `json.loads` sobre el historial de mensajes y el estado del entorno. Así evita reconstruir y volver a validar un árbol de mensajes tipados del modelo. El codificador reúne los pequeños fragmentos de JSON en bloques de aproximadamente 1 MiB antes de pasarlos a la función hash o al compresor.

La envoltura de un objeto nuevo incluye su hash, así que el escritor vuelve a necesitar el contenido una vez calculado. Cada proceso dispone de cuatro búferes que pueden conservar hasta 16 MiB cada uno de la primera pasada. Si el contenido supera esa capacidad, el escritor descarta la copia parcial y vuelve a codificarlo. Si todos están ocupados, procesa los datos en flujo sin esperar. El escritor verifica el archivo temporal comprimido antes de enlazarlo en su ubicación definitiva.

Una vez listo el manifiesto, una transacción breve de SQLite compara el punto de control vigente con el que sirvió de partida al escritor. Solo si coinciden pasa a estar vigente el nuevo. Si falla la operación de comparación e intercambio (CAS), quedan archivos válidos sin una raíz nueva. Incluso cuando se guarda con éxito, puede retirarse un manifiesto mientras una bifurcación aún apunta a algunas de sus páginas.

En Service, la vía habitual de `RunState.to_json_bytes()` inserta directamente en el JSON los bytes ya validados del historial. En [#1357](https://github.com/converge-ai-labs/agent-foundation/pull/1357) empezamos a conservar, durante el intento de ejecución en curso, los bytes codificados del último tramo activo de visualización confirmado. Si los bytes nuevos coinciden y no hay páginas ni campos nuevos, basta un PUT al almacén de objetos para guardar el estado de ejecución. Una subida cuya transacción se revierte nunca se usa como referencia para comparar. Cada intento nuevo vuelve a escribir su primer tramo activo.

### Dos plazos para cubrir dos intervalos de riesgo

El recolector examina archivos de al menos 24 horas de antigüedad. En una transacción breve toma una instantánea de las raíces persistentes, incluidos los puntos de reinicio conservados, y después recorre las referencias fuera de la transacción. Anota en disco los candidatos inaccesibles. Para borrar un archivo necesita una segunda observación completa al menos una hora después, sin cambios en la fecha de modificación.

Antes de cada lote de hasta 64 eliminaciones, el recolector comprueba si han cambiado las raíces. En una misma conexión SQLite, `pragma_data_version` detecta las confirmaciones de otras conexiones y `total_changes()` cubre las escrituras locales. Si hay cambios o la conexión es desconocida, se toma otra instantánea. Las dependencias de las nuevas raíces quedan protegidas durante el resto de la pasada. Si se rompe una dependencia de una raíz que sigue seleccionada, se detienen las eliminaciones.

Así se detecta una reutilización ya confirmada. Para cubrir el intervalo anterior, cuando el publicador reutiliza un archivo de más de 12 horas actualiza su fecha de modificación bajo el bloqueo `objects.gc.lock`. El recolector toma ese mismo bloqueo solo para volver a comprobar la antigüedad y la fecha de modificación y eliminar el archivo. Si se adelanta la reutilización, el archivo vuelve a ser reciente. Si se adelanta la eliminación, el escritor publica otra copia. Las publicaciones nuevas y las lecturas ordinarias no necesitan ese bloqueo.

![Se actualiza la fecha de una página antigua antes de seleccionarla mientras otro proceso comprueba qué archivos puede borrar](gc-aba-and-contention.svg "Figura 3. Actualizar la fecha de una página antigua la protege hasta que la raíz nueva es visible. Un barrido simultáneo sigue aumentando la latencia de escritura.")

Para la referencia de v2 creamos 384 hilos con 768 raíces y 6402 archivos. En siete pares de barridos antes de vencer el plazo de gracia, la mediana bajó de 530,41 a 300,80 ms en la segunda pasada. La identidad y los metadatos de los archivos de 1154 objetos padre coincidían con los de la caché de enlaces local al proceso. Las lecturas y verificaciones de objetos padre pasaron de 1154 a cero. Ambas pasadas inventariaron los archivos, comprobaron las hojas y registraron 4096 candidatos. Ninguna borró nada.

Para probar la eliminación, simulamos la antigüedad de los archivos y el momento de la primera observación. Después ejecutamos la segunda pasada normal en otro proceso. En copias del almacén seguimos esta secuencia: reposo, barrido, barrido y reposo. En cada prueba guardamos 320 puntos de control. Uno de cada cuatro guardados reutilizó un candidato antiguo.

| Otro proceso     | Guardados | P50 de publicación + selección (ms) | P95 (ms) | P99 (ms) |
| ---------------- | --------: | ----------------------------------: | -------: | -------: |
| En reposo        |       640 |                                6.53 |     8.91 |    10.21 |
| En pleno barrido |       640 |                                7.81 |    11.09 |    14.11 |

En cada prueba con el recolector activo, los 320 guardados tuvieron lugar durante el barrido. El recolector eliminó 4016 archivos y conservó las 80 páginas reutilizadas, con los mismos inodos. Volvimos a abrir las raíces finales y leímos y verificamos 2306 de los 2306 objetos accesibles. El escritor siguió confirmando transacciones durante todo el barrido. Su P99 subió 3,90 ms.

En v3, `CheckpointPruner` también recorre las páginas inmutables `display_directory` hasta los objetos `display_page` y sus referencias a campos. Se mantienen la antigüedad mínima de 24 horas, la espera de una hora entre comprobaciones y el mismo bloqueo de alcance limitado. En las dos repeticiones del barrido con 6403 objetos, verificamos los 2307 objetos accesibles, conservamos las 80 páginas reutilizadas y eliminamos 4016 objetos huérfanos.

## Treinta y dos escritores y un archivo SQLite

Imagina que 32 conversaciones terminan a la vez una llamada a una herramienta. Todas tienen lista una actualización del registro de consumo. Abrir 32 transacciones y dejar que compitan por el único escritor de SQLite ocuparía conexiones mientras el trabajo espera en la cola. Quien abre un hilo también necesita una conexión.

El pool asíncrono de Harness UI tiene cinco conexiones y admite diez adicionales. Las lecturas breves ordinarias pueden usar 14 de esas plazas, lo que deja una para escrituras asíncronas. Las escrituras síncronas breves más habituales tienen un pool aparte de una sola conexión, sin capacidad adicional, y un hilo escritor. Cada solicitante pone una función en la cola. Cuando el hilo puede ejecutarla, obtiene la conexión, adquiere el bloqueo de escritura con `BEGIN IMMEDIATE`, lee los valores actuales, aplica los cambios y confirma o revierte la transacción.

Por ejemplo, antes de entrar en la cola se pueden preparar los nuevos asientos a partir de una instantánea del registro de consumo. El escritor vuelve a comprobar la instantánea dentro de la transacción. Si alguien ha actualizado el registro, el solicitante repite la preparación con la versión nueva. Así, la parte costosa de la preparación se hace fuera del bloqueo de escritura y los datos obsoletos no sobrescriben una entrada más reciente.

### Tres inserciones y dos cancelaciones

Por defecto, cada escritura se confirma por separado. Un solicitante como el registro de consumo puede optar por `group=True`. La primera petición programa el lote de inmediato. Las siguientes pueden sumarse al último lote compatible hasta que el hilo lo recoge, aparece una escritura independiente o se alcanzan las 32 peticiones. No hay ningún temporizador para esperar a que se llene el lote.

En las [pruebas del escritor](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness-ui/tests/test_sqlite_writer.py), tres inserciones comparten una transacción. Cada una se ejecuta dentro de su propio `SAVEPOINT`, incluido el envío de cambios a la base de datos que puede revelar una infracción de una restricción. Falla la inserción 2. El escritor revierte los cambios hasta ese punto y ejecuta la inserción 3. Si lo detenemos justo antes de confirmar, otra conexión ve una tabla vacía y los tres solicitantes siguen esperando. Al reanudarlo aparecen las filas 1 y 3 y el solicitante 2 recibe su error. Si un error aborta la transacción externa, como un conflicto con `INSERT OR ROLLBACK`, falla todo el lote.

Ahora cancelamos dos solicitudes. Un trabajo sigue en la cola y se puede retirar. El escritor ya ha admitido el otro, así que su solicitante espera el resultado antes de ceder el control. Ambos reciben la cancelación. La inserción admitida se confirma y su fila se conserva. Quien tome el relevo tendrá que consultar la base de datos para saber por dónde continuar.

![Los pools de lectura y escritura están separados. Tres puntos de guardado comparten una confirmación. Se comparan el número de confirmaciones, el P95 de escritura y el P95 de lectura con 1, 8 y 32 escritores](sqlite-group-commit.svg "Figura 4. Los puntos de guardado aíslan los fallos ordinarios. La confirmación de la transacción externa determina cuándo se hacen visibles las escrituras correctas.")

### El lector asume parte del coste

Usamos SQLite 3.50.4 en modo WAL con `synchronous=NORMAL`. Con este ajuste, un corte de corriente puede provocar la pérdida de confirmaciones recientes. Cada corrutina de escritura incrementaba su propia fila y esperaba la confirmación antes de enviar la siguiente actualización. Un lector consultaba continuamente la fila cero. Tras 256 actualizaciones de calentamiento por caso, agrupamos los resultados de tres rondas de 1024 actualizaciones cada una.

| Escritores | Agrupación | Confirmaciones | Tamaño medio del lote | P95 de escritura (ms) | P95 de lectura (ms) | Actualizaciones/s |
| ---------: | ---------- | -------------: | --------------------: | --------------------: | ------------------: | ----------------: |
|          1 | No         |          3,072 |                  1.00 |                  1.24 |               2.434 |             1,309 |
|          1 | Sí         |          3,072 |                  1.00 |                  1.33 |               2.546 |             1,220 |
|          8 | No         |          3,072 |                  1.00 |                  7.46 |               3.263 |             1,630 |
|          8 | Sí         |            661 |                  4.65 |                  6.12 |               5.419 |             2,195 |
|         32 | No         |          3,072 |                  1.00 |                 29.47 |               3.365 |             1,498 |
|         32 | Sí         |            155 |                 19.82 |                 18.19 |               7.443 |             2,848 |

Con un solo productor no hay nada que agrupar. Con 32, el escritor hizo 155 confirmaciones para 3072 actualizaciones. El P95 de la espera desde que entró en la cola la primera petición de un lote hasta el inicio del procesamiento bajó de 28,50 a 11,45 ms. Una vez adquirido el bloqueo, el P95 del tiempo que dedicó el escritor al lote, incluida la confirmación y la notificación del resultado, pasó de 0,80 a 13,89 ms. Las lecturas breves siguieron completándose en sus propias conexiones, pero su P95 aumentó a más del doble. En una página con muchas consultas, ese coste se nota incluso con un ritmo de escritura excelente.

El mantenimiento puede ceder su turno. Una petición `advisory` devuelve el control de inmediato si la cola local está ocupada. Si se admite, fija temporalmente `busy_timeout` en 25 ms. En cinco ocasiones mantuvimos `BEGIN IMMEDIATE` en otro proceso durante unos 180 ms. Las cinco escrituras de mantenimiento encontraron la base de datos ocupada y cedieron el turno, con una mediana de 27,11 ms. Las 1689 lecturas que empezaron y terminaron dentro de esos periodos de bloqueo tuvieron un P95 de 0,914 ms. La siguiente escritura ordinaria volvió a tener el tiempo de espera original de 30 000 ms. El plazo breve limita la espera del bloqueo. Una vez adquirido, hay que limitar también el volumen de trabajo.

## Dos conexiones PostgreSQL para el trabajo que no puede esperar

En una instalación de Service como la de [Cómo operar una plataforma autohospedada de agentes de IA](/blog/es/self-hosted-ai-agent-platform/), un proceso de trabajo puede atender 128 ejecuciones con un pool principal de 32 conexiones, sin conexiones adicionales. La mayoría de las ejecuciones pasan buena parte del tiempo esperando a modelos o herramientas sin mantener abierta una sesión de base de datos. El problema surge cuando muchas terminan a la vez. El proceso necesita conexiones para guardar sus resultados y otra para comprobar si aún tiene permiso para ejecutarlas.

Guardar en caché la comprobación de permisos, aunque sea unos segundos, cambia el efecto de una revocación. Si un administrador revoca un permiso o archiva un espacio de trabajo, un acierto de caché podría mantener la ejecución activa más allá del siguiente latido. Comprobamos los permisos vigentes en cada latido. En [#2033](https://github.com/converge-ai-labs/agent-foundation/pull/2033) dimos al supervisor un pool propio, `supervisor_storage`, de dos conexiones sin capacidad adicional. También probamos a enviar menos comandos `EXPIRE` a Redis al procesar lotes de salida en vivo y después volvimos a renovar la caducidad en cada lote del flujo.

### ¿Quién se queda con la siguiente ejecución?

Redis despierta un proceso de trabajo. PostgreSQL decide a quién le corresponde la ejecución. El hilo contiene la conversación, la ejecución representa una instancia del trabajo y el intento es el periodo durante el cual un proceso tiene la ejecución asignada mediante una concesión temporal. Las operaciones que necesitan los tres registros los bloquean en el orden `thread → run → attempt`. Para tomar una ejecución basta el tramo `run → attempt`. Con `FOR UPDATE OF runs SKIP LOCKED` se pueden elegir las ejecuciones listas por orden de disponibilidad y dejar la primera fila, si está ocupada, en manos de quien la tiene bloqueada.

Una sola transacción consulta en bloque los intentos anteriores, inserta los nuevos, actualiza las ejecuciones y anota el trabajo pendiente de entrega en una bandeja de salida. En una recuperación también hay que limpiar el intento anterior. Si hay un suscriptor, se añaden notificaciones del ciclo de vida. Eso explica que asignar una ejecución pueda requerir diez sentencias SQL y asignar 128 solo nueve.

Usamos PostgreSQL 17.12 por la interfaz de bucle local con `fsync` y `synchronous_commit` activados. Elegimos la vía de asignación para un único miembro, que omite la consulta adicional de reparto del trabajo acumulado entre procesos. Tras cinco sondeos de calentamiento, contamos las sentencias de la tarea que hacía la llamada, sin incluir el control de transacciones. Una sentencia que afecta a varias filas cuenta una vez. Con `executemany` se cuenta cada juego de parámetros.

| Asignación                         | Pruebas | SQL | P50 (ms) | P95 (ms) |
| ---------------------------------- | ------: | --: | -------: | -------: |
| Cola vacía                         |      30 |   2 |     9.41 |    15.69 |
| 1, sin suscriptor                  |      20 |   8 |    37.04 |    42.70 |
| 1, sin suscriptor, recuperación    |      20 |  10 |    41.06 |    50.94 |
| 1, primer candidato bloqueado      |      20 |   8 |    39.15 |    50.18 |
| 128, con suscripción               |      15 |   9 |   281.29 |   764.08 |
| 128, con suscripción, recuperación |      15 |  11 |   312.18 |   372.16 |

Con el primer candidato bloqueado, otro proceso tomó el siguiente. La mediana superó en 2,11 ms la del caso sin bloqueo. En estos lotes no vacíos, el recuento fue `8 + int(recovery) + ceil(outbox_rows / 256)`. Los dos lotes grandes generaron 256 y 384 filas en la bandeja de salida. Con datos más voluminosos se puede alcanzar el límite de inserción de 1 MiB antes que el de filas. Al repartir las medianas de los lotes entre las ejecuciones, salen 2,20 y 2,44 ms por ejecución. Aun así, todas las ejecuciones del primer lote esperaron a la misma transacción, cuya mediana fue de 281,29 ms.

### Cada latido necesita una conexión del pool

El supervisor comprueba las cancelaciones y los permisos vigentes de todo el conjunto. Después intenta bloquear solo los intentos que ya necesitan renovación y se salta las filas ocupadas por un punto de control. Esos intentos siguen pendientes de renovación. Al prorrogar la concesión, se comprueba que el intento sigue siendo el actual y que aún no ha caducado según el reloj de la base de datos. Si el proceso no recibe la confirmación de una renovación pendiente, deja de iniciar trabajo nuevo.

| Intentos | SQL de comprobación | P50 de comprobación (ms) | SQL de comprobación + prórroga | P50 de comprobación + prórroga (ms) |
| -------: | ------------------: | -----------------------: | -----------------------------: | ----------------------------------: |
|        1 |                   4 |                     8.11 |                              6 |                               14.35 |
|       64 |                   4 |                    12.87 |                              6 |                               37.29 |
|      128 |                   4 |                    17.58 |                              6 |                               64.09 |

Cada celda resume 30 llamadas. El número de sentencias se mantuvo constante. Procesar y actualizar todas esas filas seguía llevando tiempo. Para medir cuánto añadía la espera de una conexión, hicimos que 48 tareas ocuparan repetidamente las 32 conexiones principales durante 200 ms y renovamos las concesiones en lotes de 128.

| Pool de renovación | P50 (ms) | P95 (ms) | Más de 200 ms | Con todo el pool principal ocupado y un plazo de 500 ms |
| ------------------ | -------: | -------: | ------------: | ------------------------------------------------------- |
| Exclusivo 2 + 0    |    70.24 |   100.49 |     0/25 (0%) | 10/10 completadas                                       |
| Compartido 32 + 0  |   186.44 |   296.69 |    8/25 (32%) | 5/5 agotaron el plazo                                   |

Para la última columna mantuvimos ocupadas las 32 conexiones principales hasta el final de la prueba. Una renovación en el pool compartido podía agotar todo el plazo antes de emitir su primera consulta. Con dos conexiones reservadas, el supervisor pudo seguir trabajando con la misma base de datos.

![La asignación de ejecuciones omite las filas bloqueadas y la comprobación de concesiones usa un pool distinto del que confirma los puntos de control](postgres-pools-and-locks.svg "Figura 5. Los bloqueos de fila deciden a quién corresponde el trabajo. Un pool aparte permite al supervisor comprobar esa asignación cuando el principal está lleno.")

Esto exige liberar la conexión en cuanto se pueda. El proceso sube los objetos del punto de control fuera de la transacción. A continuación bloquea las filas en orden, valida el token de la concesión, su vigencia y el intento actual, y comprueba el puntero anterior antes de confirmar el nuevo. Si una subida termina cuando otro proceso ya ha tomado el relevo, los objetos quedan para el recolector. El puntero vigente no cambia.

Un navegador lento es otro motivo para soltar la conexión. Si un flujo de Session llega a 1024 señales en cola o a 4 MiB, deja de aceptar salida en vivo, vacía la cola y se cierra. En [#2263](https://github.com/converge-ai-labs/agent-foundation/pull/2263) añadimos un plazo para cada envío por la red. Si un envío queda bloqueado durante 15 segundos, se cierra la respuesta. El lector puede volver a conectarse a partir del estado de visualización confirmado. El proceso puede cerrar la transacción del punto de control sin esperar a que el navegador se ponga al día.

## ¿Cuánto trabajo cabe entre el 90 % y el 95 %?

Una herramienta informa de un fallo cuando ya se ha usado el 91 % del contexto. El agente aún puede ejecutar una prueba más específica e inspeccionar la salida. Si empezamos a resumir los mensajes antiguos ahora, la espera de la prueba puede cubrir casi todo el tiempo del resumen. Si la herramienta genera tanta salida que el uso salta directamente al 96 %, perdemos esa oportunidad.

Es el mismo problema de planificación que vimos en [Cómo iniciar la inferencia antes de que se active el sandbox](/blog/es/starting-inference-before-the-sandbox-wakes/), con una restricción más: el historial que estamos resumiendo puede cambiar antes de que llegue el resultado.

Con la compactación en segundo plano activada, Harness puede congelar un prefijo completo a partir del umbral del 90 %. Deja en el sufijo la petición saliente y cualquier lote de herramientas que cruce el límite. Si hay un tope de peticiones, debe quedar margen para al menos dos. Por debajo del 95 %, el trabajo en primer plano puede continuar una vez admitida la operación. Al alcanzar el umbral de bloqueo, espera a una operación compatible o recurre a la compactación síncrona si no hay ninguna en curso cuyo resultado pueda aprovechar.

### Un segundo de resumen sin otras tareas en paralelo

Partimos de 20 turnos y una ventana de contexto de 10 000 tokens. Un modelo programado para la prueba tardaba `G = 1,000 ms` en devolver el resumen. Repartimos el trabajo previsto en primer plano `W` entre una herramienta y un paso del modelo. En el caso sin solapamiento, la primera comprobación ya daba un 96 %. Usamos el bucle real de Harness y el operador local en segundo plano con SQLite. Para cada modalidad y punto de medición hicimos un turno de calentamiento y medimos cinco.

La espera añadida es la duración del turno menos la mediana de la misma secuencia en primer plano con la compactación desactivada. `max(0, G − W)` estima qué parte de la generación aún tiene que esperar la tarea en primer plano.

| W (ms) | Generación sin solapar (ms) | P50 del turno de referencia (ms) | P50 añadido en modo síncrono (ms) | P50 añadido en segundo plano (ms) |
| -----: | --------------------------: | -------------------------------: | --------------------------------: | --------------------------------: |
|      0 |                       1,000 |                            31.65 |                          1,018.27 |                          1,033.67 |
|    500 |                         500 |                           582.22 |                          1,038.11 |                            492.00 |
|  1,000 |                           0 |                         1,069.51 |                          1,020.89 |                             28.30 |
|  1,500 |                           0 |                         1,640.77 |                            997.94 |                             18.01 |

Sin solapamiento, la vía en segundo plano consultó el estado almacenado y acabó recurriendo a la compactación síncrona. Costó 15,40 ms más. Con 1500 ms de trabajo útil, la espera añadida bajó a 18,01 ms. Introducir a propósito otra pausa de medio segundo para llegar a ese valor saldría caro: el turno completo tardó 1658,78 ms, frente a los 1097,81 ms con `W = 1,000`.

![El trabajo de las herramientas en primer plano se solapa con la generación del resumen hasta el umbral de bloqueo](compaction-overlap.svg "Figura 6. El trabajo útil puede absorber el tiempo de generación. Si se cruzan los dos umbrales de golpe, todo el resumen queda en la ruta crítica.")

Medimos por separado los pasos de coste fijo en 30 pruebas. Congelar el prefijo, adquirir el bloqueo del sistema operativo y registrar la admisión llevó 11,68 ms de mediana. Tras publicar los objetos, preparar el cierre de la operación y seleccionar el punto de control llevó 7,43 ms. Las dos medianas suman 19,11 ms y dan una idea del coste de gestión que queda. Los tiempos de los turnos incluyen variaciones de planificación y de la referencia. Por eso la diferencia entre dos medianas puede quedar algo por debajo de los 500 ms de generación sin solapar que predice el cálculo.

### El resumen puede llegar después de que termine la ejecución que lo pidió

La política básica de Harness y las revisiones de agentes de Service desactivan por defecto la compactación en segundo plano. Harness UI la activa para los nuevos hilos raíz nativos que tienen habilitada la compactación. Ambos sistemas permiten una operación pendiente de cierre por hilo. Su identidad incluye la longitud del prefijo y un hash para que la siguiente ejecución pueda decidir si un resumen ya generado aún es válido.

Supongamos que una ejecución actualiza sus instrucciones de sistema después de que la anterior haya pedido un resumen. Para calcular el hash se excluyen únicamente las entradas de tipo `SystemPromptPart`. Se conservan las posiciones de los mensajes y el orden de las demás partes. Si el usuario cita las instrucciones antiguas, su texto sigue contando. Modificar un resultado de herramienta anterior cambia el hash. Añadir el resultado de otra prueba después del límite deja el prefijo intacto.

Si hay coincidencia, el resumen sustituye al prefijo con la consiguiente pérdida de detalle y a continuación se conservan los mensajes más recientes. Estos mantienen su significado, pero un `provider_response_id` antiguo podría volver a vincular la siguiente petición con una conversación remota que aún contiene el prefijo descartado. Harness borra esos identificadores, los de conversación y los marcadores antiguos de compactación del proveedor. Conserva el texto legible de resúmenes anteriores.

En local, el generador mantiene un [bloqueo de archivo del sistema operativo por operación](https://github.com/converge-ai-labs/agent-foundation/pull/2408). Si una fila está en estado `running` y su bloqueo está libre, la generación se ha interrumpido. Cuando ya no hay consumidores ni generadores activos en el hilo, los resultados sin recoger pueden caducar a los siete días de `created_at`. En Service, la fila de `compactions` tiene su propia concesión renovable, independiente de la ejecución que inició el trabajo. En un hilo inactivo, el resultado sin consumir puede caducar a los siete días de `completed_at`. Si desaparece el responsable de la generación, ninguno de los dos sistemas repite su petición.

El resultado se consume cuando se selecciona el punto de control correspondiente. Service lo hace en la misma transacción que verifica la concesión. En local, cambiamos las instrucciones entre ejecuciones, aplicamos el resultado disponible y provocamos un conflicto de CAS al actualizar el punto de control vigente. La transacción se revirtió y el resultado siguió en estado `ready`. Al repetir la selección, funcionó. En total solo generamos un resumen. [Otra prueba del historial](https://github.com/converge-ai-labs/agent-foundation/blob/74eebcdb9/packages/a13n-harness/tests/test_background_compaction.py) cambia las instrucciones de sistema tipadas mientras se intercalan otras tareas y comprueba que tanto las instrucciones actuales como cada entrada intermedia se conservan exactamente una vez.

## La respuesta a Detener espera detrás del registro de compilación

El sandbox recibe `process.kill` y puede incluso ejecutarlo mientras quien pulsó Detener sigue esperando. La petición viaja hacia el sandbox. La respuesta vuelve por la conexión TCP en el mismo sentido que la salida. Una cola de prioridad en el demonio permite adelantar la respuesta al siguiente bloque, pero no a dos megabytes que el kernel ya ha aceptado.

[Cómo se ejecuta un comando en un entorno de ejecución](/blog/es/how-an-execution-environment-runs-a-command/) sigue el recorrido del comando por esa conexión. Para ver dónde se forma la cola, pensemos en una transferencia con crédito para ocho bloques de 64 KiB cada uno. A 4 MiB/s se tarda 125 ms en vaciar una ventana completa. Cuatro flujos pueden colocar 2 MiB por delante de la siguiente respuesta, cerca de medio segundo de transmisión.

### Cuatro confirmaciones con garantías distintas

El demonio en Rust cuenta los bytes de datos binarios de todos los flujos del WebSocket inverso, incluidas las cabeceras de trama y los selectores. En la versión original, cuando una trama hacía que el lote alcanzara o superara los 64 KiB, el escritor enviaba un Ping y esperaba al Pong correspondiente para enviar más datos. El lector sigue recibiendo peticiones mientras hay una escritura pendiente y las respuestas de control pueden pasar mientras esperan los datos. Cuando los datos ya se pueden enviar, `MAX_CONTROL_BURST = 8` les da paso tras ocho mensajes de control consecutivos.

| Señal                         | Qué puede deducir el emisor                                                                                                          |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Pong de WebSocket             | La capa de transporte del otro extremo ha llegado al Ping después de los bytes anteriores. La aplicación puede seguir procesándolos. |
| `CREDIT` de EIP               | El receptor ha consumido un bloque de este flujo y ha avanzado su posición acumulada. Se libera una de las ocho plazas.              |
| `END_ACK` en una subida       | El receptor ha cerrado la copia provisional. Quien lea el destino sigue viendo el archivo anterior.                                  |
| `file.commit_writer` correcto | El demonio ha comprobado el número de bytes, el hash y la política del destino, y ha publicado la copia completa de forma atómica.   |

La diferencia importa al desconectarse. Si la limpieza de la sesión se adelanta a la aceptación de la solicitud de confirmación, puede eliminar la copia provisional. Si se acepta primero la confirmación, la limpieza debe dejarla intacta. Si a partir de ese momento falta la respuesta, hay que comprobar el resultado. Un Pong no indica qué archivo es visible ahora.

### El coste de un viaje de ida y vuelta en un enlace lento

Instalamos en la interfaz de bucle local un proxy que limitaba el caudal a 4,0 MiB/s y variamos el tiempo de ida y vuelta (RTT). El cliente real de Python leía hasta el final uno o cuatro flujos de `file.open_reader` y enviaba sondeos `environment.readiness` secuenciales con una pausa de 30 ms. Los sondeos usan la clase `reconcile` y `process.kill` usa `control`. Ambas respuestas comparten el socket de salida. Medimos la espera con cuatro conexiones por punto, escalonando el primer sondeo y excluyendo los iniciados en los últimos 100 ms de la transferencia cuando ya había muestras anteriores.

En el demonio original, transmitir un lote de 64 KiB llevaba unos 16 ms. Con un RTT de 50 ms, el escritor pasaba después unos 50 ms más esperando al Pong. Un flujo alcanzó 0,840 MiB/s. Cuatro flujos compartían el mismo ciclo de envío y espera y juntos alcanzaron 0,856 MiB/s.

En [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) sustituimos la única plaza para un Ping por una cola FIFO (`VecDeque`). El escritor empieza con espacio para dos lotes y puede enviar el segundo antes de recibir el primer Pong. La ventana varía entre 1 y 16 lotes de 64 KiB. El escritor lleva la cuenta tanto de los Ping como de los bytes reales pendientes de confirmación. Con la ventana máxima deja de admitir datos al llegar a 1 MiB. Como mucho, una trama que ya esté en tránsito puede rebasar ese límite.

El escritor estima la demora en cola como `sample_rtt − min_rtt`. Si la ventana está llena y la demora no supera los 20 ms, añade una plaza. Por encima de 35 ms quita una. Un RTT más bajo reduce de inmediato el valor de referencia. Para adaptarse a una ruta más lenta, `MinRtt` puede elevar la referencia con la muestra más baja de una ventana de 10 segundos entre los Ping enviados sin ningún Ping anterior pendiente. Una cola persistente de lotes enviados en cadena no basta por sí sola para elevarla.

El [RFC 6455 §5.5.3](https://www.rfc-editor.org/rfc/rfc6455.html#section-5.5.3) permite al otro extremo enviar un único Pong en respuesta al último de varios Ping pendientes. Por eso, al recibir el Pong correspondiente se dan por confirmados ese Ping y todos los anteriores. El plazo de 20 segundos se cuenta desde el Ping pendiente más antiguo.

![Cuatro etapas de confirmación desde el Pong de WebSocket hasta file.commit_writer, con la latencia de los sondeos de disponibilidad y el caudal de cuatro flujos a 2 ms y 50 ms de RTT](websocket-backpressure.svg "Figura 7. Cuatro señales distinguen el vaciado del socket de la publicación atómica. Con 50 ms de RTT, encadenar lotes de 64 KiB multiplica por 2,69 el caudal de cuatro flujos y mantiene en 77,17 ms el P50 de los sondeos de disponibilidad.")

Comparamos compilaciones de producción de `a13n-envd` sobre el mismo enlace de 4,0 MiB/s. Dos servidores de prueba funcionaban sin límite global por conexión: uno conservaba el crédito de ocho bloques por flujo y el otro enviaba datos sin pausa. Con 2 ms de RTT enviamos 4 MiB por un flujo o 2 MiB por cada uno de cuatro flujos. Con 50 ms redujimos los tamaños a la mitad. El caudal es la mediana de la tasa agregada. Las dos últimas columnas corresponden al mismo sondeo de disponibilidad bajo carga.

|   RTT | Flujos | Caudal antes → después (MiB/s) | P50 del sondeo antes → después (ms) | P50 del sondeo, solo crédito / envío continuo (ms) |
| ----: | -----: | -----------------------------: | ----------------------------------: | -------------------------------------------------: |
|  2 ms |      1 |                  2.970 → 3.373 |                       11.34 → 33.06 |                                  129.47 / 1,053.45 |
|  2 ms |      4 |                  2.934 → 3.359 |                       11.51 → 45.71 |                                  552.66 / 2,117.26 |
| 50 ms |      1 |                  0.840 → 2.063 |                       53.25 → 73.49 |                                    131.88 / 565.62 |
| 50 ms |      4 |                  0.856 → 2.302 |                       53.33 → 77.17 |                                  548.00 / 1,136.69 |

Con 50 ms de RTT, encadenar los envíos multiplicó el caudal por 2,46 con un flujo y por 2,69 con cuatro. El coste se aprecia mejor en el enlace de menor latencia. Con cuatro flujos, la mediana del sondeo subió de 11,51 a 45,71 ms, aún muy por debajo de los 552,66 ms con solo crédito y los 2117,26 ms con envío continuo. Como los sondeos eran secuenciales, una respuesta lenta retrasaba la siguiente muestra. Esas dos últimas medianas corresponden a 16 y cinco sondeos, respectivamente.

A 20,0 MiB/s con 50 ms de RTT, el producto del ancho de banda por el retardo es de 1 MiB. Transmitir un lote lleva 3,125 ms. Esperar otros 50 ms después de cada lote impone al diseño original un máximo teórico de `0.0625 MiB / 0.053125 s ≈ 1.176 MiB/s`. Medimos el escritor con envíos encadenados en ese enlace:

| Flujos | Transferencia por flujo | Máximo con un lote (MiB/s) | Caudal con envíos encadenados (MiB/s) | P50 del sondeo (ms) |
| -----: | ----------------------: | -------------------------: | ------------------------------------: | ------------------: |
|      1 |                   8 MiB |                      1.176 |                                 6.643 |               54.66 |
|      4 |                   4 MiB |                      1.176 |                                10.017 |               76.48 |

### Dejar sitio para la respuesta en cada salto

Service retransmite tramas binarias entre Worker y Control mediante un par de Redis Streams. Cada sentido tenía ocho plazas, justo las que permite EIP para bloques de datos. Por ese canal también pasan las tramas de vinculación y de finalización. Si llegaba una novena trama antes de que el lector liberara una plaza, el productor entraba en pausa durante 20 ms.

En [#2590](https://github.com/converge-ai-labs/agent-foundation/pull/2590) ampliamos la capacidad de `StreamPair` de 8 a 10 tramas por sentido (`EIP_TRANSFER_WINDOW_CHUNKS + 2`). Así caben un `ATTACH` y ocho `CHUNK`, u ocho `CHUNK` y un `END`, sin esa pausa adicional. La capacidad de la cola y las reglas del protocolo cumplen funciones distintas: el emisor sigue esperando a recuperar el crédito pendiente antes de enviar `END`.

Antes, cada trama en cola suponía tres viajes de ida y vuelta a Redis: comprobar la titularidad, leer y confirmar. Ahora un único script de Lua, `_TAKE`, comprueba el propietario y las claves de ambos flujos, renueva su caducidad, lee la siguiente trama tras el cursor, comprueba su tamaño y la elimina, todo de forma atómica. Si el flujo está vacío, se sigue usando una llamada bloqueante a `XREAD` seguida de una confirmación aparte. Medimos la retransmisión por separado con una instancia real de Redis 7 y cuatro subidas por caso.

| Enlace con Redis                         | Subida | Caudal antes → después (MiB/s) | Factor |
| ---------------------------------------- | -----: | -----------------------------: | -----: |
| Bucle local, unos 0.15 ms de RTT         |  8 MiB |                  46.26 → 59.23 |  1.28× |
| Enlace simulado entre zonas, 2 ms de RTT |  4 MiB |                    3.84 → 5.90 |  1.54× |

Una petición también necesita una plaza antes de llegar al socket. El cliente, el enrutador de Service y el demonio en Rust usan los mismos cuatro valores de `AdmissionClass`. `ordinary` cubre tareas como iniciar comandos. `keepalive` y `control` tienen capacidad reservada para mantener activas las sesiones y detener el trabajo. `reconcile` puede usar la capacidad ordinaria y recurrir a una reserva para consultar el estado. El enrutador de Service reserva dos, ocho y cuatro plazas respectivamente para esas tres clases. La sesión de Python tiene plazas independientes para el ciclo de vida, cuatro de control y dos de conciliación. Si en un solo salto la cola ordinaria llena bloqueara todas las peticiones, de poco servirían las reservas de los demás.

Lo mismo ocurre con el tamaño codificado. En Service, el valor predeterminado de `client_environments.message_bytes` es `M = 4 MiB`. Una petición enrutada cambia de forma cuando Control reescribe el identificador JSON-RPC y, en algunos casos, añade un plazo de espera. La respuesta también cambia en el camino de vuelta.

| Salto                                    | Límite en bytes                         | Motivo de la diferencia                                                                                                                         |
| ---------------------------------------- | --------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| Petición de Worker                       | `min(M, native limit) − 64`             | Se dejan 64 bytes para el reenvío. Lo habitual es `M − 64`.                                                                                     |
| Envoltura de Redis                       | `M + 8,192`                             | Añade metadatos de enrutamiento alrededor del mismo mensaje interno.                                                                            |
| Respuesta retransmitida                  | `max(4,096, B − 32)`                    | `B` es el menor de los límites de respuesta local y solicitado. Se restaura el identificador del solicitante y se vuelve a comprobar el tamaño. |
| Trama binaria de Service                 | `min(1 MiB, native frame limit)`        | Además de los datos, se cuentan la cabecera de 24 bytes, la sesión y el identificador del recurso.                                              |
| Escritura de texto en la propia petición | `min(1 MiB, max_request_bytes) − 4,096` | Se deja espacio para la envoltura de control y se comprueban la codificación UTF-8 y los escapes de JSON.                                       |

Si está disponible `file.open_writer`, las escrituras de texto más grandes pasan a usar bloques binarios de 64 KiB. `append` conserva el método de texto porque este valida el prefijo existente. Pasar a añadir datos binarios de forma implícita cambiaría el criterio de validez de un archivo de texto.

## ¿Qué debe terminar antes de dar el siguiente paso?

| Operación                                    | Dónde se acumula el trabajo                                                                            | Qué hay que coordinar                                                                                            | Coste que aceptamos                                                                                                            |
| -------------------------------------------- | ------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Abrir y guardar el historial                 | Índice de turnos y páginas de contenido                                                                | Elegir intervalos del directorio y páginas de contenido del mismo origen                                         | Guardar un turno activo largo aún exige recorrerlo entero                                                                      |
| Reutilizar una página                        | Recorrido desde la raíz de visualización hasta los campos por el directorio y las páginas de contenido | Serializar la actualización de fechas de archivos antiguos y el borrado con un mismo bloqueo de alcance limitado | Las dos observaciones retrasan la recuperación de espacio y los barridos elevan los percentiles altos de latencia de escritura |
| Registrar el trabajo local                   | Escritor único de SQLite                                                                               | Notificar el resultado tras confirmar la transacción externa                                                     | Lotes más largos y lecturas simultáneas más lentas                                                                             |
| Supervisar ejecuciones                       | Espera de conexiones y bloqueos de fila                                                                | Reservar conexiones y verificar la concesión al confirmar                                                        | Más conexiones y procesamiento de filas por lote                                                                               |
| Sustituir el contexto                        | Generación del resumen                                                                                 | Comprobar que el prefijo coincide y cerrar la operación con el punto de control seleccionado                     | Pérdida de detalle en el historial y escaso beneficio si el uso salta de golpe                                                 |
| Detener un proceso durante una transferencia | Socket compartido y retransmisión binaria                                                              | Limitar los bytes sin confirmar entre todos los flujos y extraer las tramas de la cola de forma atómica          | Una ventana mayor aumenta el caudal a costa de esperar más por las respuestas de control                                       |

Cuando leer 64 elementos lleve segundos, cuenta los bytes que hacen falta para localizarlos. Si un latido de seis sentencias agota el plazo, comprueba si llegó a obtener una conexión. Cuando Detener tarde en responder, registra tanto la hora de llegada de la petición como la de salida de la respuesta. Cada par de mediciones distingue el trabajo solicitado del que había por delante en la cola.
