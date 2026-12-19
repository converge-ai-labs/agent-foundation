---
title: 'Arquitectura interna: protocolo EIP, workers aislados y proxy egress'
sidebarTitle: Arquitectura interna
description: 'Cómo funcionan a13n-envd y EIP 1.0: planos de control y de datos binarios, clases de repetición de operaciones, lectura paginada desde disco, sandboxes del sistema operativo e inyección de secretos en HTTPS con enrutamiento en el kernel.'
---

Esta página explica cómo `a13n-envd` (daemon en Rust) y `a13n-envd-client` (cliente de Python) operan con archivos y procesos y realizan acciones en el escritorio gráfico por stdio, HTTPS y túneles WebSocket inversos. El diseño permite resolver de forma determinista los reintentos, aplicar aislamiento en el kernel del sistema operativo y gestionar el tráfico HTTPS saliente sin exponer secretos. Para configurar y usar Envd, consulta [Límites de ejecución](isolation.md), [Tráfico saliente de la sesión](egress.md) y la [referencia del cliente de Python](python-client.md).

## Dispositivos, sesiones y tramas de doble plano en EIP 1.0

EIP distingue el **dispositivo** (un proceso `a13n-envd` en ejecución, identificado por `device_id` y por `generation`, que aumenta con cada reinicio) de las **sesiones** independientes (`session_id` y `owner_epoch`) que se multiplexan sobre él:

```mermaid
flowchart LR
    subgraph Client["a13n-envd-client (Python)"]
        Coord["RequestCoordinator<br/>Lector único y admisión limitada"]
        Sess["EIPSession (eip_session + eip_owner_epoch)"]
    end

    subgraph Wire["Transporte (stdio / HTTPS / WebSocket inverso)"]
        Control["ControlFrame: JSON-RPC 2.0"]
        Data["DataFrame: fragmentos binarios sin codificar"]
    end

    subgraph Daemon["a13n-envd (Rust)"]
        Router["Enrutador del dispositivo y registro de sesiones"]
        Worker["Worker de sesión aislado<br/>(archivos, shell, escritorio)"]
        Spool["Búfer de salida en disco"]
    end

    Sess --> Coord --> Control & Data --> Router
    Router --> Worker --> Spool

    class Coord,Sess,Router,Worker a13n
    class Control,Data ext
    class Spool store
```

1. **Multiplexación en dos planos:** Los mensajes `ControlFrame` llevan solicitudes y respuestas JSON-RPC 2.0 de tamaño limitado y sin procesamiento por lotes. Las lecturas de archivos grandes, las cargas de archivos y las capturas del escritorio se transmiten en flujos binarios `DataFrame` sin codificar. Así se evita el aumento de tamaño del 33 % de Base64 y las grandes asignaciones de memoria dinámica para JSON.
2. **Aislamiento por generación y época:** `session.open` verifica `expected_device_id` y `expected_generation` para que, tras un reinicio, el daemon rechace las solicitudes de vinculación a un estado obsoleto. Al reconectarse con `session.attach`, se incrementa `owner_epoch` y se descartan de inmediato los paquetes tardíos de la conexión anterior del cliente.

## Registro de operaciones y tres clases de repetición

Cada operación de sesión incluye `EIPCallContext(operation_id, timeout_ms)`. Envd calcula un hash de `(protocol, method, canonical_params)` para que, al reconectarse, el cliente pueda determinar de forma inequívoca qué ocurrió con las operaciones de modificación en curso o ya completadas. Hay tres clases de repetición:

| Clase de repetición | Métodos representativos                                                                                                            | Comportamiento del daemon si se repite `operation_id`                                                                                                                                                                             |
| ------------------- | ---------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ledger_external`   | `initialize`, `device.*`, `session.open`, `session.attach`, `session.close`, `egress.update`                                       | Aplica los controles explícitos de `generation`, `owner_epoch` o de comparación e intercambio (CAS) con `expected_revision`, fuera del registro de la sesión.                                                                     |
| `active_only`       | `file.read_text`, `file.list`, `file.search`, `process.wait`, `output.read`, `computer.observe`, `computer.a11y_*`                 | Deduplica las llamadas en curso (`operation_in_progress`) y atiende `operation.cancel`. No conserva las páginas de respuesta de las llamadas ya completadas.                                                                      |
| `terminal_evidence` | `file.write_text`, `file.patch_text`, `shell.exec`, `process.start`, `process.kill`, `computer.click`, `computer.{ax,uia,atspi}_*` | Registra la operación antes de iniciarla y conserva el comprobante con el resultado o error final. Si el hash coincide, devuelve el comprobante guardado; si no coincide, devuelve `conflict` sin volver a ejecutar la operación. |

El daemon guarda la salida estándar y la salida de error de los comandos en búferes de disco de tamaño limitado, independientes de cualquier socket de red. `EIPOutputReader` lee los bytes por páginas con `output.read` y verifica que los desplazamientos sean consecutivos, que los contadores de bytes no retrocedan y que los prefijos de las vistas previas no cambien. Si detecta evidencia de ejecución dañada, bloquea la sesión con `EIPProtocolError`.

## Sandboxes del sistema operativo y aislamiento con microVM

Cada llamada a `session.open` prepara un `ExecutionBoundary` inmutable sin exceder los permisos con los que se inició el daemon. El límite se reporta con un `policy_digest` SHA-256 determinista:

| Backend (`boundary.backend`) | Sistema operativo y modo      | Mecanismo de aislamiento y garantías sobre privilegios                                                                                                                                                                                                  |
| ---------------------------- | ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `linux_bubblewrap`           | Linux `sandbox: restricted`   | Usa espacios de nombres de montaje, PID e IPC que solo exponen los `grants` con rutas canónicas y los componentes mínimos de ejecución de `/usr` en modo de solo lectura. Elimina capacidades y activa `no_new_privs` (`privilege_gain_blocked: true`). |
| `linux_managed`              | Linux `egress: controlled`    | Clona el worker a partir de un árbol del sistema con rutas ya ocultas, en espacios de nombres privados de montaje, PID, IPC y red. Mantiene `seccomp` y las restricciones de capacidades incluso al usar `sudo` nativo.                                 |
| `macos_seatbelt`             | macOS `sandbox: restricted`   | Aplica reglas sobre rutas canónicas mediante `sandbox-exec` (`privilege_gain_blocked: false`). Las rutas superiores de los directorios autorizados deben permanecer estables.                                                                           |
| `windows_mxc`                | Windows `sandbox: restricted` | Usa los entornos de seguridad de procesos nativos de Microsoft eXecution Container (MXC) y un objeto Job que mantiene estables los descriptores de los directorios autorizados y termina los procesos al cerrarse.                                      |
| `boxlite` / `microsandbox`   | Linux `isolation: {mode: vm}` | Inicia una microVM de Linux dedicada por sesión (con `0:0` como root invitado). La microVM se comunica con el daemon anfitrión mediante RPC por loopback con un token de un solo uso.                                                                   |

En Linux, cuando los comandos pasan de root a un UID sin privilegios de root, el supervisor de Envd conserva los permisos mínimos para enviar señales a todo el grupo de procesos POSIX, terminarlo y recoger el estado de salida de sus procesos, incluso si algún descendiente invocó `sudo`. En Windows, al cerrar una sesión, Envd espera a que no quede ningún proceso en el objeto Job configurado para terminar los procesos al cerrarse y después elimina el estado del worker.

## Proxy egress fuera del worker

Con `egress_mode: "controlled"` activo en Linux (6.1.2 o posterior, con `unshare`, `ip`, `nft`, `seccomp` y `pidfds`), las credenciales reales de las API quedan exclusivamente en el proxy con privilegios, fuera del worker:

```mermaid
sequenceDiagram
    participant Host as Cliente de confianza
    participant Broker as Proxy Envd con privilegios de root (secretos y CA en memoria)
    participant Worker as Worker de sesión (espacio de red privado y rutas del sistema de archivos ocultas)
    participant Upstream as Servidor HTTPS permitido (443)

    Host->>Broker: session.open (GH_TOKEN="<real-secret>", inject_hosts=["api.github.com"])
    Broker->>Broker: Oculta las rutas de .a13n, de configuración y del proxy y genera el centinela a13n_7d4e9c2a_GH_TOKEN
    Broker->>Worker: Inicia el worker con GH_TOKEN=a13n_7d4e9c2a_GH_TOKEN y el conjunto de certificados CA de la sesión
    Worker->>Broker: curl https://api.github.com (enrutamiento transparente mediante el kernel y nftables)
    Broker->>Broker: Rechaza IP privadas, de loopback y de metadatos devueltas por DNS y comprueba la lista de permitidos e inject_hosts
    Broker->>Upstream: Solicitud TLS por el puerto 443 con la credencial real en el encabezado Authorization
    Upstream-->>Broker: Encabezados y fragmentos del cuerpo de la respuesta HTTP/1.1
    Broker->>Broker: Oculta las coincidencias exactas con los bytes del secreto, incluso si abarcan varios fragmentos
    Broker-->>Worker: Flujo de respuesta con los secretos ocultos
```

1. **Ocultación de rutas antes de clonar y entorno de ejecución inmutable:** Antes de aceptar una sesión, Envd toma una copia de los binarios del proxy y de los archivos de CA en un montaje privado. Oculta la configuración del daemon, los tokens de transporte y los directorios `.a13n` en el árbol que sirve de plantilla. Así, ni siquiera las cargas que se ejecutan como root con `sandbox: disabled` pueden cambiar el nombre de un directorio superior para acceder a esas rutas. `seccomp` bloquea las vías de evasión mediante sockets `raw`, `packet` y `VSOCK`, así como mediante `io_uring`.
2. **Sustitución solo en encabezados HTTPS y ocultación de secretos en tiempo real:** El kernel enruta el tráfico IPv4 del worker hacia el proxy sin depender de variables `HTTP_PROXY`. La resolución DNS descarta las IP privadas, de loopback, de enlace local y de servicios de metadatos en la nube, y fija la IP pública validada. El proxy sustituye los centinelas únicamente en los **valores de los encabezados** de solicitudes HTTPS (`443`) a destinos incluidos en `inject_hosts`. El puerto `80` rechaza cualquier encabezado que contenga un centinela. El proxy busca los valores literales de los secretos en los encabezados, el cuerpo y los campos finales de la respuesta, incluso si un valor queda dividido entre fragmentos, y oculta las coincidencias.
3. **Rotación CAS sin interrupciones (`egress.update`):** Al rotar un secreto con `expected_revision`, el proxy actualiza su tabla en memoria y conserva **la misma cadena centinela**. Los procesos que ya se ejecutan en la sesión se autentican con el nuevo token en su siguiente solicitud HTTPS. Al eliminar un secreto, el proxy retira su centinela y rechaza los encabezados posteriores que lo contengan.
