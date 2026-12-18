---
title: Conectores
description: Conecta cuentas de servicios externos como GitHub a Harness UI para usar las mismas conexiones en chats interactivos de la WebUI y flujos automatizados del Bot.
---

Los Conectores aportan cuentas y herramientas compartidas en la instancia a las conversaciones de la WebUI y al [Bot](bot.md). Cada conexión tiene su propia configuración, credenciales privadas y estado. Puedes conectar varias cuentas del mismo tipo. Las conversaciones de terminal, Live y los subagentes no reciben automáticamente las herramientas de los Conectores.

## Conectar GitHub

1. Abre **Settings → Connections → Connectors**.
2. Elige **Add connection → GitHub**, asigna un nombre a la cuenta y selecciona **Continue**. Si cancelas antes de continuar, no se crea la cuenta.
3. Si necesitas un token, abre **Create a personal access token**. Elige los permisos de repositorio y organización que correspondan al trabajo que quieres autorizar.
4. Ingresa el token y selecciona **Save connection** para finalizar la configuración y cerrar el diálogo.
5. Envía un nuevo mensaje que pida usar la conexión. Una Ejecución que ya esté en marcha conserva las herramientas que tenía al iniciarse.

La lista de conexiones muestra primero las cuentas guardadas, con un estado de preparación para cada una. Si sales antes de configurar una cuenta nueva, puedes elegir **Keep for later** para conservarla o **Remove connection** para eliminarla. Para retomar una cuenta conservada, elige **Continue setup**.

El tipo de token, la aprobación de la organización y los permisos de GitHub determinan qué operaciones puedes realizar. Guardar solo almacena la configuración localmente. Para comprobar la conexión con GitHub, elige **Test connection** en el menú de la cuenta. El proveedor ya conoce los datos de conexión de GitHub; la configuración solo pide tu token.

Al guardar por primera vez, debes proporcionar un token que no esté vacío. Se eliminan los espacios al inicio y al final, y se rechazan los caracteres de control. Si ya hay un token guardado, deja el campo vacío para conservarlo. **Saved** confirma que se guardó un token y **Remove saved token** lo elimina. Elige entre reemplazar y eliminar: no se pueden enviar ambas acciones juntas. Las credenciales se guardan en texto plano en la base de datos privada de la instancia, protegida por los permisos del sistema de archivos del equipo anfitrión. Introduce el token solo en el formulario de configuración, nunca en chats, instrucciones de Agente o llamadas a herramientas.

El Conector de GitHub aporta herramientas MCP. No consulta notificaciones, no crea entradas automáticas para el Bot y no implementa su propia aplicación OAuth de GitHub.

## Conectar Linear o Notion

1. En **Settings → Connections → Connectors**, elige **Add connection → Linear** o **Notion**, asigna un nombre a la cuenta y continúa.
2. Elige **Connect** y concede el permiso en el navegador. Si se bloqueó la ventana emergente, usa **Continue authorization**. La autorización se guarda de forma privada en la instancia y los tokens se renuevan automáticamente.
3. Pulsa **Test connection** para comprobar por separado la conexión MCP y luego **Done**. Envía un nuevo mensaje para incorporar las herramientas de la conexión a una Ejecución.

Linear concede acceso de lectura y escritura por defecto. Para cambiar de modo, abre la configuración de la cuenta, elige `read_only` o `read_write` en **Access** y pulsa **Save settings**. Después, abre **Edit connection** y vuelve a autorizar. El modo de solo lectura usa el endpoint de solo lectura y el alcance exacto `read`. El modo de lectura y escritura usa el endpoint estándar y los alcances que anuncia el proveedor. El cambio en cualquier dirección borra la autorización local anterior. Una vez que autorices, envía un nuevo mensaje para incorporar las herramientas seleccionadas. Notion solicita los alcances detectados y no tiene un ajuste local de solo lectura. Revisa su pantalla de consentimiento y los permisos del espacio de trabajo. Ninguna de las dos integraciones declara eventos automáticos ni activa al Bot. GitHub sigue usando la configuración con token de acceso personal.

Usa **Reconnect** si caduca la autorización o no se puede renovar de forma segura. **Disconnect** elimina la autorización local. Al cerrar una configuración incompleta, se cancela el inicio de sesión pendiente; si llegaste a autorizar, la autorización queda guardada. El inicio de sesión inicial y la reconexión requieren la WebUI. Estos proveedores usan el mismo [servicio DCR OAuth](mcp.md#oauth-authorization) que los recursos MCP habituales y comparten su aplicación OAuth y su almacén de tokens.

## Conectores y servidores MCP

Los Conectores ofrecen servicios específicos, como GitHub, con una configuración de cuentas que controla el proveedor de cada servicio. El selector **Add connection** enumera las integraciones instaladas.

Configura otros servidores MCP en la sección aparte [Servidores MCP](mcp.md). Esos recursos los selecciona cada Agente y también funcionan en la TUI. El soporte de MCP remoto del SDK de Conectores es una biblioteca Python para desarrollar integraciones con servicios concretos.

## Acceso del Agente a las herramientas

Para descubrir herramientas de Conectores, el Agente usa `list_connectors`, `list_connector_tools`, `discover_connector_tools` y `describe_connector_tool`. Para ejecutarlas, usa `call_connector_tool`. Cada cuenta usa su **Group name** guardado, como `github` o `work-github`, y su descripción identifica la cuenta. Al crear la conexión se sugiere un nombre normalizado. Puedes editarlo antes de continuar o más tarde en **Manage → Account settings**. Cada nombre de grupo debe ser único entre conexiones, empezar con una letra y usar hasta 32 caracteres, entre letras minúsculas, dígitos y guiones no consecutivos. Cambiar el nombre visible conserva el grupo guardado. Si cambias el grupo, inicia una nueva Ejecución para usar sus herramientas.

Al actualizar, las cuentas existentes reciben nombres de grupo legibles, con sufijos numéricos cuando hace falta. Se conservan los IDs, las credenciales y la configuración guardada. Inicia una nueva Ejecución si la configuración capturada es anterior a la introducción de nombres de grupo explícitos.

Con CodeAct activado, el Agente puede esperar esas mismas operaciones dentro de `run_code` o `run_program`. GitHub y los demás proveedores que usan la biblioteca Remote MCP admiten esta vía. Los métodos del proveedor siguen accesibles mediante `call_connector_tool`; no se convierten en funciones independientes de Python. Otros plugins declaran su propia política de CodeAct, que aparece como `codeact_eligible` en los resultados de descubrimiento. Se mantienen los permisos y las comprobaciones de la cuenta capturada. Las llamadas que requieren una aprobación que no se puede resolver en línea deben usar la vía habitual de llamada a herramientas. CodeAct no guarda un punto de ejecución de Python suspendido ni repite por sí solo las llamadas anteriores.

## Configurar desde una conversación

Un Agente puede ofrecer una tarjeta para configurar una conexión. La tarjeta no recibe credenciales ni crea una cuenta o sesión de configuración por sí sola. Elige una cuenta existente o **Add another account** y abre el mismo diálogo de configuración que verías en los ajustes. Los formularios se abren por separado de la transcripción. Cuando la cuenta está lista, la tarjeta pasa a mostrar una confirmación compacta con un enlace **Manage**.

Las tarjetas de un chat normal siguen visibles fuera de los bloques de trabajo contraídos, incluso si provienen de CodeAct. El Bot puede publicar deliberadamente una tarjeta de configuración en su conversación habitual y mantener contraída la actividad interna de herramientas. Los invitados pueden ver una tarjeta publicada expresamente; para configurar la instancia se necesita acceso completo al entorno de trabajo.

Al completar la configuración se actualizan los ajustes guardados. Para usar la conexión, envía un nuevo mensaje intencional. La configuración no inicia Ejecuciones ni vuelve a ejecutar operaciones bloqueadas.

## Cambiar, desactivar o eliminar un Conector

**Manage**, en el menú de la cuenta, abre un resumen de solo lectura, indicadores de credenciales guardadas y los ajustes generales. **Edit connection** abre el formulario de configuración por separado. El menú también ofrece **Set up again**. Los nombres permiten distinguir cuentas. Desactivar una conexión impide operaciones nuevas y retiene las entradas externas pendientes. Las escrituras ya realizadas en el servicio externo se conservan. Eliminar una conexión borra sus credenciales privadas, estado y entradas pendientes. Los IDs de cuentas eliminadas no se reutilizan.

Si la configuración o un segundo navegador cambia los ajustes guardados, los diálogos sin editar se actualizan automáticamente. Si ya hay un borrador, se conserva y se muestra un conflicto. Selecciona **Reload saved settings** antes de guardar. Si cierras un diálogo con cambios sin guardar, debes confirmar que quieres descartarlos. Al reabrir la configuración de GitHub después de cambiar una cuenta, el formulario usa los datos guardados actuales. Si un formulario abierto quedó desactualizado, rechaza las acciones: elige **Refresh status** y luego **Start again** para recargarlo. Los campos privados se limpian al enviar la acción. Si la respuesta de una acción es incierta, usa **Refresh status**; comprueba el estado externo antes de reintentar de forma explícita. Las sesiones de configuración caducan y no sobreviven a un reinicio de la aplicación, pero la configuración guardada se conserva.

Una única aplicación WebUI controla el Bot y los Conectores del directorio raíz de datos. Otra aplicación puede inspeccionar el estado guardado, pero no operar las cuentas. Si falta el plugin, sus datos de conexión se conservan y la conexión queda marcada como no disponible.

## Reglas de eventos y entrega al Bot

Un plugin puede declarar eventos, condiciones y la opción **Deliver external input to Bot**. Los ajustes convierten las condiciones del plugin en campos estructurados. Cada plugin define cómo detectar coincidencias; el anfitrión no interpreta un lenguaje universal de reglas.

La recolección y la detección de coincidencias funcionan con independencia del estado de activación o pausa del Bot. La entrada aceptada usa la bandeja compartida y acotada del Bot. La entrega queda en espera si el Bot está desactivado o pausado, falta un Modelo o hay decisiones humanas pendientes. Editar reglas conserva las coincidencias ya guardadas; desactivarlas las retiene y eliminarlas las borra. El proveedor de GitHub no declara fuentes de eventos.

## Desarrollar un Conector de confianza

Importa el SDK público desde `a13n_harness_ui.connectors`. Una `Definition` suministra una declaración segura, validadores Pydantic de configuración y condiciones, y un contexto asíncrono que entrega un `Controller`. El controlador proporciona estado, configuración opcional, capacidades y capturas nativas, servicios y un productor asociado a la generación de configuración. Registra definiciones explícitas mediante `HarnessUiIntegrations(connectors=(definition,))` o publica una fábrica sin argumentos en el grupo de puntos de entrada de Python `a13n_harness_ui.connectors`.

```toml
[project.entry-points."a13n_harness_ui.connectors"]
example = "example_connector:Example"
```

Usa el contexto vinculado para credenciales privadas, estado acotado, confirmaciones atómicas de estado y entradas, y búsqueda de servicios tipados. Realiza la E/S externa antes de la confirmación, que debe ser breve. Incluye una versión de códec en tu documento de estado. Cuando se guarda un evento seleccionado, confirma juntos la entrada y el cursor. Si se rechaza esa operación, deja el cursor intacto. Respeta la versión de configuración capturada y la política de entrega al Bot.

El perfil de formularios admite objetos, cadenas y contraseñas, booleanos, números, enumeraciones, campos que aceptan nulos, listas y filas, y referencias locales acíclicas. Marca los campos secretos como `writeOnly`. Un esquema de configuración con `readOnly: true` en la raíz mantiene visible el resumen de la cuenta y reserva las ediciones para el flujo de configuración. Las sugerencias opcionales son `x-a13n-saved` (lista raíz de rutas JSON Pointer para identificar secretos guardados), `x-a13n-null-label`, `x-a13n-selected-label`, `x-a13n-empty-label` y `x-a13n-add-label` (textos visibles por campo). Estas sugerencias solo indican presencia y textos de interfaz. Excluye los valores de las credenciales del estado, el contexto, las capturas, los valores de configuración, los registros y la entrada que ve el modelo. Los esquemas fuera de este perfil se marcan como no disponibles.

Los controladores mantienen los recursos compartidos hasta que terminan las Ejecuciones raíz admitidas. Las herramientas nativas siguen siendo capacidades por Ejecución. El productor en segundo plano se reinicia al cambiar la configuración. Las acciones de configuración son explícitas y se ejecutan en serie. Las lecturas observan el `Step` actual y un worker opcional del flujo se encarga de las esperas externas. Cierra los recursos opcionales del flujo tras una cancelación. Los plugins de Conectores se ejecutan como código Python de confianza en el proceso anfitrión.

### Convenciones de presentación

Todos los Conectores usan la misma lista de cuentas y el mismo sistema de formularios. En `Declaration`, `brand="github"` selecciona una marca reconocida y `logo_url="https://example.com/logo.png"` ofrece una imagen pública para un servicio que no está registrado. Ambos son opcionales y no requieren registrar el proveedor en el frontend. Usa una URL estable y sin credenciales: el navegador la carga sin encabezado de referencia. Si la imagen falta, no es compatible o falla al cargar, se muestra un icono genérico. Usa un nombre de servicio corto y una descripción concisa.

`SetupAction(icon="save", ...)` declara una sugerencia semántica. Los valores admitidos son `edit`, `test`, `save`, `continue`, `done`, `refresh`, `open_url` y `copy`. El anfitrión elige el icono y su disposición. Las acciones secundarias de envío `edit` y `test` aparecen como botones con iconos, ayudas al pasar el cursor y etiquetas accesibles. Las primarias y las de confirmación conservan su texto. Las sugerencias desconocidas u omitidas también conservan el texto. Las acciones de URL y copia usan el icono de su tipo por defecto. Mantén el comportamiento independiente del icono y la presentación independiente del ID de la acción. Evita incluir secretos en las URL de los logotipos y muestra con claridad los permisos, la diferencia entre guardar y probar una conexión y las instrucciones de recuperación.

### Implementar un servicio con Remote MCP

Usa `a13n_harness_ui.connectors.remote_mcp.RemoteMcp` como clase base de tu controlador para reutilizar herramientas nativas y acceso programático tipado. Combínalo con una `Definition` que defina el nombre del servicio, el modelo de configuración y su flujo de configuración, y que devuelva tu `Controller` desde `open()`. Implementa `connection(configuration)` para devolver un `ResolvedMcpRecipe` seguro o `None` mientras la cuenta esté incompleta. Fija el endpoint del servicio y la política de transporte en el código. Referencia los encabezados privados mediante `McpPrivateValueSource` para que la receta no incluya los valores de las credenciales.

La biblioteca aporta captura nativa de MCP, creación de capacidades, resolución de credenciales y comprobaciones de generación y activación. Para DCR OAuth, define `oauth` en la receta remota y usa el servicio OAuth que gestiona la aplicación desde el contexto vinculado. Usa también una acción de configuración `oauth` para mostrar los controles de autorización compartidos. Linear y Notion muestran esta vía sin duplicar el almacenamiento ni la renovación de tokens. Un proveedor puede seleccionar herramientas nativas en su receta (`None` permite todas y una tupla vacía no permite ninguna) sin exponer los controles de transporte MCP en el frontend. Consulta el [proveedor de GitHub](https://github.com/converge-ai-labs/agent-foundation/blob/main/packages/a13n-harness-ui/a13n_harness_ui/connectors/github.py) para ver una implementación concreta.

El controlador también publica la versión 1 de un servicio `mcp` tipado sin exportar credenciales:

```python
from a13n_harness_ui.connectors.remote_mcp import RemoteMcpService

service = context.service(
    "connector-account-id", "mcp", api_version=1, expected_type=RemoteMcpService
)
tools = await service.list_tools()
```

El proveedor comprueba internamente el estado de activación, la configuración actual y la selección de herramientas. Las herramientas MCP que usa el Agente siguen pasando por el transporte nativo y por ToolSearch. Consulta el [ejemplo ejecutable de un Conector](https://github.com/converge-ai-labs/agent-foundation/tree/main/examples/harness-ui-connectors) para ver las declaraciones, la configuración, la detección de coincidencias que controla el plugin y la recepción atómica de entradas.
