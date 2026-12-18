---
title: Límites de ejecución y solución de problemas
sidebarTitle: Límites de ejecución
description: Consulta cómo Envd aplica el aislamiento con espacios de nombres y Landlock en Linux, Seatbelt en macOS, MXC en Windows y máquinas virtuales, y diagnostica las comprobaciones de arranque.
---

Antes de iniciar Envd, elige la cuenta de ejecución, los valores de arranque y los permisos del despliegue. Cada sesión elige su sandbox, su modo de red y la disponibilidad de comandos dentro de esos permisos mediante `session.open.configuration`. Los comandos, las operaciones de archivos y las transferencias usan los permisos efectivos de la sesión. La exploración de directorios del dispositivo usa los permisos de arranque. El host administra la cuenta, el contenedor o la VM externos; Envd prepara y limpia los workers de sesión.

## Comportamiento del aislamiento

Primero elige qué vista del sistema de archivos exponer:

- **Sandbox desactivado:** Aplica los permisos nativos de la cuenta de ejecución. Por defecto usa la cuenta del lanzador, incluso si es root, y hereda la red.
- **Sandbox de archivos** (`filesystem`, solo Linux): Usa Landlock para el acceso al contenido de archivos, sin bubblewrap. Las operaciones de metadatos siguen los permisos de la cuenta.
- **Sandbox restringido:** Expone permisos fijos por directorio, una vista mínima de solo lectura del sistema y directorios HOME, TMP y de estado privados con escritura. Windows también permite la lectura amplia de discos con `sandbox.full_disk_read: true`.

Elige por separado si quieres heredar, denegar o [controlar el tráfico saliente](egress.md). Usa una combinación compatible con la plataforma según la tabla que aparece más abajo. El directorio de trabajo fija los valores predeterminados dentro de esa vista y no amplía los permisos ni modifica la red. Las sesiones comparten los archivos permitidos: usa despliegues externos separados para cargas de trabajo que no confíen entre sí.

El descriptor del dispositivo muestra la configuración de arranque. El descriptor de sesión indica su `boundary` efectivo, el backend, el hash de la política sin secretos y las capacidades de ejecución. El host debe validar su propio despliegue externo. Abre otra sesión para elegir un límite permitido distinto; para cambiar los permisos del despliegue, vuelve a iniciar el daemon. Los comandos quedan sujetos a ese límite y las combinaciones incompatibles fallan al prepararse, sin recurrir a un aislamiento más débil.

### Ejemplo de sandbox restringido

Este ejemplo concede a los comandos acceso de lectura y escritura a `/workspace`, acceso de solo lectura a `/reference` y ninguna ruta a la red externa.

1. Crea `/workspace` y `/reference` en el dispositivo.
2. Guarda el siguiente ejemplo como configuración JSON del daemon.
3. Inicia Envd con ese archivo siguiendo [el procedimiento de configuración](configuration.md#minimal-standalone-configuration) y abre una sesión en `/workspace`.

```json
{
  "full_control": true,
  "default_working_directory": "/workspace",
  "sandbox": {
    "mode": "restricted",
    "grants": [
      {"path": "/workspace", "access": "read_write"},
      {"path": "/reference", "access": "read_only"}
    ]
  },
  "egress": {"mode": "deny"}
}
```

Usa directorios absolutos existentes y no superpuestos para conceder acceso. Una sesión nueva puede reducir los permisos del despliegue; para modificarlos en el despliegue, vuelve a iniciar el daemon. Una lista de permisos vacía es válida si el directorio de trabajo seleccionado es accesible desde la vista resultante.

| Plataforma | Sandbox restringido                                                                                                | Red                                                                                                                                                                                                                |
| ---------- | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Linux      | bubblewrap, vista privada de procesos y archivos, eliminación de capacidades y bloqueo de elevación de privilegios | Con sandbox restringido, `inherit` y `deny` funcionan sin root si hay espacios de nombres de usuario utilizables. `deny` con sandbox desactivado y `controlled` requieren el backend privilegiado (lanzador root). |
| macOS      | Seatbelt mediante `sandbox-exec`, reglas de rutas canónicas y restricciones de proceso heredadas                   | `inherit` o `deny`; `controlled` no es compatible                                                                                                                                                                  |

En macOS, mantén estables las rutas autorizadas mientras se ejecuten los workers. Seatbelt permite consultar los metadatos de los directorios padre que necesita para resolver rutas y leer el directorio raíz durante el arranque nativo. Sigue bloqueando el contenido de archivos sin permiso. Como no ofrece espacios de nombres de montaje o de PID de Linux ni `no_new_privs`, `privilege_gain_blocked` es falso. Linux monta los directorios a partir de identificadores ya verificados.

### Modo de archivos en Linux sin bubblewrap

Usa `sandbox.mode: filesystem` cuando el contenedor o la VM externos ya proporcionen aislamiento y necesites restringir los directorios por sesión. En el ejemplo anterior, cambia el modo de sandbox a `filesystem` y el de red a `inherit`. Los mismos `grants[].path` y `grants[].access` se aplican a las API de archivos y a los comandos, incluidos sus procesos hijos. `disabled` sigue usando los permisos nativos de la cuenta.

El destino debe admitir **Landlock ABI 3 o posterior** y permitir crear e instalar conjuntos de reglas. Envd comprueba estas operaciones en cada worker antes de aceptar solicitudes. El nombre del proveedor, la versión del kernel y una consulta satisfactoria del ABI no bastan. Un destino incompatible rechaza la creación de la sesión sin ejecutar trabajo sin restricciones. Una sesión preparada indica `boundary.backend: linux_landlock` y `boundary.landlock_abi`.

`read_only` protege el contenido, impide truncar archivos y bloquea las altas y bajas en directorios. **No impide cambios con chmod o chown, en marcas de tiempo o en xattr, ni oculta los metadatos de archivos**, incluso fuera de las rutas autorizadas. Esas operaciones se rigen por los permisos de la cuenta. Elige el modo restringido para un límite de archivos más estricto. Para aislar entre tenants hostiles sigue siendo necesario un despliegue externo separado.

Los binarios y bibliotecas del sistema, ciertos archivos de configuración del sistema, los dispositivos básicos y los directorios HOME, TMPDIR y de estado privados con escritura se proporcionan por separado. Concede permisos explícitos para otras rutas de herramientas. El modo de archivos no crea un sistema de archivos raíz privado y bloquea la elevación de privilegios incluso con `allow_sudo: true`. La red heredada funciona sin root, bubblewrap ni espacios de nombres de usuario. Para denegar o controlar la red, se necesitan las [funciones gestionadas de Linux](egress.md). No se admite Computer Use ni un sandbox nativo anidado dentro de una VM administrada por Envd.

Mantén la configuración de Envd, las credenciales de transporte y el estado del intermediario fuera de los árboles de sistema expuestos. Evita crear enlaces duros a archivos de arranque protegidos. Envd rechaza esas disposiciones porque Landlock no puede excluir un archivo protegido de un permiso de ejecución más amplio.

Valida la compilación desde el código fuente en el equipo Linux de destino:

```bash
cargo build -p a13n-envd --no-default-features --locked
python3 crates/a13n-envd/tests/landlock_linux.py target/debug/a13n-envd
```

La prueba requiere compatibilidad efectiva con Landlock y comprueba las API de archivos, los comandos, la herencia en procesos hijos, el bloqueo del truncamiento en solo lectura, los permisos de directorio, el rechazo de arranque, los metadatos y la limpieza. Si se ejecuta como root, también comprueba un lanzador sin privilegios de root.

### MXC nativo en Windows

El sandbox restringido en Windows usa el backend experimental Process Security Environment de Microsoft eXecution Container (MXC), identificado como `windows_mxc`. Admite heredar o denegar la red. Envd comprueba la creación nativa, la preparación de la información de inicio y el cierre con las capacidades de red y la política de pares elegidas. Ejecuta esta comprobación en el equipo de destino para confirmar que Windows PSEC está disponible. WSL usa el backend de Linux.

La vista predeterminada incluye Windows y Program Files en solo lectura, el ejecutable de Envd y directorios HOME, USERPROFILE, TEMP y de estado privados con escritura. Para ampliar la lectura, establece `sandbox.full_disk_read: true`. Las escrituras siguen limitadas a los permisos de lectura y escritura y al estado privado del worker, pero los comandos pueden leer la configuración y las credenciales del host en disco a las que tenga acceso la cuenta. Elige esta opción si quieres conceder ese acceso. Envd sigue bloqueando el acceso a su configuración de arranque, sus credenciales de transporte y el directorio de ejecución del intermediario.

En Windows, la lectura amplia está desactivada por defecto en Envd y activada en Harness UI. Linux y macOS rechazan esta opción. Las unidades de red asignadas quedan excluidas. La vista de lectura de la raíz de los volúmenes queda fija al arrancar el worker. Abre otra sesión para incluir volúmenes locales que se hayan conectado después o nuevas entradas de nivel superior. Los directorios ya autorizados conservan sus reglas de acceso habituales.

Mantén estables las rutas antecesoras de los directorios autorizados. Envd retiene durante toda la vida del worker los identificadores de directorio verificados sin permitir la eliminación compartida. PowerShell arranca con un escritorio privado y acceso de solo lectura al registro, sin modificar las ACL ni elevar privilegios. El descriptor indica `privilege_gain_blocked: false`: MXC no ofrece la garantía `no_new_privs` de Linux.

Valida las herramientas de compilación que usarás en el equipo de destino. Las pruebas de aceptación nativas cubren PowerShell, Git y Python con lectura amplia. `fs.realpathSync.native` de Node.js 24.21 puede fallar con `EPERM` bajo MXC.

Para las pruebas de aceptación desde el código fuente, instala Rust, Python, uv, Git y PowerShell en Windows nativo. Ejecuta estos comandos desde la raíz del repositorio:

```powershell
cargo build -p a13n-envd --locked
cargo test -p a13n-envd native_mxc_probe --locked -- --ignored --nocapture
uv sync --locked --all-packages
$env:A13N_ENVD_TEST_BINARY = (Resolve-Path target/debug/a13n-envd.exe).Path
uv run --no-sync pytest packages/a13n-harness-ui/tests/test_windows_sandbox.py -v
```

Las comprobaciones nativas verifican la herencia y denegación de red, el bucle local IPv4, el bucle local IPv6 cuando está disponible y la denegación de lectura de archivos no autorizados. La suite de UI comprueba la disponibilidad, la lectura amplia con escrituras confinadas, los archivos protegidos del intermediario, los permisos de Project y de los archivos del hilo, las operaciones de archivos y la limpieza de sesiones y procesos. También cubre el confinamiento de puntos de unión, la eliminación sin seguir enlaces, el entorno privado, la pérdida del intermediario durante un comando y los permisos sustituidos. Si se selecciona el binario y falta compatibilidad con MXC, la prueba falla.

Prueba también la cancelación de la apertura de sesión en la compilación de Windows de destino. La compilación cruzada no permite validar la limpieza del kernel. Mientras no se confirme la limpieza, se conservan el estado del worker y el consumo de cuota de los procesos activos hasta reiniciar el dispositivo.

### Control de procesos nativos

| Plataforma | Ciclo de vida de los procesos                                                                                                                                     |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| POSIX      | Grupos de procesos bajo control del ejecutor, terminación acotada y retención independiente de stdout y stderr                                                    |
| Windows    | Admisión suspendida en un Job propio y limpieza de descendientes al salir, al terminar de forma forzada, al vencer el tiempo de espera o al perder el propietario |

Usa las capacidades de ejecución anunciadas para elegir cómo controlar un proceso. La terminación forzada y las señales para una salida ordenada son capacidades distintas. En Windows, un Job controla la limpieza de procesos, y el sandbox y la política de tráfico saliente elegidos determinan el aislamiento de archivos y red. Pasa los nombres exactos de los ejecutables, con `.exe` en Windows, y configura los perfiles para el shell elegido. La ejecución de comandos no admite PTY ni ConPTY.

Indica las rutas en el espacio de nombres del dispositivo: `/work/file` en POSIX, o `/C:/work/file` y `/UNC/server/share/file` en Windows. En Windows, `/` enumera volúmenes durante la exploración. Para el directorio de trabajo de un comando, elige un directorio real.

Con el sandbox desactivado, los permisos de archivos, los enlaces y el sudo nativo siguen las reglas de la cuenta de ejecución y de sudoers. Los workers restringidos aplican los permisos de la plataforma a cada ruta. En Linux, los workers en modo controlado usan además espacios de nombres privados.

## Validar desde este repositorio

Ejecuta desde una copia del código fuente con las dependencias de desarrollo del repositorio instaladas:

```bash
make local-envd-test
make eip-test

# Native macOS worker/grants/network/lifecycle integration:
cargo test -p a13n-envd --test sandbox_macos -- --nocapture
```

Estas comprobaciones cubren el funcionamiento del daemon, las tramas del dispositivo y de sesión, el ciclo de vida de recursos, la limpieza, las transferencias y la adaptación del proveedor. Ejecuta cada prueba de plataforma en su sistema operativo nativo. Valida por separado la política del sandbox externo del despliegue.

## Solución de problemas

Empieza por el error tipado de la sesión y revisa el ajuste correspondiente:

- **No se encuentra el ejecutable:** Selecciona una ruta absoluta con `resolve_a13n_envd_executable()`, establece `A13N_ENVD_EXECUTABLE` en el host o instala `a13n-envd` en `PATH`.
- **Versiones incompatibles:** Usa exactamente la misma versión del daemon nativo y del cliente Python. La versión de protocolo de EIP tiene su propio identificador.
- **Variable de arranque desconocida:** Retira del entorno del proceso hijo los ajustes `A13N_ENVD_*` exclusivos del host. Pasa las variables que enumera la [configuración](configuration.md).
- **No hay métodos de comandos:** Habilita Full Control o configura las raíces de ejecutables de confianza o los perfiles de shell. Después, consulta `available_methods`.
- **Los comandos de archivos fallan con un binario de Envd montado desde el host:** Instala o copia Envd al sistema de archivos del contenedor. Los montajes del host en Docker Desktop pueden bloquear el acceso a un ejecutable con Landlock aunque tenga una regla explícita.
- **Sudo falla:** Comprueba primero el sandbox seleccionado. Los modos de archivos y restringido de Linux impiden elevar privilegios. Con el sandbox desactivado, `allow_sudo` es verdadero por defecto y aún requiere sudo instalado, una cuenta aprovisionada y reglas adecuadas en sudoers. Siguen aplicándose `no_new_privs` o `nosuid` del entorno exterior. Usa la [configuración de identidad nativa](configuration.md#native-identity-and-sudo) para elegir una cuenta. Sin UID y GID configurados, se conserva la identidad del lanzador, incluso root. Bloquear la elevación adicional no retira privilegios a root.
- **HTTPS como root falla en una sesión controlada:** Comprueba si sudo eliminó las variables de CA de la sesión. Consérvalas según sudoers o configura el almacén de confianza del cliente. Consulta [Tráfico saliente de sesión](egress.md).
- **Directorio de trabajo inválido:** Usa la exploración de directorios para elegir una ruta existente en el dispositivo. Puedes hacerlo antes de abrir la sesión.
- **Falla una sesión mientras las demás funcionan:** Investiga el error y la evidencia nativa de esa sesión sin detener el dispositivo compartido.
- **Se perdió el transporte:** Concilia los efectos pendientes con la evidencia original de la operación. Volver a vincular la misma sesión requiere la generación original y una sesión dentro de los plazos de inactividad y duración máxima. La vinculación no autoriza volver a ejecutar mutaciones.
- **Desaparecieron archivos:** Revisa la política de ciclo de vida del host. El cierre normal del adaptador conserva el directorio de trabajo y los archivos del espacio de trabajo.
- **Conflicto de bloqueo en el directorio de ejecución:** Asigna un directorio privado diferente a cada inicio del daemon.

## Referencias

- [Guía de proveedores de entornos](../environments/index.md)
- [Configuración del daemon](configuration.md)
- [Ciclo de vida de sesiones y salida](operations.md)
- [Cliente EIP de Python](python-client.md)
