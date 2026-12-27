---
title: Provider 配置参考
description: 从模型生成的 Harness 执行输入、Service 管理 recipe、账号设置与凭据。
---

先确认配置所在的边界。Harness 执行输入描述已经选定的目标；Service 管理 recipe 添加目标创建和桌面准备。账号设置与凭据独立于这两类输入。按[配置 Provider](configuration.md)组合这些对象。

标为**必填**的字段必须提供。**默认值由模型工厂计算**表示构造时计算默认值。表格列出各字段自身的 schema；跨字段校验、自动桌面默认值和有效组合请参见设置指南。配置独立守护进程 JSON 请参阅 [Envd 配置](../a13n-envd/configuration.md)。

表格由 `scripts/docs/references.py` 选定的内置模型生成。贡献者用 `uv run --locked python scripts/docs/references.py` 重新生成英文页面并同步中文。保留执行模型与对应 Service recipe 的区别。

## 云 provider

固定目标的 Harness connector 使用执行列；Service 模板使用管理列。Service recipe 中的自动镜像或快照会在执行前解析。准备步骤与有效桌面组合见[云端设置与限制](cloud-providers.md)。

| Provider       | Harness 执行                                                        | Service 管理                                                    | 账号                                                              | 凭据                                |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Engine 认证                         |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd 和 kosa8 的执行与管理使用同一配置模型，没有独立的 Service 桌面 recipe。

## `DirectLocalEnvironmentConfiguration`

| 字段                       | 必填  | 类型 / 可选值                            | 约束与默认值                            |
| -------------------------- | ----- | ---------------------------------------- | --------------------------------------- |
| `root`                     | true  | DirectLocalRootConfiguration             | —                                       |
| `filesystem_scope`         | false | "directory", "host"                      | default="directory"                     |
| `private_package`          | false | boolean                                  | default=false                           |
| `shell_profiles`           | false | 数组，元素类型为 DirectLocalShellProfile | default=[]                              |
| `allowed_executables`      | false | string 数组                              | uniqueItems=true; default=[]            |
| `environment`              | false | EnvironmentVariables                     | —; 默认值由模型工厂计算                 |
| `envd`                     | false | EnvdSettings                             | —; 默认值由模型工厂计算                 |
| `inherit_environment`      | false | boolean                                  | default=false                           |
| `allowed_environment_keys` | false | string 数组 或 null                      | uniqueItems=true; default=[]            |
| `allowed_ports`            | false | integer 数组                             | uniqueItems=true; default=[]            |
| `max_value_bytes`          | false | integer                                  | exclusiveMinimum=0; default=67108864    |
| `max_concurrent_processes` | false | integer                                  | exclusiveMinimum=0; default=128         |
| `max_wall_time_seconds`    | false | number                                   | default=86400                           |
| `terminate_grace_seconds`  | false | number                                   | default=5.0                             |
| `max_buffer_bytes`         | false | integer                                  | exclusiveMinimum=0; default=1048576     |
| `max_spool_bytes`          | false | integer                                  | exclusiveMinimum=0; default=68719476736 |

## `DirectLocalRootConfiguration`

| 字段   | 必填 | 类型 / 可选值 | 约束与默认值  |
| ------ | ---- | ------------- | ------------- |
| `path` | true | string        | format="path" |

## `DirectLocalShellProfile`

| 字段              | 必填  | 类型 / 可选值         | 约束与默认值               |
| ----------------- | ----- | --------------------- | -------------------------- |
| `profile_id`      | true  | string                | minLength=1; maxLength=128 |
| `executable`      | true  | string                | format="path"              |
| `fixed_arguments` | false | string 数组           | default=[]                 |
| `dialect`         | false | "posix", "powershell" | default="posix"            |
| `allow_login`     | false | boolean               | default=false              |

## `EnvdLimits`

守护进程预算，默认值和约束与 config.rs 保持一致。

| 字段                               | 必填  | 类型 / 可选值 | 约束与默认值                                                 |
| ---------------------------------- | ----- | ------------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false | 整数          | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false | 整数          | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false | 整数          | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false | 整数          | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false | 整数          | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false | 整数          | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false | 整数          | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false | 整数          | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false | 整数          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false | 整数          | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false | 整数          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false | 整数          | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false | 整数          | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false | 整数          | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false | 整数          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false | 整数          | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false | 整数          | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false | 整数          | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false | 整数          | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false | 整数          | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false | 整数          | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false | 整数          | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false | 整数          | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false | 整数          | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false | 整数          | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false | 整数          | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false | 整数          | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false | 整数          | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false | 整数          | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false | 整数          | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false | 整数          | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false | 整数          | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| 字段                                 | 必填  | 类型 / 可选值 | 约束与默认值                                                  |
| ------------------------------------ | ----- | ------------- | ------------------------------------------------------------- |
| `limits`                             | false | EnvdLimits    | —; 默认值由模型工厂计算                                       |
| `vm_startup_timeout_ms`              | false | 整数          | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false | 整数          | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false | 整数          | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false | 整数或 null   | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

Agent 命令的默认变量。它们是可读取的普通配置，不用于存放密钥；命令显式指定的值优先。

类型：`object`，键和值均为字符串。

## `LocalEnvdEnvironmentConfiguration`

选择一个固定 cwd 的会话，不设置守护进程启动策略。

| 字段                | 必填  | 类型 / 可选值                   | 约束与默认值                             |
| ------------------- | ----- | ------------------------------- | ---------------------------------------- |
| `session`           | false | EnvdSessionConfiguration        | —; 默认值由模型工厂计算                  |
| `expected_boundary` | false | EnvdBoundaryRequirement 或 null | default=null                             |
| `working_directory` | false | string 或 null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false | string 数组                     | maxItems=128; default=[]                 |

## `AllowlistDestinations`

| 字段    | 必填  | 类型 / 可选值 | 约束与默认值             |
| ------- | ----- | ------------- | ------------------------ |
| `mode`  | true  | "allowlist"   | —                        |
| `hosts` | false | string 数组   | maxItems=256; default=[] |

## `DisabledSandbox`

| 字段   | 必填 | 类型 / 可选值 | 约束与默认值 |
| ------ | ---- | ------------- | ------------ |
| `mode` | true | "disabled"    | —            |

## `EgressDestinations`

可选值： `PublicDestinations or AllowlistDestinations`.

## `EgressMode`

可选值： `"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

选择远程边界，不授予修改该设备的权限。

| 字段                     | 必填  | 类型 / 可选值                   | 约束与默认值 |
| ------------------------ | ----- | ------------------------------- | ------------ |
| `sandbox`                | true  | SandboxPolicy                   | —            |
| `egress`                 | true  | "inherit", "deny", "controlled" | —            |
| `identity`               | false | ExecutionIdentity 或 null       | default=null |
| `privilege_gain_blocked` | false | boolean 或 null                 | default=null |

## `EnvdEgressConfiguration`

| 字段           | 必填  | 类型 / 可选值                        | 约束与默认值            |
| -------------- | ----- | ------------------------------------ | ----------------------- |
| `destinations` | true  | EgressDestinations                   | —                       |
| `secrets`      | false | 数组，元素类型为 EnvdSecretReference | maxItems=64; default=[] |

## `EnvdSecretReference`

| 字段           | 必填 | 类型 / 可选值               | 约束与默认值                                        |
| -------------- | ---- | --------------------------- | --------------------------------------------------- |
| `env`          | true | string                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true | string 数组                 | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

不可变的 Session 选择；获取会话时解析凭据引用。

| 字段                | 必填  | 类型 / 可选值                   | 约束与默认值                             |
| ------------------- | ----- | ------------------------------- | ---------------------------------------- |
| `working_directory` | false | string 或 null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false | SandboxPolicy 或 null           | default=null                             |
| `egress_mode`       | false | EgressMode 或 null              | default=null                             |
| `egress`            | false | EnvdEgressConfiguration 或 null | default=null                             |
| `lifecycle`         | false | SessionLifecyclePolicy 或 null  | default=null                             |
| `commands`          | false | boolean 或 null                 | default=null                             |
| `isolation`         | false | SessionIsolation 或 null        | default=null                             |

## `EnvironmentCredentialSource`

| 字段   | 必填 | 类型 / 可选值 | 约束与默认值                         |
| ------ | ---- | ------------- | ------------------------------------ |
| `kind` | true | "environment" | —                                    |
| `name` | true | string        | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| 字段  | 必填 | 类型 / 可选值 | 约束与默认值                  |
| ----- | ---- | ------------- | ----------------------------- |
| `uid` | true | integer       | minimum=0; maximum=4294967295 |
| `gid` | true | integer       | minimum=0; maximum=4294967295 |

## `FilesystemSandbox`

| 字段     | 必填  | 类型 / 可选值         | 约束和默认值 |
| -------- | ----- | --------------------- | ------------ |
| `mode`   | true  | "filesystem"          | —            |
| `grants` | false | array of SandboxGrant | default=[]   |

## `GrantAccess`

可选值： `"read_only", "read_write"`.

## `NativeIsolation`

| 字段   | 必填 | 类型 / 可选值 | 约束与默认值 |
| ------ | ---- | ------------- | ------------ |
| `mode` | true | "native"      | —            |

## `PublicDestinations`

| 字段   | 必填 | 类型 / 可选值 | 约束与默认值 |
| ------ | ---- | ------------- | ------------ |
| `mode` | true | "public"      | —            |

## `RestrictedSandbox`

| 字段             | 必填  | 类型 / 可选值                 | 约束与默认值  |
| ---------------- | ----- | ----------------------------- | ------------- |
| `mode`           | true  | "restricted"                  | —             |
| `grants`         | false | 数组，元素类型为 SandboxGrant | default=[]    |
| `full_disk_read` | false | boolean                       | default=false |

## `SandboxGrant`

| 字段     | 必填 | 类型 / 可选值             | 约束与默认值               |
| -------- | ---- | ------------------------- | -------------------------- |
| `path`   | true | string                    | format="eip-absolute-path" |
| `access` | true | "read_only", "read_write" | —                          |

## `SandboxPolicy`

可选值： `DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

可选值： `NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| 字段              | 必填  | 类型 / 可选值   | 约束与默认值                                          |
| ----------------- | ----- | --------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true  | integer         | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false | integer 或 null | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

可选值： `"boxlite", "microsandbox"`.

## `VmIsolation`

| 字段         | 必填  | 类型 / 可选值             | 约束与默认值                    |
| ------------ | ----- | ------------------------- | ------------------------------- |
| `mode`       | true  | "vm"                      | —                               |
| `backend`    | true  | "boxlite", "microsandbox" | —                               |
| `image`      | true  | string                    | minLength=1; maxLength=4096     |
| `cpus`       | true  | integer                   | minimum=1; maximum=255          |
| `memory_mib` | true  | integer                   | minimum=128; maximum=4294967295 |
| `mounts`     | false | 数组，元素类型为 VmMount  | default=[]                      |

## `VmMount`

| 字段     | 必填 | 类型 / 可选值             | 约束与默认值               |
| -------- | ---- | ------------------------- | -------------------------- |
| `source` | true | string                    | format="eip-absolute-path" |
| `target` | true | string                    | format="eip-absolute-path" |
| `access` | true | "read_only", "read_write" | —                          |

## `LocalEnvdLaunchConfiguration`

由 Host 选择的守护进程启动配置，由该运行时上的所有会话共享。

| 字段                                 | 必填  | 类型 / 可选值                            | 约束与默认值                                        |
| ------------------------------------ | ----- | ---------------------------------------- | --------------------------------------------------- |
| `execution`                          | false | EnvdExecutionConfiguration               | —; 默认值由模型工厂计算                             |
| `sandbox`                            | false | SandboxPolicy                            | —; 默认值由模型工厂计算                             |
| `egress`                             | false | EnvdNetworkConfiguration                 | —; 默认值由模型工厂计算                             |
| `default_working_directory`          | false | string 或 null                           | format="path"; default=null                         |
| `directory_discovery`                | false | boolean                                  | default=true                                        |
| `full_control`                       | false | boolean                                  | default=false                                       |
| `computer_use`                       | false | boolean                                  | default=false                                       |
| `computer_use_permission_timeout_ms` | false | integer                                  | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false | LocalEnvdMonitoringConfiguration 或 null | default=null                                        |
| `trusted_executable_roots`           | false | string 数组                              | default=[]                                          |
| `shell_profiles`                     | false | 数组，元素类型为 LocalEnvdShellProfile   | default=[]                                          |
| `max_file_bytes`                     | false | integer                                  | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false | integer                                  | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false | integer                                  | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false | integer                                  | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false | integer                                  | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| 字段         | 必填  | 类型 / 可选值   | 约束与默认值                                         |
| ------------ | ----- | --------------- | ---------------------------------------------------- |
| `uid`        | false | integer 或 null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false | integer 或 null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false | boolean         | default=true                                         |

## `EnvdNetworkConfiguration`

| 字段   | 必填 | 类型 / 可选值                   | 约束与默认值 |
| ------ | ---- | ------------------------------- | ------------ |
| `mode` | true | "inherit", "deny", "controlled" | —            |

## `LocalEnvdMonitoringConfiguration`

可选的外层守护进程采样配置，独立于会话执行策略。

| 字段                  | 必填  | 类型 / 可选值  | 约束与默认值                               |
| --------------------- | ----- | -------------- | ------------------------------------------ |
| `sample_interval_ms`  | false | integer        | minimum=1000; maximum=60000; default=10000 |
| `filesystems`         | false | object         | —; 默认值由模型工厂计算                    |
| `cgroup_v2_directory` | false | string 或 null | format="path"; default=null                |

## `LocalEnvdShellProfile`

| 字段               | 必填  | 类型 / 可选值 | 约束与默认值                        |
| ------------------ | ----- | ------------- | ----------------------------------- |
| `profile_id`       | true  | string        | minLength=1; maxLength=128          |
| `executable`       | true  | string        | format="path"                       |
| `fixed_arguments`  | false | string 数组   | default=[]                          |
| `allow_login`      | false | boolean       | default=false                       |
| `max_script_bytes` | false | integer       | exclusiveMinimum=0; default=1048576 |

## `DockerEnvironmentConfiguration`

| 字段                          | 必填  | 类型 / 可选值                             | 约束与默认值                                                                     |
| ----------------------------- | ----- | ----------------------------------------- | -------------------------------------------------------------------------------- |
| `image`                       | false | string                                    | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false | "native" 或 "envd_http" 或 "envd_ws"      | default="native"                                                                 |
| `desktop`                     | false | boolean                                   | default=false                                                                    |
| `mounts`                      | false | 数组，元素类型为 DockerMountConfiguration | default=[]                                                                       |
| `environment`                 | false | EnvironmentVariables                      | —; 默认值由模型工厂计算                                                          |
| `init_script`                 | false | string 或 null                            | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false | boolean                                   | default=false                                                                    |
| `user`                        | false | string 或 null                            | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false | string                                    | default="/bin/sh"                                                                |
| `python`                      | false | string                                    | default="python3"                                                                |
| `cpus`                        | false | number 或 null                            | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false | number 或 null                            | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false | integer 或 null                           | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false | integer                                   | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false | integer                                   | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false | integer                                   | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false | integer                                   | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false | integer                                   | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false | integer                                   | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false | integer                                   | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false | integer                                   | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false | EnvdSettings                              | —; 默认值由模型工厂计算                                                          |

## `DockerMountConfiguration`

| 字段        | 必填  | 类型 / 可选值 | 约束与默认值  |
| ----------- | ----- | ------------- | ------------- |
| `source`    | true  | string        | —             |
| `target`    | true  | string        | format="path" |
| `read_only` | false | boolean       | default=true  |

## `DockerRecipe`

| 字段                          | 必填  | 类型 / 可选值                    | 约束与默认值                                                                     |
| ----------------------------- | ----- | -------------------------------- | -------------------------------------------------------------------------------- |
| `envd_management`             | false | "managed", "preinstalled"        | default="preinstalled"                                                           |
| `image`                       | false | string                           | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false | "native", "envd_http", "envd_ws" | default="native"                                                                 |
| `desktop`                     | false | boolean                          | default=false                                                                    |
| `mounts`                      | false | 数组：DockerMountConfiguration   | default=[]                                                                       |
| `environment`                 | false | EnvironmentVariables             | —; 默认值由模型工厂计算                                                          |
| `init_script`                 | false | string 或 null                   | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false | boolean                          | default=false                                                                    |
| `user`                        | false | string 或 null                   | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false | string                           | default="/bin/sh"                                                                |
| `python`                      | false | string                           | default="python3"                                                                |
| `cpus`                        | false | number 或 null                   | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false | number 或 null                   | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false | integer 或 null                  | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false | integer                          | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false | integer                          | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false | integer                          | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false | integer                          | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false | integer                          | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false | integer                          | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false | integer                          | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false | integer                          | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false | EnvdSettings                     | —; 默认值由模型工厂计算                                                          |
| `desktop_assistance`          | false | boolean                          | default=false                                                                    |
| `desktop_viewer_url`          | false | string 或 null                   | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false | "never", "if_missing"            | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| 字段                        | 必填  | 类型 / 可选值                    | 约束与默认值                                              |
| --------------------------- | ----- | -------------------------------- | --------------------------------------------------------- |
| `template`                  | false | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false | boolean                          | default=false                                             |
| `environment`               | false | EnvironmentVariables             | —; 默认值由模型工厂计算                                   |
| `volume_mounts`             | false | object                           | —; 默认值由模型工厂计算                                   |
| `root`                      | false | string                           | default="/home/user"                                      |
| `user`                      | false | string                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false | string                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false | number                           | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false | boolean                          | default=true                                              |
| `max_file_bytes`            | false | integer                          | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false | integer                          | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false | integer                          | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false | EnvdSettings                     | —; 默认值由模型工厂计算                                   |

## `E2BRecipe`

| 字段                        | 必填  | 类型 / 可选值                    | 约束与默认值                                              |
| --------------------------- | ----- | -------------------------------- | --------------------------------------------------------- |
| `envd_management`           | false | "managed", "preinstalled"        | default="preinstalled"                                    |
| `template`                  | false | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false | boolean                          | default=false                                             |
| `environment`               | false | EnvironmentVariables             | —; 默认值由模型工厂计算                                   |
| `volume_mounts`             | false | object                           | —; 默认值由模型工厂计算                                   |
| `root`                      | false | string                           | default="/home/user"                                      |
| `user`                      | false | string                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false | string                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false | number                           | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false | boolean                          | default=true                                              |
| `max_file_bytes`            | false | integer                          | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false | integer                          | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false | integer                          | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false | EnvdSettings                     | —; 默认值由模型工厂计算                                   |
| `desktop_assistance`        | false | boolean                          | default=false                                             |
| `timeout_seconds`           | false | integer                          | minimum=30; maximum=86400; default=3600                   |

## `DaytonaRecipe`

| 字段                      | 必填  | 类型 / 可选值             | 约束与默认值                                                                                |
| ------------------------- | ----- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `snapshot`                | false | string                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false | boolean                   | default=false                                                                               |
| `execution`               | false | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false | EnvironmentVariables      | —; 默认值由模型工厂计算                                                                     |
| `volumes`                 | false | DaytonaVolumeMount 数组   | —; 默认值由模型工厂计算                                                                     |
| `request_timeout_seconds` | false | number                    | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false | EnvdSettings              | —; 默认值由模型工厂计算                                                                     |
| `base_image`              | false | string or null            | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false | boolean                   | default=false                                                                               |

## `DaytonaVolumeMount`

| 字段         | 必填  | 类型 / 可选值  | 约束与默认值              |
| ------------ | ----- | -------------- | ------------------------- |
| `volume_id`  | true  | string         | minLength=1               |
| `mount_path` | true  | string         | minLength=1               |
| `subpath`    | false | string or null | minLength=1; default=null |

## `ModalRecipe`

| 字段                      | 必填  | 类型 / 可选值             | 约束与默认值                                                                                |
| ------------------------- | ----- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `image`                   | false | string                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false | boolean                   | default=false                                                                               |
| `execution`               | false | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false | EnvironmentVariables      | —; 默认值由模型工厂计算                                                                     |
| `volumes`                 | false | ModalVolumeMount 数组     | —; 默认值由模型工厂计算                                                                     |
| `request_timeout_seconds` | false | number                    | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false | integer                   | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false | number                    | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false | integer                   | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false | EnvdSettings              | —; 默认值由模型工厂计算                                                                     |
| `startup_command`         | false | 字符串数组或 null         | minItems=1; default=null                                                                    |
| `base_image`              | false | string or null            | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false | boolean                   | default=false                                                                               |

## `ModalVolumeMount`

| 字段          | 必填  | 类型 / 可选值  | 约束与默认值                                             |
| ------------- | ----- | -------------- | -------------------------------------------------------- |
| `volume_name` | true  | string         | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true  | string         | minLength=1                                              |
| `sub_path`    | false | string or null | default=null                                             |
| `read_only`   | false | boolean        | default=false                                            |

## `VercelRecipe`

| 字段                      | 必填  | 类型 / 可选值                    | 约束与默认值                                                                        |
| ------------------------- | ----- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled"        | default="preinstalled"                                                              |
| `environment`             | false | EnvironmentVariables             | —; 默认值由模型工厂计算                                                             |
| `envd`                    | false | EnvdSettings                     | —; 默认值由模型工厂计算                                                             |
| `root`                    | false | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false | string 或 null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false | boolean                          | default=false                                                                       |
| `runtime`                 | false | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false | integer                          | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false | string 数组或 null               | minItems=1; default=null                                                            |
| `desktop_assistance`      | false | boolean                          | default=false                                                                       |

## `SpritesRecipe`

| 字段                      | 必填  | 类型 / 可选值                    | 约束与默认值                                           |
| ------------------------- | ----- | -------------------------------- | ------------------------------------------------------ |
| `envd_management`         | false | "managed", "preinstalled"        | default="preinstalled"                                 |
| `environment`             | false | EnvironmentVariables             | —; 默认值由模型工厂计算                                |
| `envd`                    | false | EnvdSettings                     | —; 默认值由模型工厂计算                                |
| `root`                    | false | string                           | default="/home/sprite"                                 |
| `python`                  | false | string                           | default="python3"                                      |
| `shell`                   | false | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false | string 或 null                   | maxLength=64; default=null                             |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false | boolean                          | default=false                                          |
| `desktop_assistance`      | false | boolean                          | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| 字段                      | 必填  | 类型 / 可选值           | 约束与默认值                                 |
| ------------------------- | ----- | ----------------------- | -------------------------------------------- |
| `snapshot`                | true  | string                  | minLength=1; maxLength=256                   |
| `desktop`                 | false | boolean                 | default=false                                |
| `execution`               | false | "envd_http", "envd_ws"  | default="envd_http"                          |
| `environment`             | false | EnvironmentVariables    | —; 默认值由模型工厂计算                      |
| `volumes`                 | false | DaytonaVolumeMount 数组 | —; 默认值由模型工厂计算                      |
| `request_timeout_seconds` | false | number                  | maximum=600; exclusiveMinimum=0; default=120 |
| `envd`                    | false | EnvdSettings            | —; 默认值由模型工厂计算                      |

## `ModalEnvironmentConfiguration`

| 字段                      | 必填  | 类型 / 可选值          | 约束与默认值                                 |
| ------------------------- | ----- | ---------------------- | -------------------------------------------- |
| `image`                   | true  | string                 | minLength=1; maxLength=256                   |
| `desktop`                 | false | boolean                | default=false                                |
| `execution`               | false | "envd_http", "envd_ws" | default="envd_http"                          |
| `environment`             | false | EnvironmentVariables   | —; 默认值由模型工厂计算                      |
| `volumes`                 | false | ModalVolumeMount 数组  | —; 默认值由模型工厂计算                      |
| `request_timeout_seconds` | false | number                 | maximum=600; exclusiveMinimum=0; default=120 |
| `timeout_seconds`         | false | integer                | minimum=300; maximum=86400; default=86400    |
| `cpu`                     | false | number                 | maximum=64; exclusiveMinimum=0; default=1    |
| `memory`                  | false | integer                | minimum=128; maximum=262144; default=1024    |
| `envd`                    | false | EnvdSettings           | —; 默认值由模型工厂计算                      |

## `VercelEnvironmentConfiguration`

| 字段                      | 必填  | 类型 / 可选值                    | 约束与默认值                                                                        |
| ------------------------- | ----- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `environment`             | false | EnvironmentVariables             | —; 默认值由模型工厂计算                                                             |
| `envd`                    | false | EnvdSettings                     | —; 默认值由模型工厂计算                                                             |
| `root`                    | false | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false | string 或 null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false | boolean                          | default=false                                                                       |
| `runtime`                 | false | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false | integer                          | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| 字段                      | 必填  | 类型 / 可选值          | 约束与默认值                                           |
| ------------------------- | ----- | ---------------------- | ------------------------------------------------------ |
| `environment`             | false | EnvironmentVariables   | —; 默认值由模型工厂计算                                |
| `envd`                    | false | EnvdSettings           | —; 默认值由模型工厂计算                                |
| `root`                    | false | string                 | default="/home/sprite"                                 |
| `python`                  | false | string                 | default="python3"                                      |
| `shell`                   | false | string                 | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | number                 | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | integer                | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | integer                | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | integer                | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false | string 或 null         | maxLength=64; default=null                             |
| `execution`               | false | "native" / "envd_http" | default="native"                                       |
| `desktop`                 | false | boolean                | default=false                                          |

## `BoxdEnvironmentConfiguration`

| Field                            | Required | Type / choices                       | Constraints and default                                |
| -------------------------------- | -------- | ------------------------------------ | ------------------------------------------------------ |
| `environment`                    | false    | EnvironmentVariables                 | —; 默认值由模型工厂计算                                |
| `envd`                           | false    | EnvdSettings                         | —; 默认值由模型工厂计算                                |
| `root`                           | false    | string                               | default="/home/boxd"                                   |
| `python`                         | false    | string                               | default="python3"                                      |
| `shell`                          | false    | string                               | default="/bin/bash"                                    |
| `request_timeout_seconds`        | false    | number                               | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`                 | false    | integer                              | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`              | false    | integer                              | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`               | false    | integer                              | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                           | false    | "1x4", "2x8", "4x16", "8x32" or null | default=null                                           |
| `from_snapshot`                  | false    | string or null                       | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false    | BoxdVolumeMount 数组                 | —; 默认值由模型工厂计算                                |
| `auto_suspend_timeout_seconds`   | false    | integer                              | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false    | integer                              | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| 字段         | 必填  | 类型 / 可选值 | 约束与默认值  |
| ------------ | ----- | ------------- | ------------- |
| `disk_id`    | true  | string        | minLength=1   |
| `mount_path` | true  | string        | minLength=1   |
| `read_only`  | false | boolean       | default=false |

## `Kosa8EnvironmentConfiguration`

| 字段                      | 必填  | 类型 / 可选值                 | 约束与默认值                                           |
| ------------------------- | ----- | ----------------------------- | ------------------------------------------------------ |
| `environment`             | false | EnvironmentVariables          | —; 默认值由模型工厂计算                                |
| `envd`                    | false | EnvdSettings                  | —; 默认值由模型工厂计算                                |
| `root`                    | false | string                        | default="/workspace"                                   |
| `python`                  | false | string                        | default="python3"                                      |
| `shell`                   | false | string                        | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | number                        | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | integer                       | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | integer                       | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | integer                       | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                    | false | "2x4", "4x8", "8x16", "16x32" | default="2x4"                                          |
| `region`                  | false | "us", "us-ash1" 或 null       | default=null                                           |
| `image`                   | false | string or null                | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false | integer or null               | minimum=8; maximum=200; default=null                   |
| `docker`                  | false | boolean                       | default=false                                          |
| `ttl_seconds`             | false | integer or null               | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| 字段                | 必填  | 类型 / 可选值                   | 约束与默认值                             |
| ------------------- | ----- | ------------------------------- | ---------------------------------------- |
| `session`           | false | EnvdSessionConfiguration        | —; 默认值由模型工厂计算                  |
| `expected_boundary` | false | EnvdBoundaryRequirement 或 null | default=null                             |
| `working_directory` | false | string 或 null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false | string 数组                     | maxItems=128; default=[]                 |

## `HostLocalProviderConfiguration`

| 字段      | 必填  | 类型 / 可选值 | 约束与默认值                                     |
| --------- | ----- | ------------- | ------------------------------------------------ |
| `host_id` | false | string        | minLength=1; maxLength=256; 默认值由模型工厂计算 |

## `DockerConnectionConfiguration`

| 字段          | 必填  | 类型 / 可选值                   | 约束与默认值                      |
| ------------- | ----- | ------------------------------- | --------------------------------- |
| `envd_http`   | false | DockerHttpConfiguration 或 null | default=null                      |
| `docker_host` | false | string                          | minLength=1; 默认值由模型工厂计算 |

## `DockerHttpConfiguration`

| 字段                           | 必填  | 类型 / 可选值  | 约束与默认值                                            |
| ------------------------------ | ----- | -------------- | ------------------------------------------------------- |
| `host`                         | true  | string         | minLength=1; maxLength=253                              |
| `bind_host`                    | false | string 或 null | default=null                                            |
| `allow_plaintext_private_link` | false | boolean        | default=false                                           |
| `credential_file`              | false | string         | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| 字段      | 必填  | 类型 / 可选值  | 约束与默认值                                                               |
| --------- | ----- | -------------- | -------------------------------------------------------------------------- |
| `domain`  | false | string         | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url` | false | string 或 null | default=null                                                               |

## `E2BCredential`

| 字段      | 必填 | 类型 / 可选值 | 约束与默认值                   |
| --------- | ---- | ------------- | ------------------------------ |
| `api_key` | true | string        | minLength=1; format="password" |

## `DaytonaConnectionConfiguration`

| 字段              | 必填  | 类型 / 可选值  | 约束与默认值                             |
| ----------------- | ----- | -------------- | ---------------------------------------- |
| `organization_id` | false | string or null | minLength=1; maxLength=128; default=null |
| `target`          | false | string         | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| 字段               | 必填  | 类型 / 可选值  | 约束与默认值                                         |
| ------------------ | ----- | -------------- | ---------------------------------------------------- |
| `workspace`        | false | string 或 null | minLength=1; maxLength=128; default=null             |
| `app_name`         | false | string         | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false | string         | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| 字段           | 必填 | 类型 / 可选值 | 约束与默认值                   |
| -------------- | ---- | ------------- | ------------------------------ |
| `token_id`     | true | string        | minLength=1; format="password" |
| `token_secret` | true | string        | minLength=1; format="password" |

## `VercelConnectionConfiguration`

| 字段         | 必填 | 类型 / 可选值 | 约束与默认值               |
| ------------ | ---- | ------------- | -------------------------- |
| `team_id`    | true | string        | minLength=1; maxLength=128 |
| `project_id` | true | string        | minLength=1; maxLength=128 |

## `SpritesConnectionConfiguration`

| 字段           | 必填 | 类型 / 可选值 | 约束与默认值               |
| -------------- | ---- | ------------- | -------------------------- |
| `organization` | true | string        | minLength=1; maxLength=128 |

## `BoxdConnectionConfiguration`

| Field          | Required | Type / choices | Constraints and default                  |
| -------------- | -------- | -------------- | ---------------------------------------- |
| `region`       | true     | "fra", "nyc"   | —                                        |
| `organization` | false    | string or null | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| 字段 | 必填 | 类型 / 可选值 | 约束与默认值 |
| ---- | ---- | ------------- | ------------ |

## `TokenCredential`

| 字段      | 必填 | 类型 / 可选值 | 约束与默认值                   |
| --------- | ---- | ------------- | ------------------------------ |
| `api_key` | true | string        | minLength=1; format="password" |

## `HttpEnvdConnectionConfiguration`

| 字段                           | 必填  | 类型 / 可选值 | 约束与默认值                                 |
| ------------------------------ | ----- | ------------- | -------------------------------------------- |
| `initialization_timeout`       | false | number        | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false | number        | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false | integer       | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true  | string        | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false | boolean       | default=false                                |

## `HttpEnvdCredential`

| 字段      | 必填  | 类型 / 可选值 | 约束与默认值                                   |
| --------- | ----- | ------------- | ---------------------------------------------- |
| `headers` | false | object        | —; 默认值由模型工厂计算                        |
| `token`   | true  | string        | minLength=1; maxLength=4096; format="password" |

## `WebSocketEnvdConnectionConfiguration`

| 字段                 | 必填  | 类型 / 可选值 | 约束与默认值                                |
| -------------------- | ----- | ------------- | ------------------------------------------- |
| `connection_timeout` | false | number        | maximum=300; exclusiveMinimum=0; default=10 |
