---
title: Referência de configuração de provedores
description: Consulte os parâmetros de execução do Harness, as receitas de gerenciamento do Service, as configurações de conta e os campos de credenciais gerados a partir dos modelos.
---

Escolha o modelo da camada que você está configurando. Os parâmetros de execução do Harness descrevem um destino já selecionado. As receitas de gerenciamento do Service acrescentam a criação do destino e a preparação do desktop. A configuração da conta e as credenciais são independentes das duas. Para reunir essas entradas, siga [Configuração de provedores](configuration.md).

Forneça os campos marcados como **Obrigatório**. **Padrão calculado pela fábrica do modelo** indica que o modelo calcula o valor durante a construção. As tabelas listam o esquema de cada campo. Consulte o guia de configuração para validações entre campos, padrões para desktops automáticos e combinações válidas. Para o JSON do daemon independente, veja [Configuração do Envd](../a13n-envd/configuration.md).

As tabelas são geradas a partir dos modelos integrados selecionados em `scripts/docs/references.py`. Ao alterar os modelos, gere novamente a referência em inglês com `uv run --locked python scripts/docs/references.py` e sincronize as traduções. Mantenha cada modelo de execução separado da receita correspondente do Service.

## Provedores de nuvem

Consulte a coluna de execução para um conector Harness de destino fixo, ou a coluna de gerenciamento para um template do Service. Imagens ou snapshots automáticos de receitas do Service são resolvidos antes da execução. Para as etapas de preparação e combinações válidas de desktop, veja [Configuração e limites de provedores de nuvem](cloud-providers.md).

| Provedor       | Execução no Harness                                                 | Gerenciamento no Service                                        | Conta                                                             | Credencial                          |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Autenticação do Engine              |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd e kosa8 usam o mesmo modelo de configuração para execução e gerenciamento, sem uma receita de desktop separada no Service.

## `DirectLocalEnvironmentConfiguration`

| Campo                      | Obrigatório | Tipo ou opções                   | Restrições e padrão                        |
| -------------------------- | ----------- | -------------------------------- | ------------------------------------------ |
| `root`                     | true        | DirectLocalRootConfiguration     | —                                          |
| `shell_profiles`           | false       | array de DirectLocalShellProfile | default=[]                                 |
| `allowed_executables`      | false       | array de string ou null          | uniqueItems=true; default=[]               |
| `environment`              | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo |
| `envd`                     | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo |
| `inherit_environment`      | false       | boolean                          | default=false                              |
| `allowed_environment_keys` | false       | array de string ou null          | uniqueItems=true; default=[]               |
| `allowed_ports`            | false       | array de integer                 | uniqueItems=true; default=[]               |
| `max_value_bytes`          | false       | integer                          | exclusiveMinimum=0; default=67108864       |
| `max_concurrent_processes` | false       | integer                          | exclusiveMinimum=0; default=128            |
| `max_wall_time_seconds`    | false       | number                           | default=86400                              |
| `terminate_grace_seconds`  | false       | number                           | default=5.0                                |
| `max_buffer_bytes`         | false       | integer                          | exclusiveMinimum=0; default=1048576        |
| `max_spool_bytes`          | false       | integer                          | exclusiveMinimum=0; default=68719476736    |

## `DirectLocalRootConfiguration`

| Campo  | Obrigatório | Tipo ou opções | Restrições e padrão |
| ------ | ----------- | -------------- | ------------------- |
| `path` | true        | string         | format="path"       |

## `DirectLocalShellProfile`

| Campo             | Obrigatório | Tipo ou opções        | Restrições e padrão        |
| ----------------- | ----------- | --------------------- | -------------------------- |
| `profile_id`      | true        | string                | minLength=1; maxLength=128 |
| `executable`      | true        | string                | format="path"              |
| `fixed_arguments` | false       | array de string       | default=[]                 |
| `dialect`         | false       | "posix", "powershell" | default="posix"            |
| `allow_login`     | false       | boolean               | default=false              |

## `EnvdLimits`

Limites do daemon, com os mesmos padrões e restrições de config.rs.

| Campo                              | Obrigatório | Tipo ou opções | Restrições e padrão                                          |
| ---------------------------------- | ----------- | -------------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false       | integer        | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false       | integer        | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false       | integer        | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false       | integer        | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false       | integer        | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false       | integer        | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false       | integer        | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false       | integer        | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false       | integer        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false       | integer        | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false       | integer        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false       | integer        | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false       | integer        | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false       | integer        | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false       | integer        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false       | integer        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false       | integer        | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false       | integer        | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false       | integer        | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false       | integer        | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false       | integer        | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false       | integer        | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false       | integer        | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false       | integer        | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false       | integer        | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false       | integer        | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false       | integer        | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false       | integer        | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false       | integer        | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false       | integer        | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false       | integer        | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false       | integer        | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| Campo                                | Obrigatório | Tipo ou opções  | Restrições e padrão                                           |
| ------------------------------------ | ----------- | --------------- | ------------------------------------------------------------- |
| `limits`                             | false       | EnvdLimits      | —; padrão calculado pela fábrica do modelo                    |
| `vm_startup_timeout_ms`              | false       | integer         | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false       | integer         | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false       | integer         | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false       | integer ou null | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

Variáveis padrão para comandos do agente. Guarde aqui configurações comuns que podem ser lidas; armazene segredos separadamente. Variáveis do comando sobrescrevem esses padrões.

Opções: `object`.

## `LocalEnvdEnvironmentConfiguration`

Seleção de uma sessão com diretório de trabalho fixo. A política de inicialização do daemon tem configuração própria.

| Campo               | Obrigatório | Tipo ou opções                  | Restrições e padrão                        |
| ------------------- | ----------- | ------------------------------- | ------------------------------------------ |
| `session`           | false       | EnvdSessionConfiguration        | —; padrão calculado pela fábrica do modelo |
| `expected_boundary` | false       | EnvdBoundaryRequirement ou null | default=null                               |
| `working_directory` | false       | string ou null                  | format="eip-absolute-path"; default=null   |
| `required_methods`  | false       | array de string                 | maxItems=128; default=[]                   |

## `AllowlistDestinations`

| Campo   | Obrigatório | Tipo ou opções  | Restrições e padrão      |
| ------- | ----------- | --------------- | ------------------------ |
| `mode`  | true        | "allowlist"     | —                        |
| `hosts` | false       | array de string | maxItems=256; default=[] |

## `DisabledSandbox`

| Campo  | Obrigatório | Tipo ou opções | Restrições e padrão |
| ------ | ----------- | -------------- | ------------------- |
| `mode` | true        | "disabled"     | —                   |

## `EgressDestinations`

Opções: `PublicDestinations or AllowlistDestinations`.

## `EgressMode`

Opções: `"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

Limite efetivo esperado para a sessão.

| Campo                    | Obrigatório | Tipo ou opções                  | Restrições e padrão |
| ------------------------ | ----------- | ------------------------------- | ------------------- |
| `sandbox`                | true        | SandboxPolicy                   | —                   |
| `egress`                 | true        | "inherit", "deny", "controlled" | —                   |
| `identity`               | false       | ExecutionIdentity ou null       | default=null        |
| `privilege_gain_blocked` | false       | boolean ou null                 | default=null        |

## `EnvdEgressConfiguration`

| Campo          | Obrigatório | Tipo ou opções               | Restrições e padrão     |
| -------------- | ----------- | ---------------------------- | ----------------------- |
| `destinations` | true        | EgressDestinations           | —                       |
| `secrets`      | false       | array de EnvdSecretReference | maxItems=64; default=[] |

## `EnvdSecretReference`

| Campo          | Obrigatório | Tipo ou opções              | Restrições e padrão                                 |
| -------------- | ----------- | --------------------------- | --------------------------------------------------- |
| `env`          | true        | string                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true        | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true        | array de string             | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

Seleção imutável da sessão. As referências a credenciais são resolvidas ao adquirir a sessão.

| Campo               | Obrigatório | Tipo ou opções                  | Restrições e padrão                      |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `working_directory` | false       | string ou null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false       | SandboxPolicy ou null           | default=null                             |
| `egress_mode`       | false       | EgressMode ou null              | default=null                             |
| `egress`            | false       | EnvdEgressConfiguration ou null | default=null                             |
| `lifecycle`         | false       | SessionLifecyclePolicy ou null  | default=null                             |
| `commands`          | false       | boolean ou null                 | default=null                             |
| `isolation`         | false       | SessionIsolation ou null        | default=null                             |

## `EnvironmentCredentialSource`

| Campo  | Obrigatório | Tipo ou opções | Restrições e padrão                  |
| ------ | ----------- | -------------- | ------------------------------------ |
| `kind` | true        | "environment"  | —                                    |
| `name` | true        | string         | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| Campo | Obrigatório | Tipo ou opções | Restrições e padrão           |
| ----- | ----------- | -------------- | ----------------------------- |
| `uid` | true        | integer        | minimum=0; maximum=4294967295 |
| `gid` | true        | integer        | minimum=0; maximum=4294967295 |

## `FilesystemSandbox`

| Campo    | Obrigatório | Tipo ou opções        | Restrições e padrão |
| -------- | ----------- | --------------------- | ------------------- |
| `mode`   | true        | "filesystem"          | —                   |
| `grants` | false       | array de SandboxGrant | default=[]          |

## `GrantAccess`

Opções: `"read_only", "read_write"`.

## `NativeIsolation`

| Campo  | Obrigatório | Tipo ou opções | Restrições e padrão |
| ------ | ----------- | -------------- | ------------------- |
| `mode` | true        | "native"       | —                   |

## `PublicDestinations`

| Campo  | Obrigatório | Tipo ou opções | Restrições e padrão |
| ------ | ----------- | -------------- | ------------------- |
| `mode` | true        | "public"       | —                   |

## `RestrictedSandbox`

| Campo            | Obrigatório | Tipo ou opções        | Restrições e padrão |
| ---------------- | ----------- | --------------------- | ------------------- |
| `mode`           | true        | "restricted"          | —                   |
| `grants`         | false       | array de SandboxGrant | default=[]          |
| `full_disk_read` | false       | boolean               | default=false       |

## `SandboxGrant`

| Campo    | Obrigatório | Tipo ou opções            | Restrições e padrão        |
| -------- | ----------- | ------------------------- | -------------------------- |
| `path`   | true        | string                    | format="eip-absolute-path" |
| `access` | true        | "read_only", "read_write" | —                          |

## `SandboxPolicy`

Opções: `DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

Opções: `NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| Campo             | Obrigatório | Tipo ou opções  | Restrições e padrão                                   |
| ----------------- | ----------- | --------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true        | integer         | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false       | integer ou null | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

Opções: `"boxlite", "microsandbox"`.

## `VmIsolation`

| Campo        | Obrigatório | Tipo ou opções            | Restrições e padrão             |
| ------------ | ----------- | ------------------------- | ------------------------------- |
| `mode`       | true        | "vm"                      | —                               |
| `backend`    | true        | "boxlite", "microsandbox" | —                               |
| `image`      | true        | string                    | minLength=1; maxLength=4096     |
| `cpus`       | true        | integer                   | minimum=1; maximum=255          |
| `memory_mib` | true        | integer                   | minimum=128; maximum=4294967295 |
| `mounts`     | false       | array de VmMount          | default=[]                      |

## `VmMount`

| Campo    | Obrigatório | Tipo ou opções            | Restrições e padrão        |
| -------- | ----------- | ------------------------- | -------------------------- |
| `source` | true        | string                    | format="eip-absolute-path" |
| `target` | true        | string                    | format="eip-absolute-path" |
| `access` | true        | "read_only", "read_write" | —                          |

## `LocalEnvdLaunchConfiguration`

Configuração de inicialização do daemon selecionada pelo Host e compartilhada por todas as sessões deste runtime.

| Campo                                | Obrigatório | Tipo ou opções                           | Restrições e padrão                                 |
| ------------------------------------ | ----------- | ---------------------------------------- | --------------------------------------------------- |
| `execution`                          | false       | EnvdExecutionConfiguration               | —; padrão calculado pela fábrica do modelo          |
| `sandbox`                            | false       | SandboxPolicy                            | —; padrão calculado pela fábrica do modelo          |
| `egress`                             | false       | EnvdNetworkConfiguration                 | —; padrão calculado pela fábrica do modelo          |
| `default_working_directory`          | false       | string ou null                           | format="path"; default=null                         |
| `directory_discovery`                | false       | boolean                                  | default=true                                        |
| `full_control`                       | false       | boolean                                  | default=false                                       |
| `computer_use`                       | false       | boolean                                  | default=false                                       |
| `computer_use_permission_timeout_ms` | false       | integer                                  | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false       | LocalEnvdMonitoringConfiguration ou null | default=null                                        |
| `trusted_executable_roots`           | false       | array de string                          | default=[]                                          |
| `shell_profiles`                     | false       | array de LocalEnvdShellProfile           | default=[]                                          |
| `max_file_bytes`                     | false       | integer                                  | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false       | integer                                  | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false       | integer                                  | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false       | integer                                  | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false       | integer                                  | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| Campo        | Obrigatório | Tipo ou opções  | Restrições e padrão                                  |
| ------------ | ----------- | --------------- | ---------------------------------------------------- |
| `uid`        | false       | integer ou null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false       | integer ou null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false       | boolean         | default=true                                         |

## `EnvdNetworkConfiguration`

| Campo  | Obrigatório | Tipo ou opções                  | Restrições e padrão |
| ------ | ----------- | ------------------------------- | ------------------- |
| `mode` | true        | "inherit", "deny", "controlled" | —                   |

## `LocalEnvdMonitoringConfiguration`

Amostragem opcional do daemon externo, independente da política de execução da sessão.

| Campo                 | Obrigatório | Tipo ou opções | Restrições e padrão                        |
| --------------------- | ----------- | -------------- | ------------------------------------------ |
| `sample_interval_ms`  | false       | integer        | minimum=1000; maximum=60000; default=10000 |
| `filesystems`         | false       | object         | —; padrão calculado pela fábrica do modelo |
| `cgroup_v2_directory` | false       | string ou null | format="path"; default=null                |

## `LocalEnvdShellProfile`

| Campo              | Obrigatório | Tipo ou opções  | Restrições e padrão                 |
| ------------------ | ----------- | --------------- | ----------------------------------- |
| `profile_id`       | true        | string          | minLength=1; maxLength=128          |
| `executable`       | true        | string          | format="path"                       |
| `fixed_arguments`  | false       | array de string | default=[]                          |
| `allow_login`      | false       | boolean         | default=false                       |
| `max_script_bytes` | false       | integer         | exclusiveMinimum=0; default=1048576 |

## `DockerEnvironmentConfiguration`

| Campo                         | Obrigatório | Tipo ou opções                       | Restrições e padrão                                                              |
| ----------------------------- | ----------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `image`                       | false       | string                               | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" ou "envd_http" ou "envd_ws" | default="native"                                                                 |
| `desktop`                     | false       | boolean                              | default=false                                                                    |
| `mounts`                      | false       | array de DockerMountConfiguration    | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                 | —; padrão calculado pela fábrica do modelo                                       |
| `init_script`                 | false       | string ou null                       | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false       | boolean                              | default=false                                                                    |
| `user`                        | false       | string ou null                       | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false       | string                               | default="/bin/sh"                                                                |
| `python`                      | false       | string                               | default="python3"                                                                |
| `cpus`                        | false       | number ou null                       | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false       | number ou null                       | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false       | integer ou null                      | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false       | integer                              | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false       | integer                              | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false       | integer                              | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false       | integer                              | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false       | integer                              | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false       | integer                              | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false       | EnvdSettings                         | —; padrão calculado pela fábrica do modelo                                       |

## `DockerMountConfiguration`

| Campo       | Obrigatório | Tipo ou opções | Restrições e padrão |
| ----------- | ----------- | -------------- | ------------------- |
| `source`    | true        | string         | —                   |
| `target`    | true        | string         | format="path"       |
| `read_only` | false       | boolean        | default=true        |

## `DockerRecipe`

| Campo                         | Obrigatório | Tipo ou opções                       | Restrições e padrão                                                              |
| ----------------------------- | ----------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `envd_management`             | false       | "managed", "preinstalled"            | default="preinstalled"                                                           |
| `image`                       | false       | string                               | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" ou "envd_http" ou "envd_ws" | default="native"                                                                 |
| `desktop`                     | false       | boolean                              | default=false                                                                    |
| `mounts`                      | false       | array de DockerMountConfiguration    | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                 | —; padrão calculado pela fábrica do modelo                                       |
| `init_script`                 | false       | string ou null                       | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false       | boolean                              | default=false                                                                    |
| `user`                        | false       | string ou null                       | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false       | string                               | default="/bin/sh"                                                                |
| `python`                      | false       | string                               | default="python3"                                                                |
| `cpus`                        | false       | number ou null                       | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false       | number ou null                       | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false       | integer ou null                      | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false       | integer                              | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false       | integer                              | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false       | integer                              | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false       | integer                              | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false       | integer                              | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false       | integer                              | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false       | EnvdSettings                         | —; padrão calculado pela fábrica do modelo                                       |
| `desktop_assistance`          | false       | boolean                              | default=false                                                                    |
| `desktop_viewer_url`          | false       | string ou null                       | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false       | "never", "if_missing"                | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| Campo                       | Obrigatório | Tipo ou opções                   | Restrições e padrão                                       |
| --------------------------- | ----------- | -------------------------------- | --------------------------------------------------------- |
| `template`                  | false       | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false       | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false       | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false       | boolean                          | default=false                                             |
| `environment`               | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo                |
| `volume_mounts`             | false       | object                           | —; padrão calculado pela fábrica do modelo                |
| `root`                      | false       | string                           | default="/home/user"                                      |
| `user`                      | false       | string                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false       | string                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false       | number                           | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false       | boolean                          | default=true                                              |
| `max_file_bytes`            | false       | integer                          | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false       | integer                          | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false       | integer                          | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo                |

## `E2BRecipe`

| Campo                       | Obrigatório | Tipo ou opções                   | Restrições e padrão                                       |
| --------------------------- | ----------- | -------------------------------- | --------------------------------------------------------- |
| `envd_management`           | false       | "managed", "preinstalled"        | default="preinstalled"                                    |
| `template`                  | false       | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false       | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false       | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false       | boolean                          | default=false                                             |
| `environment`               | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo                |
| `volume_mounts`             | false       | object                           | —; padrão calculado pela fábrica do modelo                |
| `root`                      | false       | string                           | default="/home/user"                                      |
| `user`                      | false       | string                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false       | string                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false       | number                           | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false       | boolean                          | default=true                                              |
| `max_file_bytes`            | false       | integer                          | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false       | integer                          | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false       | integer                          | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo                |
| `desktop_assistance`        | false       | boolean                          | default=false                                             |
| `timeout_seconds`           | false       | integer                          | minimum=30; maximum=86400; default=3600                   |

## `DaytonaRecipe`

| Campo                     | Obrigatório | Tipo ou opções              | Restrições e padrão                                                                         |
| ------------------------- | ----------- | --------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"   | default="preinstalled"                                                                      |
| `snapshot`                | false       | string                      | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | boolean                     | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"      | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables        | —; padrão calculado pela fábrica do modelo                                                  |
| `volumes`                 | false       | array de DaytonaVolumeMount | —; padrão calculado pela fábrica do modelo                                                  |
| `request_timeout_seconds` | false       | number                      | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false       | EnvdSettings                | —; padrão calculado pela fábrica do modelo                                                  |
| `base_image`              | false       | string ou null              | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | boolean                     | default=false                                                                               |

## `DaytonaVolumeMount`

| Campo        | Obrigatório | Tipo ou opções | Restrições e padrão       |
| ------------ | ----------- | -------------- | ------------------------- |
| `volume_id`  | true        | string         | minLength=1               |
| `mount_path` | true        | string         | minLength=1               |
| `subpath`    | false       | string ou null | minLength=1; default=null |

## `ModalRecipe`

| Campo                     | Obrigatório | Tipo ou opções            | Restrições e padrão                                                                         |
| ------------------------- | ----------- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `image`                   | false       | string                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | boolean                   | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables      | —; padrão calculado pela fábrica do modelo                                                  |
| `volumes`                 | false       | array de ModalVolumeMount | —; padrão calculado pela fábrica do modelo                                                  |
| `request_timeout_seconds` | false       | number                    | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false       | integer                   | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false       | number                    | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false       | integer                   | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false       | EnvdSettings              | —; padrão calculado pela fábrica do modelo                                                  |
| `startup_command`         | false       | array de string ou null   | minItems=1; default=null                                                                    |
| `base_image`              | false       | string ou null            | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | boolean                   | default=false                                                                               |

## `ModalVolumeMount`

| Campo         | Obrigatório | Tipo ou opções | Restrições e padrão                                      |
| ------------- | ----------- | -------------- | -------------------------------------------------------- |
| `volume_name` | true        | string         | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true        | string         | minLength=1                                              |
| `sub_path`    | false       | string ou null | default=null                                             |
| `read_only`   | false       | boolean        | default=false                                            |

## `VercelRecipe`

| Campo                     | Obrigatório | Tipo ou opções                   | Restrições e padrão                                                                 |
| ------------------------- | ----------- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"        | default="preinstalled"                                                              |
| `environment`             | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo                                          |
| `envd`                    | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo                                          |
| `root`                    | false       | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false       | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false       | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false       | string ou null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | boolean                          | default=false                                                                       |
| `runtime`                 | false       | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | integer                          | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false       | array de string ou null          | minItems=1; default=null                                                            |
| `desktop_assistance`      | false       | boolean                          | default=false                                                                       |

## `SpritesRecipe`

| Campo                     | Obrigatório | Tipo ou opções                   | Restrições e padrão                                    |
| ------------------------- | ----------- | -------------------------------- | ------------------------------------------------------ |
| `envd_management`         | false       | "managed", "preinstalled"        | default="preinstalled"                                 |
| `environment`             | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo             |
| `envd`                    | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo             |
| `root`                    | false       | string                           | default="/home/sprite"                                 |
| `python`                  | false       | string                           | default="python3"                                      |
| `shell`                   | false       | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false       | string ou null                   | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | boolean                          | default=false                                          |
| `desktop_assistance`      | false       | boolean                          | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| Campo                     | Obrigatório | Tipo ou opções              | Restrições e padrão                          |
| ------------------------- | ----------- | --------------------------- | -------------------------------------------- |
| `snapshot`                | true        | string                      | minLength=1; maxLength=256                   |
| `desktop`                 | false       | boolean                     | default=false                                |
| `execution`               | false       | "envd_http", "envd_ws"      | default="envd_http"                          |
| `environment`             | false       | EnvironmentVariables        | —; padrão calculado pela fábrica do modelo   |
| `volumes`                 | false       | array de DaytonaVolumeMount | —; padrão calculado pela fábrica do modelo   |
| `request_timeout_seconds` | false       | number                      | maximum=600; exclusiveMinimum=0; default=120 |
| `envd`                    | false       | EnvdSettings                | —; padrão calculado pela fábrica do modelo   |

## `ModalEnvironmentConfiguration`

| Campo                     | Obrigatório | Tipo ou opções            | Restrições e padrão                          |
| ------------------------- | ----------- | ------------------------- | -------------------------------------------- |
| `image`                   | true        | string                    | minLength=1; maxLength=256                   |
| `desktop`                 | false       | boolean                   | default=false                                |
| `execution`               | false       | "envd_http", "envd_ws"    | default="envd_http"                          |
| `environment`             | false       | EnvironmentVariables      | —; padrão calculado pela fábrica do modelo   |
| `volumes`                 | false       | array de ModalVolumeMount | —; padrão calculado pela fábrica do modelo   |
| `request_timeout_seconds` | false       | number                    | maximum=600; exclusiveMinimum=0; default=120 |
| `timeout_seconds`         | false       | integer                   | minimum=300; maximum=86400; default=86400    |
| `cpu`                     | false       | number                    | maximum=64; exclusiveMinimum=0; default=1    |
| `memory`                  | false       | integer                   | minimum=128; maximum=262144; default=1024    |
| `envd`                    | false       | EnvdSettings              | —; padrão calculado pela fábrica do modelo   |

## `VercelEnvironmentConfiguration`

| Campo                     | Obrigatório | Tipo ou opções                   | Restrições e padrão                                                                 |
| ------------------------- | ----------- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `environment`             | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo                                          |
| `envd`                    | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo                                          |
| `root`                    | false       | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false       | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false       | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false       | string ou null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | boolean                          | default=false                                                                       |
| `runtime`                 | false       | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | integer                          | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| Campo                     | Obrigatório | Tipo ou opções                   | Restrições e padrão                                    |
| ------------------------- | ----------- | -------------------------------- | ------------------------------------------------------ |
| `environment`             | false       | EnvironmentVariables             | —; padrão calculado pela fábrica do modelo             |
| `envd`                    | false       | EnvdSettings                     | —; padrão calculado pela fábrica do modelo             |
| `root`                    | false       | string                           | default="/home/sprite"                                 |
| `python`                  | false       | string                           | default="python3"                                      |
| `shell`                   | false       | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false       | string ou null                   | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | boolean                          | default=false                                          |

## `BoxdEnvironmentConfiguration`

| Campo                            | Obrigatório | Tipo ou opções                       | Restrições e padrão                                    |
| -------------------------------- | ----------- | ------------------------------------ | ------------------------------------------------------ |
| `environment`                    | false       | EnvironmentVariables                 | —; padrão calculado pela fábrica do modelo             |
| `envd`                           | false       | EnvdSettings                         | —; padrão calculado pela fábrica do modelo             |
| `root`                           | false       | string                               | default="/home/boxd"                                   |
| `python`                         | false       | string                               | default="python3"                                      |
| `shell`                          | false       | string                               | default="/bin/bash"                                    |
| `request_timeout_seconds`        | false       | number                               | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`                 | false       | integer                              | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`              | false       | integer                              | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`               | false       | integer                              | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                           | false       | "1x4", "2x8", "4x16", "8x32" ou null | default=null                                           |
| `from_snapshot`                  | false       | string ou null                       | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false       | array de BoxdVolumeMount             | —; padrão calculado pela fábrica do modelo             |
| `auto_suspend_timeout_seconds`   | false       | integer                              | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false       | integer                              | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| Campo        | Obrigatório | Tipo ou opções | Restrições e padrão |
| ------------ | ----------- | -------------- | ------------------- |
| `disk_id`    | true        | string         | minLength=1         |
| `mount_path` | true        | string         | minLength=1         |
| `read_only`  | false       | boolean        | default=false       |

## `Kosa8EnvironmentConfiguration`

| Campo                     | Obrigatório | Tipo ou opções                | Restrições e padrão                                    |
| ------------------------- | ----------- | ----------------------------- | ------------------------------------------------------ |
| `environment`             | false       | EnvironmentVariables          | —; padrão calculado pela fábrica do modelo             |
| `envd`                    | false       | EnvdSettings                  | —; padrão calculado pela fábrica do modelo             |
| `root`                    | false       | string                        | default="/workspace"                                   |
| `python`                  | false       | string                        | default="python3"                                      |
| `shell`                   | false       | string                        | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | number                        | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | integer                       | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | integer                       | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | integer                       | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                    | false       | "2x4", "4x8", "8x16", "16x32" | default="2x4"                                          |
| `region`                  | false       | "us", "us-ash1" ou null       | default=null                                           |
| `image`                   | false       | string ou null                | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false       | integer ou null               | minimum=8; maximum=200; default=null                   |
| `docker`                  | false       | boolean                       | default=false                                          |
| `ttl_seconds`             | false       | integer ou null               | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| Campo               | Obrigatório | Tipo ou opções                  | Restrições e padrão                        |
| ------------------- | ----------- | ------------------------------- | ------------------------------------------ |
| `session`           | false       | EnvdSessionConfiguration        | —; padrão calculado pela fábrica do modelo |
| `expected_boundary` | false       | EnvdBoundaryRequirement ou null | default=null                               |
| `working_directory` | false       | string ou null                  | format="eip-absolute-path"; default=null   |
| `required_methods`  | false       | array de string                 | maxItems=128; default=[]                   |

## `HostLocalProviderConfiguration`

| Campo     | Obrigatório | Tipo ou opções | Restrições e padrão                                                 |
| --------- | ----------- | -------------- | ------------------------------------------------------------------- |
| `host_id` | false       | string         | minLength=1; maxLength=256; padrão calculado pela fábrica do modelo |

## `DockerConnectionConfiguration`

| Campo         | Obrigatório | Tipo ou opções                  | Restrições e padrão                                  |
| ------------- | ----------- | ------------------------------- | ---------------------------------------------------- |
| `envd_http`   | false       | DockerHttpConfiguration ou null | default=null                                         |
| `docker_host` | false       | string                          | minLength=1; padrão calculado pela fábrica do modelo |

## `DockerHttpConfiguration`

| Campo                          | Obrigatório | Tipo ou opções | Restrições e padrão                                     |
| ------------------------------ | ----------- | -------------- | ------------------------------------------------------- |
| `host`                         | true        | string         | minLength=1; maxLength=253                              |
| `bind_host`                    | false       | string ou null | default=null                                            |
| `allow_plaintext_private_link` | false       | boolean        | default=false                                           |
| `credential_file`              | false       | string         | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| Campo     | Obrigatório | Tipo ou opções | Restrições e padrão                                                        |
| --------- | ----------- | -------------- | -------------------------------------------------------------------------- |
| `domain`  | false       | string         | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url` | false       | string ou null | default=null                                                               |

## `E2BCredential`

| Campo     | Obrigatório | Tipo ou opções | Restrições e padrão            |
| --------- | ----------- | -------------- | ------------------------------ |
| `api_key` | true        | string         | minLength=1; format="password" |

## `DaytonaConnectionConfiguration`

| Campo             | Obrigatório | Tipo ou opções | Restrições e padrão                      |
| ----------------- | ----------- | -------------- | ---------------------------------------- |
| `organization_id` | false       | string ou null | minLength=1; maxLength=128; default=null |
| `target`          | false       | string         | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| Campo              | Obrigatório | Tipo ou opções | Restrições e padrão                                  |
| ------------------ | ----------- | -------------- | ---------------------------------------------------- |
| `workspace`        | false       | string ou null | minLength=1; maxLength=128; default=null             |
| `app_name`         | false       | string         | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false       | string         | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| Campo          | Obrigatório | Tipo ou opções | Restrições e padrão            |
| -------------- | ----------- | -------------- | ------------------------------ |
| `token_id`     | true        | string         | minLength=1; format="password" |
| `token_secret` | true        | string         | minLength=1; format="password" |

## `VercelConnectionConfiguration`

| Campo        | Obrigatório | Tipo ou opções | Restrições e padrão        |
| ------------ | ----------- | -------------- | -------------------------- |
| `team_id`    | true        | string         | minLength=1; maxLength=128 |
| `project_id` | true        | string         | minLength=1; maxLength=128 |

## `SpritesConnectionConfiguration`

| Campo          | Obrigatório | Tipo ou opções | Restrições e padrão        |
| -------------- | ----------- | -------------- | -------------------------- |
| `organization` | true        | string         | minLength=1; maxLength=128 |

## `BoxdConnectionConfiguration`

| Campo          | Obrigatório | Tipo ou opções | Restrições e padrão                      |
| -------------- | ----------- | -------------- | ---------------------------------------- |
| `region`       | true        | "fra", "nyc"   | —                                        |
| `organization` | false       | string ou null | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| Campo | Obrigatório | Tipo ou opções | Restrições e padrão |
| ----- | ----------- | -------------- | ------------------- |

## `TokenCredential`

| Campo     | Obrigatório | Tipo ou opções | Restrições e padrão            |
| --------- | ----------- | -------------- | ------------------------------ |
| `api_key` | true        | string         | minLength=1; format="password" |

## `HttpEnvdConnectionConfiguration`

| Campo                          | Obrigatório | Tipo ou opções | Restrições e padrão                          |
| ------------------------------ | ----------- | -------------- | -------------------------------------------- |
| `initialization_timeout`       | false       | number         | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false       | number         | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false       | integer        | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true        | string         | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false       | boolean        | default=false                                |

## `HttpEnvdCredential`

| Campo     | Obrigatório | Tipo ou opções | Restrições e padrão                            |
| --------- | ----------- | -------------- | ---------------------------------------------- |
| `headers` | false       | object         | —; padrão calculado pela fábrica do modelo     |
| `token`   | true        | string         | minLength=1; maxLength=4096; format="password" |

## `WebSocketEnvdConnectionConfiguration`

| Campo                | Obrigatório | Tipo ou opções | Restrições e padrão                         |
| -------------------- | ----------- | -------------- | ------------------------------------------- |
| `connection_timeout` | false       | number         | maximum=300; exclusiveMinimum=0; default=10 |
