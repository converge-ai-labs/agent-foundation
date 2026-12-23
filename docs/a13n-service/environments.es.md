---
title: Entornos
description: Aprovisiona sandboxes de Docker, Kubernetes, E2B, Daytona, Modal, Vercel y Sprites en Service, crea instancias directamente o desde plantillas, configura políticas de inactividad y monta espacios de trabajo persistentes en los hilos.
---

Asigna un entorno a un agente cuando una tarea requiera archivos, comandos de shell o un escritorio.

El flujo de trabajo combina cuatro conceptos:

| Concepto           | Qué configuras                                                                                    | Resultado                                                                      |
| ------------------ | ------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| Proveedor          | Un motor de Docker, un clúster de Kubernetes o una cuenta en la nube                              | Service puede crear instancias allí                                            |
| Plantilla          | Imagen, CPU y memoria, variables de entorno y política de detención y eliminación por inactividad | Receta reutilizable opcional para asignar instancias                           |
| Instancia          | Un sandbox en ejecución, detenido o reservado                                                     | Contiene los archivos y procesos del espacio de trabajo y la política efectiva |
| Montaje en un hilo | Una instancia, un nombre de montaje, un directorio y permisos                                     | Pone la instancia a disposición de las ejecuciones                             |

Puedes crear instancias gestionadas directamente con un proveedor o asignarlas a partir de una plantilla guardada. También puedes conectar un equipo que ya administras mediante [Envd saliente](#connect-a-client-computer) o [HTTP directo](#register-an-external-target).

## Aprovisionamiento del espacio de trabajo

Antes de crear recursos manualmente, revisa **Entornos → Plantillas**.

- **Inicio rápido con Docker Compose (con el socket de Docker):** Crea automáticamente un proveedor **Docker** y una plantilla **Linux Sandbox** con Python, Node.js, Git y permisos de escritura en `/workspace`.
- **Desarrollo desde el código fuente (`make dev`):** Crea un proveedor **Local** y una plantilla **Local Workspace** en `var/dev/environments`. Se ejecuta directamente como el usuario de Service en el sistema operativo, sin aislamiento.

Para definir valores predeterminados personalizados o usar imágenes compiladas localmente, consulta la [configuración de aprovisionamiento del espacio de trabajo](workspace-provisioning.md#workspace-provisioning).

## Proveedores

Agrega un proveedor de entornos en **Configuración del espacio de trabajo → Proveedores → Entorno**. Se requiere el permiso `write` en el espacio de trabajo:

1. Elige un runtime (Docker, E2B, Daytona, Modal, Vercel, Sprites, boxd, kosa8 o Local) e introduce sus credenciales.
2. Guarda la configuración y deja el proveedor habilitado.
3. Para Docker, haz clic en **Probar conexión** para verificar el acceso a Docker Engine.

![Catálogo de proveedores de sandboxes y entornos en Console](../../.github/assets/console-sandbox-providers.webp)

Para Cloudflare Containers, selecciona **Cloudflare Containers**, introduce el ID de la cuenta y el token de API y haz clic en **Desplegar proveedor**.

- Consulta la [guía de proveedores](../environments/providers.md) para configurar cada backend y la [referencia de configuración](../environments/configuration-reference.md) para conocer los campos de las recetas.
- Los clientes API gestionan los proveedores en `/api/v1/environment-providers` y consultan los esquemas en `GET /api/v1/provider-types/environment`.
- Los motores Docker remotos deben cumplir la [política de tráfico saliente](configuration.md#outbound-requests) del despliegue. Los montajes vinculados al host se limitan a `environments.docker_mount_roots`.

## Plantillas

Crea una plantilla y vincúlala a un agente:

1. Abre **Entornos → Plantillas → Crear plantilla** y asígnale un nombre (por ejemplo, **Python sandbox**).
2. Selecciona un proveedor, define los límites de CPU y memoria y las políticas de inactividad, y guarda.
3. Abre el agente, habilita **Archivos** y **Shell**, selecciona la plantilla como **Plantilla de entorno predeterminada** y guarda.
4. Inicia una conversación y pide al agente que escriba `hello.txt`. En un mensaje posterior, pídele que lo lea para verificar la persistencia.

Cuando un hilo no tiene un montaje `workspace`, Service reserva una instancia desde `default_environment_template_id` del agente (o reutiliza `default_environment_id`) y la prepara en el primer uso.

Crea una plantilla mediante la API:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environment-templates" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Python sandbox","provider_id":"eprov_...",
       "config":{"recipe":{"cpus":2,"memory_gb":4},
                 "stop_after_seconds":1800,"delete_after_seconds":604800}}'
```

Esto detiene las instancias tras 30 minutos de inactividad y las elimina tras 7 días. Establece cualquiera de los valores en `null` para desactivar esa acción. Los cambios en la política de inactividad de la plantilla se aplican a las instancias que la heredan; las instancias con un `idle_policy` explícito conservan sus propios plazos. Las modificaciones de la receta se aplican a las instancias nuevas.

### Variables de entorno predeterminadas

Agrega valores predeterminados no secretos para los comandos en **Variables de entorno** de la plantilla (`config.recipe.environment`):

```json
{"environment":{"APP_MODE":"agent","TOOL_ENDPOINT":"https://tools.example.com"}}
```

Los comandos heredan estos valores y pueden reemplazarlos por ejecución mediante la [política de ejecución](execution-options.md#execution-policy). Guarda los secretos en las [credenciales de tráfico saliente](#https-credentials-in-commands); las variables de la plantilla contienen configuración de ejecución en texto legible.

### Versiones de las imágenes de Docker

Si omites `recipe.image`, Service usa su imagen revisada `ghcr.io/converge-ai-labs/a13n-sandbox`:

| Compilación de Service                                                | Etiqueta predeterminada |
| --------------------------------------------------------------------- | ----------------------- |
| Estable o RC                                                          | `1.1.0`                 |
| Desde el código fuente (`0.0.0`, incluidos sufijos locales) o `.devN` | `dev`                   |

Indica una etiqueta o huella explícita para fijar otra imagen y usa `pull_policy` (`if_missing` o `never`) para controlar las descargas. Las instancias existentes conservan su imagen resuelta hasta que se vuelven a crear.

## Instancias

Inspecciona las instancias en **Entornos → Instancias** o mediante `GET /api/v1/environments`.

| Estado                 | Significado                                                                                                     |
| ---------------------- | --------------------------------------------------------------------------------------------------------------- |
| `reserved`             | Asignada a un hilo; se inicia con el primer uso                                                                 |
| `creating`, `starting` | Se está aprovisionando o reanudando                                                                             |
| `ready`                | Disponible para las ejecuciones                                                                                 |
| `stopping`, `stopped`  | En pausa, con los archivos conservados; se reanuda al iniciar la siguiente ejecución o al iniciarla manualmente |
| `deleting`, `deleted`  | Retirada; selecciona otra instancia                                                                             |

Si un proveedor informa `environment_lost` en un montaje gestionado `workspace`, la siguiente ejecución crea automáticamente una instancia de reemplazo con la misma plantilla o receta aceptada. Si tu aplicación necesita el disco original, establece `"auto_recreate_lost_environment": false` en la sesión.

### Reservar un entorno gestionado

Crea una instancia con anticipación para inspeccionarla o compartirla entre hilos. Puedes asignarla desde una plantilla existente o configurar directamente un proveedor.

#### Crear directamente sin plantilla

En Console, abre **Entornos → Instancias → Crear entorno → Configurar directamente**, elige un runtime y una cuenta de proveedor, configura los recursos y la política de inactividad y haz clic en **Crear entorno**. Habilita **Guardar como plantilla** para conservar una copia reutilizable de la configuración.

Mediante la API (requiere el permiso `write` del proveedor):

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name":"Shared workbench","provider_id":"eprov_...",
       "recipe":{"cpus":2,"memory_gb":4},
       "idle_policy":{"stop_after_seconds":1800,"delete_after_seconds":null}}'
```

Las instancias configuradas directamente tienen su propia política de ciclo de vida. Si se omiten `idle_policy` y `reclamation`, las instancias de Kubernetes usan la configuración predeterminada de `reclamation` y los demás proveedores usan `{"stop_after_seconds": 1800, "delete_after_seconds": null}`.

#### Crear a partir de una plantilla

Crea una instancia desde una plantilla guardada (requiere el permiso `run` del proveedor). Omite `idle_policy` para heredar los plazos vigentes de la plantilla o incluye `idle_policy` para establecer plazos específicos para esta instancia:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"envtpl_...","name":"Shared data",
       "idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}'
```

Para una plantilla de E2B, selecciona volúmenes existentes en **Crear entorno** o pasa `"recipe_overrides":{"volume_mounts":{"/data":"project-123"}}` en la solicitud. Cada clave es una ruta absoluta dentro del sandbox. Omite el ajuste para heredar los montajes de la plantilla o pasa un mapa vacío para quitar todos los montajes. Los reemplazos automáticos conservan tu selección. Para seguir usando los archivos tras eliminar una instancia, monta el mismo volumen en la nueva. La cuenta de E2B debe tener habilitada la funcionalidad Volumes.

Para una plantilla de Daytona, selecciona un volumen existente en **Crear entorno** o incluye el siguiente fragmento en la solicitud de creación. Usa el ID de un volumen de Daytona que esté listo y una ruta absoluta dentro del sandbox. El campo opcional `subpath` monta una carpeta del volumen. Omite `volumes` para heredar los montajes de la plantilla o pasa `[]` para quitarlos. Los reemplazos conservan la selección de la instancia. Después de eliminar el sandbox, monta el mismo volumen y la misma subruta en otro para volver a leer los archivos.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "volume_id": "<daytona-volume-id>",
        "mount_path": "/data",
        "subpath": "projects/a"
      }
    ]
  }
}
```

Para una plantilla de Modal, selecciona los volúmenes existentes por nombre en **Crear entorno** o envía el siguiente ajuste. El proveedor busca los nombres en su entorno de Modal configurado. `mount_path` es el directorio dentro del sandbox. Usa `sub_path` para montar un directorio del volumen y `read_only: true` para acceder en modo de solo lectura. Omite `volumes` para heredar los montajes de la plantilla o envía `[]` para quitarlos. Tanto al reanudar como al reemplazar automáticamente, se reutiliza la selección de la instancia. Después de eliminarla, monta el mismo volumen y subdirectorio en la siguiente instancia para leer los archivos guardados.

```json
{
  "recipe_overrides": {
    "volumes": [
      { "volume_name": "project-files", "mount_path": "/data", "sub_path": "/projects/a" }
    ]
  }
}
```

Para una plantilla de boxd, selecciona un disco existente por ID en **Crear entorno** o pasa el ajuste que aparece abajo. Usa un disco disponible para vincular en la región del proveedor. Cada disco puede vincularse a una sola máquina a la vez. Al detener la máquina, el disco permanece vinculado. Después de eliminar la máquina, monta el mismo disco en una instancia nueva para leer sus archivos. Omite `volumes` para heredar los montajes de la plantilla o pasa `[]` para quitarlos. Las plantillas con `from_snapshot` no permiten vincular discos durante la creación.

```json
{
  "recipe_overrides": {
    "volumes": [
      {
        "disk_id": "<boxd-disk-id>",
        "mount_path": "/home/boxd/data",
        "read_only": false
      }
    ]
  }
}
```

### Iniciar, detener, actualizar y eliminar

<span id="stop-rename-and-delete"></span>

Envía el ETag actual del entorno en `If-Match` (requiere `write`):

| Operación                                                                                                       | Efecto                                                                                                  |
| --------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `PATCH /api/v1/environments/{id}` con `{"name":"New name"}`                                                     | Cambia el nombre de la instancia                                                                        |
| `PATCH /api/v1/environments/{id}` con `{"idle_policy":{"stop_after_seconds":3600,"delete_after_seconds":null}}` | Establece los plazos de inactividad para esta instancia (cada campo `null` desactiva su plazo)          |
| `PATCH /api/v1/environments/{id}` con `{"idle_policy":null}`                                                    | Hace que una instancia creada desde una plantilla vuelva a heredar sus valores vigentes                 |
| `PATCH /api/v1/environments/{id}` con `{"reclamation":{...}}`                                                   | Actualiza los plazos de recuperación de recursos de una instancia lista o detenida que use esa política |
| `POST /api/v1/environments/{id}/start`                                                                          | Reactiva una instancia gestionada detenida sin iniciar una ejecución                                    |
| `POST /api/v1/environments/{id}/stop`                                                                           | Detiene una instancia gestionada compatible y conserva los archivos                                     |
| `DELETE /api/v1/environments/{id}`                                                                              | Destruye una instancia gestionada o elimina un registro externo                                         |

Finaliza las ejecuciones activas y retira los montajes de los hilos antes de eliminar una instancia. En Console, gestiona las políticas de inactividad en **Entornos → Instancias → Detalles → Política de retención efectiva** y selecciona **Iniciar**, **Detener** o **Eliminar** en el menú de la fila o del panel.

## Montar entornos en un hilo

Vincula una instancia existente a un hilo con el ETag **del hilo**:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/threads/$THREAD/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" -H "If-Match: $THREAD_ETAG" \
  -d "{\"name\":\"data\",\"environment_id\":\"$ENVIRONMENT\"}"
```

- `workspace` se monta en `/workspace`. Los montajes con otro nombre (por ejemplo, `data`) se montan en el directorio correspondiente, como `/mnt/data`.
- Retira un montaje con `DELETE /api/v1/threads/{thread_id}/environments/{name}`.
- Por defecto (`lazy_environment: true`), los montajes reservados o detenidos se preparan con el primer uso. Pasa `{"options":{"overrides":{"lazy_environment":false}}}` para preparar todos los montajes antes de la ejecución.
- Las bifurcaciones comparten los montajes a menos que se establezca `fresh_environments`. Los [subagentes](agent-configuration.md#subagents) asíncronos siguen la política de entorno de su vínculo.

### Reutilizar una instancia con un directorio de proyecto

En Console, selecciona **Reutilizar existente** si el chat es nuevo o **Entornos y memoria → Agregar entorno** si ya existe. Si quieres, indica el **Directorio de trabajo** (`working_directory` en la API). Las rutas relativas se resuelven desde ese directorio y los comandos de shell se inician allí. Varios hilos pueden compartir una instancia y usar directorios distintos, aunque comparten el mismo espacio de procesos y sistema de archivos del sistema operativo.

## Elegir un entorno para una sola ejecución

Para reemplazar el montaje principal `workspace` en una sola ejecución sin modificar los montajes guardados del hilo, pasa `options.environment`:

```json
{"mode":"fresh","template_id":"envtpl_..."}
```

```json
{"mode":"existing","environment_id":"env_..."}
```

Pasa `{"mode":"none"}` (o selecciona **Sin entorno principal**) para omitir `workspace` en esa ejecución y conservar los montajes con otros nombres.

## Conectar tu propio equipo

### Conectar un equipo cliente

Usa Envd saliente cuando tu equipo pueda acceder a Control por HTTPS/WSS pero los workers de Service no puedan iniciar una conexión con tu equipo.

**Desde Console (recomendado):** Abre **Entornos → Instancias → Conectar mi equipo**, instala el [lanzador de macOS](../a13n-envd/installation.md#connect-this-computer-from-console) (o ejecuta el comando de terminal que aparece), introduce el código de verificación y aprueba la conexión.

**Desde la CLI o la API:** Ejecuta `a13n-envd connect-service` (consulta [Conectarse a Service](../a13n-envd/configuration.md#connect-to-service)) o registra el equipo de antemano con `POST /api/v1/client-environments?workspace_id=…`:

```json
{
  "device_id": "dev-example",
  "name": "Laptop",
  "default_working_directory": "/Users/example/project",
  "permission_ceiling": {"operations": ["environment.file.list", "environment.file.read_text"]}
}
```

Guarda el `token` devuelto en un archivo privado (`0600`) y ejecuta Envd con `A13N_ENVD_TRANSPORT=reverse_websocket`, `A13N_ENVD_REVERSE_WS_URL` y `A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE`. Los usuarios con permiso `run` en el espacio de trabajo pueden seleccionar el equipo conectado. Presiona `Ctrl+C` en Envd para desconectarlo.

### Registrar un destino externo

Si los workers de Service pueden acceder directamente a tu equipo por HTTPS (o por HTTP en bucle local):

1. Ejecuta un [daemon Envd por HTTP](../environments/remote-envd.md#connect-to-an-existing-http-daemon) con un ID de dispositivo estable y un token.
2. Permite el endpoint en la [política de tráfico saliente](configuration.md#outbound-requests).
3. Regístralo con el permiso `write` del espacio de trabajo:

```sh
curl -sS -X POST "${A13N_SERVICE_URL%/}/api/v1/environments" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"https://build-box.example.com:8443","token":"YOUR_ENVD_TOKEN","name":"Build box"}'
```

Solo la identidad que registra un destino HTTP externo puede acceder a él. Actualiza su token o endpoint con `PATCH /api/v1/environments/{id}` e `If-Match`.

## Opciones avanzadas

### Sandboxes de Kubernetes

Kubernetes ejecuta cada instancia como un Pod con Envd en un contenedor designado.

1. Pide al operador que configure `environments.kubernetes_clusters` o habilita la opción de Helm en [Configuración de Kubernetes para operadores](configuration.md#kubernetes-environments).
2. Crea un proveedor de Kubernetes en **Configuración del espacio de trabajo → Proveedores → Entorno**, elige el perfil de clúster y el espacio de nombres y haz clic en **Comprobar conexión**.
3. Compila y publica una imagen compatible de `a13n-sandbox`, o cárgala con `kind load`:

```sh
make image-sandbox SANDBOX_IMAGE=a13n-sandbox:local
kind load docker-image a13n-sandbox:local --name my-cluster
```

4. Crea una plantilla en Console (o mediante `config` en la API):

```json
{
  "recipe": {
    "execution_container": "envd",
    "envd_launcher": "non_root",
    "connection": "direct",
    "pod_template": {
      "spec": {
        "restartPolicy": "Never",
        "containers": [{"name": "envd", "image": "a13n-sandbox:local"}]
      }
    }
  },
  "reclamation": {
    "idle_delete_seconds": 1800,
    "preparation_seconds": 600,
    "failed_retention_seconds": 3600
  }
}
```

- **Modo de inicio (`envd_launcher`):** `non_root` (predeterminado) cumple el perfil Restricted de Pod Security (UID/GID 1000, tráfico saliente `inherit`, sin escritorio ni `sudo`). `root` requiere un espacio de nombres que permita contenedores como root.
- **Conexión:** `direct` se conecta a la IP del Pod. `port_forward` usa `kubectl` para la depuración local.
- **Almacenamiento y diagnóstico:** Agrega volúmenes persistentes con `recipe.storage`, inspecciona los eventos y registros del Pod mediante `GET /api/v1/environments/{id}/kubernetes/diagnostics` y `/kubernetes/logs`, o pospón la eliminación por inactividad mediante `PUT /api/v1/environments/{id}/debug-hold`.

### WebSocket saliente para sandboxes gestionados

Configura `execution: "envd_ws"` en una plantilla de Docker, E2B, Daytona, Modal, Sprites o Vercel para que el Envd del sandbox inicie la conexión con Control sin exponer un puerto HTTP entrante. Configura `server.public_url` con un origen HTTPS accesible desde el sandbox y habilita el reenvío de WebSocket. La vista previa de escritorio independiente de Console requiere `envd_http`.

### Instalación y actualización de Envd

Las recetas gestionadas aceptan `envd_management`:

| Valor          | Quién lo gestiona                                                                                    |
| -------------- | ---------------------------------------------------------------------------------------------------- |
| `managed`      | Service instala la versión fijada de Envd y la reinicia al crear, reanudar o actualizar la instancia |
| `preinstalled` | Tú proporcionas Envd y su comando de inicio; Service solo comprueba la disponibilidad                |

La preparación automática y las imágenes oficiales de Docker usan `managed` por defecto. Las imágenes, plantillas e instantáneas personalizadas usan `preinstalled`. Actualizar una instancia gestionada finaliza las sesiones y los procesos activos de Envd. Si falla una actualización, usa **Reintentar preparación** (`POST /api/v1/environments/{id}/retry-creation`).

### Credenciales HTTPS en los comandos

Para inyectar secretos en solicitudes HTTPS sin exponer los tokens reales en variables de entorno, crea una [credencial de tráfico saliente](resources.md#egress-credentials) en el espacio de trabajo y haz referencia a ella en la configuración de sesión:

```json
{
  "egress_mode": "controlled",
  "egress": {
    "destinations": { "mode": "allowlist", "hosts": ["api.github.com"] },
    "secrets": [
      {
        "env": "GH_TOKEN",
        "credential_id": "ecred_your_credential_id",
        "inject_hosts": ["api.github.com"]
      }
    ]
  }
}
```

Aplica esta política mediante `default_session_configuration` del agente, una vinculación al hilo (`PUT /api/v1/threads/{thread_id}/session-bindings/{environment_id}/{name}`) u `options.environment.session_configuration`. Envd expone un marcador en `$GH_TOKEN` y lo sustituye por el secreto real solo en los encabezados HTTPS enviados a `inject_hosts`.

### Configuración de Envd

Todas las plantillas incluyen un panel **Configuración de Envd** (`recipe.envd` en la API) para ajustar los límites de concurrencia por dispositivo y sesión, los tamaños de archivos y salidas, y los tiempos de espera de sesión:

```json
{
  "envd": {
    "limits": {
      "max_concurrent_file_transfers": 32
    },
    "idle_timeout_ms": 3600000
  }
}
```

La configuración queda fijada al crear una instancia. Crea una instancia nueva para aplicar los cambios de la plantilla.

## Computer Use (control de escritorio)

<span id="create-a-docker-desktop"></span> <span id="automatic-vercel-desktops"></span> <span id="enable-observation-and-interaction"></span> <span id="computer-coordinate-mode"></span> <span id="desktop-access-prerequisites"></span> <span id="get-and-return-desktop-control"></span> <span id="upgrade-desktop-control"></span> <span id="automatic-sprites-desktops"></span>

- [Trabajar con un escritorio](computer-use.md)

### Leer y editar archivos en el montaje de un hilo

Los clientes con permiso `run` en el espacio de trabajo pueden llamar a `POST /api/v1/threads/{thread_id}/environments/{mount_name}/files`. Envía el `environment_id` esperado en cada solicitud. Las rutas son relativas al directorio de trabajo montado. Por ejemplo, envía `{"action":"list","environment_id":"env_example","path":""}` para explorar la raíz. Las páginas del listado contienen archivos regulares y directorios, y devuelven un desplazamiento para continuar.

Guarda el `binding` devuelto con el proyecto y envíalo en las llamadas posteriores. Usa `read` para obtener el contenido, una ruta absoluta en el dispositivo y una revisión SHA-256. Si solo necesitas la ruta, usa `locate`. La lectura acepta la codificación UTF-8 o base64 para recursos binarios. Para reemplazar un archivo UTF-8, envía `write` con la vinculación, la revisión y el contenido nuevo. El tamaño máximo de un archivo es de 16 MiB.

- **HTTP 409** (`conflict` con `error.details.reason` igual a `save_in_progress`) indica que ya se está guardando un archivo para el mismo entorno y la misma ruta absoluta. Service rechaza de inmediato la solicitud, sin encolarla. Vuelve a intentarlo cuando termine la otra operación de guardado.
- **HTTP 412** (`precondition_failed`) indica que el archivo cambió desde que lo leíste. Lee la versión más reciente, concilia tus cambios y envía la nueva revisión con el contenido actualizado.

Las herramientas externas pueden escribir de forma independiente entre la comprobación de la revisión y el reemplazo atómico de Envd.

Este endpoint abre una sesión breve de Envd, sin ejecución de comandos y limitada al directorio del montaje. Requiere un destino Envd listo por HTTP o WebSocket inverso y los permisos de archivos del montaje. Rechaza los proveedores exclusivamente nativos y los montajes con políticas de sesión personalizadas, como el aislamiento en una máquina virtual. El endpoint no inicia instancias ni ejecuciones del modelo.

### Acceder a un dispositivo vinculado sin un hilo

El propietario del registro del dispositivo puede llamar a `POST /api/v1/environments/{environment_id}/files` con permiso `run` en el espacio de trabajo del registro. Usa los mismos cuerpos y respuestas de `list`, `locate`, `read` y `write` que para los archivos de un hilo. El `environment_id` del cuerpo debe coincidir con el de la URL. Las rutas parten del directorio de trabajo predeterminado que se registró. Para escribir, usa la vinculación y la revisión devueltas por este endpoint, en lugar de las de un montaje de hilo. Si se rota la credencial, se invalida la vinculación. Vuelve a explorar o leer para obtener una nueva.

El dispositivo debe estar listo y conectado con su credencial dedicada. Service comprueba cada operación contra el límite de permisos registrado y las capacidades declaradas, si las hay. Cada solicitud abre una sesión de Envd sin ejecución de comandos, limitada a ese directorio y con acceso de solo lectura salvo para `write`. No se crea ningún hilo, montaje ni ejecución.
