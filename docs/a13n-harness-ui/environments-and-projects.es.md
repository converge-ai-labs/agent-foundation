---
title: Entornos y Proyectos
description: Organiza Proyectos con varias raíces, cambia entre Full Control y los sandboxes de Envd, y vincula dispositivos Envd remotos a Harness UI.
---

Un **Entorno** define dónde lee archivos y ejecuta comandos el Agente. Un **Proyecto** agrupa conversaciones y proporciona directorios de trabajo y ajustes predeterminados.

## Elegir un Entorno

Inicia Harness UI desde el directorio del proyecto con el modo de ejecución que necesites:

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- Usa `/environment` en la TUI o **Environments** en el cuadro de redacción de la WebUI para cambiar el modo de los próximos turnos.
- Usa `--environment-profile <id>` para elegir un perfil personalizado. Consulta los perfiles con `a13n-harness-ui environment list --format json`.

## Permisos de ejecución

| Perfil integrado      | Entorno de ejecución y permisos                                                                        |
| --------------------- | ------------------------------------------------------------------------------------------------------ |
| `environment-native`  | Ejecuta directamente con tu cuenta del equipo anfitrión (sin daemon Envd)                              |
| `environment-envd`    | Full Control mediante Envd local, con Computer Use desactivado                                         |
| `environment-desktop` | Full Control mediante Envd local, con Computer Use activado                                            |
| `environment-sandbox` | Envd aísla los archivos y procesos en un sandbox del sistema operativo que hereda la red del anfitrión |

- **Full Control** hereda el `PATH`, las variables exportadas y los permisos de la cuenta de tu terminal. En los Threads locales normales, las herramientas de archivos y el directorio inicial de la shell admiten rutas absolutas y `..` dentro de los permisos de la cuenta, también desde el espacio temporal del Thread sin un Project. Las lecturas explícitas siguen los enlaces simbólicos. Empieza en el directorio de trabajo y respeta el alcance de la tarea. Desactivar la shell o exigir que se revisen sus comandos no limita las rutas accesibles a las herramientas de archivos. Elige Sandbox para imponer límites en el sistema de archivos.
- **Sandbox** limita la escritura a las raíces del Proyecto y a `tmp/` del Hilo. Linux y macOS también restringen las lecturas. En Windows, MXC (experimental) restringe las escrituras pero permite un acceso amplio de lectura al disco local. Si Sandbox falla, Harness UI informa del error y mantiene el modo seleccionado. Consulta el [aislamiento de Envd](../a13n-envd/isolation.md) para ver los límites en cada sistema operativo.

### Administrar Envd local

Abre **Settings → Environments → Local runtime** (o usa la CLI) para instalar, iniciar, comprobar o detener el binario gestionado de Envd que necesitan Sandbox y Computer Use local:

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

Para activar Computer Use (control de escritorio) en el anfitrión, activa **Desktop capability** en **Settings → Environments**, reinicia Harness UI y ejecuta **Check permissions** en ese equipo.

## Referencia del archivo de Proyecto

Para un Proyecto con varios directorios o ajustes reutilizables, guarda `projects/work.yaml` junto al archivo raíz de configuración:

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

Valida con `a13n-harness-ui config validate`. La primera raíz es el directorio desde el que se inicia la TUI y el directorio de trabajo predeterminado.

### Valores predeterminados de conversaciones nuevas

Agrega un bloque `defaults` al archivo del Proyecto (o edita **Project settings** en la WebUI):

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

El orden de prioridad para conversaciones nuevas es: selección explícita en el inicio o la interfaz → valores del Proyecto → valores del Agente → valores del YAML raíz. Las conversaciones existentes conservan su selección a menos que pulses **Apply Project defaults**.

## Vincular Dispositivos

Conecta otro equipo mediante Envd para que los Agentes puedan acceder a archivos y ejecutar comandos de forma remota.

### Conectar y aprobar Envd

1. En el equipo remoto, ejecuta:

```console
a13n-envd connect https://your-webui-host.example.com --host work
```

2. Abre en la WebUI la URL de aprobación que aparece y aprueba el código de verificación.
3. En **Project settings → Environments** (o **Conversation details → Configuration**), vincula el Dispositivo aprobado, elige un directorio de trabajo y configura las operaciones permitidas.

Para mantener la suspensión habitual durante el trabajo remoto, añade `--keep-awake off` al comando. Consulta [suspensión automática](../a13n-envd/configuration.md#idle-sleep-during-remote-work).

Para definir manualmente Dispositivos HTTP o con WebSocket inverso, guarda un archivo `devices/*.yaml` con referencias a las credenciales. Mantén los tokens fuera del archivo.

Si un Dispositivo se desconecta, el chat puede continuar sin las Skills ni el contexto opcionales de ese Dispositivo. Las solicitudes que necesitan sus archivos o comandos siguen dirigidas al mismo Dispositivo. Para volver a usarlo, conéctalo de nuevo y envía otro mensaje.

Si el mismo Dispositivo se reinició sin cambios de configuración, el siguiente turno que lo necesite abrirá una nueva Sesión y mostrará un aviso en el chat. Los comandos anteriores no se vuelven a ejecutar automáticamente. Comprueba el resultado del comando original antes de reintentarlo.

### Revocar un Dispositivo

Abre **Settings → Environments → Devices** y pulsa **Revoke** para invalidar de inmediato la credencial de un Dispositivo e impedir nuevas conexiones. Si olvidas la configuración local, solo se elimina la entrada guardada. Los archivos remotos se conservan.

## Perfiles de Entorno personalizados

Crea perfiles en `environment_profiles/*.yaml` (con `schema_version: "1"`, `kind: environment_profile`, `id` y `name`) para usar proveedores de sandboxes en la nube (Docker, E2B, Modal, Daytona, Vercel, Sprites) o políticas personalizadas de tráfico saliente y aislamiento de Envd. Consulta la [introducción a los Entornos](../environments/index.md) para ver ejemplos de proveedores.
