---
title: Referencia de comandos
description: Referencia completa de subcomandos y opciones globales de a13n-harness-ui y de comandos interactivos de la TUI, como /agent, /model, /steer, /goal y /resume.
---

Los comandos del shell inician y administran Harness UI. Los comandos con barra controlan una conversación dentro de la TUI. Elige una tarea en la tabla y consulta la referencia para ver los argumentos exactos.

| Quiero…                           | Comando                                           | Guía                                                |
| --------------------------------- | ------------------------------------------------- | --------------------------------------------------- |
| Configurar mi primer Agente       | `a13n-harness-ui setup`                           | [Configuración inicial](setup.md)                   |
| Conversar en la terminal          | `a13n-harness-ui`                                 | [Uso de la TUI](everyday-use.md)                    |
| Conversar en el navegador         | `a13n-harness-ui webui`                           | [WebUI](webui.md)                                   |
| Conectar un editor o cliente ACP  | `a13n-harness-ui acp`                             | [Agent Client Protocol](agent-client-protocol.md)   |
| Enviar un mensaje desde un script | `a13n-harness-ui run "PROMPT" --format json`      | [Automatización](automation-and-troubleshooting.md) |
| Localizar o validar mis archivos  | `a13n-harness-ui config path` / `config validate` | [Configuración](configuration.md)                   |
| Comprobar la ejecución local      | `a13n-harness-ui environment status`              | [Entornos](environments-and-projects.md)            |
| Revisar la autenticación          | `a13n-harness-ui auth status`                     | [Modelos y cuentas](models-and-authentication.md)   |

## Invocación desde el shell

```console
a13n-harness-ui [GLOBAL OPTIONS] [COMMAND] [COMMAND OPTIONS]
```

Coloca las opciones globales antes del comando. Por ejemplo, para validar otro árbol de configuración:

```bash
a13n-harness-ui --config ./a13n-harness-ui.yaml config validate
```

Omite `COMMAND` para abrir la TUI. Usa `-h` o `--help` en cualquier nivel, por ejemplo, `a13n-harness-ui run --help`. La ayuda y `--version` se muestran y terminan antes de inicializar la aplicación, la base de datos, el Modelo o el Entorno.

Los argumentos en mayúsculas se sustituyen por valores propios. Los corchetes indican argumentos opcionales en la sintaxis. Las tablas distinguen los valores predeterminados del analizador de comandos de los ajustes cargados desde la [configuración](configuration.md).

### Opciones globales

| Opción                  | Valor                     | Efecto al proporcionarla                                                                                   |
| ----------------------- | ------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `--config`              | Ruta YAML                 | Selecciona el árbol de configuración. La raíz predeterminada es `~/.a13n-harness-ui/a13n-harness-ui.yaml`. |
| `--data-root`           | Ruta de directorio        | Cambia el directorio raíz de datos locales.                                                                |
| `--resume`              | ID del Hilo               | Abre una conversación guardada.                                                                            |
| `--agent`               | ID de Agente              | Selecciona el Agente de una conversación nueva.                                                            |
| `--environment-mode`    | `full-control`, `sandbox` | Selecciona un modo integrado para una conversación nueva.                                                  |
| `--environment-profile` | ID de perfil              | Selecciona un perfil personalizado para una conversación nueva.                                            |
| `--display`             | `concise`, `detailed`     | Reemplaza `display.mode`; el valor configurado por defecto es `concise`.                                   |
| `--no-update-check`     | Indicador                 | Omite las comprobaciones de actualizaciones de la terminal o la WebUI para esta invocación.                |
| `--version`             | Indicador                 | Imprime la versión instalada y termina.                                                                    |

Por defecto, estas opciones no están definidas y los indicadores son falsos. `--environment-mode` y `--environment-profile` son mutuamente excluyentes. `--resume` no se puede combinar con cambios de Agente, Entorno o título destinados a conversaciones nuevas. Reanuda primero y cambia la selección en la TUI.

## Comandos

Cada encabezado nombra el subcomando que va después de `a13n-harness-ui`. Si se indica `--format text|json`, el valor predeterminado es `text`. Los comandos de autenticación y plugins pueden modificar almacenes locales. Las consultas de `config` también abren el estado de la aplicación.

### `webui`

Inicia el servidor web en primer plano. Completa la [configuración de acceso de la WebUI](webui.md) antes de exponerlo a otros equipos.

| Opción                                                            | Valor predeterminado | Finalidad                                                                                                    |
| ----------------------------------------------------------------- | -------------------- | ------------------------------------------------------------------------------------------------------------ |
| `--host ADDRESS`                                                  | `127.0.0.1`          | Dirección IPv4 o IPv6 de escucha.                                                                            |
| `--port PORT`                                                     | `8765`               | Puerto TCP, de 1 a 65535.                                                                                    |
| `--apikey KEY`, `--api-key KEY`                                   | Sin definir          | Reemplaza `A13N_HARNESS_UI_API_KEY`. El valor es visible en los argumentos del shell.                        |
| `--dangerous-skip-permissions`, `--dangerously-bypass-permission` | Desactivado          | Desactiva la autenticación web y mantiene los permisos del Agente.                                           |
| `--share-computer` / `--no-share-computer`                        | Activado             | Comparte archivos, cambios de Git y terminal del anfitrión con la cuenta del sistema operativo del servidor. |
| `--browser-no-sandbox` / `--browser-sandbox`                      | Sandbox activado     | Reemplaza `A13N_HARNESS_UI_BROWSER_NO_SANDBOX`.                                                              |

`--no-share-computer` también desactiva el panel del navegador del anfitrión, su descubrimiento y la automatización. El acceso compartido al anfitrión se controla por separado de los permisos del Agente.

Ejecuta el navegador del anfitrión con un usuario que no sea root y con el sandbox de Chromium activo. Solo debes desactivar la protección de forma explícita en un anfitrión que ya esté aislado por otros medios. Si ejecutas como root sin tomar esa decisión, se rechaza el inicio. `--browser-sandbox` restaura la protección aunque la variable de entorno la desactive. Configura por separado las [rutas de ejecutables del navegador](configuration.md#host-browser).

### `envd update`

Actualiza la instalación nativa de Envd sin abrir la aplicación. Detén primero los daemons que usen esa instalación. Si no indicas otro ejecutable, el comando prepara la versión gestionada que selecciona el cliente Python.

| Opción              | Valor predeterminado | Finalidad                                                                                                  |
| ------------------- | -------------------- | ---------------------------------------------------------------------------------------------------------- |
| `--executable PATH` | Sin definir          | Actualiza el ejecutable independiente en `PATH`.                                                           |
| `--version VERSION` | Sin definir          | Elige una versión nativa exacta. Las instalaciones gestionadas conservan la versión fijada por el cliente. |
| `--check`           | Desactivado          | Comprueba la actualización sin instalar.                                                                   |
| `--force`           | Desactivado          | Reinstala la versión seleccionada. No se puede combinar con `--check`.                                     |

Consulta el procedimiento en [Mantenimiento de Envd](automation-and-troubleshooting.md#logs-updates-and-exit).

### `update`

Actualiza de inmediato la instalación actual de uv tool. No acepta otros argumentos ni pide una segunda confirmación. Termina sin iniciar la TUI ni el asistente de configuración.

### `setup`

Abre la configuración inicial interactiva para elegir un Modelo, el presupuesto de contexto y los permisos de ejecución. Usa `--advanced` para elegir de forma explícita el contexto, el razonamiento, la revisión de herramientas, los subagentes y las instrucciones.

### `add agent`

Crea otro Agente y conserva los Agentes y valores predeterminados existentes. Usa `--advanced` para personalizar el razonamiento, la revisión de herramientas y las instrucciones.

### `add model`

Crea un Modelo reutilizable sin crear ni cambiar un Agente. Usa `--advanced` para personalizar los ajustes de contexto y razonamiento de suscripciones.

### `run`

Envía una solicitud y termina al finalizar la operación. Usa `--format json` si el script necesita el ID del Hilo, el estado o el resultado estructurado.

```bash
a13n-harness-ui run "Reply with one short sentence." --format json
```

| Argumento u opción                 | Valor predeterminado | Finalidad                                                 |
| ---------------------------------- | -------------------- | --------------------------------------------------------- |
| `PROMPT`                           | Obligatorio          | Texto de la solicitud. Usa comillas si contiene espacios. |
| `--resume THREAD_ID`               | Sin definir          | Continúa un Hilo guardado.                                |
| `--agent AGENT_ID`                 | Sin definir          | Elige el Agente de un Hilo nuevo.                         |
| `--environment-mode MODE`          | Sin definir          | Elige `full-control` o `sandbox` para un Hilo nuevo.      |
| `--environment-profile PROFILE_ID` | Sin definir          | Elige un perfil personalizado para un Hilo nuevo.         |
| `--title TITLE`                    | Sin definir          | Da un nombre a un Hilo nuevo.                             |
| `--format text\|json`              | `text`               | Elige el formato de salida.                               |

`run` siempre se ejecuta en modo desatendido. Para trabajo que requiera aprobación, usa una interfaz interactiva. `run --resume` conserva el Proyecto y las raíces guardadas del Hilo. Si una decisión pendiente impide la admisión, resuélvela en una interfaz interactiva antes de reintentar.

### `acp`

Sirve [Agent Client Protocol v1](agent-client-protocol.md) mediante `stdin` y `stdout` en macOS, Linux y Windows. Los diagnósticos salen por `stderr`.

| Opción         | Valor predeterminado | Finalidad                                                                                                                  |
| -------------- | -------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `--unattended` | Desactivado          | Excluye las herramientas que requieren intervención humana en vez de reenviar al cliente solicitudes de permiso puntuales. |
| `--setup`      | Desactivado          | Abre `setup` de forma interactiva para conectar un Modelo. No se puede combinar con `--unattended`.                        |

Antes de `acp` se admiten las opciones globales `--config`, `--data-root` y `--no-update-check`. ACP selecciona Hilos mediante el protocolo y usa los valores configurados de Agente y Entorno, por lo que rechaza `--resume`, `--agent`, `--environment-mode` y `--environment-profile`.

### `storage compact`

Recupera espacio que no se usa en la base de datos SQLite local de metadatos. Antes de ejecutarlo, cierra todas las aplicaciones de Harness UI y los clientes externos de SQLite que usen el directorio raíz de datos seleccionado. Reserva espacio libre de hasta el doble del tamaño de la base.

| Opción                   | Valor predeterminado | Finalidad                                                                                                   |
| ------------------------ | -------------------- | ----------------------------------------------------------------------------------------------------------- |
| `--busy-timeout SECONDS` | 30 segundos          | Tiempo máximo de espera por un bloqueo de SQLite (de 0 a 60 segundos). Solo afecta a la espera de bloqueos. |

### `config path`

Imprime `configuration_path` y `data_root`. Usa el primer valor para localizar el YAML raíz y los directorios de recursos contiguos. Acepta `--format text|json`.

### `config validate`

Valida el árbol de archivos seleccionado y muestra los errores locales de YAML y del esquema o los avisos de capacidades (`--format text|json`). Después, envía una solicitud de prueba para comprobar la conexión con el proveedor o MCP.

### `config show`

Inspecciona la configuración aceptada. Acepta `--format text|json`. Si una edición no superó la validación, la generación aceptada puede diferir de los archivos del disco.

### `config subagents`

Enumera los subagentes incluidos en el paquete e indica cuáles están seleccionados. Acepta `--format text|json`.

### `import subagents`

Muestra una vista previa de la conversión de definiciones de subagentes externas. Revisa los candidatos antes de repetir con `--apply` para escribir las importaciones listas.

```bash
a13n-harness-ui import subagents --product codex --scope project --project-root .
```

| Opción                | Valor predeterminado   | Finalidad                                                     |
| --------------------- | ---------------------- | ------------------------------------------------------------- |
| `--product PRODUCT`   | Obligatorio            | `claude-code`, `cursor` o `codex`.                            |
| `--scope SCOPE`       | Obligatorio            | `user` o `project`.                                           |
| `--project-root PATH` | Sin definir            | Directorio de origen; obligatorio para el ámbito de Proyecto. |
| `--user-home PATH`    | Tu directorio personal | Directorio personal de origen para el ámbito de usuario.      |
| `--apply`             | Desactivado            | Escribe todos los candidatos listos.                          |
| `--format text\|json` | `text`                 | Elige el formato de salida.                                   |

La importación escribe los archivos convertidos. Selecciona los subagentes que quieres usar en la [configuración del Agente](agents-and-subagents.md).

### `plugin install`

Instala un Content Plugin desde Git: `plugin install REPOSITORY`. Usa `--plugin ID` si el repositorio contiene varios plugins y `--ref REF` para elegir una rama, etiqueta o commit. Ambas opciones quedan sin definir por defecto. Acepta `--format text|json`.

### `plugin list`

Enumera los Content Plugins instalados y sus directorios editables. Acepta `--format text|json`.

### `plugin uninstall`

Elimina un plugin con `plugin uninstall PLUGIN_ID`. Borra permanentemente el directorio instalado, incluidas las ediciones locales, sin pedir otra confirmación. Guarda una copia de los cambios antes de ejecutarlo. Acepta `--format text|json`.

### `environment list`

Enumera los modos y perfiles de Entorno disponibles. Acepta `--format text|json`.

### `environment status`

Consulta la instalación local y el estado de ejecución de Envd sin descargar nada, iniciar el daemon ni pedir permisos de escritorio. Acepta `--format text|json`.

### `environment check`

Prepara un perfil integrado y verifica que esté listo sin cambiar el valor predeterminado guardado. La preparación puede descargar la versión correspondiente de Envd.

```bash
a13n-harness-ui environment check --profile environment-envd
```

`--profile` acepta `environment-native`, `environment-envd`, `environment-desktop` o `environment-sandbox`. El valor predeterminado es `environment-envd`. También acepta `--format text|json`. El código de salida `0` indica que está listo y `1` indica que falló la preparación.

Para `environment-desktop`, activa primero Computer Use en los ajustes del entorno de ejecución y reinicia Harness UI. La comprobación puede solicitar permisos del sistema operativo en el anfitrión de Harness. Consulta [Configuración de Envd local](environments-and-projects.md#manage-local-envd).

### `environment configure`

Prepara un perfil y guárdalo como valor predeterminado para conversaciones nuevas. `--profile` es obligatorio y admite las mismas opciones que `environment check`. También acepta `--format text|json`.

Si se completa, termina con `0`. Si falla la preparación, termina con `1` y conserva el valor anterior. Los Hilos existentes mantienen sus selecciones. La preparación del escritorio tiene los mismos requisitos que `environment check`.

### `doctor`

Consulta diagnósticos de la aplicación y sus extensiones. Acepta `--format text|json`. Usa la guía de [solución de problemas](automation-and-troubleshooting.md) para decidir qué revisar según el síntoma informado.

### `extensions`

Enumera las extensiones instaladas y los diagnósticos de los proveedores de Modelos OAuth. Acepta `--format text|json`.

### `app-sdk types`

Exporta las declaraciones TypeScript del SDK v1 de navegador de App Plugins instalado: `app-sdk types DESTINATION`. Usa `-` como destino para escribir en la salida estándar.

```bash
a13n-harness-ui app-sdk types app-sdk-v1.d.ts
```

### `auth status`

Inspecciona la autenticación de Modelos: `auth status [PROVIDER]`. El proveedor opcional puede ser `chatgpt`, `codex`, `grok`, `copilot` o la clave de un proveedor de Modelos OAuth instalado. Acepta `--format text|json`.

### `auth key list`

Enumera referencias a claves de API guardadas sin mostrar los valores secretos. Acepta `--format text|json`.

### `auth key set`

Guarda una clave con `auth key set REFERENCE`, por ejemplo, `auth key set key-primary`. Ingresa el secreto cuando se solicite en el campo oculto. La línea de comandos solo contiene la referencia.

### `auth key delete`

Elimina una clave con `auth key delete REFERENCE`. El comando pide confirmación a menos que agregues `--yes`. Los Modelos que usan esa referencia necesitan otra clave para volver a autenticarse.

### `auth sources`

Enumera los orígenes de cuentas con `auth sources PROVIDER`. El analizador acepta `chatgpt`, `codex`, `grok` y `copilot`. Copilot permite elegir origen y cuenta, y ChatGPT permite elegir el registro nativo. Acepta `--format text|json` y no muestra credenciales.

### `auth select`

Cambia la cuenta y el origen vinculados a este directorio raíz de datos. Primero ejecuta `auth sources copilot` y luego selecciona uno de los inicios de sesión de la lista:

```bash
a13n-harness-ui auth select copilot --source native --account YOUR_GITHUB_LOGIN
```

`PROVIDER`, `--source` y `--account` son obligatorios. `--source` acepta `native` o `copilot_cli_file`. El anfitrión resuelve la ruta del archivo. Usa la misma sintaxis de proveedor que en `auth sources`. Copilot admite ambos orígenes. ChatGPT usa `native` con una clave de registro devuelta por `auth sources chatgpt`. Acepta `--format text|json`.

### `auth logout`

Elimina las credenciales locales seleccionadas con `auth logout PROVIDER`. Usa `chatgpt`, `codex`, `grok`, `copilot` o la clave de un proveedor de Modelos OAuth instalado. En un plugin, se cierra la sesión de su cuenta predeterminada. Acepta `--format text|json`.

Si el origen es un archivo compartido con Copilot CLI, el cierre también quita de ese archivo los campos de token admitidos de la cuenta seleccionada y afecta a Copilot CLI. Las demás cuentas se conservan y el anfitrión no selecciona otro origen automáticamente.

### `login`

Autentícate con `login PROVIDER` usando `chatgpt`, `codex`, `grok`, `copilot` o la clave de un proveedor de Modelos OAuth instalado.

| Opción                                      | Valor predeterminado | Finalidad                                                                           |
| ------------------------------------------- | -------------------- | ----------------------------------------------------------------------------------- |
| `--allow-account-switch`                    | Desactivado          | Permite sustituir otra cuenta guardada.                                             |
| `--device-code` / `--browser`               | `--device-code`      | Elige autorización de dispositivo o devolución de llamada desde el navegador local. |
| `--method device\|browser\|manual_callback` | Valor del proveedor  | Elige un método OAuth declarado.                                                    |
| `--format text\|json`                       | `text`               | Elige el formato de salida.                                                         |

Por defecto, ChatGPT pide pegar la URL de retorno. Codex y Grok admiten devoluciones de llamada desde el navegador local. Copilot solo admite autorización de dispositivo y usa por defecto la identidad pública de la aplicación Copilot. Los suscriptores pueden usarla sin registrar una aplicación OAuth. Consulta la [configuración de Copilot](models-and-authentication.md#github-copilot-subscription) para permisos y compatibilidad.

## Comandos con barra

Escribe estos comandos en el cuadro de redacción de la TUI. Usa Tab para completar argumentos, `/help` o `/?` para ayuda y `/help COMMAND` para un comando concreto. Ejecuta la configuración y el inicio de sesión en tu shell, y responde a las preguntas o aprobaciones pendientes con los selectores interactivos de la TUI.

Las tablas agrupan comandos por tarea. «En curso» indica si el analizador acepta el comando mientras el Agente trabaja. El destino debe estar disponible. Si pulsas Enter en ese estado, el texto y los adjuntos del borrador se envían para orientar la Ejecución.

### Conversación y entrada

| Comando                  | En curso | Uso                                                                                     |
| ------------------------ | -------- | --------------------------------------------------------------------------------------- |
| `/new`                   | No       | Inicia una conversación nueva y conserva el historial guardado.                         |
| `/btw [question]`        | Sí       | Abre una conversación secundaria temporal.                                              |
| `/resume [thread-id]`    | No       | Busca, previsualiza, nombra o reabre una conversación guardada.                         |
| `/history`               | No       | Consulta los mensajes guardados. También se abre con Ctrl+T.                            |
| `/notes`                 | No       | Lee las notas guardadas dentro de los límites de visualización.                         |
| `/goal task description` | No       | Inicia el trabajo guiado por un objetivo, con verificaciones y continuaciones acotadas. |
| `/attach path`           | Sí       | Agrega un archivo o imagen al borrador.                                                 |
| `/paste-image`           | Sí       | Lee una imagen del portapapeles del anfitrión de la TUI.                                |
| `/recover`               | No       | Recupera una solicitud sin enviar.                                                      |
| `/review request-id`     | No       | Inspecciona una solicitud pendiente con la continuación seleccionada.                   |
| `/steer message`         | Sí       | Envía indicaciones a una operación raíz que admita orientación en vivo.                 |
| `/cancel`                | Sí       | Detiene la Ejecución activa.                                                            |
| `/quit`, `/exit`         | Sí       | Sale de la TUI y conserva el estado guardado de la conversación.                        |

`/steer` conserva el mensaje que sigue al comando, incluidas las comillas y los saltos de línea. El ajuste global `input.steering_mode` controla la entrega: por defecto, se intenta una interrupción inmediata o una entrega cooperativa; `queued` espera hasta el siguiente punto seguro. `/cancel` también impide que la finalización de una herramienta vuelva a activar el Agente hasta recibir otra entrada. Para cancelar una herramienta, usa su control específico.

### Selección de Modelo y Entorno

| Comando                                | En curso | Uso                                                                                        |
| -------------------------------------- | -------- | ------------------------------------------------------------------------------------------ |
| `/agent [agent-id]`                    | No       | Selecciona un Agente con su Modelo, instrucciones y herramientas.                          |
| `/model [model-id\|default\|defaults]` | No       | Cambia el Modelo, restaura el predeterminado o configura la comprensión multimedia global. |
| `/fast [on\|off\|ultrafast\|reset]`    | No       | Elige los ajustes Fast o Ultrafast de la sesión.                                           |
| `/pro [on\|off\|reset]`                | No       | Elige razonamiento Pro o Standard, o hereda el ajuste del Modelo.                          |
| `/thinking [level]`                    | No       | Elige un esfuerzo de razonamiento admitido por el Modelo.                                  |
| `/environment [mode]`                  | No       | Cambia la ejecución local de los siguientes turnos.                                        |
| `/import`                              | No       | Previsualiza subagentes externos y permite habilitarlos con herencia del Agente padre.     |
| `/config`                              | No       | Localiza los archivos de configuración.                                                    |

`/model` recuerda el Modelo elegido en el Proyecto. `default` borra tanto la selección de la sesión como la opción recordada. `defaults` abre el editor global de comprensión multimedia con opciones para guardar o cancelar. Las selecciones de velocidad solo afectan a la sesión.

`/thinking` y su autocompletado usan las opciones admitidas por el Modelo seleccionado. `default` hereda los ajustes configurados. Según el adaptador, los niveles explícitos pueden incluir `off`, `minimal`, `low`, `medium`, `high`, `xhigh` y `max`. Para modelos desconocidos solo se ofrece `default`, con una explicación. Los niveles no admitidos se rechazan.

`/environment` acepta `full-control`, `envd`, `desktop` o `sandbox` donde sean compatibles. `envd` y `desktop` preparan el entorno de ejecución antes de cambiar el perfil del próximo turno del Hilo actual. Los valores globales de conversaciones nuevas quedan intactos. Si falla la preparación, se conserva la selección previa.

### Estado y presentación

| Comando                                                                     | En curso | Uso                                                                                                                   |
| --------------------------------------------------------------------------- | -------- | --------------------------------------------------------------------------------------------------------------------- |
| `/help [command]`, `/?`                                                     | Sí       | Muestra ayuda y atajos.                                                                                               |
| `/mode [concise\|detailed]`                                                 | Sí       | Cambia el nivel de detalle de la TUI (`concise` o `detailed`).                                                        |
| `/theme [auto\|dark\|light]`                                                | Sí       | Cambia el tema de la TUI.                                                                                             |
| `/mouse [on\|off]`                                                          | Sí       | Activa o desactiva la captura de la rueda. `off` permite seleccionar y copiar texto con los controles de la terminal. |
| `/status`                                                                   | Sí       | Inspecciona el Modelo, el contexto, el Entorno y el uso de la suscripción.                                            |
| `/ps`                                                                       | Sí       | Consulta procesos observados y el último estado informado.                                                            |
| `/executions [offset\|cancel execution-id]`                                 | Sí       | Recorre las ejecuciones retenidas de herramientas o solicita su cancelación.                                          |
| `/questions [list\|answer execution-id answers-json\|dismiss execution-id]` | Sí       | Abre la tarjeta o el selector de preguntas asíncronas. Usa subcomandos para enumerar, responder o descartar.          |
| `/subagents [execution-id\|next]`                                           | Sí       | Inspecciona Ejecuciones secundarias y resultados conservados.                                                         |
| `/usage [all\|root\|subagents\|details\|subscription\|accounts\|reset]`     | Sí       | Consulta el uso del Hilo, límites o cuentas de suscripción, o créditos confirmados de restablecimiento de Codex.      |

**F3** y **Alt+Q** abren la misma interfaz que `/questions` sin argumentos, incluso si hay una Ejecución activa. `/questions list` imprime IDs de ejecución y comandos de respuesta que puedes copiar. Por ejemplo, `/questions answer exec-id ["Option label",["First choice","Second choice"]]` responde a una pregunta de selección única y luego a una múltiple. `/questions dismiss exec-id` cierra la solicitud sin despertar al Agente.

`/usage details` agrega la atribución por Ejecución. `all`, `root` y `subagents` seleccionan el ámbito del uso. Los límites de suscripción son independientes de los totales de tokens y costo del Hilo. `/executions` consulta el estado local del proceso sin consumir resultados. `cancel execution-id` solicita cancelar esa ejecución retenida. Consulta [Controles de ejecución de herramientas](webui.md#tool-executions-and-immediate-steering).

## Acciones con efectos y límites

| Acción                               | Antes de usarla                                                                                                                          |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `plugin uninstall`                   | Guarda una copia de los cambios locales del plugin. La eliminación es inmediata.                                                         |
| `auth key delete --yes`              | Confirma la referencia: la opción omite la pregunta de confirmación.                                                                     |
| `update`, `envd update`              | La instalación no pide una segunda confirmación. Si aparece un aviso de actualización, ejecuta `a13n-harness-ui update` para instalarla. |
| `import subagents --apply`           | Revisa primero la vista previa: este comando escribe archivos importados.                                                                |
| `run`                                | Siempre es desatendido. Resuelve las decisiones pendientes en una interfaz interactiva.                                                  |
| `webui --dangerous-skip-permissions` | Desactiva solo la autenticación HTTP de la WebUI. Se siguen comprobando los permisos de herramientas del Agente.                         |

## Guías por tarea

- [Configuración inicial](setup.md): Conecta un Modelo y envía el primer mensaje.
- [Configuración](configuration.md): Localiza archivos, edita recursos y valida cambios.
- [Modelos y autenticación](models-and-authentication.md): Selecciona rutas y gestiona credenciales.
- [MCP](mcp.md) y [Habilidades y Content Plugins](skills-and-content-plugins.md): Agrega integraciones.
- [Uso de la TUI](everyday-use.md): Redacta mensajes, inspecciona el historial y responde a decisiones.
- [Agent Client Protocol](agent-client-protocol.md): Conecta Zed, JetBrains o clientes ACP v1 sin interfaz mediante stdio.
- [Automatización y solución de problemas](automation-and-troubleshooting.md): Inspecciona resultados, diagnostica fallos y retoma trabajo guardado.
