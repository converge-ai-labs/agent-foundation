---
title: Bot
description: Activa el Bot persistente de la WebUI para coordinar Hilos de varios Proyectos, ejecutar listas de comprobaciones periódicas y procesar eventos de Conectores.
---

Bot es el Agente que aparece en la barra lateral de la WebUI y funciona para toda la instancia. Dale un objetivo continuo. Puede buscar o crear Proyectos, abrir Hilos de trabajo ordinarios y consultar sus resultados guardados en comprobaciones posteriores. Su conversación usa el lector, el editor y los paneles nativos de los Hilos.

## Activar y configurar Bot

1. Abre **Bot** en la barra lateral. Está desactivado por defecto. El formulario inicial tiene selectores independientes de Agente y Modelo, ambos en **Default**. El Agente sigue el valor predeterminado global. El Modelo sigue al Agente elegido.
2. Si quieres, agrega instrucciones específicas, por ejemplo, tu forma de coordinar el trabajo. Se aplican junto con las instrucciones integradas y las pautas globales de `AGENTS.md` capturadas para la Ejecución.
3. Elige **Turn on Bot**. La primera vez que puede funcionar, el servidor envía un mensaje de usuario visible que le pide explorar y explicar tu espacio de trabajo. Es una solicitud normal al Modelo y puede generar costos. Puedes seguir conversando de inmediato. La primera comprobación de Heartbeat se programa un intervalo más tarde, aunque no envíes un mensaje. Puedes cambiar los ajustes en **Settings → Bot**.

Por defecto, Heartbeat se ejecuta **cada hora**. Abrir la página no llama al modelo. La presentación inicial del espacio de trabajo se ejecuta una vez, con independencia de Heartbeat y de si hay un navegador conectado. El historial existente o un intento previo impiden que se repita tras reiniciar o reactivar el Bot. Un intento fallido queda visible; una comprobación posterior puede inspeccionar la Ejecución fallida y continuar. Para ejecutar Heartbeat, el servidor WebUI debe permanecer en marcha. Bot es compartido entre quienes tienen la clave de la instancia. Los invitados con acceso acotado no pueden usarlo. El [modo Live](live-mode.md) funciona por separado.

Incorpora estos campos al bloque `webui` existente en el YAML raíz seleccionado:

```yaml title="a13n-harness-ui.yaml — Bot"
webui:
  bot:
    enabled: true
    agent: null # Follow a native defaults.agent; a native Agent ID selects its execution settings
    model: null # Follow the selected Agent's Model; an existing Model ID overrides it
    files_enabled: null # Follow the Agent; true/false overrides this axis for Bot
    shell_enabled: null
    computer_enabled: null
    instructions: "Prefer coordinating work in project Threads."
    heartbeat_enabled: true
    interval_seconds: 3600
    connector_interval_seconds: 60
```

Bot hereda los ajustes de ejecución del Agente seleccionado: capacidades (incluidas la compactación y el traspaso), herramientas y permisos, subagentes, plugins y selecciones MCP. Para el rol, usa su política integrada y tus instrucciones opcionales de Bot. Los archivos, el shell y el escritorio nativos siguen los ajustes de `dynamic_environment` del Agente. En `webui.bot`, cada opción (`files_enabled`, `shell_enabled`, `computer_enabled`) admite `null` o puede omitirse para heredar el ajuste, o especificarse como `true` o `false` para cambiarlo por separado. Sin Agente, los valores nativos activan los tres. Siguen vigentes las listas de herramientas permitidas, los permisos y los límites del Entorno. El navegador usa el navegador del anfitrión existente cuando está habilitado. `ask_user_question` permanece desactivado; para aclaraciones, Bot usa el chat normal.

Bot usa Agentes y Modelos nativos. Un `webui.bot.agent` explícito debe nombrar un Agente nativo. Si es nulo o se omite, sigue `defaults.agent` cuando ese Agente es nativo. Un Agente ACP predeterminado global sigue disponible para Hilos ordinarios. Cuando Bot no tiene un Agente efectivo, define `webui.bot.model` para usar los ajustes de ejecución integrados. Si tiene Agente, `model` nulo u omitido sigue el Modelo del Agente y un ID explícito lo sustituye de forma independiente. Cambiar de Agente conserva el Modelo elegido explícitamente. Las referencias no válidas a Agentes o Modelos rechazan la actualización y conservan la última configuración aceptada. Sin un Modelo efectivo, Bot no puede ejecutar. Los cambios se aplican a las Ejecuciones posteriores; las ya capturadas conservan su configuración.

Heartbeat acepta intervalos de 60 a 86 400 segundos. Los intervalos de entrega de Conectores pueden ser de 1 a 86 400 segundos. Las instrucciones personalizadas admiten hasta 1 048 576 caracteres. Valida los cambios en archivos con `a13n-harness-ui config validate`.

## Coordinar el trabajo y la memoria

Bot tiene el espacio de trabajo exclusivo `bot/` junto al YAML raíz seleccionado. Con la configuración predeterminada es `~/.a13n-harness-ui/bot/`. `--config` explícito cambia ese directorio padre. Incluso al abrir un Entorno de Proyecto, Bot conserva `bot/` como directorio de trabajo predeterminado. Resuelve tareas breves y acotadas con sus herramientas nativas y delega implementaciones, investigaciones u operaciones prolongadas a Hilos de trabajo. Reserva `bot/` para listas de comprobaciones y notas de coordinación, y guarda el código en los directorios del Proyecto.

Bot puede acceder directamente a los Entornos de Proyectos configurados, sin abrir un Hilo solo para llegar a sus archivos o herramientas:

1. Usa `list_environment_targets` para descubrir los destinos capturados en la Ejecución actual.
2. Usa `open_environment_target` con el ID del destino elegido.
3. Usa las rutas virtuales devueltas para archivos y los alias explícitos para el shell o el control de escritorio. El directorio predeterminado de Bot no cambia.

Cada destino de Proyecto usa sus raíces, perfil local, Dispositivos vinculados y selección predeterminada. Bot mantiene su política de ejecución: el Agente, las selecciones MCP y las extensiones de Ejecución del Proyecto se aplican en su propio ámbito. Las conexiones solo se abren al usar el destino, así que un destino no disponible no bloquea otras tareas. Cada destino tiene su propia Sesión, incluso si varios apuntan al mismo directorio. Los cambios de configuración afectan a Ejecuciones futuras. `host-desktop` ofrece Computer Use del anfitrión si está activado y disponible. El navegador pertenece al anfitrión y funciona por separado. Los permisos y límites de las herramientas y del Entorno siguen vigentes: para operaciones con consecuencias, comprueba que exista autorización expresa.

Guarda las instrucciones que siempre se aplican al espacio de trabajo en `bot/AGENTS.md`. Si el archivo existe, su contenido se incluye automáticamente como contexto acotado en cada Ejecución de Bot, junto con el `AGENTS.md` global.

Bot administra las comprobaciones periódicas en `bot/HEARTBEAT.md`. Cada comprobación le pide que lea el archivo, si existe, y siga su lista. Bot puede crearlo y editarlo para registrar comprobaciones, prioridades y criterios de seguimiento, y quitar entradas obsoletas. También puedes editarlo. Si falta el archivo, Heartbeat sigue funcionando. Los cambios se aplican en las comprobaciones futuras según el intervalo configurado.

Para programar la ejecución de un prompt concreto en Bot, abre **Programaciones** en la WebUI y elige Bot como destino, o pide a un Agente en un chat raíz interactivo que cree la programación con `target="thread_bot"`. Puedes pedirle que liste las programaciones que coincidan o consulte su historial de Ejecuciones. Las Ejecuciones con destino a Bot enlazan al chat de Bot, donde puedes leer la conversación.

Si una herramienta en segundo plano o un subagente asíncrono termina durante una Ejecución activa de Bot, el anfitrión entrega un aviso de estado a esa Ejecución. Si Bot está en espera, el aviso no lo activa. Puede consultar el resultado guardado la próxima vez que se le permita ejecutar.

Bot puede llamar a `create_project` para registrar un Proyecto y a `create_thread` para iniciar una conversación de trabajo independiente. Usa la política compartida de Modelos para creación de Agentes (**Settings → Agents**). Crear el Proyecto, crear el Hilo, admitir la Ejecución y completar la tarea son hitos separados. Bot consulta el resultado guardado en el Hilo antes de informar que la tarea terminó.

Con memoria activada, Bot usa las herramientas de memoria existentes para el ámbito global y su propio ámbito `bot`, en `memory/bot/` junto al YAML raíz. Mantiene `MEMORY.md` como mapa breve del espacio de trabajo y conserva en archivos temáticos lo que ha aprendido de los Proyectos a largo plazo, con referencias y dudas pendientes. Cada Heartbeat revisa de forma acotada los Proyectos relevantes, nuevos o que cambiaron. Todo se guarda en la memoria existente, sin una base separada de perfiles de Proyecto ni otro proceso de extracción.

Con memoria activada, Bot descubre los IDs actuales de Proyectos y llama a `read_project_memory` según sea necesario. Lee contexto de origen acotado y de solo lectura; empieza por los índices y consulta archivos concretos cuando hace falta. Antes de abrir trabajo de un Proyecto, lo verifica y pasa su ID explícito a `create_thread`. Las notas de Bot guardan los traspasos actuales y la memoria global se reserva para preferencias que se aplican a varios Proyectos. La presentación inicial solo orienta sobre el espacio de trabajo y mantiene la memoria.

## Notas de Bot

Los Agentes mantienen un resumen de traspaso breve en Markdown por Hilo raíz ordinario. Cuando Bot está activado, los Hilos de trabajo registran pronto las tareas prolongadas, actualizan avances significativos y bloqueos, y concilian la nota antes de ceder el control. Quitan el trabajo completado o cancelado y borran la nota cuando no queda seguimiento. Un Hilo de trabajo usa `read_bot_note()`, `write_bot_note(content)` y `clear_bot_note()` para su propia nota. La nota actual y el estado activo o pausado de Bot aparecen automáticamente en el contexto del modelo. Bot puede dirigirse a las notas de Hilos raíz ordinarios y enumerar resúmenes acotados con `list_bot_notes`.

Abre **Work notes** en el panel auxiliar de Bot para ver enlaces de Hilos, Proyectos, horas de actualización y vistas previas Markdown. Expande una nota para leerla completa. El inspector de notas del Hilo ordinario también muestra su propia nota de Bot por separado de las notas de trabajo privadas. Ambas vistas son de solo lectura.

Las notas guardan objetivos, referencias, hallazgos y próximos pasos hasta 16 KiB en UTF-8. El contenido vacío borra la nota. Si el contenido es idéntico, no hay cambio. Prevalece la última escritura confirmada. Con Bot desactivado, los Agentes dejan de recibir herramientas de notas y contexto de traspaso; las notas guardadas siguen visibles en las vistas de solo lectura. Archivar un Hilo conserva su nota; una bifurcación empieza sin nota y eliminar un Hilo elimina su nota. Escribir una nota no activa a Bot. Si Bot está activo y las herramientas de notas están disponibles, el Hilo primero actualiza su nota para señalar un traspaso, resultado, impedimento o pregunta. Luego envía un solo `send_thread_message(thread_id='thread_bot', kind='report', message=...)` con información útil. El anfitrión conserva la identidad del Hilo de origen y notifica al mecanismo de entrega del Bot. Los informes quedan pendientes si Bot está desactivado, pausado, no disponible o a la espera de una decisión humana. Los Agentes supervisados informan por medio de su Coordinador. Los mensajes que Bot envía a otros Hilos incluyen indicaciones ocultas de a quién responder. Los destinatarios guardan su resultado final y, además, informan de vuelta.

## Mensajes y decisiones

El pie de página siempre muestra contexto y costo a la derecha. Los controles para inspeccionar tareas y Ejecuciones aparecen a la izquierda en modo **Debug**. Los chats ordinarios conservan su pie habitual. El indicador de contexto refleja la capacidad del Modelo capturado y los tokens de la última solicitud raíz. Si faltan metadatos de capacidad, muestra que el dato es desconocido. Los estados de conexión, los errores que requieren acción y las aprobaciones siguen visibles fuera de Debug. Los avisos genéricos de interrupción del anfitrión se pueden consultar en el diagnóstico de Debug.

Usa **Voice input** si has configurado el dictado. Bot comparte la grabadora y los ajustes de transcripción del chat normal, incluida la selección de cuenta de suscripción. Al detener la grabación se inserta una sola vez la transcripción final en tu borrador. El mensaje se envía únicamente cuando tú lo decides. Los adjuntos y la voz siguen disponibles sin Debug, incluso mientras Bot trabaja.

La conversación muestra tus mensajes, los textos del Agente, las respuestas finales y los mensajes proactivos deliberados. Los registros ordinarios usan los mismos bloques plegables de los chats normales para mostrar razonamiento visible, llamadas a herramientas, resultados y progreso en vivo, incluso después de recargar. Las instrucciones inyectadas ocultas y el contenido marcado con `display: false` siguen ocultos. Cuando recibe una entrada humana, Bot responde brevemente antes de emprender un trabajo lento y comparte avances útiles. Cada segmento de texto visible que termina marca la conversación como no leída y genera una notificación, incluidos los textos intermedios anteriores a las herramientas. La finalización no notifica otra vez el mismo mensaje. Mientras estás en `/bot`, se suprimen los avisos emergentes de Bot en la aplicación, pero se mantienen los de otras conversaciones. El estado de no leído y la disponibilidad de notificaciones Push del sistema no cambian. Los registros de trabajo, el razonamiento y los tokens en difusión no generan notificaciones por separado.

Heartbeat y otras tareas automáticas usan herramientas sin preámbulo ni narración de rutina. Bot solo informa de resultados importantes, bloqueos que se pueden resolver y decisiones que requieren tu atención. Los detalles internos de coordinación quedan en las notas y tareas. Si no hace falta responder, llama a la herramienta de salida nativa `finish_silently` para finalizar correctamente sin publicar un mensaje nuevo. Esto conserva el texto que ya se haya mostrado. La llamada y su resultado quedan ocultos tanto en vivo como en la conversación guardada. El historial de ejecución sigue disponible para inspección. Bot puede publicar explícitamente un resultado verificado, un bloqueo o una pregunta.

Resuelve las decisiones humanas directamente en la conversación de Bot. Bot tiene una única vista de chat; las acciones de notificaciones y los enlaces antiguos de sus Hilos abren ese chat. Heartbeat y los eventos externos no pueden contestar una solicitud de aprobación. El selector de paneles nativos muestra Files y Browser si están habilitados en el servidor; Bot usa la implementación de navegador que ya existe.

Bot usa el cuadro de redacción compartido habitual. Los participantes de confianza editan el mismo texto y selección de adjuntos, con presencia, sincronización y guardado del borrador en el servidor. Abrir o recargar `/bot` restaura el borrador compartido sin iniciar una Ejecución. El envío y las indicaciones en vivo esperan la sincronización y solo consumen las ediciones capturadas tras la aceptación. Las ediciones simultáneas y las entradas rechazadas quedan en el borrador. Si no puedes confirmar la respuesta a un envío, conserva el comando retenido y usa su acción explícita de reintento. El reintento reutiliza el ID, las partes en orden y la captura de la entrada, sin crear otra. Bot sigue excluido del acceso de invitados con alcance limitado. Si Bot está en espera, un mensaje nuevo inicia una Ejecución nativa de inmediato. Si está activo, el mensaje orienta de inmediato esa misma Ejecución, incluso si la inició Heartbeat o un Conector. La respuesta final aparece en la conversación. Una Ejecución en preparación, en cancelación o desactualizada puede rechazar la indicación. En ese caso, el borrador queda disponible para reenviar, sin poner el mensaje en cola ni iniciar una Ejecución de reemplazo. Sigue las actualizaciones de la conversación o consulta el resultado guardado del Hilo para verificar cuándo termina el trabajo aceptado.

## Pausar y recuperar

Usa el icono de pausa para suspender el procesamiento automático. Se siguen acumulando comprobaciones de Heartbeat, eventos seleccionados de Conectores e informes explícitos de Hilos, y puedes seguir enviando mensajes directos. La pausa conserva tanto la Ejecución en curso como el calendario de Heartbeat. Si quieres detener solo las comprobaciones y seguir recibiendo eventos de Conectores, desactiva Heartbeat por separado.

Desactiva Bot en la configuración para detener las nuevas comprobaciones y la entrega. Se conservan el historial, los ajustes, las notas y las entradas pendientes. El trabajo ya admitido y los demás Hilos continúan. La conversación pasa a solo lectura. Si lo reactivas, las entradas guardadas se pueden procesar en la siguiente oportunidad normal de entrega. Las decisiones humanas pendientes solo pueden reanudarse con Bot activo.

Una Ejecución fallida conserva su entrada y error para inspección, y la automatización sigue activa. Un Heartbeat posterior o una nueva entrada automática inicia otra Ejecución que revisa el fallo antes de continuar y evita repetir la entrada fallida o los efectos de sus herramientas. El éxito despeja el error actual y mantiene el historial de la entrada fallida. Se conserva cualquier pausa explícita. La automatización se pausa ante entradas con admisión o resultado inciertos, Ejecuciones canceladas manualmente o entradas incompletas detectadas al reiniciar el servidor. Las entradas humanas de la antigua cola se marcan como interrumpidas para que puedas comprobar posibles efectos de herramientas antes de enviar un seguimiento explícito. Bot sigue el ciclo de ejecución nativo sin un límite de tiempo propio. Al actualizar, elimina la clave obsoleta `webui.bot.run_timeout_seconds` si está presente. Los intervalos de Heartbeat omitidos se agrupan en una sola comprobación.

## Recepción de eventos de Conectores

El anfitrión dispone de almacenamiento privado para los ajustes, las credenciales y los sobres de eventos seleccionados de Conectores. Heartbeat y esos eventos comparten una bandeja automática que funciona con independencia de la actividad del Modelo. Un intento periódico de entrega agrupa de forma equitativa una comprobación pendiente y los eventos de distintos Conectores. Envía ese lote a la operación exacta de Bot o lo usa para orientarla. La aceptación nativa consume el lote de inmediato. Una decisión humana pendiente retiene la entrega.

Administra las cuentas en **Settings → Connections → Connectors** o abre una tarjeta de configuración que aparezca en una conversación. [Conectores](connectors.md) ofrece un SDK para plugins de confianza, formularios estructurados de configuración y reglas, estado privado y recepción atómica de eventos. El proveedor integrado de GitHub expone herramientas del servicio mediante la biblioteca reutilizable Remote MCP, que no agrega una entrada genérica de configuración de MCP. Los plugins que producen eventos se encargan de recogerlos y determinar las coincidencias. Las credenciales de Conectores se guardan en texto plano en la base local privada: protege el directorio de datos y sus copias de seguridad. El contenido de los eventos externos aporta contexto de tareas. Las llamadas sensibles conservan los permisos y las aprobaciones humanas configuradas.

Para integrar un cliente, consulta la [API HTTP de Bot](http-api.md#bot). Para los ajustes raíz, consulta la [referencia de configuración](configuration.md#webui-bot).
