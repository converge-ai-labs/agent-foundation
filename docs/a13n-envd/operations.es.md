---
title: Administrar sesiones y salida retenida
sidebarTitle: Sesiones y salida
description: Gestiona el ciclo de vida de las sesiones de Envd, los tiempos de inactividad, las épocas de reconexión, la capacidad de salida retenida y las transferencias por bloques.
---

Abre una sesión por cada ámbito de trabajo, lee la salida que necesites y cierra la sesión al terminar. Cada sesión posee sus comandos, transferencias, salida retenida e historial de operaciones. Un mismo daemon atiende varias sesiones; el lanzador gestiona el ciclo de vida del daemon.

## Comprobar que la sesión esté lista

1. Crea el directorio padre privado de ejecución y configura el [daemon](configuration.md): identidad del dispositivo, directorio de trabajo predeterminado, política de ejecutables, límites y canal de transporte.
2. Inicia el daemon e inicializa una conexión al dispositivo. La inicialización devuelve el descriptor del dispositivo sin abrir una sesión.
3. Consulta los métodos y los límites del descriptor. Explora los directorios del dispositivo si necesitas elegir un directorio de trabajo.
4. Abre una sesión con ese directorio y los métodos requeridos. Espera a que esté lista antes de enviar operaciones.
5. Guarda juntas la generación del dispositivo, la identidad de la sesión y las confirmaciones de operación para que las lecturas y conciliaciones posteriores se refieran al mismo trabajo.

Usa el mecanismo de mantenimiento de sesión para conservar activo su ámbito. De forma predeterminada, la sesión caduca tras una hora de inactividad y no tiene duración máxima; consulta la política efectiva en el descriptor. Para volver a vincularte a la misma sesión, solicítalo de forma explícita con la misma generación y una época de propietario más reciente antes del vencimiento. Cuando vuelvas a conectar el transporte, vincula explícitamente las sesiones que sigan retenidas mediante sus descriptores guardados.

Cierra la sesión al finalizar su ámbito. La limpieza conserva las demás sesiones y los archivos del espacio de trabajo. Las cuotas de admisión de sesiones y las cuotas totales del dispositivo limitan la concurrencia. Si la limpieza falla, la sesión sigue ocupando capacidad hasta que se confirme su liberación.

El directorio de trabajo define las rutas predeterminadas. El acceso a otras rutas del dispositivo depende de la cuenta de ejecución y de los permisos del sandbox. Usa cuentas, contenedores o sandboxes externos separados para cargas de trabajo que no confíen entre sí. Consulta [Límites de ejecución](isolation.md).

El [cliente EIP de Python](python-client.md) administra sesiones con alcance delimitado e incluye una tabla de métodos. Configura por separado los tiempos de espera del cliente y del daemon.

## Reiniciar tras instalar una versión

Ejecuta `a13n-envd daemon` bajo un gestor de servicios externo y pídele que lo reinicie tras la instalación. Usa `a13n-envd supervise` si el despliegue no dispone de un gestor de servicios fiable. A lo largo de su vida, el supervisor nativo reemplaza un daemon que haya terminado hasta tres veces, con esperas crecientes de uno, dos y cuatro segundos. Si el operador lo detiene, drena y limpia el proceso hijo bajo su control sin reemplazarlo. El proceso que invoca stdio conserva el control de ese transporte.

El supervisor finaliza con un error y su endpoint local de reinicio deja de estar disponible si se agotan los tres reemplazos por fallos o si, después de drenar el daemon anterior, un reinicio aceptado no confirma la identidad del hijo nuevo. Revisa el registro de arranque del lanzador o del sistema invitado, corrige el fallo y pide al gestor de servicios o al lanzador del contenedor que cree un proceso `a13n-envd supervise` con los mismos argumentos de confianza, estado de instalación, archivos de credenciales y espacio de trabajo. Esto restablece el cupo de reemplazos; `a13n-envd restart` no puede recuperar un supervisor que ya terminó. Comprueba que EIP responda con autenticación y abre sesiones nuevas antes de continuar. Si el proveedor no puede reiniciar el destino, usa su procedimiento explícito para sustituir la instancia.

Después de instalar de forma atómica una versión en la ruta original del ejecutable, solicita desde la misma cuenta un reinicio a la versión indicada:

```sh
a13n-envd restart --runtime-dir /run/a13n-envd-state --version 0.12.0
```

El directorio de ejecución toma por defecto el valor de `A13N_ENVD_RUNTIME_DIR`. El comando comprueba la versión instalada antes de detener el daemon anterior. Si la versión seleccionada ya está en ejecución, la operación se completa sin reiniciar de nuevo, de modo que puedes repetirla si se pierde la confirmación. Un reinicio explícito no consume ni restablece el cupo de sustituciones por fallo. La confirmación de reinicio verifica que la versión compilada del hijo coincide con la solicitada. Comprueba también que EIP responda con autenticación antes de enviar operaciones.

El host se encarga de descargar el archivo, verificar su suma de comprobación e instalarlo. Al reiniciar se crea una generación nueva del daemon y se cierran todas las sesiones y procesos anteriores, así como su salida retenida. Se conservan la identidad del dispositivo, las credenciales y los archivos del espacio de trabajo. Una sesión nueva no reproduce comandos ni recupera identificadores anteriores. Un reinicio nativo del daemon mantiene en ejecución el lanzador externo del escritorio y la pantalla; un gestor externo aplica el ámbito de su servicio.

Si al cerrar la sesión se indica que quedó incompleta la limpieza de directorios privados, conserva el directorio de ejecución del dispositivo. Al reiniciar, Envd usa los registros de la generación anterior para verificar y eliminar los directorios de worker restantes. Si un directorio fue sustituido, detiene la recuperación y lo señala para su inspección.

**Recuperación de sesiones por HTTP.** Antes de desplegar el Host que necesita identificar al daemon que responde, actualiza los daemons Envd preinstalados a una versión compatible que incluya esa identidad cuando la sesión no exista o haya caducado. Espera a que termine el trabajo activo antes de reiniciar. Con Envd 0.12.0 por HTTP, todavía puedes volver a conectar una sesión activa y confirmar un cierre correcto. Si una respuesta posterior indica que la sesión no existe o ha caducado, el vínculo anterior queda sin resolver: no se puede abrir un reemplazo ni completar la retirada. Si la ruta HTTP cambió y la sesión original sigue activa, restaura la ruta y vuelve a intentarlo. De lo contrario, usa el procedimiento de restablecimiento del Host si está disponible, o utiliza un vínculo nuevo para el trabajo nuevo. Un daemon reiniciado pertenece a una nueva generación y no puede confirmar la pérdida por la anterior. El stdio de confianza y una única conexión WebSocket inversa aceptada todavía pueden usar respuestas antiguas de la generación original.

## Planificar la capacidad de salida antes de iniciar el daemon

Calcula la capacidad de salida para todos los comandos concurrentes y para el historial retenido. Estos son los valores predeterminados del daemon independiente:

| Límite                                | Valor predeterminado |
| ------------------------------------- | -------------------- |
| Vista previa en línea                 | 2 MiB                |
| Cada flujo stdout o stderr            | 256 MiB              |
| Búfer de salida por sesión            | 1 GiB                |
| Búfer de salida total por dispositivo | 4 GiB                |

Cada comando reserva capacidad de stdout y stderr antes de arrancar. Con estos valores, un par activo reserva 512 MiB. Dos pares pueden llenar el búfer de 1 GiB de una sesión antes de considerar cargos adicionales, y los registros retenidos dejan menos espacio. Reduce la capacidad máxima de salida retenida para reservar menos memoria.

Si el inicio indica que el daemon está ocupado, revisa las reservas de salida y la ocupación del búfer retenido. Libera las observaciones que ya no necesites, aumenta la cuota o reduce el límite por flujo. Mantén `spool >= 2 * per_stream` y `preview <= per_stream`. Si falta espacio, el daemon puede liberar historial completado apto para limpieza; el trabajo en curso mantiene su reserva.

Configura estos límites en la configuración que inicia el daemon. Local Envd en Python aplica sus propios valores predeterminados de vista previa y contenido de archivos a través de los [campos de ejecución](../environments/configuration-reference.md#localenvdlaunchconfiguration) del host. Docker nativo tiene límites de salida propios; si en Docker seleccionas explícitamente Envd como método de ejecución, se aplican los límites del daemon.

## Vista previa, bytes retenidos y finalización

El resultado de un comando puede incluir una vista previa y una referencia a los bytes retenidos. Para recopilar la salida:

1. Conserva la referencia de salida devuelta, junto con los campos de rango, finalización y truncamiento.
2. Lee páginas de tamaño acotado a partir de esa referencia. Continúa con el siguiente desplazamiento o cursor devuelto en cada lectura. Las lecturas sucesivas no eliminan el contenido retenido.
3. Comprueba tanto si el productor terminó como si llegaste al final de los datos retenidos. El comando puede terminar antes de que leas todos esos bytes, y un productor activo puede escribir más después de que alcances el final actual.
4. Verifica por separado que el contenido esté completo. Llegar a EOF no recupera los bytes omitidos por un límite de retención.
5. Copia la salida importante a archivos de la aplicación o a registros duraderos y libera las observaciones de proceso y salida que no necesites con los métodos EIP correspondientes.

La inspección del proceso muestra su estado sin adjuntar la salida ni restablecer el cupo de retención. Liberar observaciones y terminar un comando activo son operaciones distintas. El búfer privado y la conexión activa son recursos temporales de ejecución; guarda los puntos de control duraderos del agente en el almacenamiento del host.

## Transferencias y comandos con resultado incierto

Finaliza cada transferencia de archivo con una confirmación explícita del escritor y comprueba el resultado. Cerrar o abandonar el escritor descarta los datos sin confirmar. Conserva la confirmación de la operación para distinguir si no se envió, si se completó o si el resultado es incierto.

Tras un tiempo de espera agotado o una pérdida de transporte, concilia la operación original si su clase de reproducción lo permite. Si se pierde la confirmación, comprueba el estado del archivo o proceso de destino antes de reintentar. Volver a lanzarla como una operación nueva puede repetir el efecto.

Comprueba la sesión y la generación del dispositivo antes de reutilizar identificadores. Una nueva generación invalida los identificadores y selectores de salida ligados a la anterior aunque el destino remoto del proveedor siga existiendo. El estado guardado del proveedor identifica el destino, pero no reconstruye la salida descartada ni recupera todos los comandos.

Usa la interrupción de ejecución del producto para detener una ejecución, el cierre de sesión para terminar su ámbito y la limpieza del lanzador para detener el daemon bajo su control. Después de una interrupción abrupta, comprueba el resultado para confirmar la limpieza.

## Diagnosticar los fallos en la capa correspondiente

| Síntoma                                              | Qué comprobar                                                                                                                  |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Inicialización o admisión de sesión ocupada          | Capacidad de sesiones del dispositivo, cuotas totales, limpieza pendiente y vencimiento por inactividad                        |
| Falta un método obligatorio                          | Selección de métodos obligatorios, identidad efectiva de ejecución y política de ejecutables                                   |
| Ocupado o error de cuota antes de iniciar un comando | Reserva para el par de flujos y ocupación del búfer retenido                                                                   |
| Vista previa parcial                                 | Referencia e intervalo devueltos y evidencia de finalización del productor                                                     |
| Acceso a archivos o a comandos denegado              | Identidad efectiva de ejecución, permisos del sandbox y [límite externo del host](isolation.md)                                |
| Resultado de comando o escritura desconocido         | Confirmación de la operación original y clase de reproducción y conciliación; evita volver a enviarla como una operación nueva |
| Destino remoto no disponible                         | Acceso al proveedor o backend e identidad exacta del destino guardado                                                          |

Comprueba con EIP si el dispositivo está listo. El transporte HTTP de EIP ofrece rutas autenticadas de control y transferencia. Para verificar que el despliegue siga activo, habilita explícitamente la [sonda de estado](configuration.md#optional-health-probe), que opera por separado. En stdio, escribe los diagnósticos fuera del stdout del protocolo. Consulta [Configuración](configuration.md) para los ajustes de transporte y arranque.
