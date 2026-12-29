---
title: Conectar un cliente ACP a Harness UI
description: Usa Harness UI como Agente ACP v1 en Zed o JetBrains, o inícialo desde otro programa a través de la entrada y salida estándar, sin aprobaciones interactivas.
---

`a13n-harness-ui acp` sirve [Agent Client Protocol (ACP)](https://agentclientprotocol.com/) v1 a través de `stdin` y `stdout` en macOS, Linux y Windows. Usa tu configuración local de Harness UI y guarda los Hilos en SQLite. Los diagnósticos se envían a `stderr`.

## Conectar tu editor

Busca la ruta absoluta del ejecutable con `command -v a13n-harness-ui` en macOS o Linux, o con `(Get-Command a13n-harness-ui).Source` en PowerShell en Windows. La ruta absoluta funciona aunque el editor use otro `PATH`.

En Zed, agrega un agente personalizado a tus ajustes:

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

En JetBrains AI Assistant, agrega un Agente ACP personalizado (para clientes configurados mediante `~/.jetbrains/acp.json`):

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Selecciona **Harness UI** en el cliente. Si el cliente ofrece **Set up Harness UI**, selecciónalo para conectar un Modelo y configurar un Agente en una terminal. Después, vuelve a abrir la sesión. También puedes ejecutar `a13n-harness-ui acp --setup` o seguir la [guía de configuración de Harness UI](setup.md). Envía un mensaje breve para comprobar la configuración. En modo interactivo, Harness UI envía al editor las solicitudes de aprobación de herramientas. **Allow once** y **Reject once** se aplican solo a esa llamada y conservan las reglas de permisos guardadas.

Para usar otro árbol de configuración, coloca las opciones globales antes de `acp`:

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

`acp` y `acp --setup` aceptan las opciones globales `--config`, `--data-root` y `--no-update-check`. Usa las mismas rutas de configuración y datos en el editor y en la configuración inicial. Añade `--agent`, `--environment-mode` o `--environment-profile` antes de `acp` para fijar valores predeterminados para las sesiones nuevas. Al reabrir una sesión se conserva el Agente guardado. Selecciona el Hilo mediante ACP; el comando no admite `--thread` ni `--resume`.

## Ejecutar desde otro programa

Inicia `a13n-harness-ui acp --unattended` con tuberías para `stdin` y `stdout`, conecta por ellas un cliente ACP v1 y lee los diagnósticos en `stderr`:

1. Llama a `initialize`.
2. Llama a `session/new` con la ruta absoluta `cwd` del espacio de trabajo, o a `session/resume` con el ID de la sesión existente y su primera raíz local guardada. Si la reanudación falla, obtienes un error y no se crea otra sesión.
3. Envía `session/prompt` y sigue las notificaciones `session/update` en vivo mientras esperas la respuesta. Usa `session/cancel` para detener un turno en curso. El resultado final de la solicitud confirma la respuesta definitiva.

Consulta las credenciales locales con `auth/status`. `session/options` muestra las opciones de Agente, Entorno y Modelo sin iniciar un Agente externo. En `configOptions`, elige primero `agent` y, si hace falta, `environment`; después, configura el Modelo. Los Agentes ACP externos requieren Full Control y su propio inicio de sesión. `session/set_config_option` guarda los cambios cuando la sesión está inactiva.

En `session/new`, `session/load`, `session/resume` y `session/fork`, envía la lista completa `additionalDirectories` junto con `cwd`. Si la omites, solo se usa `cwd`. Para añadir instrucciones de texto, usa `systemPrompt` con `mode: "append"`. Al reabrir, vuelve a enviar los directorios, las instrucciones y los servidores MCP que quieras usar en esa conexión. Los mensajes admiten imágenes, audio, recursos incrustados y enlaces a recursos. Harness UI no accede a esos enlaces.

`session/status` indica `open` o `saved`. `session/load` reproduce el texto y las llamadas a herramientas; `session/resume` omite la reproducción. `session/fork` abre una copia independiente en el mismo `cwd`. Usa `session/set_title` para cambiar el título. `session/close` detiene el turno actual y conserva el Thread. `session/archive` también lo oculta de la lista predeterminada. Usa `session/list` con `archived: "only"` y luego `session/unarchive` para restaurarlo. `session/delete` elimina el Thread de forma permanente.

El modo desatendido oculta las herramientas que necesitan intervención externa o tienen el permiso efectivo `ask` o `deny`, y rechaza las solicitudes de permiso e información de Agentes ACP externos. Las herramientas MCP no interactivas y Shell conservan sus permisos habituales; las llamadas a Shell que requieran aprobación fallan. Resuelve las decisiones guardadas en una sesión ACP interactiva, en la TUI o en la WebUI. Para enviar una sola solicitud desatendida, usa [`a13n-harness-ui run`](command-reference.md#run).

## Usar el perfil de a13n

Un cliente ACP estándar puede mostrar el progreso de las herramientas, los diffs de archivos que corresponden al espacio de trabajo local, los títulos de sesión, los comandos disponibles y el uso observado. Los clientes compatibles con los avisos de ACP, la compactación y los subagentes pueden solicitar esas funciones durante `initialize`.

### Inspeccionar la sesión actual

Escribe `/status`, `/context`, `/usage`, `/tools`, `/work`, `/subagents`, `/executions` o `/config` en una sesión ACP interactiva. Estos comandos consultan el Hilo actual sin llamar al modelo ni agregar un mensaje al historial. `/usage root` limita los totales al Agente raíz y `/usage subagents` muestra los de sus descendientes. En las sesiones desatendidas, activa expresamente los comandos con barra para usarlos.

Para inspeccionar desde código, llama a `_a13n/inspect` con el `sessionId` admitido. Por ejemplo, pasa `sections: ["context", "usage", "inventory"]` para obtener cuánto contexto se está usando, el uso acumulado observado del Hilo y su inventario. La misma solicitud admite consultas de `transcript`, `savedOutput` y `childOutput`. Usa los cursores y referencias a resultados guardados que devuelve el servidor. Puedes consultar un Hilo mientras procesa una solicitud.

### Negociar actualizaciones estructuradas

La respuesta de `initialize` anuncia `dev.a13n.harness-ui` (`version: 2`) y sus funciones. ACP estándar mantiene `protocolVersion: 1`. Los clientes compatibles con el perfil pueden enviar estas `clientCapabilities` en `initialize`:

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

`version` es opcional en las solicitudes. Si lo envías, debe ser `2`. `events` habilita `_a13n/event`, los informes detallados de uso y las actualizaciones de citas. Cada actualización de citas es un `agent_message_chunk` vacío con el `messageId` nativo del texto anotado. `contextBreakdown` agrega el desglose opcional de caracteres de texto. `slashCommands` habilita los comandos locales en sesiones desatendidas. Sin estas opciones, el cliente puede seguir recibiendo actualizaciones estándar de ACP y leyendo `_a13n/inspect`.

Usa `usage_update` para mostrar la ventana de contexto actual y el costo acumulado conocido en USD. El campo `usage` del resultado mide el turno actual. Los totales del Hilo en los metadatos del perfil separan el uso del Agente raíz del de sus descendientes e identifican los modelos con costos desconocidos. Los fragmentos del informe de uso describen cambios, así que usa los totales publicados del Hilo para mostrar agregados.

Para orientar un turno con identificadores, pasa un nuevo `turnId` y un `inputIds` por bloque en el espacio de nombres del perfil dentro de `_meta`. `_a13n/input_accepted` confirma que una entrada se incorporó a la solicitud principal. `_a13n/steer` se dirige al turno abierto con `sessionId`, `turnId`, `inputId` y `text`. Evita reenviar la entrada si se pierde la conexión o si recibes `delivery: "unknown"`. Si la solicitud finaliza correctamente, sus metadatos de perfil identifican la respuesta guardada con `finalMessage` cuando está disponible.

### Conectar servidores MCP para una sesión

Cada vez que abras una sesión, envía en `mcpServers` servidores de confianza por stdio, Streamable HTTP o SSE. Usa HTTPS para los servidores remotos. Las direcciones de bucle local admiten HTTP con cabeceras de autorización. Los servidores se inician bajo demanda durante un Run.

**Con `--unattended`, si omites `unattendedSafeMcpServers`, todos los servidores enviados pueden iniciarse.** Usa `[]` para bloquearlos todos o indica los nombres permitidos como en el ejemplo. Se mantienen los permisos de las herramientas y no se solicita intervención humana. Consulta los servidores excluidos en `omittedMcpServers`:

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

Para administrar Proyectos, Hilos y la bandeja de entrada, usa por separado el [endpoint MCP de administración de WebUI](http-api.md#manage-projects-threads-and-inbox-over-mcp).

> [!WARNING]
> El proceso ACP usa el Entorno configurado en Harness UI. Las reglas de aislamiento del editor no se aplican. Usa solo comandos MCP por stdio de confianza: se ejecutan directamente en el equipo anfitrión de ACP.
