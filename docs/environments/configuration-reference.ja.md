---
title: プロバイダー設定リファレンス
description: Harness の実行入力、Service の管理レシピ、アカウント設定、認証情報のモデルから生成したリファレンスです。
---

設定対象の境界に対応するモデルを選びます。Harness の実行入力には選択済みのターゲットを指定します。Service の管理レシピには、ターゲットの作成やデスクトップの準備も指定できます。アカウント設定と認証情報は、どちらの場合も別に指定します。入力を組み合わせる手順は[プロバイダーの設定](configuration.md)を参照してください。

**必須** と表示されたフィールドは指定する必要があります。**既定値はモデルのファクトリーで計算**と表示された場合は、モデルの生成時に値が決まります。表には各フィールドのスキーマを記載しています。フィールド間の検証、デスクトップに自動適用される既定値、有効な組み合わせは設定ガイドを参照してください。スタンドアロンデーモンの JSON は [Envd の設定](../a13n-envd/configuration.md)を参照してください。

これらの表は、`scripts/docs/references.py` が選んだ組み込みモデルから生成しています。コントリビューターは `uv run --locked python scripts/docs/references.py` で表を再生成し、中国語版を同期します。実行モデルと対応する Service のレシピは分けて扱います。

## クラウドプロバイダー

固定ターゲットの Harness コネクターには実行列を、Service のテンプレートには管理列を参照してください。Service のレシピで自動選択したイメージやスナップショットは実行前に解決されます。準備手順と有効なデスクトップの組み合わせは[クラウドの設定と制約](cloud-providers.md)を参照してください。

| プロバイダー   | Harness の実行                                                      | Service の管理                                                  | アカウント設定                                                    | 認証情報                            |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Engine authentication               |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd と kosa8 は実行と管理に同じ設定モデルを使います。Service 用のデスクトップレシピは別途用意されていません。

## `DirectLocalEnvironmentConfiguration`

| フィールド                 | 必須  | 型 / 選択肢                   | 制約と既定値                            |
| -------------------------- | ----- | ----------------------------- | --------------------------------------- |
| `root`                     | true  | DirectLocalRootConfiguration  | —                                       |
| `shell_profiles`           | false | DirectLocalShellProfileの配列 | default=[]                              |
| `allowed_executables`      | false | 文字列の配列 または null      | uniqueItems=true; default=[]            |
| `environment`              | false | EnvironmentVariables          | —; 既定値はモデルのファクトリーで計算   |
| `envd`                     | false | EnvdSettings                  | —; 既定値はモデルのファクトリーで計算   |
| `inherit_environment`      | false | 真偽値                        | default=false                           |
| `allowed_environment_keys` | false | 文字列の配列 または null      | uniqueItems=true; default=[]            |
| `allowed_ports`            | false | 整数の配列                    | uniqueItems=true; default=[]            |
| `max_value_bytes`          | false | 整数                          | exclusiveMinimum=0; default=67108864    |
| `max_concurrent_processes` | false | 整数                          | exclusiveMinimum=0; default=128         |
| `max_wall_time_seconds`    | false | 数値                          | default=86400                           |
| `terminate_grace_seconds`  | false | 数値                          | default=5.0                             |
| `max_buffer_bytes`         | false | 整数                          | exclusiveMinimum=0; default=1048576     |
| `max_spool_bytes`          | false | 整数                          | exclusiveMinimum=0; default=68719476736 |

## `DirectLocalRootConfiguration`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値  |
| ---------- | ---- | ----------- | ------------- |
| `path`     | true | 文字列      | format="path" |

## `DirectLocalShellProfile`

| フィールド        | 必須  | 型 / 選択肢           | 制約と既定値               |
| ----------------- | ----- | --------------------- | -------------------------- |
| `profile_id`      | true  | 文字列                | minLength=1; maxLength=128 |
| `executable`      | true  | 文字列                | format="path"              |
| `fixed_arguments` | false | 文字列の配列          | default=[]                 |
| `dialect`         | false | "posix", "powershell" | default="posix"            |
| `allow_login`     | false | 真偽値                | default=false              |

## `EnvdLimits`

デーモンの上限です。既定値と制約は config.rs と同じです。

| フィールド                         | 必須  | 型 / 選択肢 | 制約と既定値                                                 |
| ---------------------------------- | ----- | ----------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false | 整数        | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false | 整数        | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false | 整数        | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false | 整数        | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false | 整数        | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false | 整数        | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false | 整数        | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false | 整数        | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false | 整数        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false | 整数        | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false | 整数        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false | 整数        | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false | 整数        | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false | 整数        | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false | 整数        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false | 整数        | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false | 整数        | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false | 整数        | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false | 整数        | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false | 整数        | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false | 整数        | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false | 整数        | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false | 整数        | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false | 整数        | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false | 整数        | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false | 整数        | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false | 整数        | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false | 整数        | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false | 整数        | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false | 整数        | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false | 整数        | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false | 整数        | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| フィールド                           | 必須  | 型 / 選択肢      | 制約と既定値                                                  |
| ------------------------------------ | ----- | ---------------- | ------------------------------------------------------------- |
| `limits`                             | false | EnvdLimits       | —; 既定値はモデルのファクトリーで計算                         |
| `vm_startup_timeout_ms`              | false | 整数             | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false | 整数             | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false | 整数             | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false | 整数 または null | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

エージェントのコマンドに渡す既定の変数です。通常の読み取り可能な設定なので、シークレットの保存には使わないでください。コマンドごとの変数がこれらの既定値に優先されます。

選択肢：`object`.

## `LocalEnvdEnvironmentConfiguration`

作業ディレクトリが固定された一つの Session の設定です。デーモンの起動ポリシーは別に設定します。

| フィールド          | 必須  | 型 / 選択肢                         | 制約と既定値                             |
| ------------------- | ----- | ----------------------------------- | ---------------------------------------- |
| `session`           | false | EnvdSessionConfiguration            | —; 既定値はモデルのファクトリーで計算    |
| `expected_boundary` | false | EnvdBoundaryRequirement または null | default=null                             |
| `working_directory` | false | 文字列 または null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false | 文字列の配列                        | maxItems=128; default=[]                 |

## `AllowlistDestinations`

| フィールド | 必須  | 型 / 選択肢  | 制約と既定値             |
| ---------- | ----- | ------------ | ------------------------ |
| `mode`     | true  | "allowlist"  | —                        |
| `hosts`    | false | 文字列の配列 | maxItems=256; default=[] |

## `DisabledSandbox`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値 |
| ---------- | ---- | ----------- | ------------ |
| `mode`     | true | "disabled"  | —            |

## `EgressDestinations`

選択肢：`PublicDestinations or AllowlistDestinations`.

## `EgressMode`

選択肢：`"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

Session に実際に適用される境界の要件です。

| フィールド               | 必須  | 型 / 選択肢                     | 制約と既定値 |
| ------------------------ | ----- | ------------------------------- | ------------ |
| `sandbox`                | true  | SandboxPolicy                   | —            |
| `egress`                 | true  | "inherit", "deny", "controlled" | —            |
| `identity`               | false | ExecutionIdentity または null   | default=null |
| `privilege_gain_blocked` | false | 真偽値 または null              | default=null |

## `EnvdEgressConfiguration`

| フィールド     | 必須  | 型 / 選択肢               | 制約と既定値            |
| -------------- | ----- | ------------------------- | ----------------------- |
| `destinations` | true  | EgressDestinations        | —                       |
| `secrets`      | false | EnvdSecretReferenceの配列 | maxItems=64; default=[] |

## `EnvdSecretReference`

| フィールド     | 必須 | 型 / 選択肢                 | 制約と既定値                                        |
| -------------- | ---- | --------------------------- | --------------------------------------------------- |
| `env`          | true | 文字列                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true | 文字列の配列                | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

Session の固定設定です。認証情報の参照は取得時に解決します。

| フィールド          | 必須  | 型 / 選択肢                         | 制約と既定値                             |
| ------------------- | ----- | ----------------------------------- | ---------------------------------------- |
| `working_directory` | false | 文字列 または null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false | SandboxPolicy または null           | default=null                             |
| `egress_mode`       | false | EgressMode または null              | default=null                             |
| `egress`            | false | EnvdEgressConfiguration または null | default=null                             |
| `lifecycle`         | false | SessionLifecyclePolicy または null  | default=null                             |
| `commands`          | false | 真偽値 または null                  | default=null                             |
| `isolation`         | false | SessionIsolation または null        | default=null                             |

## `EnvironmentCredentialSource`

| フィールド | 必須 | 型 / 選択肢   | 制約と既定値                         |
| ---------- | ---- | ------------- | ------------------------------------ |
| `kind`     | true | "environment" | —                                    |
| `name`     | true | 文字列        | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値                  |
| ---------- | ---- | ----------- | ----------------------------- |
| `uid`      | true | 整数        | minimum=0; maximum=4294967295 |
| `gid`      | true | 整数        | minimum=0; maximum=4294967295 |

## `FilesystemSandbox`

| フィールド | 必須  | 型 / 選択肢        | 制約と既定値 |
| ---------- | ----- | ------------------ | ------------ |
| `mode`     | true  | "filesystem"       | —            |
| `grants`   | false | SandboxGrantの配列 | default=[]   |

## `GrantAccess`

選択肢：`"read_only", "read_write"`.

## `NativeIsolation`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値 |
| ---------- | ---- | ----------- | ------------ |
| `mode`     | true | "native"    | —            |

## `PublicDestinations`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値 |
| ---------- | ---- | ----------- | ------------ |
| `mode`     | true | "public"    | —            |

## `RestrictedSandbox`

| フィールド       | 必須  | 型 / 選択肢        | 制約と既定値  |
| ---------------- | ----- | ------------------ | ------------- |
| `mode`           | true  | "restricted"       | —             |
| `grants`         | false | SandboxGrantの配列 | default=[]    |
| `full_disk_read` | false | 真偽値             | default=false |

## `SandboxGrant`

| フィールド | 必須 | 型 / 選択肢               | 制約と既定値               |
| ---------- | ---- | ------------------------- | -------------------------- |
| `path`     | true | 文字列                    | format="eip-absolute-path" |
| `access`   | true | "read_only", "read_write" | —                          |

## `SandboxPolicy`

選択肢：`DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

選択肢：`NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| フィールド        | 必須  | 型 / 選択肢      | 制約と既定値                                          |
| ----------------- | ----- | ---------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true  | 整数             | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false | 整数 または null | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

選択肢：`"boxlite", "microsandbox"`.

## `VmIsolation`

| フィールド   | 必須  | 型 / 選択肢               | 制約と既定値                    |
| ------------ | ----- | ------------------------- | ------------------------------- |
| `mode`       | true  | "vm"                      | —                               |
| `backend`    | true  | "boxlite", "microsandbox" | —                               |
| `image`      | true  | 文字列                    | minLength=1; maxLength=4096     |
| `cpus`       | true  | 整数                      | minimum=1; maximum=255          |
| `memory_mib` | true  | 整数                      | minimum=128; maximum=4294967295 |
| `mounts`     | false | VmMountの配列             | default=[]                      |

## `VmMount`

| フィールド | 必須 | 型 / 選択肢               | 制約と既定値               |
| ---------- | ---- | ------------------------- | -------------------------- |
| `source`   | true | 文字列                    | format="eip-absolute-path" |
| `target`   | true | 文字列                    | format="eip-absolute-path" |
| `access`   | true | "read_only", "read_write" | —                          |

## `LocalEnvdLaunchConfiguration`

ホストが選択するデーモン起動設定です。このランタイム上のすべての Session で共通です。

| フィールド                           | 必須  | 型 / 選択肢                                  | 制約と既定値                                        |
| ------------------------------------ | ----- | -------------------------------------------- | --------------------------------------------------- |
| `execution`                          | false | EnvdExecutionConfiguration                   | —; 既定値はモデルのファクトリーで計算               |
| `sandbox`                            | false | SandboxPolicy                                | —; 既定値はモデルのファクトリーで計算               |
| `egress`                             | false | EnvdNetworkConfiguration                     | —; 既定値はモデルのファクトリーで計算               |
| `default_working_directory`          | false | 文字列 または null                           | format="path"; default=null                         |
| `directory_discovery`                | false | 真偽値                                       | default=true                                        |
| `full_control`                       | false | 真偽値                                       | default=false                                       |
| `computer_use`                       | false | 真偽値                                       | default=false                                       |
| `computer_use_permission_timeout_ms` | false | 整数                                         | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false | LocalEnvdMonitoringConfiguration または null | default=null                                        |
| `trusted_executable_roots`           | false | 文字列の配列                                 | default=[]                                          |
| `shell_profiles`                     | false | LocalEnvdShellProfileの配列                  | default=[]                                          |
| `max_file_bytes`                     | false | 整数                                         | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false | 整数                                         | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false | 整数                                         | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false | 整数                                         | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false | 整数                                         | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| フィールド   | 必須  | 型 / 選択肢      | 制約と既定値                                         |
| ------------ | ----- | ---------------- | ---------------------------------------------------- |
| `uid`        | false | 整数 または null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false | 整数 または null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false | 真偽値           | default=true                                         |

## `EnvdNetworkConfiguration`

| フィールド | 必須 | 型 / 選択肢                     | 制約と既定値 |
| ---------- | ---- | ------------------------------- | ------------ |
| `mode`     | true | "inherit", "deny", "controlled" | —            |

## `LocalEnvdMonitoringConfiguration`

外側のデーモンをサンプリングするためのオプションです。Session の実行ポリシーとは独立しています。

| フィールド            | 必須  | 型 / 選択肢        | 制約と既定値                               |
| --------------------- | ----- | ------------------ | ------------------------------------------ |
| `sample_interval_ms`  | false | 整数               | minimum=1000; maximum=60000; default=10000 |
| `filesystems`         | false | オブジェクト       | —; 既定値はモデルのファクトリーで計算      |
| `cgroup_v2_directory` | false | 文字列 または null | format="path"; default=null                |

## `LocalEnvdShellProfile`

| フィールド         | 必須  | 型 / 選択肢  | 制約と既定値                        |
| ------------------ | ----- | ------------ | ----------------------------------- |
| `profile_id`       | true  | 文字列       | minLength=1; maxLength=128          |
| `executable`       | true  | 文字列       | format="path"                       |
| `fixed_arguments`  | false | 文字列の配列 | default=[]                          |
| `allow_login`      | false | 真偽値       | default=false                       |
| `max_script_bytes` | false | 整数         | exclusiveMinimum=0; default=1048576 |

## `DockerEnvironmentConfiguration`

| フィールド                    | 必須  | 型 / 選択肢                                  | 制約と既定値                                                                     |
| ----------------------------- | ----- | -------------------------------------------- | -------------------------------------------------------------------------------- |
| `image`                       | false | 文字列                                       | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false | "native" または "envd_http" または "envd_ws" | default="native"                                                                 |
| `desktop`                     | false | 真偽値                                       | default=false                                                                    |
| `mounts`                      | false | DockerMountConfigurationの配列               | default=[]                                                                       |
| `environment`                 | false | EnvironmentVariables                         | —; 既定値はモデルのファクトリーで計算                                            |
| `init_script`                 | false | 文字列 または null                           | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false | 真偽値                                       | default=false                                                                    |
| `user`                        | false | 文字列 または null                           | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false | 文字列                                       | default="/bin/sh"                                                                |
| `python`                      | false | 文字列                                       | default="python3"                                                                |
| `cpus`                        | false | 数値 または null                             | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false | 数値 または null                             | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false | 整数 または null                             | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false | 整数                                         | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false | 整数                                         | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false | 整数                                         | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false | 整数                                         | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false | 整数                                         | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false | 整数                                         | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false | 整数                                         | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false | 整数                                         | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false | EnvdSettings                                 | —; 既定値はモデルのファクトリーで計算                                            |

## `DockerMountConfiguration`

| フィールド  | 必須  | 型 / 選択肢 | 制約と既定値  |
| ----------- | ----- | ----------- | ------------- |
| `source`    | true  | 文字列      | —             |
| `target`    | true  | 文字列      | format="path" |
| `read_only` | false | 真偽値      | default=true  |

## `DockerRecipe`

| フィールド                    | 必須  | 型 / 選択肢                                  | 制約と既定値                                                                     |
| ----------------------------- | ----- | -------------------------------------------- | -------------------------------------------------------------------------------- |
| `envd_management`             | false | "managed", "preinstalled"                    | default="preinstalled"                                                           |
| `image`                       | false | 文字列                                       | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false | "native" または "envd_http" または "envd_ws" | default="native"                                                                 |
| `desktop`                     | false | 真偽値                                       | default=false                                                                    |
| `mounts`                      | false | DockerMountConfigurationの配列               | default=[]                                                                       |
| `environment`                 | false | EnvironmentVariables                         | —; 既定値はモデルのファクトリーで計算                                            |
| `init_script`                 | false | 文字列 または null                           | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false | 真偽値                                       | default=false                                                                    |
| `user`                        | false | 文字列 または null                           | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false | 文字列                                       | default="/bin/sh"                                                                |
| `python`                      | false | 文字列                                       | default="python3"                                                                |
| `cpus`                        | false | 数値 または null                             | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false | 数値 または null                             | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false | 整数 または null                             | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false | 整数                                         | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false | 整数                                         | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false | 整数                                         | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false | 整数                                         | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false | 整数                                         | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false | 整数                                         | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false | 整数                                         | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false | 整数                                         | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false | EnvdSettings                                 | —; 既定値はモデルのファクトリーで計算                                            |
| `desktop_assistance`          | false | 真偽値                                       | default=false                                                                    |
| `desktop_viewer_url`          | false | 文字列 または null                           | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false | "never", "if_missing"                        | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| フィールド                  | 必須  | 型 / 選択肢                      | 制約と既定値                                              |
| --------------------------- | ----- | -------------------------------- | --------------------------------------------------------- |
| `template`                  | false | 文字列                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false | 真偽値                           | default=false                                             |
| `environment`               | false | EnvironmentVariables             | —; 既定値はモデルのファクトリーで計算                     |
| `volume_mounts`             | false | オブジェクト                     | —; 既定値はモデルのファクトリーで計算                     |
| `root`                      | false | 文字列                           | default="/home/user"                                      |
| `user`                      | false | 文字列                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false | 文字列                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false | 数値                             | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false | 真偽値                           | default=true                                              |
| `max_file_bytes`            | false | 整数                             | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false | 整数                             | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false | 整数                             | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false | 整数                             | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false | 整数                             | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false | EnvdSettings                     | —; 既定値はモデルのファクトリーで計算                     |

## `E2BRecipe`

| フィールド                  | 必須  | 型 / 選択肢                      | 制約と既定値                                              |
| --------------------------- | ----- | -------------------------------- | --------------------------------------------------------- |
| `envd_management`           | false | "managed", "preinstalled"        | default="preinstalled"                                    |
| `template`                  | false | 文字列                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false | 真偽値                           | default=false                                             |
| `environment`               | false | EnvironmentVariables             | —; 既定値はモデルのファクトリーで計算                     |
| `volume_mounts`             | false | オブジェクト                     | —; 既定値はモデルのファクトリーで計算                     |
| `root`                      | false | 文字列                           | default="/home/user"                                      |
| `user`                      | false | 文字列                           | `pattern="^[a-z_][a-z0-9_-]{0,63}$"`; default="user"      |
| `python`                    | false | 文字列                           | default="/usr/bin/python3"                                |
| `request_timeout_seconds`   | false | 数値                             | maximum=300; exclusiveMinimum=0; default=30               |
| `allow_internet_access`     | false | 真偽値                           | default=true                                              |
| `max_file_bytes`            | false | 整数                             | maximum=1073741824; exclusiveMinimum=0; default=104857600 |
| `max_observation_bytes`     | false | 整数                             | maximum=16777216; exclusiveMinimum=0; default=1048576     |
| `max_active_observations`   | false | 整数                             | maximum=1024; exclusiveMinimum=0; default=128             |
| `max_retained_output_bytes` | false | 整数                             | maximum=1073741824; exclusiveMinimum=0; default=134217728 |
| `max_query_entries`         | false | 整数                             | maximum=100000; exclusiveMinimum=0; default=10000         |
| `envd`                      | false | EnvdSettings                     | —; 既定値はモデルのファクトリーで計算                     |
| `desktop_assistance`        | false | 真偽値                           | default=false                                             |
| `timeout_seconds`           | false | 整数                             | minimum=30; maximum=86400; default=3600                   |

## `DaytonaRecipe`

| フィールド                | 必須  | 型 / 選択肢               | 制約と既定値                                                                                |
| ------------------------- | ----- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `snapshot`                | false | 文字列                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false | 真偽値                    | default=false                                                                               |
| `execution`               | false | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false | EnvironmentVariables      | —; 既定値はモデルのファクトリーで計算                                                       |
| `volumes`                 | false | DaytonaVolumeMountの配列  | —; 既定値はモデルのファクトリーで計算                                                       |
| `request_timeout_seconds` | false | 数値                      | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false | EnvdSettings              | —; 既定値はモデルのファクトリーで計算                                                       |
| `base_image`              | false | 文字列 または null        | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false | 真偽値                    | default=false                                                                               |

## `DaytonaVolumeMount`

| フィールド   | 必須  | 型 / 選択肢        | 制約と既定値              |
| ------------ | ----- | ------------------ | ------------------------- |
| `volume_id`  | true  | 文字列             | minLength=1               |
| `mount_path` | true  | 文字列             | minLength=1               |
| `subpath`    | false | 文字列 または null | minLength=1; default=null |

## `ModalRecipe`

| フィールド                | 必須  | 型 / 選択肢               | 制約と既定値                                                                                |
| ------------------------- | ----- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `image`                   | false | 文字列                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false | 真偽値                    | default=false                                                                               |
| `execution`               | false | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false | EnvironmentVariables      | —; 既定値はモデルのファクトリーで計算                                                       |
| `volumes`                 | false | ModalVolumeMountの配列    | —; 既定値はモデルのファクトリーで計算                                                       |
| `request_timeout_seconds` | false | 数値                      | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false | 整数                      | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false | 数値                      | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false | 整数                      | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false | EnvdSettings              | —; 既定値はモデルのファクトリーで計算                                                       |
| `startup_command`         | false | 文字列の配列 または null  | minItems=1; default=null                                                                    |
| `base_image`              | false | 文字列 または null        | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false | 真偽値                    | default=false                                                                               |

## `ModalVolumeMount`

| フィールド    | 必須  | 型 / 選択肢        | 制約と既定値                                             |
| ------------- | ----- | ------------------ | -------------------------------------------------------- |
| `volume_name` | true  | 文字列             | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true  | 文字列             | minLength=1                                              |
| `sub_path`    | false | 文字列 または null | default=null                                             |
| `read_only`   | false | 真偽値             | default=false                                            |

## `VercelRecipe`

| フィールド                | 必須  | 型 / 選択肢                      | 制約と既定値                                                                        |
| ------------------------- | ----- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `envd_management`         | false | "managed", "preinstalled"        | default="preinstalled"                                                              |
| `environment`             | false | EnvironmentVariables             | —; 既定値はモデルのファクトリーで計算                                               |
| `envd`                    | false | EnvdSettings                     | —; 既定値はモデルのファクトリーで計算                                               |
| `root`                    | false | 文字列                           | default="/vercel/sandbox"                                                           |
| `python`                  | false | 文字列                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false | 文字列                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false | 数値                             | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false | 整数                             | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false | 整数                             | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false | 整数                             | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false | 文字列 または null               | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false | 真偽値                           | default=false                                                                       |
| `runtime`                 | false | 文字列                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false | 整数                             | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false | 整数                             | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false | 文字列の配列 または null         | minItems=1; default=null                                                            |
| `desktop_assistance`      | false | 真偽値                           | default=false                                                                       |

## `SpritesRecipe`

| フィールド                | 必須  | 型 / 選択肢                      | 制約と既定値                                           |
| ------------------------- | ----- | -------------------------------- | ------------------------------------------------------ |
| `envd_management`         | false | "managed", "preinstalled"        | default="preinstalled"                                 |
| `environment`             | false | EnvironmentVariables             | —; 既定値はモデルのファクトリーで計算                  |
| `envd`                    | false | EnvdSettings                     | —; 既定値はモデルのファクトリーで計算                  |
| `root`                    | false | 文字列                           | default="/home/sprite"                                 |
| `python`                  | false | 文字列                           | default="python3"                                      |
| `shell`                   | false | 文字列                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | 数値                             | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | 整数                             | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | 整数                             | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | 整数                             | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false | 文字列 または null               | maxLength=64; default=null                             |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false | 真偽値                           | default=false                                          |
| `desktop_assistance`      | false | 真偽値                           | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| フィールド                | 必須  | 型 / 選択肢              | 制約と既定値                                 |
| ------------------------- | ----- | ------------------------ | -------------------------------------------- |
| `snapshot`                | true  | 文字列                   | minLength=1; maxLength=256                   |
| `desktop`                 | false | 真偽値                   | default=false                                |
| `execution`               | false | "envd_http", "envd_ws"   | default="envd_http"                          |
| `environment`             | false | EnvironmentVariables     | —; 既定値はモデルのファクトリーで計算        |
| `volumes`                 | false | DaytonaVolumeMountの配列 | —; 既定値はモデルのファクトリーで計算        |
| `request_timeout_seconds` | false | 数値                     | maximum=600; exclusiveMinimum=0; default=120 |
| `envd`                    | false | EnvdSettings             | —; 既定値はモデルのファクトリーで計算        |

## `ModalEnvironmentConfiguration`

| フィールド                | 必須  | 型 / 選択肢            | 制約と既定値                                 |
| ------------------------- | ----- | ---------------------- | -------------------------------------------- |
| `image`                   | true  | 文字列                 | minLength=1; maxLength=256                   |
| `desktop`                 | false | 真偽値                 | default=false                                |
| `execution`               | false | "envd_http", "envd_ws" | default="envd_http"                          |
| `environment`             | false | EnvironmentVariables   | —; 既定値はモデルのファクトリーで計算        |
| `volumes`                 | false | ModalVolumeMountの配列 | —; 既定値はモデルのファクトリーで計算        |
| `request_timeout_seconds` | false | 数値                   | maximum=600; exclusiveMinimum=0; default=120 |
| `timeout_seconds`         | false | 整数                   | minimum=300; maximum=86400; default=86400    |
| `cpu`                     | false | 数値                   | maximum=64; exclusiveMinimum=0; default=1    |
| `memory`                  | false | 整数                   | minimum=128; maximum=262144; default=1024    |
| `envd`                    | false | EnvdSettings           | —; 既定値はモデルのファクトリーで計算        |

## `VercelEnvironmentConfiguration`

| フィールド                | 必須  | 型 / 選択肢                      | 制約と既定値                                                                        |
| ------------------------- | ----- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `environment`             | false | EnvironmentVariables             | —; 既定値はモデルのファクトリーで計算                                               |
| `envd`                    | false | EnvdSettings                     | —; 既定値はモデルのファクトリーで計算                                               |
| `root`                    | false | 文字列                           | default="/vercel/sandbox"                                                           |
| `python`                  | false | 文字列                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false | 文字列                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false | 数値                             | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false | 整数                             | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false | 整数                             | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false | 整数                             | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false | 文字列 または null               | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false | 真偽値                           | default=false                                                                       |
| `runtime`                 | false | 文字列                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false | 整数                             | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false | 整数                             | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| フィールド                | 必須  | 型 / 選択肢                      | 制約と既定値                                           |
| ------------------------- | ----- | -------------------------------- | ------------------------------------------------------ |
| `environment`             | false | EnvironmentVariables             | —; 既定値はモデルのファクトリーで計算                  |
| `envd`                    | false | EnvdSettings                     | —; 既定値はモデルのファクトリーで計算                  |
| `root`                    | false | 文字列                           | default="/home/sprite"                                 |
| `python`                  | false | 文字列                           | default="python3"                                      |
| `shell`                   | false | 文字列                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | 数値                             | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | 整数                             | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | 整数                             | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | 整数                             | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false | 文字列 または null               | maxLength=64; default=null                             |
| `execution`               | false | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false | 真偽値                           | default=false                                          |

## `BoxdEnvironmentConfiguration`

| フィールド                       | 必須  | 型 / 選択肢                              | 制約と既定値                                           |
| -------------------------------- | ----- | ---------------------------------------- | ------------------------------------------------------ |
| `environment`                    | false | EnvironmentVariables                     | —; 既定値はモデルのファクトリーで計算                  |
| `envd`                           | false | EnvdSettings                             | —; 既定値はモデルのファクトリーで計算                  |
| `root`                           | false | 文字列                                   | default="/home/boxd"                                   |
| `python`                         | false | 文字列                                   | default="python3"                                      |
| `shell`                          | false | 文字列                                   | default="/bin/bash"                                    |
| `request_timeout_seconds`        | false | 数値                                     | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`                 | false | 整数                                     | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`              | false | 整数                                     | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`               | false | 整数                                     | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                           | false | "1x4", "2x8", "4x16", "8x32" または null | default=null                                           |
| `from_snapshot`                  | false | 文字列 または null                       | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false | BoxdVolumeMountの配列                    | —; 既定値はモデルのファクトリーで計算                  |
| `auto_suspend_timeout_seconds`   | false | 整数                                     | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false | 整数                                     | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| フィールド   | 必須  | 型 / 選択肢 | 制約と既定値  |
| ------------ | ----- | ----------- | ------------- |
| `disk_id`    | true  | 文字列      | minLength=1   |
| `mount_path` | true  | 文字列      | minLength=1   |
| `read_only`  | false | 真偽値      | default=false |

## `Kosa8EnvironmentConfiguration`

| フィールド                | 必須  | 型 / 選択肢                   | 制約と既定値                                           |
| ------------------------- | ----- | ----------------------------- | ------------------------------------------------------ |
| `environment`             | false | EnvironmentVariables          | —; 既定値はモデルのファクトリーで計算                  |
| `envd`                    | false | EnvdSettings                  | —; 既定値はモデルのファクトリーで計算                  |
| `root`                    | false | 文字列                        | default="/workspace"                                   |
| `python`                  | false | 文字列                        | default="python3"                                      |
| `shell`                   | false | 文字列                        | default="/bin/bash"                                    |
| `request_timeout_seconds` | false | 数値                          | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false | 整数                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false | 整数                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false | 整数                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                    | false | "2x4", "4x8", "8x16", "16x32" | default="2x4"                                          |
| `region`                  | false | "us", "us-ash1" または null   | default=null                                           |
| `image`                   | false | 文字列 または null            | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false | 整数 または null              | minimum=8; maximum=200; default=null                   |
| `docker`                  | false | 真偽値                        | default=false                                          |
| `ttl_seconds`             | false | 整数 または null              | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| フィールド          | 必須  | 型 / 選択肢                         | 制約と既定値                             |
| ------------------- | ----- | ----------------------------------- | ---------------------------------------- |
| `session`           | false | EnvdSessionConfiguration            | —; 既定値はモデルのファクトリーで計算    |
| `expected_boundary` | false | EnvdBoundaryRequirement または null | default=null                             |
| `working_directory` | false | 文字列 または null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false | 文字列の配列                        | maxItems=128; default=[]                 |

## `HostLocalProviderConfiguration`

| フィールド | 必須  | 型 / 選択肢 | 制約と既定値                                                   |
| ---------- | ----- | ----------- | -------------------------------------------------------------- |
| `host_id`  | false | 文字列      | minLength=1; maxLength=256; 既定値はモデルのファクトリーで計算 |

## `DockerConnectionConfiguration`

| フィールド    | 必須  | 型 / 選択肢                         | 制約と既定値                                    |
| ------------- | ----- | ----------------------------------- | ----------------------------------------------- |
| `envd_http`   | false | DockerHttpConfiguration または null | default=null                                    |
| `docker_host` | false | 文字列                              | minLength=1; 既定値はモデルのファクトリーで計算 |

## `DockerHttpConfiguration`

| フィールド                     | 必須  | 型 / 選択肢        | 制約と既定値                                            |
| ------------------------------ | ----- | ------------------ | ------------------------------------------------------- |
| `host`                         | true  | 文字列             | minLength=1; maxLength=253                              |
| `bind_host`                    | false | 文字列 または null | default=null                                            |
| `allow_plaintext_private_link` | false | 真偽値             | default=false                                           |
| `credential_file`              | false | 文字列             | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| フィールド | 必須  | 型 / 選択肢        | 制約と既定値                                                               |
| ---------- | ----- | ------------------ | -------------------------------------------------------------------------- |
| `domain`   | false | 文字列             | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url`  | false | 文字列 または null | default=null                                                               |

## `E2BCredential`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値                   |
| ---------- | ---- | ----------- | ------------------------------ |
| `api_key`  | true | 文字列      | minLength=1; format="password" |

## `DaytonaConnectionConfiguration`

| フィールド        | 必須  | 型 / 選択肢        | 制約と既定値                             |
| ----------------- | ----- | ------------------ | ---------------------------------------- |
| `organization_id` | false | 文字列 または null | minLength=1; maxLength=128; default=null |
| `target`          | false | 文字列             | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| フィールド         | 必須  | 型 / 選択肢        | 制約と既定値                                         |
| ------------------ | ----- | ------------------ | ---------------------------------------------------- |
| `workspace`        | false | 文字列 または null | minLength=1; maxLength=128; default=null             |
| `app_name`         | false | 文字列             | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false | 文字列             | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| フィールド     | 必須 | 型 / 選択肢 | 制約と既定値                   |
| -------------- | ---- | ----------- | ------------------------------ |
| `token_id`     | true | 文字列      | minLength=1; format="password" |
| `token_secret` | true | 文字列      | minLength=1; format="password" |

## `VercelConnectionConfiguration`

| フィールド   | 必須 | 型 / 選択肢 | 制約と既定値               |
| ------------ | ---- | ----------- | -------------------------- |
| `team_id`    | true | 文字列      | minLength=1; maxLength=128 |
| `project_id` | true | 文字列      | minLength=1; maxLength=128 |

## `SpritesConnectionConfiguration`

| フィールド     | 必須 | 型 / 選択肢 | 制約と既定値               |
| -------------- | ---- | ----------- | -------------------------- |
| `organization` | true | 文字列      | minLength=1; maxLength=128 |

## `BoxdConnectionConfiguration`

| フィールド     | 必須  | 型 / 選択肢        | 制約と既定値                             |
| -------------- | ----- | ------------------ | ---------------------------------------- |
| `region`       | true  | "fra", "nyc"       | —                                        |
| `organization` | false | 文字列 または null | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値 |
| ---------- | ---- | ----------- | ------------ |

## `TokenCredential`

| フィールド | 必須 | 型 / 選択肢 | 制約と既定値                   |
| ---------- | ---- | ----------- | ------------------------------ |
| `api_key`  | true | 文字列      | minLength=1; format="password" |

## `HttpEnvdConnectionConfiguration`

| フィールド                     | 必須  | 型 / 選択肢 | 制約と既定値                                 |
| ------------------------------ | ----- | ----------- | -------------------------------------------- |
| `initialization_timeout`       | false | 数値        | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false | 数値        | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false | 整数        | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true  | 文字列      | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false | 真偽値      | default=false                                |

## `HttpEnvdCredential`

| フィールド | 必須  | 型 / 選択肢  | 制約と既定値                                   |
| ---------- | ----- | ------------ | ---------------------------------------------- |
| `headers`  | false | オブジェクト | —; 既定値はモデルのファクトリーで計算          |
| `token`    | true  | 文字列       | minLength=1; maxLength=4096; format="password" |

## `WebSocketEnvdConnectionConfiguration`

| フィールド           | 必須  | 型 / 選択肢 | 制約と既定値                                |
| -------------------- | ----- | ----------- | ------------------------------------------- |
| `connection_timeout` | false | 数値        | maximum=300; exclusiveMinimum=0; default=10 |
