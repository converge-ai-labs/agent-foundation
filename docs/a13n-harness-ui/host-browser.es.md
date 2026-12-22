---
title: Usar el navegador del anfitrión
description: Automatiza Chromium visualmente en el equipo anfitrión Linux o macOS, toma el control para iniciar sesión y anota capturas para el Agente.
---

Usa el navegador del anfitrión cuando el Agente necesite operar un sitio web o quieras revisar una página con él. Primero [inicia la WebUI](webui.md#start-the-server). El navegador se ejecuta en el equipo donde corre el servidor, por separado del navegador que muestra la WebUI.

## Navegar en el equipo anfitrión

**Browser** permite al Agente navegar con Chromium en el servidor mientras tú ves su ventana nativa. Linux muestra un escritorio privado compartido; macOS muestra solo la ventana del navegador que corresponde a la conversación. Para navegar se requiere un anfitrión Linux o macOS, acceso compartido al equipo y una Ejecución en Full Control. Desde un navegador en Windows puedes ver un anfitrión compatible, pero Windows no puede alojar este escritorio.

### Configuración inicial

1. [Instala los componentes del anfitrión](#install-host-components) en el equipo que ejecuta la WebUI. Los dispositivos clientes solo necesitan un navegador normal. Al iniciar la WebUI, mantén habilitado el acceso compartido al equipo.
2. Inicia la WebUI con el valor predeterminado `browser.mode: auto`. Harness UI detecta los componentes instalados y prepara el navegador compartido. Consulta **Settings → Environments → Host browser** para ver el estado y los componentes. Si falla el inicio, corrige el problema y usa **Retry browser startup**.
3. Inicia una conversación en **Full Control** y pide al Agente que navegue. La Ejecución recibe herramientas de navegador si está listo al admitirla. La primera navegación o creación de pestaña abre la ventana de la conversación. También puedes elegir **Browser → Open browser**, incluso durante una Ejecución.
4. El primer uso en vivo muestra el visor sin cambiar el foco del teclado. Si está abierto Files/Changes o la pantalla es estrecha, elige **View browser**. Si cierras el visor, el navegador sigue funcionando y no vuelve a mostrarse automáticamente durante esa Ejecución.
5. Para iniciar sesión o corregir algo manualmente en Linux, pulsa **Take control**, realiza la acción y elige **Hand back to Agent**. En macOS, pulsa **Pause automation**, usa el navegador localmente en el Mac y luego elige **Resume automation**.

Activa **Navegador del servidor** en **Entornos** en la conversación. Usa **Settings → Environments → Host browser** para el modo global Auto/Disabled y las rutas de ejecutables. Guarda y reinicia después de cambiar estos ajustes. El chat ordinario, Files y Shell no abren páginas del navegador para la conversación. La puesta en marcha del navegador no retrasa una Ejecución: si el navegador no está disponible, se comunica el motivo al Agente y este continúa sin esas herramientas. Cuando se recupere, inicia otra Ejecución para usarlo. Las herramientas se asignan al comenzar, no sobre la marcha.

### Instalar componentes del anfitrión

**Linux:** instala Chrome, Chromium o Edge según las instrucciones de tu distribución o del proveedor. En Debian/Ubuntu, prepara TigerVNC con:

```bash
sudo apt-get update
sudo apt-get install --no-install-recommends tigervnc-standalone-server
```

Para controles de ventana y ajuste de tamaño opcional con TigerVNC:

```bash
sudo apt-get install --no-install-recommends openbox x11-xserver-utils
```

Instala Chrome, Chromium o Edge por separado: los comandos anteriores agregan la capa de visualización VNC y el gestor de ventanas. Harness incluye cdp-use y genera las contraseñas VNC y la autenticación X11. No hace falta configurar Node.js, `vncpasswd`, `xauth` ni websockify por separado. Con Docker, instala los componentes dentro de la imagen o del contenedor del servidor. Si se muestran **Manual installation commands**, ejecútalos tú en un shell del equipo anfitrión.

Ejecuta con una cuenta sin privilegios de root y el sandbox de Chromium activado. Para ejecutar como root debes pasar `--browser-no-sandbox` o `A13N_HARNESS_UI_BROWSER_NO_SANDBOX=1`, lo que elimina la protección del sandbox de Chromium. `--browser-sandbox` prevalece sobre esa variable de desactivación. WayVNC/Sway requiere por su parte una cuenta que no sea root.

**macOS:**

1. Instala Chrome, Chromium o Edge y ejecuta Harness UI con la cuenta que tiene la sesión de escritorio abierta.
2. Elige **Browser → Open browser** para abrir una ventana. Chromium es el único componente de navegador necesario.
3. Para habilitar la vista previa opcional en macOS 14 o posterior, concede el permiso de grabación de pantalla a la aplicación que ejecuta Harness UI. **Open Mac Screen Recording settings** abre los ajustes del anfitrión para que puedas concederlo allí.
4. Mantén el Mac desbloqueado y la ventana visible. Tras conceder permiso o desbloquearlo, elige **Reconnect**. Reinicia la aplicación anfitriona si macOS lo solicita.

La vista previa solo captura la ventana exacta de la conversación creada por Harness UI, incluida la barra de direcciones real. Si falta el permiso o falla la captura, la automatización sigue disponible. El visor es de solo lectura y no reenvía eventos de teclado, ratón ni portapapeles. No necesita Compartir pantalla ni contraseñas de VNC; las credenciales guardadas anteriormente y la antigua variable de entorno de contraseña quedan sin uso.

La captura se limita a la ventana vinculada: excluye el escritorio, navegadores personales o ventanas de otras conversaciones. Las ventanas emergentes independientes y los diálogos nativos quedan fuera. Si se cierra la ventana vinculada o no se puede identificar, usa **Reset browser** para crear otra vista previa. Usa el zoom local. Durante el control manual puedes redimensionar el área de visualización de la página sin cambiar la resolución física de la pantalla.

### Detectar y seleccionar ejecutables

La selección automática usa navegadores instalados y prefiere Chrome, luego Chromium y después Edge. En Linux busca en el `PATH` del servidor. En macOS revisa `/Applications` y `~/Applications`. Instala los programas que falten antes de usar **Scan** o **Retry browser startup**. Reinicia el servidor si cambias su `PATH`.

| Pantalla en Linux    | Componentes necesarios                                                       | Ajuste de tamaño                         |
| -------------------- | ---------------------------------------------------------------------------- | ---------------------------------------- |
| TigerVNC (preferido) | `Xtigervnc` o `Xvnc`                                                         | Compatibilidad opcional con RandR/xrandr |
| x11vnc               | x11vnc y Xvfb                                                                | Escritorio de tamaño fijo                |
| WayVNC               | WayVNC compatible, Sway sin pantalla física y cuenta sin privilegios de root | Escritorio dinámico                      |

La detección automática prefiere el primer adaptador completo en ese orden. WayVNC necesita sockets Unix privados y que el visor pueda funcionar sin admitir entrada. Cada escritorio Linux asigna directorios privados dedicados de visualización y ejecución, aislados del escritorio de los usuarios conectados. Un gestor X11 como Openbox, Fluxbox, IceWM o twm permite arrastrar y cerrar ventanas. La navegación básica funciona sin gestor.

Para especificar una ruta, abre **Settings → Environments → Host browser**, elige un ejecutable detectado u **Other** con una ruta absoluta, guarda y reinicia. **Automatic** borra la selección explícita. Las rutas explícitas no válidas fallan de inmediato y muestran el error de configuración. **Scan** comprueba el borrador actual y actualiza el estado de los componentes obligatorios y opcionales sin guardar ni iniciar nada. Aunque la detección funcione, el inicio aún puede fallar, por ejemplo, si faltan bibliotecas compartidas o permisos de pantalla.

**Active configuration** muestra los ajustes con los que se está ejecutando la aplicación. Los cambios guardados del navegador se aplican al reiniciar Harness UI. **Retry** usa la configuración activa sin abrir páginas de conversaciones.

En macOS, la configuración incluye un interruptor opcional **Window preview**. Los ejecutables y las contraseñas de VNC solo se aplican a Linux.

El perfil compartido se guarda en `<data_root>/browsers/profile`, normalmente `~/.a13n-harness-ui/data/browsers/profile`. Su ubicación deriva del directorio de datos. Las conversaciones y los Proyectos comparten una instancia y un perfil de Chromium, con ventanas y pestañas del Agente separadas. Los perfiles personales no se importan y los directorios de perfiles ya existentes quedan donde están, sin combinarse.

En Linux, el navegador gestionado usa almacenamiento básico de contraseñas para evitar esperas por un llavero de escritorio bloqueado. Las contraseñas y cookies guardadas **no están protegidas por el llavero del sistema operativo**. Protege el perfil y sus copias como credenciales. El llavero del sistema y el almacenamiento de credenciales de macOS no cambian. Tras actualizar, reinicia Harness UI para aplicar este comportamiento. El perfil se conserva, pero puede que debas iniciar sesión otra vez en sitios cuyos datos de acceso se cifraban con el llavero.

### Iniciar y controlar el navegador

La visualización inicial es de solo lectura. En Linux, **Take control** pausa las herramientas de navegador y la recopilación de páginas en todas las conversaciones, y lleva el foco a la ventana de la conversación actual. Solo un visor puede controlar la entrada. **Hand back to Agent** devuelve el control al Agente, que debe volver a observar la página. Puedes devolverlo desde cualquier conversación, incluso si no tiene pestañas abiertas. Tomar el control desde otra conversación transfiere la entrada a esa ventana sin reanudar las herramientas de navegador del Agente.

Cada solicitud al modelo incluye un resumen de la disponibilidad de Browser. Mientras tengas el control, el Agente puede llamar a `browser_notify_on_handback` para pedir un aviso cuando lo devuelvas, sin acceder a la página ni esperar. Una llamada a una herramienta de página que queda bloqueada registra el mismo aviso. Las solicitudes repetidas se agrupan. Si ya devolviste el control, la herramienta indica que está disponible, sin programar otro aviso. El Agente puede continuar con otro trabajo o terminar el turno, sin hacer consultas periódicas. La devolución notifica solo a las conversaciones interesadas, incluso si su turno acabó, para que el Agente vuelva a observar y continúe el trabajo pertinente. Las aprobaciones pendientes siguen requiriendo tu decisión. Detener, archivar o limpiar el contexto cancela los avisos pendientes. Los avisos se mantienen mientras sigan activos el servidor y el navegador. Los objetivos terminados siguen cerrados.

Para cambiar de dispositivo, abre el mismo Hilo en otro navegador y elige **Take control here**. El control anterior se revoca y el Agente permanece en pausa. Abrir el Hilo por sí solo inicia un visor de solo lectura. Tras una desconexión, elige **Reconnect control** para reconectar sin reanudar al Agente, o **Hand back to Agent** para continuar la automatización.

La barra de herramientas muestra **Taking control…** mientras terminan las operaciones en curso y luego **Connecting control…** y **Waiting for the first frame…**. Espera a que diga **You have control** antes de escribir o hacer clic. Al conectar, puede permanecer la imagen anterior con un mensaje de espera. Si se agota el tiempo, puedes reintentar. También puedes devolver el control mientras la conexión está pendiente o tras un fallo.

En macOS, pulsa **Pause automation** antes de interactuar con el navegador local en el Mac. También se pausan las herramientas de navegador y la recopilación de páginas en todas las conversaciones. Al terminar, elige **Resume automation**. El Agente debe volver a observar la página actualizada antes de continuar. Cerrar el visor mantiene la pausa y la vista previa de la WebUI sigue siendo de solo lectura en todo momento.

En Linux, haz clic en el escritorio remoto antes de escribir. Los métodos de entrada locales componen el texto en tu dispositivo y pegan el texto confirmado en el campo remoto. El campo debe admitir pegar y el anfitrión necesita fuentes adecuadas. Para transferir Unicode a Linux se necesita un servidor con portapapeles extendido, como TigerVNC o WayVNC. El servidor x11vnc probado no lo admite.

Cuando controlas Linux, se sincronizan hasta 65 536 caracteres de texto entre los portapapeles de los escritorios que tienen el foco. Se requiere HTTPS o localhost y permiso de portapapeles en el navegador. Los atajos Command del cliente se convierten en atajos Ctrl en Linux. La devolución del control, la desconexión y el cierre del visor detienen la sincronización. El portapapeles remoto transfiere solo texto plano; los diálogos de archivos exploran el equipo anfitrión.

Una vez que tengas el control, abre **Display**. Elige **Page viewport** y selecciona, gira o ingresa un tamaño en píxeles CSS para revisar un diseño adaptable. El ancho mínimo de Chromium puede superar el de un modelo de teléfono predefinido. El visor indica el tamaño real. Cambiar el tamaño conserva la página y la sesión iniciada sin emular un teléfono, un agente de usuario ni una pantalla táctil.

En una pantalla Linux con tamaño ajustable, elige **Desktop** para cambiar el búfer de pantalla virtual. Con x11vnc/Xvfb el búfer es fijo y el área de visualización se ajusta dentro de él. **Match panel** usa el tamaño del visor una vez. **Auto-fit** sigue ese tamaño si lo activas durante la sesión de control actual, sin prolongar el tiempo de control. **Viewer zoom** cambia solo tu vista, incluso mientras observas. Los ajustes del navegador permiten definir el tamaño inicial del escritorio Linux: en `config.yaml`, configura `browser.default_display_size: {width: 1280, height: 800}`, guarda y reinicia.

| Acción                                                           | Resultado                                                                                                 |
| ---------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| Cerrar el panel, cambiar de conversación o terminar la Ejecución | El navegador sigue funcionando.                                                                           |
| **Browser options → Close conversation tabs**                    | Cierra las ventanas actuales y mantiene el vínculo de la Ejecución para que pueda volver a abrir páginas. |
| **Reset browser**                                                | Vuelve a crear la ventana de esta conversación en una posición visible.                                   |
| **Reconnect**                                                    | Reconecta el visor sin reiniciar Chromium.                                                                |
| Cerrar la última pestaña de la conversación                      | El vínculo sigue activo. Si el Agente navega o eliges Open browser, se puede crear otra.                  |
| Salir de Chromium o perder un proceso de visualización requerido | Se detienen el entorno de ejecución compartido y todas las ventanas.                                      |

Pulsa **Try again** después de que se detenga el entorno de ejecución compartido. Envía una nueva solicitud a la conversación afectada para usar su ventana de reemplazo. Las acciones anteriores no se repiten y las herramientas que estaban esperando fallan de inmediato. Al restablecer una sola conversación, las demás conservan sus ventanas. Si el navegador falla, se pueden perder datos sin guardar de las páginas. Cuando el servidor se reinicia, el modo Auto prepara otra vez el navegador compartido. Cerrar pestañas durante el control humano mantiene la automatización en pausa hasta que devuelvas el control. **Close conversation tabs** también libera el control humano cuando esa conversación lo tiene.

Quienes toman el control en Linux pueden ver y operar otras ventanas del escritorio privado compartido. En macOS la vista previa se limita a una ventana, pero las sesiones web, las contraseñas guardadas y las preferencias usan el mismo perfil de Chromium en todas las conversaciones. Los permisos y la red del navegador pertenecen al anfitrión y quedan fuera del aislamiento de Sandbox. Linux usa noVNC. Su aviso de código fuente y licencia se sirve en `/assets/LICENSE.noVNC`, y los demás avisos incluidos en `/third-party-licenses.txt`.

### Capturar y anotar una imagen de pantalla

1. En el panel Browser conectado, pulsa la cámara (**Capture and annotate screenshot**). El editor congela localmente la imagen actual del escritorio Linux o la ventana de macOS, incluidos los controles del navegador. El navegador sigue funcionando en vivo.
2. Recorta o agrega flechas, figuras, marcas a mano alzada, texto o mosaico con un ratón, lápiz o puntero táctil. Para ocultar datos privados, usa **Opaque redaction**. El mosaico es solo un efecto visual.
3. Usa **Select** o el selector **Annotations** para elegir una marca. Puedes moverla, cambiar su tamaño, borrarla con Delete o desplazarla con las flechas (Shift aumenta el paso). Ctrl/Cmd+Z deshace y Ctrl/Cmd+Shift+Z rehace. Shift restringe las figuras y los ángulos de las flechas.
4. Termina de editar el texto con Ctrl/Cmd+Enter o cancela con Escape. Fuera del campo de texto, **Copy PNG** o Ctrl/Cmd+Enter copia el resultado y devuelve el foco al chat.
5. Pega la imagen en el cuadro de redacción, revisa el adjunto, agrega tus instrucciones y envíalo.

Para capturar no hace falta tomar el control y el Agente sigue trabajando. El editor solo suspende la entrada remota y la sincronización de texto de este visor. La copia espera a que terminen las escrituras de texto pendientes al portapapeles. Pega la imagen en el cuadro de redacción cuando quieras enviarla.

Las dimensiones del PNG corresponden al recorte en píxeles de origen, con independencia del zoom de la vista previa o de la densidad de la pantalla. El teclado permite editar marcas existentes; para crear marcas o recortes, usa un puntero. Si falla la copia o exportación, se conservan los cambios. Reintenta o usa **Download PNG**, que deja el editor abierto. Al cerrar, se pide confirmación si se perdería texto o el historial de deshacer y rehacer. Las imágenes pegadas en el chat siguen los límites habituales de adjuntos.

## Navegador del dispositivo

Activa **Control del navegador** al [conectar un dispositivo](environments-and-projects.md#connect-and-approve-envd). Si ya está vinculado, reinicia Envd con el comando anterior y `--browser auto` o define `A13N_ENVD_BROWSER_MODE=auto`.

Para usar las pestañas abiertas, activa la depuración remota en `chrome://inspect/#remote-debugging` en el dispositivo y acepta la solicitud de conexión. Si no encuentra un punto de conexión, `auto` abre un navegador con un perfil independiente.

En **Entornos** de la conversación, activa **Navegador** junto al dispositivo, elige **Navegador predeterminado** y aplica los cambios.
