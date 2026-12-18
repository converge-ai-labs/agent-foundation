---
title: Configuración y límites de proveedores en la nube
sidebarTitle: Proveedores en la nube
description: Configura sandboxes de E2B, Daytona, Modal, Vercel, Sprites, boxd y kosa8 con ejecución nativa o Envd e imágenes de escritorio personalizadas.
---

Elige un backend de nube en la [introducción a entornos](index.md#choose-a-backend), organiza los parámetros en [Configuración](configuration.md) y guarda los destinos devueltos siguiendo [Ciclo de vida](lifecycle.md).

## Proveedores en la nube

Daytona y Modal ejecutan a través de Envd. E2B, Vercel y Sprites admiten tanto archivos y shell nativos como Envd. boxd y kosa8 solo ofrecen archivos y shell nativos. Guarda las claves de API en tu almacén de credenciales y mantén las recetas y el `EnvironmentState` guardado libres de secretos:

| Proveedor      | Ajustes del backend                                                              | Campos de credenciales       | Ajustes habituales de receta                                                                                        |
| -------------- | -------------------------------------------------------------------------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| E2B            | `domain`, `api_url` opcional                                                     | `api_key`                    | `template`, `execution`, `preparation`, `desktop`, `user`, `root`, `allow_internet_access`, `timeout_seconds`       |
| Daytona        | `organization_id`, `target` (`us` por defecto)                                   | `api_key`                    | `snapshot` (`"auto"` o nombre de instantánea), `desktop`, `desktop_assistance`                                      |
| Modal          | `workspace` opcional, `app_name` (`a13n-sandboxes`), `environment_name` (`main`) | `token_id`, `token_secret`   | `image` (`"auto"` o ID de imagen), `desktop`, `desktop_assistance`, `cpu`, `memory` (MiB), `timeout_seconds`        |
| Vercel Sandbox | `team_id`, `project_id`                                                          | `api_key` (token de acceso)  | `execution`, `snapshot` (`"auto"` o ID), `desktop`, `runtime`, `vcpus`, `timeout_seconds`                           |
| Fly.io Sprites | `organization`                                                                   | `api_key` (token de Sprites) | `region`, `execution`, `desktop`                                                                                    |
| boxd           | `region` (`fra` o `nyc`), `organization` opcional                                | `api_key`                    | `size` (`1x4`–`8x32`), `volumes`, `from_snapshot`, `auto_suspend_timeout_seconds`, `auto_hibernate_timeout_seconds` |
| kosa8          | Ninguno                                                                          | `api_key`                    | `region` opcional (`us` o `us-ash1`), `size` (`2x4`–`16x32`), `image`, `disk_gb`, `docker`, `ttl_seconds`           |

### Reconexión y ciclo de vida

Crea o inicia un destino mediante la gestión y guarda el `EnvironmentState` devuelto antes de ejecutar agentes. Conéctate a través de un conector de destino fijo por ejecución y usa la gestión para detener o destruir el destino al terminar:

| Proveedor      | Comportamiento al detener o reanudar                                                      | Conserva la memoria | Vencimiento y renovación                                                                                             |
| -------------- | ----------------------------------------------------------------------------------------- | ------------------- | -------------------------------------------------------------------------------------------------------------------- |
| E2B            | La pausa y reanudación nativas conservan el disco                                         | Sí                  | TTL renovable para todo el sandbox (`timeout_seconds`, por defecto `3600`)                                           |
| Daytona        | Detención e inicio nativos, incluidos sandboxes archivados                                | Sin garantía        | Requiere desactivar el borrado automático y que la organización no imponga un TTL fijo                               |
| Modal          | Instantánea del sistema de archivos al detenerse; `start()` crea un sandbox nuevo         | No                  | TTL de ejecución máximo de 24 h. Las instantáneas no vencen y se limpian al reanudar o destruir                      |
| Vercel Sandbox | La detención y reanudación nativas por nombre conservan el disco                          | No                  | Tiempo de espera de sesión acotado, renovable hasta el límite total. Las instantáneas al detener no vencen           |
| Fly.io Sprites | Sin `stop()` explícito; los Sprites inactivos se suspenden y se reactivan automáticamente | Sin garantía        | El disco duradero se conserva durante la suspensión. Destrúyelo explícitamente al terminar                           |
| boxd           | La hibernación y reactivación nativas conservan disco y RAM                               | Sí                  | Sin vencimiento fijo. `auto_hibernate_timeout_seconds` es opcional y detiene el destino hasta un `start()` explícito |
| kosa8          | La suspensión y reactivación nativas conservan disco y memoria                            | Sí                  | Suspensión por inactividad desactivada. `ttl_seconds` opcional elimina el sandbox al vencer                          |

### Entorno de ejecución E2B

Usa `template: "base"` para archivos y shell nativos (`/home/user`, `/usr/bin/python3`) sin compilaciones personalizadas, o ejecuta `cd examples/environment-provider && uv run python -m a13n_environment_example.e2b` para un ejemplo con limpieza automática:

```python
import os
from a13n_service.providers.environments.e2b.definition import E2B

recipe = {"template": "base", "timeout_seconds": 300}
async with await E2B.open_provider(
    configuration={"domain": "e2b.dev"}, credential={"api_key": os.environ["E2B_API_KEY"]}
) as provider:
    state = await provider.create(recipe, environment_id="env-example", operation_id="op-create")
    await state_store.publish(environment_key, state)
    connector = E2B.execution.execution_connector(
        E2B.execution_environment(recipe),
        credential={"api_key": os.environ["E2B_API_KEY"]},
        environment_id="env-example",
        state=state,
    )
result = await executable.run("Inspect the sandbox", environment=PreparedSource(connector))
```

E2B nativo limita los búferes de observación por separado del TTL del sandbox (`max_active_observations=128`, `max_observation_bytes=1 MiB`, `max_retained_output_bytes=128 MiB`, `request_timeout_seconds=30`). Para Envd sin escritorio, usa una plantilla con glibc 2.39 o posterior (Debian 13, Ubuntu 24.04 o posterior) con `{"template": "your-base", "execution": "envd_http", "preparation": "headless", "timeout_seconds": 1200}` (`>= 960` s).

### Preparación del escritorio E2B

Habilita **Automatic desktop** en Service (`{"template": "auto", "execution": "envd_http", "desktop": true, "desktop_assistance": true}`) para construir y reutilizar automáticamente una plantilla privada de escritorio, o construye una plantilla personalizada desde un binario Envd de Linux `amd64`:

```bash
cd examples/environment-provider && uv sync --locked
uv run python desktop_template.py my-envd-desktop --binary /absolute/path/to/linux-amd64/a13n-envd
```

Las [operaciones de Computer Use](../a13n-envd/computer-use.md), los archivos y el shell funcionan sobre EIP en `/workspace`. El supervisor de escritorio permite revocar tanto la visualización como el control por parte de personas.

### Daytona

Establece la región predeterminada de tu organización en Daytona y proporciona una clave de API con permisos de Sandbox y Snapshot. Usa `snapshot: "auto"` (2 vCPU, 4 GiB de RAM y 10 GiB de disco) para preparar automáticamente Envd con o sin escritorio. Si las claves solo permiten ejecutar, prepara antes una instantánea personalizada:

```bash
uv run --with daytona==0.225.0 python examples/environment-provider/daytona_desktop_snapshot.py \
  my-envd --region us --binary /absolute/path/to/linux-amd64/a13n-envd
```

Las operaciones del agente usan EIP en el puerto `8888` en `/workspace`. La asistencia humana en el escritorio usa rutas firmadas de corta duración en el puerto `6081`.

### Modal

Proporciona `token_id` y `token_secret` y deja `image` sin configurar o en `"auto"` (`desktop=false` para el modo sin escritorio, `desktop=true` para Computer Use y asistencia humana con 2 CPU y 4096 MiB). Las compilaciones automáticas de Modal y Daytona también admiten `base_image` opcional fijada por digest (glibc >= 2.39 y UID/GID 1000 sin utilizar). Para construir una imagen personalizada con Envd preinstalado:

```sh
uv run --locked python examples/environment-provider/modal_desktop_image.py \
  --app a13n-sandbox-dev --binary /path/to/linux-amd64/a13n-envd
```

Referencia el `"image": "im-..."` resultante con `"envd_management": "preinstalled"` y `"startup_command": ["a13n-sandbox-entrypoint", "a13n-sandbox-desktop", "a13n-envd", "supervise"]`. EIP funciona en `/workspace` (UID/GID 1000) por TLS en el puerto `8888`, separado del puerto `6081` del visor.

### Vercel Sandbox

Usa `execution: "native"` (`/vercel/sandbox`) para archivos y shell nativos, o `{"execution": "envd_http", "snapshot": "auto", "desktop": false, "timeout_seconds": 2700}` (`desktop: true` para Computer Use y acceso humano) para preparar Envd en `/workspace` (UID/GID 1001). También puedes preparar una instantánea personalizada con `uv run --locked python examples/environment-provider/vercel_desktop_snapshot.py --binary /path/to/linux-amd64/a13n-envd` y pasar `"envd_management": "preinstalled"` junto con `startup_command` en segundo plano.

### Fly.io Sprites

Sprites usa `/home/sprite` por defecto en ejecución nativa o instala Envd sin escritorio cuando `execution="envd_http"` (`desktop=false`). Habilita Desktop en Service para crear [escritorios automáticos de Sprites](../a13n-service/computer-use.md#automatic-sprites-desktops). Sprites se suspende automáticamente al quedar inactivo y se reactiva al ejecutar. No invoques `stop()`.

### boxd

Cada entorno aprovisiona una VM aislada de [boxd](https://boxd.sh?ref=agent-foundation) en `/home/boxd` (`pip install a13n-harness[boxd]`, con clave de API mediante `boxd auth keys create <name>`). `stop()` pone en hibernación el disco, la memoria y los procesos; `start()` reactiva el equipo.

### kosa8

Crea una clave de API en el panel de [kosa8](https://kosa8.com) para la organización que ejecutará los sandboxes. El proveedor usa la API REST de kosa8 Cloud sin dependencias adicionales. Cada entorno recibe una microVM con `/workspace` como raíz predeterminada. Establece `region` de la receta en `us` o `us-ash1` para ubicar las instancias nuevas, u omítelo para usar la región predeterminada de la organización.

Elige un `size`: `2x4`, `4x8`, `8x16` o `16x32` (vCPU × GiB). Omite `image` para usar la plantilla Ubuntu `universal-<size>` correspondiente, que incluye `python3`. Para una imagen propia, establece `python` y `shell` según sus ejecutables. La comprobación de disponibilidad verifica el Python configurado. `disk_gb` y `docker: true` requieren una imagen explícita. Docker requiere además que la imagen incluya `dockerd`.

`stop()` suspende el sandbox y conserva su memoria, disco y procesos; `start()` lo reactiva. La suspensión por inactividad está desactivada. Una conexión nueva de ejecución rechaza un sandbox suspendido. Sin embargo, las llamadas de archivos o shell por una conexión abierta pueden reactivarlo si se suspendió después de abrirla. Define `ttl_seconds` para que kosa8 lo elimine transcurridos esos segundos. Service no renueva ese plazo.

### Configuración en una aplicación

Conéctate directamente desde un host que integre Harness en Python con `select_builtin_environment_providers` y un `EnvironmentState` guardado:

```python
from a13n_harness.providers.environment.builtins import select_builtin_environment_providers

(DAYTONA,) = select_builtin_environment_providers(("daytona",))
connector = DAYTONA.execution_connector(
    {"snapshot": "my-envd"},
    configuration={"organization_id": "your-organization"},
    credential={"api_key": api_key},
    environment_id="env-workspace",
    state=saved_state,
)
async with await connector.open() as execution:
    assert execution.operations.files is not None
    listing = await execution.operations.files.list("/", max_results=20)
```

### Validación en la nube

Ejecuta por defecto las pruebas unitarias de adaptadores sin conexión. Activa las comprobaciones reales en la nube con credenciales limitadas al proveedor, sabiendo que asignan y limpian sandboxes facturables:

```sh
A13N_TEST_CLOUD_PROVIDERS=daytona make test \
  PYTHON_TEST_DIRS=packages/a13n-service/tests/environment_providers/test_cloud_live.py
```

Documentación de los SDK de los proveedores: [E2B](https://e2b.dev/docs), [Daytona](https://www.daytona.io/docs/en/python-sdk/async/async-sandbox/), [Modal](https://modal.com/docs/guide/sandbox-snapshots), [Vercel Sandbox](https://github.com/vercel/sandbox), [Sprites](https://docs.sprites.dev/api/dev-latest/exec/), [boxd](https://docs.boxd.sh/reference/python-sdk?ref=agent-foundation) y [kosa8](https://docs.kosa8.com/guides/cloud/).
