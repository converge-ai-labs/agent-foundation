---
title: Configuración del daemon y transportes
sidebarTitle: Configuración y transportes
description: Configura stdio, HTTP y WebSocket inverso en Envd, los valores predeterminados de sesión, la habilitación de comandos y la recopilación de telemetría.
---

Configura `a13n-envd` al iniciarlo para elegir cómo se conecta al host, qué comandos permite y con qué cuenta del sistema operativo se ejecuta. Para usar un contenedor precompilado con ajustes de aislamiento, consulta [Imagen de sandbox](sandbox.md).

## Conectar con Service

Registra un equipo en un espacio de trabajo de Service con un token de API que tenga permiso `write`, guardado en un archivo con permisos `0600`:

```sh
a13n-envd connect-service https://control.example.com --host work \
  --workspace-id ws_example --api-token-file /private/path/api-token \
  --default-working-directory /path/to/project
```

La primera ejecución registra el equipo y guarda la credencial propia del dispositivo en `--state-dir` (`~/.a13n-envd` por defecto). En los reinicios posteriores, ejecuta `a13n-envd connect-service work` sin el archivo del token de API.

Si pierdes la credencial guardada, rótala con `POST /api/v1/client-environments/{id}/rotate-credential?workspace_id=…` (con `If-Match`), guarda el token nuevo en un archivo privado y reinicia con `--credential-file /private/path/device-token`.

## Conectar con Harness UI

Inicia una conexión saliente a un servidor de Harness UI:

```console
a13n-envd connect https://host.example.com --host work
```

1. Abre la URL de aprobación que se muestra, inicia sesión y aprueba el código de verificación correspondiente.
2. Mantén Envd en ejecución. En los reinicios posteriores, ejecuta `a13n-envd connect work`.

Se requiere HTTPS salvo en la interfaz de bucle local (`http://127.0.0.1:8765`). Usa `--ca-file` para una CA privada, `--name` para el nombre visible y `--default-working-directory` para la ruta predeterminada.

### Instancias y hosts guardados

Envd guarda su identidad de dispositivo y las credenciales de cada host en `--state-dir` (`A13N_ENVD_STATE_DIR`, por defecto `~/.a13n-envd` en Unix o `%LOCALAPPDATA%/.a13n-envd` en Windows).

Para conectar un mismo equipo a dos hosts, ejecuta un proceso independiente con su propio `--instance` y `--host`:

```console
a13n-envd connect https://personal.example.com --instance personal --host personal
a13n-envd connect https://team.example.com --instance team --host team
```

Conserva el directorio de estado entre reinicios y protégelo como una credencial de cuenta.

## Habilitar comandos

De forma predeterminada, Envd solo permite operaciones de archivos. Habilita Full Control para exponer `/bin/sh` (Unix) o PowerShell (Windows) con la cuenta de ejecución:

```bash
A13N_ENVD_FULL_CONTROL=1 a13n-envd connect https://host.example.com
```

También puedes omitir `full_control` y definir explícitamente `trusted_executable_roots` y `shell_profiles` en el JSON del daemon:

```json
{
  "default_working_directory": "/absolute/path/to/workspace",
  "trusted_executable_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
  "shell_profiles": [
    {
      "profile_id": "sh",
      "display_name": "POSIX shell",
      "native_executable": "/bin/sh",
      "fixed_arguments": ["-c"],
      "executable_search_roots": ["/usr/local/bin", "/usr/bin", "/bin"],
      "max_script_bytes": 1048576
    }
  ]
}
```

## Capas de configuración

<span id="minimal-standalone-configuration"></span>

Envd combina cinco capas, de menor a mayor prioridad. Los objetos se combinan de forma recursiva; los valores escalares y las listas se sustituyen:

1. Valores predeterminados integrados
2. `--config /path/to/a13n-envd.json`
3. `A13N_ENVD_CONFIG_JSON`
4. Variables de entorno escalares `A13N_ENVD_*` (por ejemplo, `A13N_ENVD_FULL_CONTROL=true`, `A13N_ENVD_DEVICE_ID=...`, `A13N_ENVD_ALLOW_SUDO=false`)
5. Opciones explícitas de la CLI

## Perfiles de transporte

Configura `A13N_ENVD_TRANSPORT` según tu despliegue:

| Perfil              | Dirección                       | Uso típico                                             |
| ------------------- | ------------------------------- | ------------------------------------------------------ |
| `stdio`             | Tuberías del proceso padre      | Daemon local administrado por el host (predeterminado) |
| `http`              | El host se conecta a Envd       | Daemon con HTTPS directo o HTTP por bucle local        |
| `reverse_websocket` | Envd se conecta al host (`wss`) | Conexión saliente detrás de NAT o de un firewall       |

Ejemplo de inicio HTTP en la interfaz de bucle local:

```bash
mkdir -p "$HOME/.a13n-envd-runtime" && chmod 700 "$HOME/.a13n-envd-runtime"
export A13N_ENVD_RUNTIME_DIR="$HOME/.a13n-envd-runtime"
export A13N_ENVD_DEVICE_ID=device-http-example
export A13N_ENVD_TRANSPORT=http
export A13N_ENVD_HTTP_BIND=127.0.0.1:8787
export A13N_ENVD_HTTP_CREDENTIAL_FILE=/private/envd-token
export A13N_ENVD_HTTP_PLAINTEXT_SCOPE=loopback
a13n-envd --default-working-directory /absolute/path/to/workspace
```

Para HTTPS, elimina `A13N_ENVD_HTTP_PLAINTEXT_SCOPE` y establece `A13N_ENVD_HTTP_TLS_CERT_FILE` y `A13N_ENVD_HTTP_TLS_KEY_FILE`. Para `reverse_websocket`, establece `A13N_ENVD_REVERSE_WS_URL` y `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`.

## Ciclo de vida y reinicios del daemon

<span id="lifecycle-and-ownership"></span>

| Despliegue                                                     | Comando                         | Responsable del reinicio                      |
| -------------------------------------------------------------- | ------------------------------- | --------------------------------------------- |
| Gestor de servicios externo o `stdio` administrado por el host | `a13n-envd daemon [options]`    | Gestor de servicios o host                    |
| HTTP independiente o WebSocket inverso                         | `a13n-envd supervise [options]` | Supervisor incorporado (hasta tres reinicios) |

Un reinicio conserva el ID del dispositivo, los archivos del espacio de trabajo y las credenciales. Inicia una generación nueva, por lo que los clientes deben abrir otra sesión.

### Suspensión automática durante el trabajo remoto

`connect` y `connect-service` usan `--keep-awake active` de forma predeterminada. Envd pide al sistema que evite la suspensión por inactividad hasta que terminen las tareas y hayan pasado cinco minutos desde la última solicitud de trabajo. Una conexión inactiva o los mensajes de mantenimiento no prolongan ese plazo. Los trabajos largos y las transmisiones de pantalla conectadas pueden agotar la batería aunque la imagen no cambie.

Para mantener la suspensión habitual, ejecuta `a13n-envd connect work --keep-awake off`. Los daemons independientes usan `off` de forma predeterminada. Activa la función con `--keep-awake active`. También puedes configurar `A13N_ENVD_KEEP_AWAKE` o el campo JSON `keep_awake`.

La pantalla puede apagarse o bloquearse. El bloqueo puede interrumpir el control del escritorio. La suspensión manual, el cierre de la tapa, la batería baja o las directivas del sistema pueden suspender el equipo. Linux requiere compatibilidad con GNOME, KDE o systemd-logind. El intermediario administrado de Linux deja la gestión de energía en manos del sistema.

## Identidad nativa y sudo

En Linux, Envd se ejecuta por defecto como el usuario que lo inicia. Para pasar de root a una cuenta sin privilegios ya aprovisionada, configura tanto `execution.uid` como `execution.gid` (o `A13N_ENVD_EXECUTION_UID` y `A13N_ENVD_EXECUTION_GID`).

> [!IMPORTANT]
> `execution.allow_sudo` vale `true` por defecto y queda sujeto a las reglas de sudoers de la imagen. Para impedir la elevación de privilegios con `no_new_privs` en Linux, pasa `--allow-sudo false` o establece `A13N_ENVD_ALLOW_SUDO=false`.

## Sonda de estado y monitoreo

### Sonda de estado opcional

Habilita una sonda HTTP sin autenticación para comprobar que el proceso sigue activo (`GET /healthz` o `/ping`, con respuesta `200 ok`):

```bash
A13N_ENVD_HEALTH_ENABLED=true A13N_ENVD_HEALTH_BIND=127.0.0.1:8080 a13n-envd daemon
```

### Información del sistema y monitoreo de recursos

Envd puede tomar muestras de métricas de CPU, memoria y disco del equipo o contenedor y exportarlas por Prometheus u OpenTelemetry. Para configurarlo, consulta [Monitoreo y métricas](monitoring.md).

## Referencia de campos del daemon independiente

| Campo JSON                                   | Valor predeterminado o finalidad                                                                      |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `device_id`                                  | Identidad estable del dispositivo; por defecto, el directorio de estado de la instalación             |
| `default_working_directory`                  | Directorio de trabajo inicial de la sesión; por defecto, el directorio desde el que arrancó el daemon |
| `directory_discovery`                        | `true`: permite explorar directorios con límites antes de abrir una sesión                            |
| `keep_awake`                                 | `off` / `active`                                                                                      |
| `idle_timeout_ms` / `max_lifetime_ms`        | Tiempo de inactividad predeterminado de la sesión (`3600000` ms) y duración máxima                    |
| `vm_startup_timeout_ms`                      | `120000` ms: tiempo máximo de admisión para arrancar la VM                                            |
| `execution.uid`, `execution.gid`             | Par opcional de UID y GID en Linux                                                                    |
| `execution.allow_sudo`                       | `true`: usa `false` en Linux para aplicar `no_new_privs`                                              |
| `sandbox`                                    | `{"mode":"disabled"}`, `filesystem` en Linux o `restricted` con permisos de directorio `grants`       |
| `egress`                                     | `{"mode":"inherit"}`, `deny` o `controlled` (consulta [Tráfico saliente de sesión](egress.md))        |
| `full_control`                               | `false`: al activarlo habilita el shell nativo y el entorno heredado                                  |
| `computer_use`                               | `false`: control de escritorio opcional (consulta [Computer Use](computer-use.md))                    |
| `trusted_executable_roots`, `shell_profiles` | Lista explícita de comandos permitidos cuando `full_control` es `false`                               |
| `limits`                                     | Límites de concurrencia, tamaño de archivos y búfer de salida para el dispositivo y cada sesión       |
