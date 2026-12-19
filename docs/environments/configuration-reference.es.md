---
title: Referencia de configuración de proveedores
description: Referencia generada de entradas de ejecución de Harness, recetas de gestión de Service, ajustes de cuenta y credenciales.
---

Elige el modelo según la capa que vas a configurar. Las entradas de ejecución de Harness describen un destino ya seleccionado. Las recetas de gestión de Service añaden la creación del destino y la preparación del escritorio. Los ajustes de cuenta y las credenciales se definen por separado. Consulta [Configurar proveedores](configuration.md) para combinar estas entradas.

Debes proporcionar todos los campos marcados como **Obligatorio**. **Valor predeterminado calculado por el modelo** indica que el valor se calcula al construir el modelo. Las tablas enumeran los esquemas de campos individuales. Consulta la guía de configuración para ver las validaciones entre campos, los valores automáticos de escritorio y las combinaciones válidas. Para el JSON del daemon independiente, consulta [Configuración de Envd](../a13n-envd/configuration.md).

Estas tablas se generan a partir de los modelos integrados seleccionados en `scripts/docs/references.py`. Para regenerar la fuente, ejecuta `uv run --locked python scripts/docs/references.py` y sincroniza las traducciones correspondientes. Mantén cada modelo de ejecución separado de su receta de Service.

## Proveedores en la nube

Elige la columna de ejecución para un conector de destino fijo en Harness o la de gestión para una plantilla de Service. La imagen o instantánea automática de una receta de Service se resuelve antes de ejecutar. Consulta [Configuración y límites en la nube](cloud-providers.md) para ver cómo preparar el destino y qué combinaciones de escritorio se admiten.

| Proveedor      | Ejecución en Harness                                                | Gestión en Service                                              | Cuenta                                                            | Credencial                          |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Autenticación de Engine             |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd y kosa8 usan el mismo modelo de configuración para ejecución y gestión. No tienen una receta de escritorio separada en Service.

## `DirectLocalEnvironmentConfiguration`

| Campo                      | Obligatorio | Tipo u opciones                                    | Restricciones y valor predeterminado            |
| -------------------------- | ----------- | -------------------------------------------------- | ----------------------------------------------- |
| `root`                     | true        | DirectLocalRootConfiguration                       | —                                               |
| `shell_profiles`           | false       | lista de elementos de tipo DirectLocalShellProfile | default=[]                                      |
| `allowed_executables`      | false       | lista de cadenas o null                            | uniqueItems=true; default=[]                    |
| `environment`              | false       | EnvironmentVariables                               | —; valor predeterminado calculado por el modelo |
| `envd`                     | false       | EnvdSettings                                       | —; valor predeterminado calculado por el modelo |
| `inherit_environment`      | false       | booleano                                           | default=false                                   |
| `allowed_environment_keys` | false       | lista de cadenas o null                            | uniqueItems=true; default=[]                    |
| `allowed_ports`            | false       | lista de enteros                                   | uniqueItems=true; default=[]                    |
| `max_value_bytes`          | false       | entero                                             | exclusiveMinimum=0; default=67108864            |
| `max_concurrent_processes` | false       | entero                                             | exclusiveMinimum=0; default=128                 |
| `max_wall_time_seconds`    | false       | número                                             | default=86400                                   |
| `terminate_grace_seconds`  | false       | número                                             | default=5.0                                     |
| `max_buffer_bytes`         | false       | entero                                             | exclusiveMinimum=0; default=1048576             |
| `max_spool_bytes`          | false       | entero                                             | exclusiveMinimum=0; default=68719476736         |

## `DirectLocalRootConfiguration`

| Campo  | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------ | ----------- | --------------- | ------------------------------------ |
| `path` | true        | cadena          | format="path"                        |

## `DirectLocalShellProfile`

| Campo             | Obligatorio | Tipo u opciones       | Restricciones y valor predeterminado |
| ----------------- | ----------- | --------------------- | ------------------------------------ |
| `profile_id`      | true        | cadena                | minLength=1; maxLength=128           |
| `executable`      | true        | cadena                | format="path"                        |
| `fixed_arguments` | false       | lista de cadenas      | default=[]                           |
| `dialect`         | false       | "posix", "powershell" | default="posix"                      |
| `allow_login`     | false       | booleano              | default=false                        |

## `EnvdLimits`

Límites del daemon, con los mismos valores predeterminados y restricciones que config.rs.

| Campo                              | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                         |
| ---------------------------------- | ----------- | --------------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false       | entero          | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false       | entero          | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false       | entero          | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false       | entero          | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false       | entero          | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false       | entero          | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false       | entero          | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false       | entero          | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false       | entero          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false       | entero          | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false       | entero          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false       | entero          | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false       | entero          | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false       | entero          | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false       | entero          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false       | entero          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false       | entero          | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false       | entero          | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false       | entero          | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false       | entero          | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false       | entero          | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false       | entero          | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false       | entero          | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false       | entero          | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false       | entero          | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false       | entero          | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false       | entero          | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false       | entero          | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false       | entero          | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false       | entero          | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false       | entero          | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false       | entero          | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| Campo                                | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                          |
| ------------------------------------ | ----------- | --------------- | ------------------------------------------------------------- |
| `limits`                             | false       | EnvdLimits      | —; valor predeterminado calculado por el modelo               |
| `vm_startup_timeout_ms`              | false       | entero          | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false       | entero          | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false       | entero          | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false       | entero o null   | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

Variables predeterminadas de los comandos del agente. Son ajustes legibles de uso general; guarda los secretos por separado. Las variables de cada comando prevalecen sobre estos valores.

Opciones: `object`.

## `LocalEnvdEnvironmentConfiguration`

Selección de una sesión con directorio de trabajo fijo. La política de arranque del daemon se configura por separado.

| Campo               | Obligatorio | Tipo u opciones                | Restricciones y valor predeterminado            |
| ------------------- | ----------- | ------------------------------ | ----------------------------------------------- |
| `session`           | false       | EnvdSessionConfiguration       | —; valor predeterminado calculado por el modelo |
| `expected_boundary` | false       | EnvdBoundaryRequirement o null | default=null                                    |
| `working_directory` | false       | cadena o null                  | format="eip-absolute-path"; default=null        |
| `required_methods`  | false       | lista de cadenas               | maxItems=128; default=[]                        |

## `AllowlistDestinations`

| Campo   | Obligatorio | Tipo u opciones  | Restricciones y valor predeterminado |
| ------- | ----------- | ---------------- | ------------------------------------ |
| `mode`  | true        | "allowlist"      | —                                    |
| `hosts` | false       | lista de cadenas | maxItems=256; default=[]             |

## `DisabledSandbox`

| Campo  | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------ | ----------- | --------------- | ------------------------------------ |
| `mode` | true        | "disabled"      | —                                    |

## `EgressDestinations`

Opciones: `PublicDestinations or AllowlistDestinations`.

## `EgressMode`

Opciones: `"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

Límite efectivo esperado de la sesión.

| Campo                    | Obligatorio | Tipo u opciones                 | Restricciones y valor predeterminado |
| ------------------------ | ----------- | ------------------------------- | ------------------------------------ |
| `sandbox`                | true        | SandboxPolicy                   | —                                    |
| `egress`                 | true        | "inherit", "deny", "controlled" | —                                    |
| `identity`               | false       | ExecutionIdentity o null        | default=null                         |
| `privilege_gain_blocked` | false       | booleano o null                 | default=null                         |

## `EnvdEgressConfiguration`

| Campo          | Obligatorio | Tipo u opciones                                | Restricciones y valor predeterminado |
| -------------- | ----------- | ---------------------------------------------- | ------------------------------------ |
| `destinations` | true        | EgressDestinations                             | —                                    |
| `secrets`      | false       | lista de elementos de tipo EnvdSecretReference | maxItems=64; default=[]              |

## `EnvdSecretReference`

| Campo          | Obligatorio | Tipo u opciones             | Restricciones y valor predeterminado                |
| -------------- | ----------- | --------------------------- | --------------------------------------------------- |
| `env`          | true        | cadena                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true        | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true        | lista de cadenas            | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

Selección inmutable de sesión. Las referencias a credenciales se resuelven al adquirirla.

| Campo               | Obligatorio | Tipo u opciones                | Restricciones y valor predeterminado     |
| ------------------- | ----------- | ------------------------------ | ---------------------------------------- |
| `working_directory` | false       | cadena o null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false       | SandboxPolicy o null           | default=null                             |
| `egress_mode`       | false       | EgressMode o null              | default=null                             |
| `egress`            | false       | EnvdEgressConfiguration o null | default=null                             |
| `lifecycle`         | false       | SessionLifecyclePolicy o null  | default=null                             |
| `commands`          | false       | booleano o null                | default=null                             |
| `isolation`         | false       | SessionIsolation o null        | default=null                             |

## `EnvironmentCredentialSource`

| Campo  | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------ | ----------- | --------------- | ------------------------------------ |
| `kind` | true        | "environment"   | —                                    |
| `name` | true        | cadena          | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| Campo | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ----- | ----------- | --------------- | ------------------------------------ |
| `uid` | true        | entero          | minimum=0; maximum=4294967295        |
| `gid` | true        | entero          | minimum=0; maximum=4294967295        |

## `FilesystemSandbox`

| Campo    | Obligatorio | Tipo u opciones                         | Restricciones y valor predeterminado |
| -------- | ----------- | --------------------------------------- | ------------------------------------ |
| `mode`   | true        | "filesystem"                            | —                                    |
| `grants` | false       | lista de elementos de tipo SandboxGrant | default=[]                           |

## `GrantAccess`

Opciones: `"read_only", "read_write"`.

## `NativeIsolation`

| Campo  | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------ | ----------- | --------------- | ------------------------------------ |
| `mode` | true        | "native"        | —                                    |

## `PublicDestinations`

| Campo  | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------ | ----------- | --------------- | ------------------------------------ |
| `mode` | true        | "public"        | —                                    |

## `RestrictedSandbox`

| Campo            | Obligatorio | Tipo u opciones                         | Restricciones y valor predeterminado |
| ---------------- | ----------- | --------------------------------------- | ------------------------------------ |
| `mode`           | true        | "restricted"                            | —                                    |
| `grants`         | false       | lista de elementos de tipo SandboxGrant | default=[]                           |
| `full_disk_read` | false       | booleano                                | default=false                        |

## `SandboxGrant`

| Campo    | Obligatorio | Tipo u opciones           | Restricciones y valor predeterminado |
| -------- | ----------- | ------------------------- | ------------------------------------ |
| `path`   | true        | cadena                    | format="eip-absolute-path"           |
| `access` | true        | "read_only", "read_write" | —                                    |

## `SandboxPolicy`

Opciones: `DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

Opciones: `NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| Campo             | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                  |
| ----------------- | ----------- | --------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true        | entero          | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false       | entero o null   | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

Opciones: `"boxlite", "microsandbox"`.

## `VmIsolation`

| Campo        | Obligatorio | Tipo u opciones                    | Restricciones y valor predeterminado |
| ------------ | ----------- | ---------------------------------- | ------------------------------------ |
| `mode`       | true        | "vm"                               | —                                    |
| `backend`    | true        | "boxlite", "microsandbox"          | —                                    |
| `image`      | true        | cadena                             | minLength=1; maxLength=4096          |
| `cpus`       | true        | entero                             | minimum=1; maximum=255               |
| `memory_mib` | true        | entero                             | minimum=128; maximum=4294967295      |
| `mounts`     | false       | lista de elementos de tipo VmMount | default=[]                           |

## `VmMount`

| Campo    | Obligatorio | Tipo u opciones           | Restricciones y valor predeterminado |
| -------- | ----------- | ------------------------- | ------------------------------------ |
| `source` | true        | cadena                    | format="eip-absolute-path"           |
| `target` | true        | cadena                    | format="eip-absolute-path"           |
| `access` | true        | "read_only", "read_write" | —                                    |

## `LocalEnvdLaunchConfiguration`

Configuración de arranque del daemon seleccionada por el host y compartida por todas las sesiones de este runtime.

| Campo                                | Obligatorio | Tipo u opciones                                  | Restricciones y valor predeterminado                |
| ------------------------------------ | ----------- | ------------------------------------------------ | --------------------------------------------------- |
| `execution`                          | false       | EnvdExecutionConfiguration                       | —; valor predeterminado calculado por el modelo     |
| `sandbox`                            | false       | SandboxPolicy                                    | —; valor predeterminado calculado por el modelo     |
| `egress`                             | false       | EnvdNetworkConfiguration                         | —; valor predeterminado calculado por el modelo     |
| `default_working_directory`          | false       | cadena o null                                    | format="path"; default=null                         |
| `directory_discovery`                | false       | booleano                                         | default=true                                        |
| `full_control`                       | false       | booleano                                         | default=false                                       |
| `computer_use`                       | false       | booleano                                         | default=false                                       |
| `computer_use_permission_timeout_ms` | false       | entero                                           | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false       | LocalEnvdMonitoringConfiguration o null          | default=null                                        |
| `trusted_executable_roots`           | false       | lista de cadenas                                 | default=[]                                          |
| `shell_profiles`                     | false       | lista de elementos de tipo LocalEnvdShellProfile | default=[]                                          |
| `max_file_bytes`                     | false       | entero                                           | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false       | entero                                           | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false       | entero                                           | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false       | entero                                           | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false       | entero                                           | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| Campo        | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                 |
| ------------ | ----------- | --------------- | ---------------------------------------------------- |
| `uid`        | false       | entero o null   | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false       | entero o null   | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false       | booleano        | default=true                                         |

## `EnvdNetworkConfiguration`

| Campo  | Obligatorio | Tipo u opciones                 | Restricciones y valor predeterminado |
| ------ | ----------- | ------------------------------- | ------------------------------------ |
| `mode` | true        | "inherit", "deny", "controlled" | —                                    |

## `LocalEnvdMonitoringConfiguration`

Muestreo opcional del daemon exterior, independiente de la política de ejecución de sesión.

| Campo                 | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado            |
| --------------------- | ----------- | --------------- | ----------------------------------------------- |
| `sample_interval_ms`  | false       | entero          | minimum=1000; maximum=60000; default=10000      |
| `filesystems`         | false       | objeto          | —; valor predeterminado calculado por el modelo |
| `cgroup_v2_directory` | false       | cadena o null   | format="path"; default=null                     |

## `LocalEnvdShellProfile`

| Campo              | Obligatorio | Tipo u opciones  | Restricciones y valor predeterminado |
| ------------------ | ----------- | ---------------- | ------------------------------------ |
| `profile_id`       | true        | cadena           | minLength=1; maxLength=128           |
| `executable`       | true        | cadena           | format="path"                        |
| `fixed_arguments`  | false       | lista de cadenas | default=[]                           |
| `allow_login`      | false       | booleano         | default=false                        |
| `max_script_bytes` | false       | entero           | exclusiveMinimum=0; default=1048576  |

## `DockerEnvironmentConfiguration`

| Campo                         | Obligatorio | Tipo u opciones                                     | Restricciones y valor predeterminado                                             |
| ----------------------------- | ----------- | --------------------------------------------------- | -------------------------------------------------------------------------------- |
| `image`                       | false       | cadena                                              | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" o "envd_http" o "envd_ws"                  | default="native"                                                                 |
| `desktop`                     | false       | booleano                                            | default=false                                                                    |
| `mounts`                      | false       | lista de elementos de tipo DockerMountConfiguration | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                                | —; valor predeterminado calculado por el modelo                                  |
| `init_script`                 | false       | cadena o null                                       | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false       | booleano                                            | default=false                                                                    |
| `user`                        | false       | cadena o null                                       | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false       | cadena                                              | default="/bin/sh"                                                                |
| `python`                      | false       | cadena                                              | default="python3"                                                                |
| `cpus`                        | false       | número o null                                       | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false       | número o null                                       | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false       | entero o null                                       | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false       | entero                                              | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false       | entero                                              | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false       | entero                                              | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false       | entero                                              | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false       | entero                                              | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false       | entero                                              | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false       | entero                                              | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false       | entero                                              | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false       | EnvdSettings                                        | —; valor predeterminado calculado por el modelo                                  |

## `DockerMountConfiguration`

| Campo       | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ----------- | ----------- | --------------- | ------------------------------------ |
| `source`    | true        | cadena          | —                                    |
| `target`    | true        | cadena          | format="path"                        |
| `read_only` | false       | booleano        | default=true                         |

## `DockerRecipe`

| Campo                         | Obligatorio | Tipo u opciones                                     | Restricciones y valor predeterminado                                             |
| ----------------------------- | ----------- | --------------------------------------------------- | -------------------------------------------------------------------------------- |
| `envd_management`             | false       | "managed", "preinstalled"                           | default="preinstalled"                                                           |
| `image`                       | false       | cadena                                              | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" o "envd_http" o "envd_ws"                  | default="native"                                                                 |
| `desktop`                     | false       | booleano                                            | default=false                                                                    |
| `mounts`                      | false       | lista de elementos de tipo DockerMountConfiguration | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                                | —; valor predeterminado calculado por el modelo                                  |
| `init_script`                 | false       | cadena o null                                       | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false       | booleano                                            | default=false                                                                    |
| `user`                        | false       | cadena o null                                       | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false       | cadena                                              | default="/bin/sh"                                                                |
| `python`                      | false       | cadena                                              | default="python3"                                                                |
| `cpus`                        | false       | número o null                                       | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false       | número o null                                       | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false       | entero o null                                       | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false       | entero                                              | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false       | entero                                              | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false       | entero                                              | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false       | entero                                              | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false       | entero                                              | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false       | entero                                              | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false       | entero                                              | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false       | entero                                              | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false       | EnvdSettings                                        | —; valor predeterminado calculado por el modelo                                  |
| `desktop_assistance`          | false       | booleano                                            | default=false                                                                    |
| `desktop_viewer_url`          | false       | cadena o null                                       | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false       | "never", "if_missing"                               | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| Campo                       | Obligatorio | Tipo u opciones                  | Restricciones y valor predeterminado                      |
| --------------------------- | ----------- | -------------------------------- | --------------------------------------------------------- |
| `template`                  | false       | cadena                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false       | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false       | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false       | booleano                         | default=false                                             |
| `environment`               | false       | EnvironmentVariables             | —; valor predeterminado calculado por el modelo           |
| `volume_mounts`             | false       | objeto                           | —; valor predeterminado calculado por el modelo           |
| `root`                      | false       | cadena                           | default="/home/user"                                      |
| `user`                      | false       | cadena                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false       | cadena                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false       | número                           | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false       | booleano                         | default=true                                              |
| `max_file_bytes`            | false       | entero                           | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false       | entero                           | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false       | entero                           | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false       | entero                           | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false       | entero                           | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false       | EnvdSettings                     | —; valor predeterminado calculado por el modelo           |

## `E2BRecipe`

| Campo                       | Obligatorio | Tipo u opciones                  | Restricciones y valor predeterminado                      |
| --------------------------- | ----------- | -------------------------------- | --------------------------------------------------------- |
| `envd_management`           | false       | "managed", "preinstalled"        | default="preinstalled"                                    |
| `template`                  | false       | cadena                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false       | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false       | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false       | booleano                         | default=false                                             |
| `environment`               | false       | EnvironmentVariables             | —; valor predeterminado calculado por el modelo           |
| `volume_mounts`             | false       | objeto                           | —; valor predeterminado calculado por el modelo           |
| `root`                      | false       | cadena                           | default="/home/user"                                      |
| `user`                      | false       | cadena                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false       | cadena                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false       | número                           | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false       | booleano                         | default=true                                              |
| `max_file_bytes`            | false       | entero                           | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false       | entero                           | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false       | entero                           | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false       | entero                           | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false       | entero                           | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false       | EnvdSettings                     | —; valor predeterminado calculado por el modelo           |
| `desktop_assistance`        | false       | booleano                         | default=false                                             |
| `timeout_seconds`           | false       | entero                           | minimum=30; maximum=86400; default=3600                   |

## `DaytonaRecipe`

| Campo                     | Obligatorio | Tipo u opciones                               | Restricciones y valor predeterminado                                                        |
| ------------------------- | ----------- | --------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"                     | default="preinstalled"                                                                      |
| `snapshot`                | false       | cadena                                        | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | booleano                                      | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"                        | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables                          | —; valor predeterminado calculado por el modelo                                             |
| `volumes`                 | false       | lista de elementos de tipo DaytonaVolumeMount | —; valor predeterminado calculado por el modelo                                             |
| `request_timeout_seconds` | false       | número                                        | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false       | EnvdSettings                                  | —; valor predeterminado calculado por el modelo                                             |
| `base_image`              | false       | cadena o null                                 | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | booleano                                      | default=false                                                                               |

## `DaytonaVolumeMount`

| Campo        | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------------ | ----------- | --------------- | ------------------------------------ |
| `volume_id`  | true        | cadena          | minLength=1                          |
| `mount_path` | true        | cadena          | minLength=1                          |
| `subpath`    | false       | cadena o null   | minLength=1; default=null            |

## `ModalRecipe`

| Campo                     | Obligatorio | Tipo u opciones                             | Restricciones y valor predeterminado                                                        |
| ------------------------- | ----------- | ------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"                   | default="preinstalled"                                                                      |
| `image`                   | false       | cadena                                      | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | booleano                                    | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"                      | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables                        | —; valor predeterminado calculado por el modelo                                             |
| `volumes`                 | false       | lista de elementos de tipo ModalVolumeMount | —; valor predeterminado calculado por el modelo                                             |
| `request_timeout_seconds` | false       | número                                      | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false       | entero                                      | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false       | número                                      | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false       | entero                                      | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false       | EnvdSettings                                | —; valor predeterminado calculado por el modelo                                             |
| `startup_command`         | false       | lista de cadenas o null                     | minItems=1; default=null                                                                    |
| `base_image`              | false       | cadena o null                               | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | booleano                                    | default=false                                                                               |

## `ModalVolumeMount`

| Campo         | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                     |
| ------------- | ----------- | --------------- | -------------------------------------------------------- |
| `volume_name` | true        | cadena          | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true        | cadena          | minLength=1                                              |
| `sub_path`    | false       | cadena o null   | default=null                                             |
| `read_only`   | false       | booleano        | default=false                                            |

## `VercelRecipe`

| Campo                     | Obligatorio | Tipo u opciones                  | Restricciones y valor predeterminado                                                |
| ------------------------- | ----------- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"        | default="preinstalled"                                                              |
| `environment`             | false       | EnvironmentVariables             | —; valor predeterminado calculado por el modelo                                     |
| `envd`                    | false       | EnvdSettings                     | —; valor predeterminado calculado por el modelo                                     |
| `root`                    | false       | cadena                           | default="/vercel/sandbox"                                                           |
| `python`                  | false       | cadena                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false       | cadena                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false       | número                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false       | entero                           | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false       | entero                           | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false       | entero                           | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false       | cadena o null                    | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | booleano                         | default=false                                                                       |
| `runtime`                 | false       | cadena                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | entero                           | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | entero                           | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false       | lista de cadenas o null          | minItems=1; default=null                                                            |
| `desktop_assistance`      | false       | booleano                         | default=false                                                                       |

## `SpritesRecipe`

| Campo                     | Obligatorio | Tipo u opciones                  | Restricciones y valor predeterminado                   |
| ------------------------- | ----------- | -------------------------------- | ------------------------------------------------------ |
| `envd_management`         | false       | "managed", "preinstalled"        | default="preinstalled"                                 |
| `environment`             | false       | EnvironmentVariables             | —; valor predeterminado calculado por el modelo        |
| `envd`                    | false       | EnvdSettings                     | —; valor predeterminado calculado por el modelo        |
| `root`                    | false       | cadena                           | default="/home/sprite"                                 |
| `python`                  | false       | cadena                           | default="python3"                                      |
| `shell`                   | false       | cadena                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | número                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | entero                           | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | entero                           | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | entero                           | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false       | cadena o null                    | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | booleano                         | default=false                                          |
| `desktop_assistance`      | false       | booleano                         | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| Campo                     | Obligatorio | Tipo u opciones                               | Restricciones y valor predeterminado            |
| ------------------------- | ----------- | --------------------------------------------- | ----------------------------------------------- |
| `snapshot`                | true        | cadena                                        | minLength=1; maxLength=256                      |
| `desktop`                 | false       | booleano                                      | default=false                                   |
| `execution`               | false       | "envd_http", "envd_ws"                        | default="envd_http"                             |
| `environment`             | false       | EnvironmentVariables                          | —; valor predeterminado calculado por el modelo |
| `volumes`                 | false       | lista de elementos de tipo DaytonaVolumeMount | —; valor predeterminado calculado por el modelo |
| `request_timeout_seconds` | false       | número                                        | maximum=600; exclusiveMinimum=0; default=120    |
| `envd`                    | false       | EnvdSettings                                  | —; valor predeterminado calculado por el modelo |

## `ModalEnvironmentConfiguration`

| Campo                     | Obligatorio | Tipo u opciones                             | Restricciones y valor predeterminado            |
| ------------------------- | ----------- | ------------------------------------------- | ----------------------------------------------- |
| `image`                   | true        | cadena                                      | minLength=1; maxLength=256                      |
| `desktop`                 | false       | booleano                                    | default=false                                   |
| `execution`               | false       | "envd_http", "envd_ws"                      | default="envd_http"                             |
| `environment`             | false       | EnvironmentVariables                        | —; valor predeterminado calculado por el modelo |
| `volumes`                 | false       | lista de elementos de tipo ModalVolumeMount | —; valor predeterminado calculado por el modelo |
| `request_timeout_seconds` | false       | número                                      | maximum=600; exclusiveMinimum=0; default=120    |
| `timeout_seconds`         | false       | entero                                      | minimum=300; maximum=86400; default=86400       |
| `cpu`                     | false       | número                                      | maximum=64; exclusiveMinimum=0; default=1       |
| `memory`                  | false       | entero                                      | minimum=128; maximum=262144; default=1024       |
| `envd`                    | false       | EnvdSettings                                | —; valor predeterminado calculado por el modelo |

## `VercelEnvironmentConfiguration`

| Campo                     | Obligatorio | Tipo u opciones                  | Restricciones y valor predeterminado                                                |
| ------------------------- | ----------- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `environment`             | false       | EnvironmentVariables             | —; valor predeterminado calculado por el modelo                                     |
| `envd`                    | false       | EnvdSettings                     | —; valor predeterminado calculado por el modelo                                     |
| `root`                    | false       | cadena                           | default="/vercel/sandbox"                                                           |
| `python`                  | false       | cadena                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false       | cadena                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false       | número                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false       | entero                           | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false       | entero                           | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false       | entero                           | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false       | cadena o null                    | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | booleano                         | default=false                                                                       |
| `runtime`                 | false       | cadena                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | entero                           | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | entero                           | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| Campo                     | Obligatorio | Tipo u opciones                  | Restricciones y valor predeterminado                   |
| ------------------------- | ----------- | -------------------------------- | ------------------------------------------------------ |
| `environment`             | false       | EnvironmentVariables             | —; valor predeterminado calculado por el modelo        |
| `envd`                    | false       | EnvdSettings                     | —; valor predeterminado calculado por el modelo        |
| `root`                    | false       | cadena                           | default="/home/sprite"                                 |
| `python`                  | false       | cadena                           | default="python3"                                      |
| `shell`                   | false       | cadena                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | número                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | entero                           | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | entero                           | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | entero                           | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false       | cadena o null                    | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | booleano                         | default=false                                          |

## `BoxdEnvironmentConfiguration`

| Campo                            | Obligatorio | Tipo u opciones                            | Restricciones y valor predeterminado                   |
| -------------------------------- | ----------- | ------------------------------------------ | ------------------------------------------------------ |
| `environment`                    | false       | EnvironmentVariables                       | —; valor predeterminado calculado por el modelo        |
| `envd`                           | false       | EnvdSettings                               | —; valor predeterminado calculado por el modelo        |
| `root`                           | false       | cadena                                     | default="/home/boxd"                                   |
| `python`                         | false       | cadena                                     | default="python3"                                      |
| `shell`                          | false       | cadena                                     | default="/bin/bash"                                    |
| `request_timeout_seconds`        | false       | número                                     | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`                 | false       | entero                                     | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`              | false       | entero                                     | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`               | false       | entero                                     | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                           | false       | "1x4", "2x8", "4x16", "8x32" o null        | default=null                                           |
| `from_snapshot`                  | false       | cadena o null                              | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false       | lista de elementos de tipo BoxdVolumeMount | —; valor predeterminado calculado por el modelo        |
| `auto_suspend_timeout_seconds`   | false       | entero                                     | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false       | entero                                     | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| Campo        | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------------ | ----------- | --------------- | ------------------------------------ |
| `disk_id`    | true        | cadena          | minLength=1                          |
| `mount_path` | true        | cadena          | minLength=1                          |
| `read_only`  | false       | booleano        | default=false                        |

## `Kosa8EnvironmentConfiguration`

| Campo                     | Obligatorio | Tipo u opciones               | Restricciones y valor predeterminado                   |
| ------------------------- | ----------- | ----------------------------- | ------------------------------------------------------ |
| `environment`             | false       | EnvironmentVariables          | —; valor predeterminado calculado por el modelo        |
| `envd`                    | false       | EnvdSettings                  | —; valor predeterminado calculado por el modelo        |
| `root`                    | false       | cadena                        | default="/workspace"                                   |
| `python`                  | false       | cadena                        | default="python3"                                      |
| `shell`                   | false       | cadena                        | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | número                        | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | entero                        | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | entero                        | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | entero                        | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                    | false       | "2x4", "4x8", "8x16", "16x32" | default="2x4"                                          |
| `region`                  | false       | "us", "us-ash1" o null        | default=null                                           |
| `image`                   | false       | cadena o null                 | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false       | entero o null                 | minimum=8; maximum=200; default=null                   |
| `docker`                  | false       | booleano                      | default=false                                          |
| `ttl_seconds`             | false       | entero o null                 | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| Campo               | Obligatorio | Tipo u opciones                | Restricciones y valor predeterminado            |
| ------------------- | ----------- | ------------------------------ | ----------------------------------------------- |
| `session`           | false       | EnvdSessionConfiguration       | —; valor predeterminado calculado por el modelo |
| `expected_boundary` | false       | EnvdBoundaryRequirement o null | default=null                                    |
| `working_directory` | false       | cadena o null                  | format="eip-absolute-path"; default=null        |
| `required_methods`  | false       | lista de cadenas               | maxItems=128; default=[]                        |

## `HostLocalProviderConfiguration`

| Campo     | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                                     |
| --------- | ----------- | --------------- | ------------------------------------------------------------------------ |
| `host_id` | false       | cadena          | minLength=1; maxLength=256; valor predeterminado calculado por el modelo |

## `DockerConnectionConfiguration`

| Campo         | Obligatorio | Tipo u opciones                | Restricciones y valor predeterminado                      |
| ------------- | ----------- | ------------------------------ | --------------------------------------------------------- |
| `envd_http`   | false       | DockerHttpConfiguration o null | default=null                                              |
| `docker_host` | false       | cadena                         | minLength=1; valor predeterminado calculado por el modelo |

## `DockerHttpConfiguration`

| Campo                          | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                    |
| ------------------------------ | ----------- | --------------- | ------------------------------------------------------- |
| `host`                         | true        | cadena          | minLength=1; maxLength=253                              |
| `bind_host`                    | false       | cadena o null   | default=null                                            |
| `allow_plaintext_private_link` | false       | booleano        | default=false                                           |
| `credential_file`              | false       | cadena          | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| Campo     | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                                       |
| --------- | ----------- | --------------- | -------------------------------------------------------------------------- |
| `domain`  | false       | cadena          | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url` | false       | cadena o null   | default=null                                                               |

## `E2BCredential`

| Campo     | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| --------- | ----------- | --------------- | ------------------------------------ |
| `api_key` | true        | cadena          | minLength=1; format="password"       |

## `DaytonaConnectionConfiguration`

| Campo             | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado     |
| ----------------- | ----------- | --------------- | ---------------------------------------- |
| `organization_id` | false       | cadena o null   | minLength=1; maxLength=128; default=null |
| `target`          | false       | cadena          | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| Campo              | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado                 |
| ------------------ | ----------- | --------------- | ---------------------------------------------------- |
| `workspace`        | false       | cadena o null   | minLength=1; maxLength=128; default=null             |
| `app_name`         | false       | cadena          | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false       | cadena          | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| Campo          | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| -------------- | ----------- | --------------- | ------------------------------------ |
| `token_id`     | true        | cadena          | minLength=1; format="password"       |
| `token_secret` | true        | cadena          | minLength=1; format="password"       |

## `VercelConnectionConfiguration`

| Campo        | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ------------ | ----------- | --------------- | ------------------------------------ |
| `team_id`    | true        | cadena          | minLength=1; maxLength=128           |
| `project_id` | true        | cadena          | minLength=1; maxLength=128           |

## `SpritesConnectionConfiguration`

| Campo          | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| -------------- | ----------- | --------------- | ------------------------------------ |
| `organization` | true        | cadena          | minLength=1; maxLength=128           |

## `BoxdConnectionConfiguration`

| Campo          | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado     |
| -------------- | ----------- | --------------- | ---------------------------------------- |
| `region`       | true        | "fra", "nyc"    | —                                        |
| `organization` | false       | cadena o null   | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| Campo | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| ----- | ----------- | --------------- | ------------------------------------ |

## `TokenCredential`

| Campo     | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado |
| --------- | ----------- | --------------- | ------------------------------------ |
| `api_key` | true        | cadena          | minLength=1; format="password"       |

## `HttpEnvdConnectionConfiguration`

| Campo                          | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado         |
| ------------------------------ | ----------- | --------------- | -------------------------------------------- |
| `initialization_timeout`       | false       | número          | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false       | número          | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false       | entero          | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true        | cadena          | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false       | booleano        | default=false                                |

## `HttpEnvdCredential`

| Campo     | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado            |
| --------- | ----------- | --------------- | ----------------------------------------------- |
| `headers` | false       | objeto          | —; valor predeterminado calculado por el modelo |
| `token`   | true        | cadena          | minLength=1; maxLength=4096; format="password"  |

## `WebSocketEnvdConnectionConfiguration`

| Campo                | Obligatorio | Tipo u opciones | Restricciones y valor predeterminado        |
| -------------------- | ----------- | --------------- | ------------------------------------------- |
| `connection_timeout` | false       | número          | maximum=300; exclusiveMinimum=0; default=10 |
