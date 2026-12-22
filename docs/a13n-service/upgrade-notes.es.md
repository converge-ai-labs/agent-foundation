---
title: Notas de actualización de Service
description: Consulta los pasos de migración por versión, la transición ante cambios incompatibles y la conversión de datos para actualizar un despliegue existente de Service.
---

Usa esta página para actualizar un despliegue existente de Service. Las instalaciones nuevas ya usan el esquema y los contratos vigentes. Elige las transiciones que correspondan a las versiones de origen y destino, sigue el [procedimiento de copia de seguridad y migración](operations.md) y mantén cerrada la admisión de nuevas tareas hasta confirmar que los datos, los workers y los clientes sean compatibles. Conserva el registro de las operaciones externas cuyo resultado no se conozca para poder conciliarlas.

## Actualizar a 1.0

Si actualizas desde `0.x`, revisa las dos imágenes antes del despliegue:

- **Service:** Usa una imagen de la versión `1.0.1` o posterior. A partir de `1.0.1`, la compilación de la imagen fija las dependencias de Python de terceros a las versiones del archivo `uv.lock` de cada versión de Service.
- **Sandbox de Docker:** Las instancias nuevas sin imagen explícita usan la [imagen de sandbox de Envd `1.0.0`](environments.md#docker-image-versions). Revisa las etiquetas o los digests que hayas fijado. Las instancias existentes conservan su imagen hasta que las vuelvas a crear.

Consulta las secciones siguientes según las funciones que uses. Por ejemplo, revisa los [precios de los modelos](#model-pricing-cutover) antes de programar la parada y las [firmas de webhooks](#webhook-signatures) antes de cambiar los receptores.

## Transición al nuevo sistema de precios de modelos

Para actualizar a una compilación que incluye los modos de precios de modelos (revisión de base de datos `b684f589e53b`), programa una ventana de mantenimiento. Cierra la admisión, deja que terminen las ejecuciones activas y detén todos los procesos `all`, `control` y `worker` de la versión anterior. Ejecuta una vez la migración con la compilación de destino y arranca solo réplicas de esa compilación. Con el nuevo esquema, los procesos de escritura anteriores no pueden crear modelos y algunas actualizaciones de precios fallan.

Las tarifas personalizadas existentes se conservan. De forma predeterminada, los modelos sin una tarifa guardada pasan a usar la del catálogo de su proveedor si está disponible. Revisa la lista **Models** y selecciona **None** para los modelos que deban seguir sin estimación de costos. Los costos históricos no cambian.

## Despliegue de la función en tiempo real

En los despliegues con roles separados, ejecuta el job de migración de la compilación de destino, actualiza de forma gradual **todas** las réplicas `worker` y después las réplicas `control`. Antes de iniciar las nuevas réplicas de control, confirma que ningún worker anterior pueda seguir tomando ejecuciones. Al actualizar desde una compilación sin soporte en tiempo real, el job de migración crea las tablas de tickets y llamadas en tiempo real. Las actualizaciones posteriores del transporte en tiempo real y del control de llamadas usan el mismo esquema. Consulta el [procedimiento de despliegue](operations.md#roll-out-realtime-in-split-deployments) para comprobar la disponibilidad y hacer pruebas básicas de funcionamiento.

## Despliegue de las instrucciones de memoria por módulos

La configuración guardada omite la clave opcional `modules` cuando se usan las instrucciones de archivo predeterminadas o las de una configuración predefinida. Los montajes de memoria congelados conservan su estructura anterior. Durante una actualización gradual, se pueden seguir leyendo las ejecuciones existentes que tienen memoria montada. Actualiza todas las réplicas de control y de workers antes de guardar una selección explícita de módulos o iniciar los nuevos flujos de organización. Los procesos anteriores no pueden interpretar una configuración explícita de módulos ni ejecutar las herramientas nuevas.

Antes de volver a una compilación sin instrucciones por módulos, restablece las selecciones explícitas a `modules: null` mediante la API actual y deja que terminen las nuevas tareas de organización. Conserva lectores compatibles para las ejecuciones ya aceptadas: revertir el esquema no convierte su historial de ejecución. La organización automática requiere que el propietario de la política tenga los permisos `read`, `write` y `run` tanto en el registro de permisos capturado como en los permisos vigentes. Si se revoca un permiso, el sistema registra un fallo de admisión y respeta el intervalo configurado antes del siguiente intento.

## Despliegue de las políticas automáticas de memoria

La migración agrega tablas para las políticas independientes y el registro del historial procesado correctamente. Conserva las filas de programación de los espacios de memoria, los ID de memorias y espacios, los archivos, las revisiones, las vinculaciones de sesiones y las ejecuciones aceptadas. La migración no rellena datos, no recorre el historial ni ejecuta modelos. Las claves foráneas nuevas requieren bloqueos breves en las tablas referenciadas. Los tiempos de espera de la migración limitan la espera para adquirir los bloqueos. Si la migración se revierte, se puede volver a intentar.

Actualiza todos los procesos de control y los workers antes de configurar `instructions` o `history` en una política, o de usar la automatización independiente. Al guardar, se omiten los campos nuevos sin configurar, por lo que las políticas predeterminadas conservan la estructura anterior. Los procesos anteriores rechazan los campos nuevos configurados de forma explícita. Antes de revertir la versión, deshabilita las políticas independientes, borra `instructions` y `history` de los espacios y deja que terminen las ejecuciones de organización ya aceptadas. Conserva las tablas nuevas y los lectores compatibles para el historial de esas ejecuciones. Si eliminas las tablas, perderás las políticas independientes y el avance del procesamiento del historial.

La automatización del historial requiere una lista explícita de sesiones autorizadas y una fecha y hora inicial de sellado. Las políticas existentes que solo actúan sobre archivos siguen reaccionando a los cambios guardados hasta que configures `history` de forma explícita.

## Despliegue de la búsqueda de ejecuciones

Si la actualización incorpora la búsqueda de ejecuciones, la migración agrega una columna de búsqueda con un valor vacío de forma predeterminada y crea su índice GIN de forma concurrente. No rellena el contenido histórico. Los cambios en columnas y triggers siguen requiriendo bloqueos breves de tabla. Los tiempos de espera configurados acotan la migración. Si falla la creación del índice, puedes repetirla: se eliminan los índices no válidos y se conservan los que se completaron correctamente.

Actualiza todos los procesos de control y los lectores antes de habilitar los nuevos workers. Los workers actuales escriben puntos de control en el formato 4 y leen los formatos 1–4. Los workers anteriores omiten los formatos con los que no pueden reanudar una ejecución. Si ya hay escrituras en el nuevo formato, conserva lectores, Console y workers compatibles aunque reviertas la versión. Revertir la versión de la base de datos elimina los datos de búsqueda derivados, pero no convierte los objetos guardados.

## Convierte los objetos de ejecución antiguos

Usa este procedimiento solo si actualizas desde la versión original de la vista de ejecuciones sin paginación y el comando de migración detecta punteros antiguos. La migración del esquema cambia el nombre del campo de la base de datos. La conversión se ejecuta por separado y genera números de orden para los mensajes y objetos comprimidos.

1. Deja que termine el trabajo aceptado y en curso y detén **todas** las réplicas de control y de workers.
2. Completa la migración del esquema. Si después aparece un error por objetos antiguos, queda pendiente el paso de conversión.
3. Usa los permisos del propietario de la base de datos y un directorio privado de copias de seguridad en almacenamiento persistente, fuera del repositorio. Las copias contienen datos de las conversaciones.
4. Inspecciona un lote y luego aplica la conversión:

```sh
a13n-service --config service.toml migrate-run-objects
a13n-service --config service.toml migrate-run-objects --apply --backup-dir /private/backups/a13n-run-objects
```

El comando procesa 100 ejecuciones por defecto; `--limit` acepta valores de 1 a 1000. Verifica y copia los objetos originales y los punteros de la base de datos antes de sustituir los punteros de cada ejecución. Conserva los ID, el orden y el contenido de los mensajes, la cobertura del flujo de eventos y los datos del punto de control. Omite las ejecuciones ya convertidas, por lo que puedes reanudar un lote interrumpido.

5. Repite el comando que aplica la conversión hasta que devuelva `"converted": 0`. Si rechaza algún objeto, investiga la causa antes de seguir: puede haber una limpieza de puntos de control pendiente, páginas de visualización existentes, objetos ausentes o dañados, o un historial ya truncado.
6. Comprueba que la migración del despliegue esté completa:

```sh
a13n-service --config service.toml migrate --check
```

7. Vuelve a iniciar las réplicas, abre una ejecución histórica y su lista de mensajes y continúa la conversación.

Para volver al lector anterior sin paginación, detén las réplicas y restaura juntos los punteros de la base de datos y los objetos desde la copia de seguridad. Una limpieza posterior puede eliminar los objetos originales, así que conserva la copia privada por separado.

## Herramientas internas de la plataforma

Esta transición afecta a los despliegues que usaban las antiguas herramientas internas de la plataforma expuestas mediante la API. Puede que debas reescribir por completo las configuraciones de agentes ya normalizadas, aunque las entradas de las herramientas retiradas estuvieran deshabilitadas. No hay garantía de que exista una capa de compatibilidad, de que se puedan combinar versiones distintas de control y workers, ni de que se puedan recuperar las ejecuciones antiguas. Antes del despliegue, cierra la admisión de tareas nuevas y detén el envío de tareas programadas o manuales. Deja que terminen las ejecuciones activas y resuelve las aprobaciones pendientes, las ejecuciones en espera y las operaciones externas de resultado incierto. Apaga el despliegue anterior, actualiza juntos los procesos de control y los workers, migra o vuelve a crear los datos y reabre la admisión.

## Selectores de descubrimiento de herramientas

**Cambio incompatible en Service:** sustituye cualquier entrada `environment` de `capabilities` en los grupos de descubrimiento por `files`, `shell` y `computer` (o por el subconjunto que necesites). Los operadores deben corregir las revisiones de agentes guardadas y las configuraciones congeladas de ejecuciones, bandejas de entrada y programaciones que resulten afectadas. Service no las migra ni las convierte. Las lecturas individuales o la reutilización de registros incompatibles devuelven `409 conflict` con `reason: configuration_unavailable` y el ID del recurso afectado. Las listas de revisiones de agentes, bandejas de entrada y programaciones conservan los elementos válidos e identifican los registros incompatibles en `unavailable`. Sigue `next_cursor` aunque `items` esté vacío. Los datos de cada hilo de una sesión señalan del mismo modo las ejecuciones y entradas abiertas incompatibles, para que los demás hilos se sigan actualizando. Este cambio de selectores no modifica la configuración de Harness ni la de Harness UI cuando se usan de forma independiente.

## Firmas de webhooks

Si una suscripción se creó antes de que se incorporaran las firmas de Standard Webhooks, sustituye el secreto por un valor `whsec_…` válido mediante un `PATCH` con permisos de administrador o vuelve a crear la suscripción. Las entregas antiguas que sigan en cola conservan el secreto anterior y fallan con `signing_secret_unavailable`. Volver a enviarlas no corrige el fallo. Las nuevas entregas usan el secreto de reemplazo. Los receptores usan los [encabezados `webhook-*`](webhooks.md#payload-and-signature). Ya no se envía el formato de firma anterior `X-A13n-*`.

## Transición al nuevo control de escritorio

Este cambio sustituye las API de asistencia, pausa y reanudación asociadas a cada ejecución por el control de escritorio asociado al entorno. Coordina la transición:

1. Deja de admitir tareas nuevas y solicitudes de toma de control en la versión anterior. Deja que terminen el trabajo de sus workers activos y las ejecuciones de herramientas retenidas.
2. Con la versión anterior, revoca y concilia todas las concesiones y reservas de escritorio antiguas. Completa las esperas de escritorio antiguas y reanuda las ejecuciones, o cancela la ejecución que esté a la cabeza del hilo. Conserva intactas las ejecuciones históricas ya completadas. Resuelve cualquier limpieza cuyo resultado siga sin conocerse antes de continuar.
3. Detén todas las réplicas de control y de workers de la versión anterior. Haz una copia de seguridad de la base de datos y ejecuta la migración del esquema una sola vez con el procedimiento de migración admitido. La migración se rechaza si quedan reservas activas, solicitudes de asistencia sin resolver o esperas de escritorio que puedan reanudarse.
4. Actualiza juntos los procesos de control, los workers y los clientes. Prepara los sistemas invitados de escritorio con la versión 2 del protocolo antes de habilitar el acceso humano. Los invitados existentes con la versión 1 requieren un sustituto compatible explícito o una actualización a cargo del operador. Conectarlos no los actualiza.
5. Verifica la visualización, la toma y la devolución del control en un destino preparado antes de reabrir la admisión.

En esta transición no se admiten réplicas de versiones distintas. La reversión de la base de datos se rechaza si existe historial nuevo de control o devolución que la versión anterior no puede representar. Una vez generado ese historial, aplica las correcciones sobre la nueva versión.
