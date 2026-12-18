---
title: Trabajar con un escritorio

description: Prepara escritorios gráficos de Linux o en la nube para agentes de Service, configura coordenadas en píxeles o relativas y transfiere el control del escritorio en vivo desde Console.
---

Empieza con un [proveedor y una plantilla de entorno](environments.md) y prepara un escritorio compatible con tu despliegue. Verifica que funcione la observación y comprueba los permisos necesarios antes de habilitar las herramientas Computer. Esta página cubre la interacción del agente y la toma de control por una persona. Para automatizar únicamente el navegador, consulta la [guía de navegadores](browsers.md).

## Computer Use (control de escritorio)

Las tareas de escritorio requieren un entorno gráfico compatible, el conjunto de herramientas **Computer** activado en el agente y los permisos Computer en el montaje del hilo. Prepara primero el escritorio y luego habilita la observación o la interacción.

### Crear un escritorio con Docker

1. Configura el **Canal de operaciones del entorno** y la **Dirección de acceso al host** del proveedor Docker. Los workers deben poder acceder a esa dirección y al puerto asignado por Docker. Docker Engine usa una conexión independiente.
2. Crea una plantilla de Docker y selecciona **Entorno de escritorio**. Esta configuración predefinida selecciona la imagen de escritorio y la ejecución mediante HTTP, y exige que el escritorio esté listo.
3. Selecciona la plantilla como entorno predeterminado del agente o crea una instancia y agrégala a una conversación.
4. Cuando esté en ejecución, selecciona **Comprobar escritorio** en **Entornos y memoria** y concede los permisos que se indican más abajo.

Usa una dirección de bucle local o una ruta HTTP privada en la que confíes explícitamente, junto con la política de tráfico saliente correspondiente. Los demás nombres de host necesitan una IP de escucha explícita. Para una imagen gráfica personalizada compatible con Envd por HTTP, establece `execution: "envd_http"` y `desktop: true`. Para el control humano se requiere también una ruta al visor accesible desde el navegador, tal como se explica más abajo.

### Escritorios automáticos de Vercel

1. Agrega un proveedor de Vercel con un token de acceso. Selecciona **Cargar equipos de Vercel** y luego elige un equipo y un proyecto accesibles con ese token.
2. Crea una plantilla con **Entorno de escritorio → Envd automático**.
3. Crea una instancia. La instalación en cada destino nuevo puede tardar varios minutos. Console muestra la fase y el tiempo transcurrido. Si sales de la página, vuelve a **Instancias de entorno** para consultar el progreso.
4. Cuando esté lista, inspecciona la vista previa del escritorio y habilita los permisos del agente.

Usa un token con permisos para gestionar el ciclo de vida del sandbox y una vigencia adecuada para el uso desatendido. Service instala directamente en el sandbox persistente de Ubuntu que se usará después y conserva su identidad al retomar la creación. No crea un sandbox temporal de compilación ni una instantánea de preparación. También admite una instantánea personalizada exacta como alternativa preinstalada. Las instantáneas nativas para detener y reanudar conservan sus propios permisos de ciclo de vida.

### Habilitar la observación y la interacción

1. Habilita el conjunto de herramientas **Computer** del agente y guarda los cambios. Las aprobaciones por herramienta siguen vigentes.
2. En **Entornos y memoria**, abre los **Permisos de Computer** del montaje. Permite la observación para obtener capturas de pantalla o la interacción para utilizar el mouse y el teclado.
3. Envía un mensaje nuevo pidiendo al agente que describa la pantalla. Expande la actividad y selecciona **Ver captura de pantalla** en el paso de observación.
4. Para una tarea interactiva, inspecciona la siguiente captura para confirmar que la aplicación cambió como esperabas.

Los permisos de Computer están desactivados por defecto. Los cambios se aplican a las ejecuciones que se acepten a partir de entonces, incluidas las de `workspace`. La disponibilidad del escritorio se comprueba por separado: **Comprobar escritorio** sondea una instancia en ejecución sin capturar píxeles, enviar entradas, conceder permisos ni iniciar una instancia detenida. Una captura guardada en un paso muestra el estado en ese momento; usa el control de escritorio para ver el estado en vivo.

Los clientes de la API actualizan un montaje mediante `PATCH /api/v1/threads/{thread_id}/environments/{name}` y el ETag del hilo. Este cuerpo permite únicamente la observación con Computer:

```json
{"permission_ceiling":{"operations":["environment.computer.describe","environment.computer.observe","environment.computer.zoom"]}}
```

La lista de acciones sustituye todo el conjunto de permisos. Incluye las acciones de archivos y ejecución que quieras conservar. Las configuraciones predefinidas de Console las conservan. Los permisos Computer rigen las herramientas Computer; la shell y las demás herramientas conservan sus propios permisos.

### Permisos de accesibilidad nativa

El conjunto Computer incluye lecturas semánticas y herramientas agrupadas de modificación `computer_ax`, `computer_uia` y `computer_atspi`. Identifica el backend con `computer_accessibility_describe`, inspecciona las capacidades efectivas del elemento de destino y verifica cualquier cambio mediante una nueva lectura o una captura de pantalla. La disponibilidad del backend nativo se comprueba por separado de los permisos.

El permiso de observación incluye las siete acciones de lectura `environment.computer.a11y_*`. Concede las acciones específicas de la plataforma en el límite de permisos del montaje (por ejemplo, `environment.computer.uia_invoke` o `environment.computer.atspi_do_action`) para autorizar modificaciones individuales dentro de las herramientas agrupadas. Las referencias conservadas a nodos y rangos de texto quedan vinculadas a su montaje y ejecución originales. Antes de dar por ausente un nodo, comprueba que el resultado no se haya truncado por los límites de la consulta.

Las lecturas y modificaciones semánticas están sujetas a las mismas reglas de admisión de Computer durante la toma de control. Tras devolver el control, se necesita una captura nueva y una decisión posterior del modelo antes de hacer una modificación nativa. Las lecturas semánticas, las proyecciones y las lecturas de verificación de cambios no sustituyen a esa nueva captura. Si se desconoce el resultado de una modificación nativa, verifica y concilia el estado antes de volver a intentarla.

### Modo de coordenadas de Computer

Si el modelo devuelve posiciones relativas, agrega este fragmento a la configuración del agente:

```json
{"toolsets":{"computer":{"enabled":true,"config":{"coordinate_space":"normalized_1000"}}}}
```

Pasa directamente posiciones de 0 a 1000. Las herramientas las convierten a píxeles de la captura de pantalla, incluidos ambos extremos al arrastrar. Los modelos que devuelven píxeles usan el modo predeterminado `pixels`. Las distancias de desplazamiento y las entradas de teclado no cambian. Verifica el resultado en la aplicación después de cada acción.

### Requisitos de acceso al escritorio

Habilita `desktop: true` y `desktop_assistance: true` en la receta para que una persona pueda ver el escritorio desde Console y tomar el control interactivo. Configura por separado las herramientas Computer del agente y los permisos del montaje. Si una aplicación quiere que el agente solicite asistencia explícitamente, puede proporcionar una herramienta personalizada. Prepara un endpoint compatible con la versión 2 del acceso al escritorio según la [guía de proveedores](../environments/providers.md).

Para Docker, configura `desktop_viewer_url`, por ejemplo `wss://desktop.example/{container_id}/websockify`, con enrutamiento al puerto 6081 de cada contenedor. El acceso a Docker Engine y Envd no proporciona esa ruta al navegador. Solo se acepta WS sin cifrar en bucle local. E2B requiere una plantilla de escritorio con preparación automática o una plantilla personalizada compatible; la plantilla estándar `desktop` por sí sola no basta. Los demás proveedores usan su supervisor preparado y rutas específicas del proveedor. Abrir el visor no inicia el entorno ni prolonga su vigencia.

### Tomar y devolver el control del escritorio

1. Selecciona el icono **Escritorio** junto a **Navegador** en una conversación interactiva. El panel derecho abre automáticamente una vista de solo lectura del montaje de entorno seleccionado.
2. Selecciona **Tomar el control** para reservar la entrada de Computer. Service bloquea las llamadas posteriores de Computer y conecta la entrada una vez autorizada. Las llamadas ya admitidas pueden terminar, incluido el envío de entradas.
3. Usa el escritorio. Mientras tanto, las tareas con archivos, la shell, los procesos, los scripts, otros escritorios y el trabajo del modelo del agente pueden continuar.
4. Si usas el escritorio durante la concesión, Console la renueva cuando está por vencer. Si no hay actividad, Console te avisa antes de que venza. Usa el escritorio o selecciona **Renovar control** para continuar. La concesión dura cinco minutos por defecto. Los operadores configuran ese valor y los límites de duración solicitada mediante `control.desktop_control_seconds`, `control.desktop_control_min_seconds` y `control.desktop_control_max_seconds`.
5. Selecciona **Devolver el control** cuando termines. Service revoca la entrada y confirma que no hayan quedado teclas ni botones presionados antes de reabrir el canal de Computer.

Cerrar el visor o la página desconecta ese visor y mantiene el control hasta que se devuelva explícitamente o venza la concesión. Las autorizaciones de conexión de corta duración se renuevan por separado de la concesión humana. Solo una identidad puede controlar un escritorio nativo a la vez, incluso si varios alias de entorno o hilos lo comparten. Los visores de solo lectura son independientes. El control del navegador tiene su propio ciclo de vida.

Cada solicitud normal al modelo incluye el estado actual de admisión de Computer para los montajes de escritorio nativos conocidos, por separado de los permisos y la disponibilidad. Cuando el control está en manos de una persona, el agente puede llamar a `computer_notify(alias="workspace")` para recibir un aviso cuando esta lo devuelva, sin intentar una acción bloqueada. Si una llamada de Computer se bloquea durante la toma de control, también se registra automáticamente para recibir ese aviso. Los registros se deduplican por hilo y por toma de control. Si el control ya se devolvió, el registro devuelve `already_available` y no se suscribe a una toma de control futura. El agente puede continuar otras tareas o terminar su turno sin hacer consultas periódicas. Cuando termina esa toma de control, incluso si se cancela antes de habilitar la entrada, la bandeja existente entrega un aviso a los solicitantes que correspondan. Una toma de control posterior no elimina ese evento. El aviso pide al agente que compruebe el estado de admisión actual de Computer: no garantiza que el escritorio siga disponible ni registra al agente para una toma posterior. Antes de enviar entradas, el agente debe observar el escritorio actual y tomar una nueva decisión del modelo. Los gestos anteriores no se repiten. Los agentes secundarios que ya terminaron no se reinician. Las preguntas y aprobaciones pendientes siguen requiriendo el lote completo de respuestas habitual.

Si no se confirma la revocación del visor humano o la liberación de las entradas que quedaron presionadas, Computer sigue bloqueado hasta conciliar el estado. Las llamadas fallidas o abandonadas del agente a Computer no demoran la toma de control. Este límite de control rige las llamadas gestionadas a Computer, incluidas las realizadas dentro de CodeAct. Los procesos del sistema invitado, la automatización de interfaz iniciada desde la shell y los clientes independientes siguen funcionando.

### Actualizar el control de escritorio

[Sigue el procedimiento coordinado de actualización del escritorio](upgrade-notes.md#desktop-control-cutover).

### Escritorios automáticos de Sprites

1. Agrega un proveedor de Sprites con su organización y un token con permisos para gestionar etiquetas de propiedad, ejecutar, eliminar y configurar URL.
2. Crea una plantilla con **Entorno de escritorio** habilitado.
3. Crea una instancia. Cada Sprite nuevo instala Envd, las dependencias del escritorio y Chrome. Console muestra el progreso. Vuelve más tarde para inspeccionarlo o reintenta la instalación si se confirma un fallo.
4. Cuando esté lista, selecciona **Ver escritorio** para obtener una captura. Usa el control de escritorio de una conversación para acceder de forma interactiva.

Un Sprite existente conserva los archivos y la instalación durante la suspensión; un Sprite nuevo vuelve a instalar los componentes. Si la instalación falla, se conserva el destino que pertenece al despliegue para que puedas reintentarla o eliminarlo explícitamente. Sprites no ofrece una operación explícita de detención. El navegador accede mediante autorizaciones de corta duración y autenticación VNC. El token de la API de la nube permanece en Service.
