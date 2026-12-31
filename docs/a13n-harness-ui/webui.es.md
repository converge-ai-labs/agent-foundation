---
title: Uso de la WebUI
description: Colabora con Agentes desde el navegador con el espacio de conversaciones de la WebUI, el explorador de archivos, los diffs de Git, las terminales y los Coordinadores.
---

WebUI es el entorno de trabajo de Harness UI en el navegador. Comparte la aplicación y las conversaciones guardadas con la TUI y agrega Proyectos, revisión de archivos y diffs, terminales integradas, control del navegador del anfitrión y colaboración.

| Quiero…                                                | Empezar por…                                                                                                                                |
| ------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Obtener una primera respuesta                          | [Iniciar el servidor](#start-the-server)                                                                                                    |
| Cambiar de Agente, Modelo o directorios de trabajo     | [Ajustes de Agente y Modelo](#agent-and-model-settings)                                                                                     |
| Orientar una Ejecución o responder a una decisión      | [Orientación en vivo](#tool-executions-and-immediate-steering) y [decisiones pendientes](#pending-questions-approvals-and-external-results) |
| Revisar un archivo o diff con el Agente                | [Archivos y cambios](#read-and-capture-host-files-and-git-changes)                                                                          |
| Dejar que el Agente navegue o anotar una página        | [Navegador del anfitrión](host-browser.md#browse-on-the-host)                                                                               |
| Invitar a un colaborador o coordinar Agentes           | [Acceso compartido](#share-a-thread-or-project) y [Coordinador](#work-with-a-coordinator)                                                   |
| Ejecutar la WebUI de forma remota o detrás de un proxy | [Ejecutar y reiniciar la WebUI](running-webui.md)                                                                                           |

## Iniciar el servidor

Instala Harness UI con la [guía de instalación](installation.md) y ejecuta:

```bash
a13n-harness-ui webui
```

1. Espera a que aparezca **WebUI ready** (por defecto `http://127.0.0.1:8765`) y abre el enlace de acceso que se imprimió.
2. La primera vez, conecta un Modelo en el asistente, elige **Full Control** o **Sandbox** y pulsa **Save and start chatting**.
3. Envía un mensaje breve para verificar la conexión con el modelo de extremo a extremo.

Para cambiar el puerto o desactivar el acceso a los paneles nativos del anfitrión (**Files**, **Changes**, **Terminal**, **Browser**):

```bash
a13n-harness-ui webui --host 127.0.0.1 --port 9000
a13n-harness-ui webui --no-share-computer
```

```mermaid
flowchart TB
    Browser -->|Archivos, cambios, terminal| Host[Cuenta del servidor WebUI]
    Browser -->|Enviar mensaje| App[HarnessUiApp]
    App --> Agent[Ejecución del Agente]
    Agent --> Environment[Entorno o Dispositivo elegido]

    class Browser app
    class App,Agent a13n
```

La clave de la instancia concede acceso completo al entorno de trabajo y al anfitrión. Para invitados, usa un [enlace de acceso compartido](#share-a-thread-or-project). Para identidades gestionadas y RBAC, usa [Service](../a13n-service/index.md).

## Organizar Proyectos y trabajar en una conversación

Usa el menú lateral para cambiar entre **Projects** (agrupados por directorio) y **Conversations** (lista **Recent**, sin agrupar por Proyecto).

1. Pulsa **Add project** para nombrar un Proyecto y vincular uno o más directorios del servidor.
2. Pulsa **Home** o el botón **+** del Proyecto para iniciar un chat. También puedes iniciar chats sin Proyecto.
3. Comprueba **Agent & Model settings**, escribe tu mensaje y pulsa **Send**.

### Acciones habituales en conversaciones

Haz clic con el botón derecho en una conversación de la barra lateral o abre su menú de tres puntos para acceder a las mismas acciones. La lista de chats archivados ofrece Restore y Delete junto a cada chat que admita esas acciones.

| Acción                                   | Cómo hacerlo                                                                                                                                                                                                                                                                               |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Enviar o saltar de línea                 | `Enter` envía por defecto. `Shift+Enter` inserta una línea nueva.                                                                                                                                                                                                                          |
| Adjuntar archivos                        | Adjunta, pega o arrastra archivos al cuadro de redacción.                                                                                                                                                                                                                                  |
| Buscar chats                             | Pulsa **Search** o `Cmd/Ctrl+F`.                                                                                                                                                                                                                                                           |
| Renombrar, destacar, archivar o eliminar | Abre el menú **…** de la conversación. **Delete chat** es permanente; detén primero el trabajo activo.                                                                                                                                                                                     |
| Bifurcar o crear una rama                | Elige **… → Fork conversation** o pasa el puntero por una respuesta y selecciona **Branch in new chat**.                                                                                                                                                                                   |
| Editar un mensaje enviado                | Pasa el puntero por el mensaje y elige **Edit message**. Pulsa la marca de verificación para reenviarlo en este chat.                                                                                                                                                                      |
| Recorrer el historial                    | Salta a una de las últimas 12 entradas desde la barra izquierda. Abre **Historial de entradas** para ver primero las más recientes. Selecciona **Cargar entradas anteriores** para seguir retrocediendo. En pantallas estrechas, desplázate por la conversación para mostrar el historial. |
| Revisar uso y costo                      | Abre el uso de la conversación para ver totales de tokens y costo estimado en USD por modelo.                                                                                                                                                                                              |

Editar reemplaza el mensaje seleccionado y todo lo que le sigue. Puedes conservar o quitar los adjuntos existentes mientras editas. Si hay una Ejecución activa, **Stop & send** la detiene antes de enviar el mensaje de reemplazo. Pulsa `Escape` para descartar la edición sin afectar la Ejecución.

Para enviar con `Ctrl+Enter` (`⌘+Enter` en dispositivos Apple), abre **Settings → Chats → Chat input**, cambia **Send messages with** y guarda. El ajuste se guarda como `webui.send_shortcut` en la configuración de la instancia y se aplica en todos los navegadores. En ese modo, `Enter` y `Shift+Enter` insertan una línea nueva. En dispositivos táctiles, Enter del teclado en pantalla inserta una línea nueva en ambos modos.

Para sugerir a los Agentes que resuman historiales largos antes de iniciar una tarea, abre **Settings → Chats → Context & follow-ups** y activa **Suggest summarizing before a new task**. **New-task summary threshold (%)** tiene como valor predeterminado el 50 % de la ventana de contexto del Modelo. Ajústalo si hace falta y guarda. El aviso puede aparecer cuando un chat nativo o un Agente supervisado en espera inicia una nueva Ejecución, o una reanudación vinculada asigna una tarea a un subagente existente. Las indicaciones a una Ejecución activa omiten el aviso.

El ajuste de instancia está desactivado por defecto. En YAML, define `webui.new_run_summary_reminder` como `{ enabled: true, threshold: 0.75 }` para activarlo al 75 %. Puedes [personalizar el umbral por Agente](extensions-and-mcp.md#context-management).

Para personalizar los atajos del entorno de trabajo, abre **Settings → Chats → Keyboard shortcuts**, asigna un atajo a cada acción y guarda. Por defecto, `Ctrl+F` (`⌘F` en Apple) abre la búsqueda de chats. La terminal usa `` Ctrl+` `` para abrir o cerrar y `` Ctrl+Shift+` `` para crear una sesión. Los demás empiezan desactivados. Elige **Off** para desactivar un atajo sin ocultar su control. La interfaz del propietario lee estos ajustes en `webui.shortcuts` de la configuración de la instancia. Si editas el YAML directamente, escribe `"off"` entre comillas.

La acción New chat ofrece `Ctrl+Shift+O` (`⌘⇧O`) para pestañas del navegador. Si ves un chat de un Proyecto, el atajo abre un chat nuevo con ese Proyecto seleccionado. Los navegadores suelen reservar `Ctrl+N` (`⌘N`) para abrir una ventana nueva. Elígelo para una ventana de aplicación instalada o un entorno de escritorio. De igual forma, en macOS usa `⌘,` en una aplicación instalada o un entorno de escritorio: los navegadores lo reservan para sus ajustes. Los editores conservan la búsqueda local, y el navegador del anfitrión y la terminal conservan sus entradas de teclado.

Los mensajes y las vistas previas de Markdown renderizan fórmulas LaTeX (`$inline$` y `$$display$$`). Los borradores compartidos sobreviven a una recarga y su fila en la barra lateral muestra un lápiz hasta que se envían o se borran.

## Ajustes de Agente y Modelo

Pulsa el Modelo actual al pie del cuadro de redacción para elegir **Agent**, **Model** y controles compatibles, como **Thinking** y **Fast**. Las selecciones se guardan en el chat y se aplican a su siguiente Ejecución. Elige **Agent default** para seguir el Modelo del Agente, o **Default** en un control para heredar el ajuste del Modelo. Cambiar de Agente o Modelo restablece los controles guardados.

Abre **Chat options → Environments** para elegir el modo de ejecución local y los directorios de trabajo. **Follow Project** sigue los directorios del Proyecto. Los Agentes supervisados pueden elegir **Follow Coordinator**. Elige **Custom** para editar una copia para este chat y pulsa **Save**. **Chat Details → Configuration** muestra los mismos ajustes. Puedes cambiarlos durante una Ejecución activa, que conservará sus ajustes originales. Las opciones de la contraparte ACP, como su Modelo, se pueden editar mientras el chat está en espera.

## Ejecuciones de herramientas y orientación inmediata

- **Steer:** Envía indicaciones mientras el Agente trabaja. El valor predeterminado (`input.steering_mode: immediate`) interrumpe la generación del modelo o libera las esperas de herramientas compatibles. Usa `queued` en la [configuración](configuration.md#built-in-tools-and-subagents) para esperar al siguiente punto seguro.
- **Trabajo en segundo plano:** Abre **Background work → View all** para inspeccionar o cancelar ejecuciones de herramientas activas que se mantienen en segundo plano.
- **Stop:** Cancela la Ejecución actual e impide que una herramienta completada vuelva a activarla automáticamente hasta tu siguiente mensaje.

## Preguntas, aprobaciones y resultados externos pendientes

Cuando el Agente hace una pregunta asíncrona, aparece una tarjeta sobre el cuadro de redacción. Elige opciones o escribe tu propia respuesta y pulsa **Send answer**. Puedes seguir conversando, recorrer varias preguntas, contraer la tarjeta sin perder el borrador o pulsar **Dismiss** para cerrarla sin despertar al Agente. Las preguntas asíncronas se conservan después de un reinicio y solo las ve el propietario.

En **Settings → Chats**, elige **Sync (blocking)** para pausar la Ejecución ante cada pregunta.

Responde a decisiones pendientes y solicitudes ACP o MCP en las tarjetas al final de la conversación. Si estás leyendo mensajes anteriores, pulsa **Response needed** para volver al final y ver la solicitud. Responde desde la propia tarjeta.

| Solicitud                 | Qué hacer                                                                      |
| ------------------------- | ------------------------------------------------------------------------------ |
| Pregunta                  | Elige una opción o escribe texto propio.                                       |
| Aprobación de herramienta | Revisa el comando y sus argumentos; después pulsa **Approve once** o **Deny**. |
| Resultado externo         | Ingresa el resultado JSON en **Provide a result**.                             |
| Varias solicitudes        | Completa todos los elementos del lote y pulsa **Submit responses**.            |

### Plazos de preguntas y aprobaciones

Cada lote de decisiones bloqueantes comparte una cuenta regresiva en el servidor (`tools.interaction_timeout_seconds`, 120 segundos por defecto). Cuando se agota el tiempo, se deniegan las aprobaciones pendientes y se pide al Agente que continúe con supuestos razonables para las preguntas sin respuesta.

## Leer y capturar archivos del anfitrión y cambios de Git

Con un Proyecto vinculado y el acceso compartido al equipo activado:

- **Files:** Explora directorios, previsualiza Markdown, busca (`Cmd/Ctrl+F`), renombra, sube o elimina archivos. También puedes seleccionar líneas y pulsar **Add to chat** para adjuntar una captura del texto.
- **Changes:** Inspecciona diffs de Git y adjunta fragmentos seleccionados al cuadro de redacción.
- **Terminal:** Abre una terminal nativa compartida que se ejecuta con la cuenta del servidor.
- **Navegador del anfitrión:** Deja que el Agente navegue o anota capturas con él. Consulta [Navegador del anfitrión](host-browser.md#browse-on-the-host).
- **Aplicaciones MCP interactivas:** Las [aplicaciones MCP](mcp-apps.md) habilitadas aparecen junto a los resultados de herramientas. Pulsa **Open App** y **Activate interactions** para usarlas.

### Trabajar en un worktree de Git separado

Con un Proyecto de Git en **Full Control** y el acceso compartido al equipo habilitado, abre **Chat options** en el cuadro de redacción, activa **Worktree** y envía tu tarea. El Agente sigue las convenciones del Proyecto para crear y registrar un worktree aislado de Git. También puedes pedirle que vincule un worktree, un pull request, una incidencia o cualquier URL HTTP(S) a un chat existente.

Abre **Activity** en la cabecera del chat para ver **Worktrees** y **Links** junto a **Tasks** y **Notes**, o pulsa **View all** para abrir una pestaña auxiliar específica. Cuando hay referencias, la cabecera muestra iconos compactos de worktrees y enlaces. Usa **Changes**, **Files** o **Terminal** para abrir un worktree en su ruta. **Unlink** quita el marcador y conserva los archivos en disco. Los enlaces se conservan en bifurcaciones y ramas de chats. Los invitados de alcance limitado no ven worktrees ni enlaces.

## Entrada de voz

1. Abre **Settings → Chats → Dictation**, elige **Codex subscription** (o un Modelo que admita entrada de audio) y activa **Voice input**.
2. Pulsa el micrófono del cuadro de redacción o de un comentario **Add to chat**, habla y pulsa **Stop**.
3. La transcripción final se inserta en la posición del cursor y queda como borrador. La captura del micrófono requiere `localhost` o HTTPS.

Con una **suscripción de Codex**, el texto de las grabaciones largas aparece mientras hablas. Si falla un segmento de audio, selecciona **Reintentar**. Tras detener la grabación, selecciona **Usar original** para insertar la transcripción sin esperar a que se revise. Cuando el foco esté en los controles de dictado, **Enter** detiene la grabación y **Esc** la cancela.

## Consultar la bandeja de entrada

**Inbox** reúne entregas solicitadas, hitos importantes y avisos de decisiones de distintos chats. Para un elemento en **Needs you**, abre el chat de origen y responde a la pregunta estructurada o escribe tu respuesta allí.

1. Abre **Inbox** debajo del buscador de conversaciones. Primero aparecen los elementos de **Needs you** y luego los de **Updates**.
2. Pulsa una fila para leer allí mismo, **Open in chat** para ir al turno de origen o **Mark as done** para marcarla como completada.
3. Usa los iconos junto a **Needs you** o **Updates**. **Mark all as read** quita las marcas de no leído y conserva los elementos en **Open**. **Mark all as done** mueve toda la sección a **Done**. Ambas opciones incluyen elementos que aún no has cargado.
4. En el chat, usa el sobre o la marca de verificación de la tarjeta **Sent to Inbox** para cambiar su estado de lectura o de finalización sin salir. En una tarjeta en **Done**, usa **Move back to Open** para reabrirla.

Por defecto, al ver el último resultado guardado en un chat que tiene el foco, enviar un mensaje o responder a una decisión, los elementos anteriores se marcan como leídos. Desactiva **Settings → Chats → Inbox → Automatically mark Inbox items as read in chats** (`inbox.auto_mark_read: false`) para evitar ese marcado automático. Si abres un elemento directamente, se seguirá marcando como leído. **Let agents post to Inbox** controla por separado las publicaciones de las nuevas Ejecuciones (`inbox.enabled`).

## Compartir un Hilo o Proyecto

1. Pulsa **Compartir** en un hilo o en el menú del proyecto. En **Incluir**, elige el hilo actual o todos los hilos del proyecto.
2. Selecciona **Solo lectura** o **Enviar mensajes** y elige cuándo caduca el enlace: **1 hora**, **1 día** (opción predeterminada), **7 días** o **Nunca vence**. Un enlace sin caducidad funciona mientras el Hilo o Proyecto compartido siga disponible y no revoques el enlace.
3. Pulsa **Crear enlace** y **Copiar enlace**. El secreto se muestra una sola vez. Administra o revoca enlaces desde **Gestionar enlaces**.

Si varios procesos de WebUI comparten un directorio de datos, actualiza y reinicia todos los que gestionan el acceso compartido antes de crear el primer enlace con **Nunca vence**. Las versiones anteriores no pueden mostrar esos enlaces en la lista ni abrirlos. Durante la actualización siguen funcionando los enlaces existentes y los nuevos con fecha de caducidad.

> [!IMPORTANT]
> Comparte enlaces **Enviar mensajes** solo con colaboradores de confianza. Sus solicitudes se ejecutan con las herramientas configuradas del Agente y los permisos de su Entorno. Los invitados no pueden cambiar ajustes, aprobar herramientas ni usar los paneles nativos Archivos y Terminal.

## Trabajar con un Coordinador

Un Coordinador planifica el trabajo, delega a Agentes en chats independientes y revisa sus resultados. Los Agentes supervisados informan de los bloqueos al Coordinador. Si la siguiente acción queda fuera del alcance acordado, el Coordinador te pide aprobarla, acotarla o detenerla.

1. Selecciona un Proyecto, activa **Coordinate agents** en **Chat options** y envía tu objetivo. También puedes convertir un chat de Proyecto en espera con **Make Coordinator**.
2. Expande el Coordinador en la barra lateral para inspeccionar los Agentes que supervisa, o pulsa **New worker** para asignar una tarea directamente.
3. Usa **Pause/Enable automatic follow-up** en el menú del Coordinador para decidir si la finalización de un Agente supervisado activa automáticamente al Coordinador.

Para preseleccionar **Coordinate agents** en chats nuevos de un Proyecto, activa **Settings → Chats → New chats → Coordinate agents by default** y guarda. El ajuste de instancia es `webui.coordinator_by_default` (desactivado por defecto). Puedes desactivar **Coordinate agents** antes del primer mensaje.

## Colaboración entre Agentes

Los hilos raíz independientes, incluidos los coordinadores, Bot y Live, pueden encontrar y consultar hilos raíz visibles de distintos proyectos. Los workers gestionados solo pueden verse a sí mismos y a su coordinador, y solo pueden enviar mensajes a su coordinador.

| Herramienta                  | Qué crea o a qué se dirige                                                                                                          | Quién puede llamarla                                                         |
| ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| `list_threads`, `get_thread` | Encuentra chats visibles o consulta su historial y su ejecución activa                                                              | Hilos raíz independientes y workers, dentro del ámbito descrito arriba       |
| `create_thread`              | Crea un chat independiente en cualquier proyecto o sin proyecto; usa `coordinator=true` para crear un coordinador en un proyecto    | Hilos raíz independientes                                                    |
| `create_worker`              | Chat de Agente supervisado en el Proyecto del Coordinador                                                                           | Solo Coordinadores                                                           |
| `spawn_subagent`             | Ejecución secundaria en la conversación actual                                                                                      | Chats raíz con subagentes dinámicos habilitados                              |
| `send_thread_message`        | Envía un mensaje de seguimiento u orienta una ejecución activa                                                                      | Hilos raíz independientes; los workers solo pueden escribir a su coordinador |
| `stop_thread`                | Solicita detener la ejecución activa de otro chat con el recibo obtenido mediante `get_thread`; para Live, usa los controles de voz | Hilos raíz independientes                                                    |

Pídele a un coordinador que abra un chat separado para planificar el lanzamiento en el proyecto de QA. El coordinador te enviará el enlace. Si quieres delegar trabajo y recibir informes a través del coordinador, pídele un worker. Si la creación por agentes está desactivada, usa el botón **+** junto al proyecto para abrir un chat.

Abre **Settings → Agents** para ajustar la política de creación:

- **New chats & workers:** Permite todos los Agentes configurados, elige Agentes específicos o desactiva la creación por parte de Agentes. La creación manual de chats no cambia.
- **Subagents:** Habilita la creación dinámica, selecciona los roles integrados y establece un límite de concurrencia.
- **Allowed models:** Agrega Modelos para delegar a subagentes y reemplazar selecciones en chats o Agentes supervisados. Los subagentes siempre pueden usar **Current chat model**. Selecciona su estrella para quitar un valor predeterminado fijo.

Usa **When to use** en el editor de Modelo o Agente para indicar las tareas adecuadas. También puedes editar la descripción desde una fila seleccionada de la política.

## Consultar la memoria y configurar el entorno de trabajo

- **Memoria:** Abre **Memory** en la navegación inferior izquierda para consultar los archivos de memoria globales o del Proyecto y las ejecuciones de organización automática. Administra los ajustes en **Settings → Memory**.
- **Ajustes:** Usa **Settings** para configurar **Agents**, **Models**, **Accounts & API keys**, **Connections** (MCP y plugins), **Environments**, **General** (Live, notificaciones y diagnósticos) y los archivos sin procesar en **Configuration files**. Consulta [Recetas de configuración](configuration-recipes.md) para usar archivos.
- **Notificaciones y PWA:** Activa las notificaciones del navegador y de tareas en **Settings → Preferences → Notifications**. Elige **Entire workspace** o **My runs only** para los avisos en la aplicación y en segundo plano. My runs incluye el trabajo que se inicia desde este perfil del navegador en todas sus pestañas. Cada dispositivo tiene su propio ajuste. También puedes instalar la WebUI como aplicación de escritorio o móvil desde el menú de instalación de tu navegador.
- **Operación remota:** Consulta [Ejecutar y reiniciar la WebUI](running-webui.md) para ver las claves de autenticación, los proxies inversos, los reinicios y los registros del servidor.
