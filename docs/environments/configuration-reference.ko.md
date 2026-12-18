---
title: 실행 환경 제공자 설정 레퍼런스
description: 모델 정의에서 생성한 Harness 실행 입력, Service 관리 레시피, 계정 설정, 자격 증명을 확인합니다.
---

설정하려는 범위에 맞는 모델을 선택하세요. Harness 실행 입력은 이미 선택한 대상을 설명합니다. Service 관리 레시피에는 대상 생성과 데스크톱 준비도 들어 있습니다. 계정 설정과 자격 증명은 두 입력과 별도로 관리합니다. [제공자 설정](configuration.md)을 따라 입력을 조합하세요.

**필수**로 표시된 필드는 값을 제공해야 합니다. **모델 팩터리가 계산하는 기본값**은 모델을 생성할 때 기본값을 계산한다는 뜻입니다. 표에는 개별 필드 스키마가 나옵니다. 여러 필드 사이의 검증 규칙, 데스크톱 자동 기본값, 허용하는 조합은 설정 가이드를 참고하세요. 독립 데몬의 JSON 설정은 [Envd 설정](../a13n-envd/configuration.md)을 참고하세요.

표는 `scripts/docs/references.py`가 선택한 내장 모델에서 생성합니다. 기여자는 `uv run --locked python scripts/docs/references.py`로 영어 원본을 재생성하고 중국어 페이지를 동기화합니다. 실행 모델과 해당 Service 레시피의 구분을 유지하세요.

## 클라우드 제공자

실행 대상을 고정한 Harness 커넥터에는 실행 열을, Service 템플릿에는 관리 열을 사용합니다. Service 레시피가 자동으로 선택하는 이미지나 스냅샷은 실행 전에 결정됩니다. 준비와 데스크톱 조합은 [클라우드 설정과 한도](cloud-providers.md)를 참고하세요.

| 제공자         | Harness 실행                                                        | Service 관리                                                    | 계정                                                              | 자격 증명                           |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Engine 인증                         |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd와 kosa8은 실행과 관리에 같은 설정 모델을 사용합니다. 별도 Service 데스크톱 레시피는 없습니다.

## `DirectLocalEnvironmentConfiguration`

| 필드                       | 필수  | 타입 / 선택지                | 제약 및 기본값                          |
| -------------------------- | ----- | ---------------------------- | --------------------------------------- |
| `root`                     | true  | DirectLocalRootConfiguration | —                                       |
| `shell_profiles`           | false | DirectLocalShellProfile 배열 | default=[]                              |
| `allowed_executables`      | false | string 배열 또는 null        | uniqueItems=true; default=[]            |
| `environment`              | false | EnvironmentVariables         | —; 모델 팩터리가 계산하는 기본값        |
| `envd`                     | false | EnvdSettings                 | —; 모델 팩터리가 계산하는 기본값        |
| `inherit_environment`      | false | boolean                      | default=false                           |
| `allowed_environment_keys` | false | string 배열 또는 null        | uniqueItems=true; default=[]            |
| `allowed_ports`            | false | integer 배열                 | uniqueItems=true; default=[]            |
| `max_value_bytes`          | false | integer                      | exclusiveMinimum=0; default=67108864    |
| `max_concurrent_processes` | false | integer                      | exclusiveMinimum=0; default=128         |
| `max_wall_time_seconds`    | false | number                       | default=86400                           |
| `terminate_grace_seconds`  | false | number                       | default=5.0                             |
| `max_buffer_bytes`         | false | integer                      | exclusiveMinimum=0; default=1048576     |
| `max_spool_bytes`          | false | integer                      | exclusiveMinimum=0; default=68719476736 |

## `DirectLocalRootConfiguration`

| 필드   | 필수 | 타입 / 선택지 | 제약 및 기본값 |
| ------ | ---- | ------------- | -------------- |
| `path` | true | string        | format="path"  |

## `DirectLocalShellProfile`

| 필드              | 필수  | 타입 / 선택지         | 제약 및 기본값             |
| ----------------- | ----- | --------------------- | -------------------------- |
| `profile_id`      | true  | string                | minLength=1; maxLength=128 |
| `executable`      | true  | string                | format="path"              |
| `fixed_arguments` | false | string 배열           | default=[]                 |
| `dialect`         | false | "posix", "powershell" | default="posix"            |
| `allow_login`     | false | boolean               | default=false              |

## `EnvdLimits`

데몬 예산입니다. 기본값과 제약은 config.rs와 같습니다.

| 필드                               | 필수  | 타입 / 선택지 | 제약 및 기본값                                               |
| ---------------------------------- | ----- | ------------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false | integer       | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false | integer       | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false | integer       | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false | integer       | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false | integer       | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false | integer       | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false | integer       | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false | integer       | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false | integer       | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false | integer       | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false | integer       | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false | integer       | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false | integer       | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false | integer       | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false | integer       | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false | integer       | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false | integer       | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false | integer       | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false | integer       | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false | integer       | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false | integer       | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false | integer       | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false | integer       | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false | integer       | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| 필드                                 | 필수  | 타입 / 선택지     | 제약 및 기본값                                                |
| ------------------------------------ | ----- | ----------------- | ------------------------------------------------------------- |
| `limits`                             | false | EnvdLimits        | —; 모델 팩터리가 계산하는 기본값                              |
| `vm_startup_timeout_ms`              | false | integer           | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false | integer           | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false | integer           | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false | integer 또는 null | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

에이전트 명령에서 사용할 기본 환경 변수입니다. 일반 설정처럼 읽을 수 있으므로 비밀값은 저장하지 않습니다. 각 명령에 지정한 변수가 기본값보다 우선합니다.

선택지: `object`.

## `LocalEnvdEnvironmentConfiguration`

작업 디렉터리가 고정된 Envd 세션 하나를 선택하는 설정입니다. 데몬 시작 정책은 별도로 설정합니다.

| 필드                | 필수  | 타입 / 선택지                     | 제약 및 기본값                           |
| ------------------- | ----- | --------------------------------- | ---------------------------------------- |
| `session`           | false | EnvdSessionConfiguration          | —; 모델 팩터리가 계산하는 기본값         |
| `expected_boundary` | false | EnvdBoundaryRequirement 또는 null | default=null                             |
| `working_directory` | false | string 또는 null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false | string 배열                       | maxItems=128; default=[]                 |

## `AllowlistDestinations`

| 필드    | 필수  | 타입 / 선택지 | 제약 및 기본값           |
| ------- | ----- | ------------- | ------------------------ |
| `mode`  | true  | "allowlist"   | —                        |
| `hosts` | false | string 배열   | maxItems=256; default=[] |

## `DisabledSandbox`

| 필드   | 필수 | 타입 / 선택지 | 제약 및 기본값 |
| ------ | ---- | ------------- | -------------- |
| `mode` | true | "disabled"    | —              |

## `EgressDestinations`

선택지: `PublicDestinations or AllowlistDestinations`.

## `EgressMode`

선택지: `"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

예상하는 Envd 세션의 유효 실행 경계입니다.

| 필드                     | 필수  | 타입 / 선택지                   | 제약 및 기본값 |
| ------------------------ | ----- | ------------------------------- | -------------- |
| `sandbox`                | true  | SandboxPolicy                   | —              |
| `egress`                 | true  | "inherit", "deny", "controlled" | —              |
| `identity`               | false | ExecutionIdentity 또는 null     | default=null   |
| `privilege_gain_blocked` | false | boolean 또는 null               | default=null   |

## `EnvdEgressConfiguration`

| 필드           | 필수  | 타입 / 선택지            | 제약 및 기본값          |
| -------------- | ----- | ------------------------ | ----------------------- |
| `destinations` | true  | EgressDestinations       | —                       |
| `secrets`      | false | EnvdSecretReference 배열 | maxItems=64; default=[] |

## `EnvdSecretReference`

| 필드           | 필수 | 타입 / 선택지               | 제약 및 기본값                                      |
| -------------- | ---- | --------------------------- | --------------------------------------------------- |
| `env`          | true | string                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true | string 배열                 | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

변경할 수 없는 Envd 세션 선택입니다. 획득 시점에 자격 증명 참조를 해석합니다.

| 필드                | 필수  | 타입 / 선택지                     | 제약 및 기본값                           |
| ------------------- | ----- | --------------------------------- | ---------------------------------------- |
| `working_directory` | false | string 또는 null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false | SandboxPolicy 또는 null           | default=null                             |
| `egress_mode`       | false | EgressMode 또는 null              | default=null                             |
| `egress`            | false | EnvdEgressConfiguration 또는 null | default=null                             |
| `lifecycle`         | false | SessionLifecyclePolicy 또는 null  | default=null                             |
| `commands`          | false | boolean 또는 null                 | default=null                             |
| `isolation`         | false | SessionIsolation 또는 null        | default=null                             |

## `EnvironmentCredentialSource`

| 필드   | 필수 | 타입 / 선택지 | 제약 및 기본값                       |
| ------ | ---- | ------------- | ------------------------------------ |
| `kind` | true | "environment" | —                                    |
| `name` | true | string        | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| 필드  | 필수 | 타입 / 선택지 | 제약 및 기본값                |
| ----- | ---- | ------------- | ----------------------------- |
| `uid` | true | integer       | minimum=0; maximum=4294967295 |
| `gid` | true | integer       | minimum=0; maximum=4294967295 |

## `FilesystemSandbox`

| 필드     | 필수  | 타입 / 선택지     | 제약 및 기본값 |
| -------- | ----- | ----------------- | -------------- |
| `mode`   | true  | "filesystem"      | —              |
| `grants` | false | SandboxGrant 배열 | default=[]     |

## `GrantAccess`

선택지: `"read_only", "read_write"`.

## `NativeIsolation`

| 필드   | 필수 | 타입 / 선택지 | 제약 및 기본값 |
| ------ | ---- | ------------- | -------------- |
| `mode` | true | "native"      | —              |

## `PublicDestinations`

| 필드   | 필수 | 타입 / 선택지 | 제약 및 기본값 |
| ------ | ---- | ------------- | -------------- |
| `mode` | true | "public"      | —              |

## `RestrictedSandbox`

| 필드             | 필수  | 타입 / 선택지     | 제약 및 기본값 |
| ---------------- | ----- | ----------------- | -------------- |
| `mode`           | true  | "restricted"      | —              |
| `grants`         | false | SandboxGrant 배열 | default=[]     |
| `full_disk_read` | false | boolean           | default=false  |

## `SandboxGrant`

| 필드     | 필수 | 타입 / 선택지             | 제약 및 기본값             |
| -------- | ---- | ------------------------- | -------------------------- |
| `path`   | true | string                    | format="eip-absolute-path" |
| `access` | true | "read_only", "read_write" | —                          |

## `SandboxPolicy`

선택지: `DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

선택지: `NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| 필드              | 필수  | 타입 / 선택지     | 제약 및 기본값                                        |
| ----------------- | ----- | ----------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true  | integer           | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false | integer 또는 null | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

선택지: `"boxlite", "microsandbox"`.

## `VmIsolation`

| 필드         | 필수  | 타입 / 선택지             | 제약 및 기본값                  |
| ------------ | ----- | ------------------------- | ------------------------------- |
| `mode`       | true  | "vm"                      | —                               |
| `backend`    | true  | "boxlite", "microsandbox" | —                               |
| `image`      | true  | string                    | minLength=1; maxLength=4096     |
| `cpus`       | true  | integer                   | minimum=1; maximum=255          |
| `memory_mib` | true  | integer                   | minimum=128; maximum=4294967295 |
| `mounts`     | false | VmMount 배열              | default=[]                      |

## `VmMount`

| 필드     | 필수 | 타입 / 선택지             | 제약 및 기본값             |
| -------- | ---- | ------------------------- | -------------------------- |
| `source` | true | string                    | format="eip-absolute-path" |
| `target` | true | string                    | format="eip-absolute-path" |
| `access` | true | "read_only", "read_write" | —                          |

## `LocalEnvdLaunchConfiguration`

호스트가 선택하는 데몬 실행 설정입니다. 이 런타임의 모든 Envd 세션이 공유합니다.

| 필드                                 | 필수  | 타입 / 선택지                              | 제약 및 기본값                                      |
| ------------------------------------ | ----- | ------------------------------------------ | --------------------------------------------------- |
| `execution`                          | false | EnvdExecutionConfiguration                 | —; 모델 팩터리가 계산하는 기본값                    |
| `sandbox`                            | false | SandboxPolicy                              | —; 모델 팩터리가 계산하는 기본값                    |
| `egress`                             | false | EnvdNetworkConfiguration                   | —; 모델 팩터리가 계산하는 기본값                    |
| `default_working_directory`          | false | string 또는 null                           | format="path"; default=null                         |
| `directory_discovery`                | false | boolean                                    | default=true                                        |
| `full_control`                       | false | boolean                                    | default=false                                       |
| `computer_use`                       | false | boolean                                    | default=false                                       |
| `computer_use_permission_timeout_ms` | false | integer                                    | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false | LocalEnvdMonitoringConfiguration 또는 null | default=null                                        |
| `trusted_executable_roots`           | false | string 배열                                | default=[]                                          |
| `shell_profiles`                     | false | LocalEnvdShellProfile 배열                 | default=[]                                          |
| `max_file_bytes`                     | false | integer                                    | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false | integer                                    | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false | integer                                    | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false | integer                                    | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false | integer                                    | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| 필드         | 필수  | 타입 / 선택지     | 제약 및 기본값                                       |
| ------------ | ----- | ----------------- | ---------------------------------------------------- |
| `uid`        | false | integer 또는 null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false | integer 또는 null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false | boolean           | default=true                                         |

## `EnvdNetworkConfiguration`

| 필드   | 필수 | 타입 / 선택지                   | 제약 및 기본값 |
| ------ | ---- | ------------------------------- | -------------- |
| `mode` | true | "inherit", "deny", "controlled" | —              |

## `LocalEnvdMonitoringConfiguration`

데몬 바깥 경계의 선택적 샘플링 설정입니다. Envd 세션 실행 정책과 독립적입니다.

| 필드                  | 필수  | 타입 / 선택지    | 제약 및 기본값                             |
| --------------------- | ----- | ---------------- | ------------------------------------------ |
| `sample_interval_ms`  | false | integer          | minimum=1000; maximum=60000; default=10000 |
| `filesystems`         | false | object           | —; 모델 팩터리가 계산하는 기본값           |
| `cgroup_v2_directory` | false | string 또는 null | format="path"; default=null                |

## `LocalEnvdShellProfile`

| 필드               | 필수  | 타입 / 선택지 | 제약 및 기본값                      |
| ------------------ | ----- | ------------- | ----------------------------------- |
| `profile_id`       | true  | string        | minLength=1; maxLength=128          |
| `executable`       | true  | string        | format="path"                       |
| `fixed_arguments`  | false | string 배열   | default=[]                          |
| `allow_login`      | false | boolean       | default=false                       |
| `max_script_bytes` | false | integer       | exclusiveMinimum=0; default=1048576 |

## `DockerEnvironmentConfiguration`

| 필드                          | 필수  | 타입 / 선택지                            | 제약 및 기본값                                                                   |
| ----------------------------- | ----- | ---------------------------------------- | -------------------------------------------------------------------------------- |
| `image`                       | false | string                                   | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false | "native" 또는 "envd_http" 또는 "envd_ws" | default="native"                                                                 |
| `desktop`                     | false | boolean                                  | default=false                                                                    |
| `mounts`                      | false | DockerMountConfiguration 배열            | default=[]                                                                       |
| `environment`                 | false | EnvironmentVariables                     | —; 모델 팩터리가 계산하는 기본값                                                 |
| `init_script`                 | false | string 또는 null                         | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false | boolean                                  | default=false                                                                    |
| `user`                        | false | string 또는 null                         | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false | string                                   | default="/bin/sh"                                                                |
| `python`                      | false | string                                   | default="python3"                                                                |
| `cpus`                        | false | number 또는 null                         | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false | number 또는 null                         | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false | integer 또는 null                        | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false | integer                                  | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false | integer                                  | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false | integer                                  | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false | integer                                  | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false | integer                                  | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false | integer                                  | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false | integer                                  | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false | integer                                  | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false | EnvdSettings                             | —; 모델 팩터리가 계산하는 기본값                                                 |

## `DockerMountConfiguration`

| 필드        | 필수  | 타입 / 선택지 | 제약 및 기본값 |
| ----------- | ----- | ------------- | -------------- |
| `source`    | true  | string        | —              |
| `target`    | true  | string        | format="path"  |
| `read_only` | false | boolean       | default=true   |

## `DockerRecipe`

| 필드                          | 필수  | 타입 / 선택지                            | 제약 및 기본값                                                                   |
| ----------------------------- | ----- | ---------------------------------------- | -------------------------------------------------------------------------------- |
| `envd_management`             | false | "managed", "preinstalled"                | default="preinstalled"                                                           |
| `image`                       | false | string                                   | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false | "native" 또는 "envd_http" 또는 "envd_ws" | default="native"                                                                 |
| `desktop`                     | false | boolean                                  | default=false                                                                    |
| `mounts`                      | false | DockerMountConfiguration 배열            | default=[]                                                                       |
| `environment`                 | false | EnvironmentVariables                     | —; 모델 팩터리가 계산하는 기본값                                                 |
| `init_script`                 | false | string 또는 null                         | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false | boolean                                  | default=false                                                                    |
| `user`                        | false | string 또는 null                         | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false | string                                   | default="/bin/sh"                                                                |
| `python`                      | false | string                                   | default="python3"                                                                |
| `cpus`                        | false | number 또는 null                         | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false | number 또는 null                         | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false | integer 또는 null                        | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false | integer                                  | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false | integer                                  | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false | integer                                  | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false | integer                                  | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false | integer                                  | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false | integer                                  | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false | integer                                  | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false | integer                                  | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false | EnvdSettings                             | —; 모델 팩터리가 계산하는 기본값                                                 |
| `desktop_assistance`          | false | boolean                                  | default=false                                                                    |
| `desktop_viewer_url`          | false | string 또는 null                         | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false | "never", "if_missing"                    | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| 필드                        | 필수  | 타입 / 선택지                    | 제약 및 기본값                                            |
| --------------------------- | ----- | -------------------------------- | --------------------------------------------------------- |
| `template`                  | false | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false | boolean                          | default=false                                             |
| `environment`               | false | EnvironmentVariables             | —; 모델 팩터리가 계산하는 기본값                          |
| `volume_mounts`             | false | object                           | —; 모델 팩터리가 계산하는 기본값                          |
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
| `envd`                      | false | EnvdSettings                     | —; 모델 팩터리가 계산하는 기본값                          |

## `E2BRecipe`

| 필드                        | 필수  | 타입 / 선택지                    | 제약 및 기본값                                            |
| --------------------------- | ----- | -------------------------------- | --------------------------------------------------------- |
| `envd_management`           | false | "managed", "preinstalled"        | default="preinstalled"                                    |
| `template`                  | false | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false | boolean                          | default=false                                             |
| `environment`               | false | EnvironmentVariables             | —; 모델 팩터리가 계산하는 기본값                          |
| `volume_mounts`             | false | object                           | —; 모델 팩터리가 계산하는 기본값                          |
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
| `envd`                      | false | EnvdSettings                     | —; 모델 팩터리가 계산하는 기본값                          |
| `desktop_assistance`        | false | boolean                          | default=false                                             |
| `timeout_seconds`           | false | integer                          | minimum=30; maximum=86400; default=3600                   |

## `DaytonaRecipe`

| 필드                      | 필수  | 타입 / 선택지             | 제약 및 기본값                                                                              |
| ------------------------- | ----- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `snapshot`                | false | string                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false | boolean                   | default=false                                                                               |
| `execution`               | false | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false | EnvironmentVariables      | —; 모델 팩터리가 계산하는 기본값                                                            |
| `volumes`                 | false | DaytonaVolumeMount 배열   | —; 모델 팩터리가 계산하는 기본값                                                            |
| `request_timeout_seconds` | false | number                    | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false | EnvdSettings              | —; 모델 팩터리가 계산하는 기본값                                                            |
| `base_image`              | false | string 또는 null          | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false | boolean                   | default=false                                                                               |

## `DaytonaVolumeMount`

| 필드         | 필수  | 타입 / 선택지    | 제약 및 기본값            |
| ------------ | ----- | ---------------- | ------------------------- |
| `volume_id`  | true  | string           | minLength=1               |
| `mount_path` | true  | string           | minLength=1               |
| `subpath`    | false | string 또는 null | minLength=1; default=null |

## `ModalRecipe`

| 필드                      | 필수  | 타입 / 선택지             | 제약 및 기본값                                                                              |
| ------------------------- | ----- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `image`                   | false | string                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false | boolean                   | default=false                                                                               |
| `execution`               | false | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false | EnvironmentVariables      | —; 모델 팩터리가 계산하는 기본값                                                            |
| `volumes`                 | false | ModalVolumeMount 배열     | —; 모델 팩터리가 계산하는 기본값                                                            |
| `request_timeout_seconds` | false | number                    | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false | integer                   | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false | number                    | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false | integer                   | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false | EnvdSettings              | —; 모델 팩터리가 계산하는 기본값                                                            |
| `startup_command`         | false | string 배열 또는 null     | minItems=1; default=null                                                                    |
| `base_image`              | false | string 또는 null          | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false | boolean                   | default=false                                                                               |

## `ModalVolumeMount`

| 필드          | 필수  | 타입 / 선택지    | 제약 및 기본값                                           |
| ------------- | ----- | ---------------- | -------------------------------------------------------- |
| `volume_name` | true  | string           | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true  | string           | minLength=1                                              |
| `sub_path`    | false | string 또는 null | default=null                                             |
| `read_only`   | false | boolean          | default=false                                            |

## `VercelRecipe`

| 필드                      | 필수  | 타입 / 선택지                    | 제약 및 기본값                                                                      |
| ------------------------- | ----- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled"        | default="preinstalled"                                                              |
| `environment`             | false | EnvironmentVariables             | —; 모델 팩터리가 계산하는 기본값                                                    |
| `envd`                    | false | EnvdSettings                     | —; 모델 팩터리가 계산하는 기본값                                                    |
| `root`                    | false | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false | string 또는 null                 | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false | boolean                          | default=false                                                                       |
| `runtime`                 | false | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false | integer                          | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false | string 배열 또는 null            | minItems=1; default=null                                                            |
| `desktop_assistance`      | false | boolean                          | default=false                                                                       |

## `SpritesRecipe`

| 필드                      | 필수  | 타입 / 선택지                    | 제약 및 기본값                                         |
| ------------------------- | ----- | -------------------------------- | ------------------------------------------------------ |
| `envd_management`         | false | "managed", "preinstalled"        | default="preinstalled"                                 |
| `environment`             | false | EnvironmentVariables             | —; 모델 팩터리가 계산하는 기본값                       |
| `envd`                    | false | EnvdSettings                     | —; 모델 팩터리가 계산하는 기본값                       |
| `root`                    | false | string                           | default="/home/sprite"                                 |
| `python`                  | false | string                           | default="python3"                                      |
| `shell`                   | false | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false | string 또는 null                 | maxLength=64; default=null                             |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false | boolean                          | default=false                                          |
| `desktop_assistance`      | false | boolean                          | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| 필드                      | 필수  | 타입 / 선택지           | 제약 및 기본값                               |
| ------------------------- | ----- | ----------------------- | -------------------------------------------- |
| `snapshot`                | true  | string                  | minLength=1; maxLength=256                   |
| `desktop`                 | false | boolean                 | default=false                                |
| `execution`               | false | "envd_http", "envd_ws"  | default="envd_http"                          |
| `environment`             | false | EnvironmentVariables    | —; 모델 팩터리가 계산하는 기본값             |
| `volumes`                 | false | DaytonaVolumeMount 배열 | —; 모델 팩터리가 계산하는 기본값             |
| `request_timeout_seconds` | false | number                  | maximum=600; exclusiveMinimum=0; default=120 |
| `envd`                    | false | EnvdSettings            | —; 모델 팩터리가 계산하는 기본값             |

## `ModalEnvironmentConfiguration`

| 필드                      | 필수  | 타입 / 선택지          | 제약 및 기본값                               |
| ------------------------- | ----- | ---------------------- | -------------------------------------------- |
| `image`                   | true  | string                 | minLength=1; maxLength=256                   |
| `desktop`                 | false | boolean                | default=false                                |
| `execution`               | false | "envd_http", "envd_ws" | default="envd_http"                          |
| `environment`             | false | EnvironmentVariables   | —; 모델 팩터리가 계산하는 기본값             |
| `volumes`                 | false | ModalVolumeMount 배열  | —; 모델 팩터리가 계산하는 기본값             |
| `request_timeout_seconds` | false | number                 | maximum=600; exclusiveMinimum=0; default=120 |
| `timeout_seconds`         | false | integer                | minimum=300; maximum=86400; default=86400    |
| `cpu`                     | false | number                 | maximum=64; exclusiveMinimum=0; default=1    |
| `memory`                  | false | integer                | minimum=128; maximum=262144; default=1024    |
| `envd`                    | false | EnvdSettings           | —; 모델 팩터리가 계산하는 기본값             |

## `VercelEnvironmentConfiguration`

| 필드                      | 필수  | 타입 / 선택지                    | 제약 및 기본값                                                                      |
| ------------------------- | ----- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `environment`             | false | EnvironmentVariables             | —; 모델 팩터리가 계산하는 기본값                                                    |
| `envd`                    | false | EnvdSettings                     | —; 모델 팩터리가 계산하는 기본값                                                    |
| `root`                    | false | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false | string 또는 null                 | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false | boolean                          | default=false                                                                       |
| `runtime`                 | false | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false | integer                          | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| 필드                      | 필수  | 타입 / 선택지                    | 제약 및 기본값                                         |
| ------------------------- | ----- | -------------------------------- | ------------------------------------------------------ |
| `environment`             | false | EnvironmentVariables             | —; 모델 팩터리가 계산하는 기본값                       |
| `envd`                    | false | EnvdSettings                     | —; 모델 팩터리가 계산하는 기본값                       |
| `root`                    | false | string                           | default="/home/sprite"                                 |
| `python`                  | false | string                           | default="python3"                                      |
| `shell`                   | false | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false | string 또는 null                 | maxLength=64; default=null                             |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false | boolean                          | default=false                                          |

## `BoxdEnvironmentConfiguration`

| 필드                             | 필수  | 타입 / 선택지                          | 제약 및 기본값                                         |
| -------------------------------- | ----- | -------------------------------------- | ------------------------------------------------------ |
| `environment`                    | false | EnvironmentVariables                   | —; 모델 팩터리가 계산하는 기본값                       |
| `envd`                           | false | EnvdSettings                           | —; 모델 팩터리가 계산하는 기본값                       |
| `root`                           | false | string                                 | default="/home/boxd"                                   |
| `python`                         | false | string                                 | default="python3"                                      |
| `shell`                          | false | string                                 | default="/bin/bash"                                    |
| `request_timeout_seconds`        | false | number                                 | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`                 | false | integer                                | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`              | false | integer                                | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`               | false | integer                                | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                           | false | "1x4", "2x8", "4x16", "8x32" 또는 null | default=null                                           |
| `from_snapshot`                  | false | string 또는 null                       | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false | BoxdVolumeMount 배열                   | —; 모델 팩터리가 계산하는 기본값                       |
| `auto_suspend_timeout_seconds`   | false | integer                                | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false | integer                                | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| 필드         | 필수  | 타입 / 선택지 | 제약 및 기본값 |
| ------------ | ----- | ------------- | -------------- |
| `disk_id`    | true  | string        | minLength=1    |
| `mount_path` | true  | string        | minLength=1    |
| `read_only`  | false | boolean       | default=false  |

## `Kosa8EnvironmentConfiguration`

| 필드                      | 필수  | 타입 / 선택지                 | 제약 및 기본값                                         |
| ------------------------- | ----- | ----------------------------- | ------------------------------------------------------ |
| `environment`             | false | EnvironmentVariables          | —; 모델 팩터리가 계산하는 기본값                       |
| `envd`                    | false | EnvdSettings                  | —; 모델 팩터리가 계산하는 기본값                       |
| `root`                    | false | string                        | default="/workspace"                                   |
| `python`                  | false | string                        | default="python3"                                      |
| `shell`                   | false | string                        | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | number                        | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | integer                       | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | integer                       | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | integer                       | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                    | false | "2x4", "4x8", "8x16", "16x32" | default="2x4"                                          |
| `region`                  | false | "us", "us-ash1" 또는 null     | default=null                                           |
| `image`                   | false | string 또는 null              | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false | integer 또는 null             | minimum=8; maximum=200; default=null                   |
| `docker`                  | false | boolean                       | default=false                                          |
| `ttl_seconds`             | false | integer 또는 null             | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| 필드                | 필수  | 타입 / 선택지                     | 제약 및 기본값                           |
| ------------------- | ----- | --------------------------------- | ---------------------------------------- |
| `session`           | false | EnvdSessionConfiguration          | —; 모델 팩터리가 계산하는 기본값         |
| `expected_boundary` | false | EnvdBoundaryRequirement 또는 null | default=null                             |
| `working_directory` | false | string 또는 null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false | string 배열                       | maxItems=128; default=[]                 |

## `HostLocalProviderConfiguration`

| 필드      | 필수  | 타입 / 선택지 | 제약 및 기본값                                            |
| --------- | ----- | ------------- | --------------------------------------------------------- |
| `host_id` | false | string        | minLength=1; maxLength=256; 모델 팩터리가 계산하는 기본값 |

## `DockerConnectionConfiguration`

| 필드          | 필수  | 타입 / 선택지                     | 제약 및 기본값                             |
| ------------- | ----- | --------------------------------- | ------------------------------------------ |
| `envd_http`   | false | DockerHttpConfiguration 또는 null | default=null                               |
| `docker_host` | false | string                            | minLength=1; 모델 팩터리가 계산하는 기본값 |

## `DockerHttpConfiguration`

| 필드                           | 필수  | 타입 / 선택지    | 제약 및 기본값                                          |
| ------------------------------ | ----- | ---------------- | ------------------------------------------------------- |
| `host`                         | true  | string           | minLength=1; maxLength=253                              |
| `bind_host`                    | false | string 또는 null | default=null                                            |
| `allow_plaintext_private_link` | false | boolean          | default=false                                           |
| `credential_file`              | false | string           | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| 필드      | 필수  | 타입 / 선택지    | 제약 및 기본값                                                             |
| --------- | ----- | ---------------- | -------------------------------------------------------------------------- |
| `domain`  | false | string           | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url` | false | string 또는 null | default=null                                                               |

## `E2BCredential`

| 필드      | 필수 | 타입 / 선택지 | 제약 및 기본값                 |
| --------- | ---- | ------------- | ------------------------------ |
| `api_key` | true | string        | minLength=1; format="password" |

## `DaytonaConnectionConfiguration`

| 필드              | 필수  | 타입 / 선택지    | 제약 및 기본값                           |
| ----------------- | ----- | ---------------- | ---------------------------------------- |
| `organization_id` | false | string 또는 null | minLength=1; maxLength=128; default=null |
| `target`          | false | string           | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| 필드               | 필수  | 타입 / 선택지    | 제약 및 기본값                                       |
| ------------------ | ----- | ---------------- | ---------------------------------------------------- |
| `workspace`        | false | string 또는 null | minLength=1; maxLength=128; default=null             |
| `app_name`         | false | string           | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false | string           | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| 필드           | 필수 | 타입 / 선택지 | 제약 및 기본값                 |
| -------------- | ---- | ------------- | ------------------------------ |
| `token_id`     | true | string        | minLength=1; format="password" |
| `token_secret` | true | string        | minLength=1; format="password" |

## `VercelConnectionConfiguration`

| 필드         | 필수 | 타입 / 선택지 | 제약 및 기본값             |
| ------------ | ---- | ------------- | -------------------------- |
| `team_id`    | true | string        | minLength=1; maxLength=128 |
| `project_id` | true | string        | minLength=1; maxLength=128 |

## `SpritesConnectionConfiguration`

| 필드           | 필수 | 타입 / 선택지 | 제약 및 기본값             |
| -------------- | ---- | ------------- | -------------------------- |
| `organization` | true | string        | minLength=1; maxLength=128 |

## `BoxdConnectionConfiguration`

| 필드           | 필수  | 타입 / 선택지    | 제약 및 기본값                           |
| -------------- | ----- | ---------------- | ---------------------------------------- |
| `region`       | true  | "fra", "nyc"     | —                                        |
| `organization` | false | string 또는 null | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| 필드 | 필수 | 타입 / 선택지 | 제약 및 기본값 |
| ---- | ---- | ------------- | -------------- |

## `TokenCredential`

| 필드      | 필수 | 타입 / 선택지 | 제약 및 기본값                 |
| --------- | ---- | ------------- | ------------------------------ |
| `api_key` | true | string        | minLength=1; format="password" |

## `HttpEnvdConnectionConfiguration`

| 필드                           | 필수  | 타입 / 선택지 | 제약 및 기본값                               |
| ------------------------------ | ----- | ------------- | -------------------------------------------- |
| `initialization_timeout`       | false | number        | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false | number        | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false | integer       | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true  | string        | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false | boolean       | default=false                                |

## `HttpEnvdCredential`

| 필드      | 필수  | 타입 / 선택지 | 제약 및 기본값                                 |
| --------- | ----- | ------------- | ---------------------------------------------- |
| `headers` | false | object        | —; 모델 팩터리가 계산하는 기본값               |
| `token`   | true  | string        | minLength=1; maxLength=4096; format="password" |

## `WebSocketEnvdConnectionConfiguration`

| 필드                 | 필수  | 타입 / 선택지 | 제약 및 기본값                              |
| -------------------- | ----- | ------------- | ------------------------------------------- |
| `connection_timeout` | false | number        | maximum=300; exclusiveMinimum=0; default=10 |
