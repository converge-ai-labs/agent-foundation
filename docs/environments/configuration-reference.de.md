---
title: Provider-Konfigurationsreferenz
description: Generierte Harness-Ausführungseingaben, Service-Verwaltungsrezepte, Kontoeinstellungen und Zugangsdaten.
---

Wähle das Modell für den Bereich, den du konfigurierst. Harness-Ausführungseingaben beschreiben ein bereits ausgewähltes Ziel. Service-Verwaltungsrezepte ergänzen Zielerstellung und Desktop-Vorbereitung. Kontoeinstellungen und Zugangsdaten bleiben von beiden getrennt. Unter [Provider konfigurieren](configuration.md) steht, wie du die Eingaben zusammenstellst.

In der Spalte **Pflichtfeld** bedeutet `true`, dass du den Wert angeben musst. **Default from model factory** heißt, dass das Modell den Wert beim Erstellen berechnet. Die Tabellen zeigen die einzelnen Feldschemata. Feldübergreifende Prüfungen, automatische Desktop-Standardwerte und gültige Kombinationen stehen in der Einrichtungsanleitung. Das eigenständige Daemon-JSON ist unter [Envd-Konfiguration](../a13n-envd/configuration.md) beschrieben.

Diese Tabellen entstehen aus den ausgewählten integrierten Modellen in `scripts/docs/references.py`. Wenn du daran mitarbeitest, generiere sie mit `uv run --locked python scripts/docs/references.py` neu und gleiche die lokalisierte Fassung ab. Halte jedes Ausführungsmodell von seinem Service-Rezept getrennt.

## Cloud-Provider

Wähle für einen Harness-Connector mit festem Ziel die Spalte für die Ausführung und für eine Service-Vorlage die Spalte für die Verwaltung. Ein automatisches Image oder ein automatischer Snapshot eines Service-Rezepts wird vor der Ausführung aufgelöst. Die Vorbereitung und gültige Desktop-Kombinationen stehen unter [Cloud-Einrichtung und Limits](cloud-providers.md).

| Provider       | Harness-Ausführung                                                  | Service-Verwaltung                                              | Konto                                                             | Zugangsdaten                        |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Engine-Authentifizierung            |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd und kosa8 verwenden dasselbe Konfigurationsmodell für Ausführung und Verwaltung und haben kein separates Service-Desktop-Rezept.

## `DirectLocalEnvironmentConfiguration`

| Feld                       | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert        |
| -------------------------- | ----------- | -------------------------------- | --------------------------------------- |
| `root`                     | true        | DirectLocalRootConfiguration     | —                                       |
| `shell_profiles`           | false       | array of DirectLocalShellProfile | default=[]                              |
| `allowed_executables`      | false       | array of string or null          | uniqueItems=true; default=[]            |
| `environment`              | false       | EnvironmentVariables             | —; default from model factory           |
| `envd`                     | false       | EnvdSettings                     | —; default from model factory           |
| `inherit_environment`      | false       | boolean                          | default=false                           |
| `allowed_environment_keys` | false       | array of string or null          | uniqueItems=true; default=[]            |
| `allowed_ports`            | false       | array of integer                 | uniqueItems=true; default=[]            |
| `max_value_bytes`          | false       | integer                          | exclusiveMinimum=0; default=67108864    |
| `max_concurrent_processes` | false       | integer                          | exclusiveMinimum=0; default=128         |
| `max_wall_time_seconds`    | false       | number                           | default=86400                           |
| `terminate_grace_seconds`  | false       | number                           | default=5.0                             |
| `max_buffer_bytes`         | false       | integer                          | exclusiveMinimum=0; default=1048576     |
| `max_spool_bytes`          | false       | integer                          | exclusiveMinimum=0; default=68719476736 |

## `DirectLocalRootConfiguration`

| Feld   | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ------ | ----------- | ----------- | -------------------------------- |
| `path` | true        | string      | format="path"                    |

## `DirectLocalShellProfile`

| Feld              | Pflichtfeld | Typ/Auswahl           | Einschränkungen und Standardwert |
| ----------------- | ----------- | --------------------- | -------------------------------- |
| `profile_id`      | true        | string                | minLength=1; maxLength=128       |
| `executable`      | true        | string                | format="path"                    |
| `fixed_arguments` | false       | array of string       | default=[]                       |
| `dialect`         | false       | "posix", "powershell" | default="posix"                  |
| `allow_login`     | false       | boolean               | default=false                    |

## `EnvdLimits`

Zeit- und Kapazitätslimits des Daemons mit denselben Standardwerten und Einschränkungen wie config.rs.

| Feld                               | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert                             |
| ---------------------------------- | ----------- | ----------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false       | integer     | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false       | integer     | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false       | integer     | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false       | integer     | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false       | integer     | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false       | integer     | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false       | integer     | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false       | integer     | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false       | integer     | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false       | integer     | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false       | integer     | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false       | integer     | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false       | integer     | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false       | integer     | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false       | integer     | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false       | integer     | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false       | integer     | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false       | integer     | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false       | integer     | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false       | integer     | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false       | integer     | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false       | integer     | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false       | integer     | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false       | integer     | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false       | integer     | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false       | integer     | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false       | integer     | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false       | integer     | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false       | integer     | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false       | integer     | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false       | integer     | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false       | integer     | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| Feld                                 | Pflichtfeld | Typ/Auswahl     | Einschränkungen und Standardwert                              |
| ------------------------------------ | ----------- | --------------- | ------------------------------------------------------------- |
| `limits`                             | false       | EnvdLimits      | —; default from model factory                                 |
| `vm_startup_timeout_ms`              | false       | integer         | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false       | integer         | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false       | integer         | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false       | integer or null | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

Standardvariablen für Agent-Befehle. Die Konfiguration ist lesbar; speichere Geheimnisse getrennt. Befehlsvariablen überschreiben diese Standardwerte.

Auswahl: `object`.

## `LocalEnvdEnvironmentConfiguration`

Die Auswahl für eine Session mit festem Arbeitsverzeichnis. Die Daemon-Startrichtlinie wird separat konfiguriert.

| Feld                | Pflichtfeld | Typ/Auswahl                     | Einschränkungen und Standardwert         |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `session`           | false       | EnvdSessionConfiguration        | —; default from model factory            |
| `expected_boundary` | false       | EnvdBoundaryRequirement or null | default=null                             |
| `working_directory` | false       | string or null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false       | array of string                 | maxItems=128; default=[]                 |

## `AllowlistDestinations`

| Feld    | Pflichtfeld | Typ/Auswahl     | Einschränkungen und Standardwert |
| ------- | ----------- | --------------- | -------------------------------- |
| `mode`  | true        | "allowlist"     | —                                |
| `hosts` | false       | array of string | maxItems=256; default=[]         |

## `DisabledSandbox`

| Feld   | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ------ | ----------- | ----------- | -------------------------------- |
| `mode` | true        | "disabled"  | —                                |

## `EgressDestinations`

Auswahl: `PublicDestinations or AllowlistDestinations`.

## `EgressMode`

Auswahl: `"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

Die erwartete effektive Session-Grenze.

| Feld                     | Pflichtfeld | Typ/Auswahl                     | Einschränkungen und Standardwert |
| ------------------------ | ----------- | ------------------------------- | -------------------------------- |
| `sandbox`                | true        | SandboxPolicy                   | —                                |
| `egress`                 | true        | "inherit", "deny", "controlled" | —                                |
| `identity`               | false       | ExecutionIdentity or null       | default=null                     |
| `privilege_gain_blocked` | false       | boolean or null                 | default=null                     |

## `EnvdEgressConfiguration`

| Feld           | Pflichtfeld | Typ/Auswahl                  | Einschränkungen und Standardwert |
| -------------- | ----------- | ---------------------------- | -------------------------------- |
| `destinations` | true        | EgressDestinations           | —                                |
| `secrets`      | false       | array of EnvdSecretReference | maxItems=64; default=[]          |

## `EnvdSecretReference`

| Feld           | Pflichtfeld | Typ/Auswahl                 | Einschränkungen und Standardwert                    |
| -------------- | ----------- | --------------------------- | --------------------------------------------------- |
| `env`          | true        | string                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true        | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true        | array of string             | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

Unveränderliche Session-Auswahl; Referenzen auf Zugangsdaten werden beim Anfordern aufgelöst.

| Feld                | Pflichtfeld | Typ/Auswahl                     | Einschränkungen und Standardwert         |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `working_directory` | false       | string or null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false       | SandboxPolicy or null           | default=null                             |
| `egress_mode`       | false       | EgressMode or null              | default=null                             |
| `egress`            | false       | EnvdEgressConfiguration or null | default=null                             |
| `lifecycle`         | false       | SessionLifecyclePolicy or null  | default=null                             |
| `commands`          | false       | boolean or null                 | default=null                             |
| `isolation`         | false       | SessionIsolation or null        | default=null                             |

## `EnvironmentCredentialSource`

| Feld   | Pflichtfeld | Typ/Auswahl   | Einschränkungen und Standardwert     |
| ------ | ----------- | ------------- | ------------------------------------ |
| `kind` | true        | "environment" | —                                    |
| `name` | true        | string        | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| Feld  | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ----- | ----------- | ----------- | -------------------------------- |
| `uid` | true        | integer     | minimum=0; maximum=4294967295    |
| `gid` | true        | integer     | minimum=0; maximum=4294967295    |

## `FilesystemSandbox`

| Feld     | Pflichtfeld | Typ/Auswahl           | Einschränkungen und Standardwert |
| -------- | ----------- | --------------------- | -------------------------------- |
| `mode`   | true        | "filesystem"          | —                                |
| `grants` | false       | array of SandboxGrant | default=[]                       |

## `GrantAccess`

Auswahl: `"read_only", "read_write"`.

## `NativeIsolation`

| Feld   | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ------ | ----------- | ----------- | -------------------------------- |
| `mode` | true        | "native"    | —                                |

## `PublicDestinations`

| Feld   | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ------ | ----------- | ----------- | -------------------------------- |
| `mode` | true        | "public"    | —                                |

## `RestrictedSandbox`

| Feld             | Pflichtfeld | Typ/Auswahl           | Einschränkungen und Standardwert |
| ---------------- | ----------- | --------------------- | -------------------------------- |
| `mode`           | true        | "restricted"          | —                                |
| `grants`         | false       | array of SandboxGrant | default=[]                       |
| `full_disk_read` | false       | boolean               | default=false                    |

## `SandboxGrant`

| Feld     | Pflichtfeld | Typ/Auswahl               | Einschränkungen und Standardwert |
| -------- | ----------- | ------------------------- | -------------------------------- |
| `path`   | true        | string                    | format="eip-absolute-path"       |
| `access` | true        | "read_only", "read_write" | —                                |

## `SandboxPolicy`

Auswahl: `DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

Auswahl: `NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| Feld              | Pflichtfeld | Typ/Auswahl     | Einschränkungen und Standardwert                      |
| ----------------- | ----------- | --------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true        | integer         | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false       | integer or null | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

Auswahl: `"boxlite", "microsandbox"`.

## `VmIsolation`

| Feld         | Pflichtfeld | Typ/Auswahl               | Einschränkungen und Standardwert |
| ------------ | ----------- | ------------------------- | -------------------------------- |
| `mode`       | true        | "vm"                      | —                                |
| `backend`    | true        | "boxlite", "microsandbox" | —                                |
| `image`      | true        | string                    | minLength=1; maxLength=4096      |
| `cpus`       | true        | integer                   | minimum=1; maximum=255           |
| `memory_mib` | true        | integer                   | minimum=128; maximum=4294967295  |
| `mounts`     | false       | array of VmMount          | default=[]                       |

## `VmMount`

| Feld     | Pflichtfeld | Typ/Auswahl               | Einschränkungen und Standardwert |
| -------- | ----------- | ------------------------- | -------------------------------- |
| `source` | true        | string                    | format="eip-absolute-path"       |
| `target` | true        | string                    | format="eip-absolute-path"       |
| `access` | true        | "read_only", "read_write" | —                                |

## `LocalEnvdLaunchConfiguration`

Vom Host gewählte Daemon-Startkonfiguration, die alle Sessions dieser Laufzeit gemeinsam nutzen.

| Feld                                 | Pflichtfeld | Typ/Auswahl                              | Einschränkungen und Standardwert                    |
| ------------------------------------ | ----------- | ---------------------------------------- | --------------------------------------------------- |
| `execution`                          | false       | EnvdExecutionConfiguration               | —; default from model factory                       |
| `sandbox`                            | false       | SandboxPolicy                            | —; default from model factory                       |
| `egress`                             | false       | EnvdNetworkConfiguration                 | —; default from model factory                       |
| `default_working_directory`          | false       | string or null                           | format="path"; default=null                         |
| `directory_discovery`                | false       | boolean                                  | default=true                                        |
| `full_control`                       | false       | boolean                                  | default=false                                       |
| `computer_use`                       | false       | boolean                                  | default=false                                       |
| `computer_use_permission_timeout_ms` | false       | integer                                  | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false       | LocalEnvdMonitoringConfiguration or null | default=null                                        |
| `trusted_executable_roots`           | false       | array of string                          | default=[]                                          |
| `shell_profiles`                     | false       | array of LocalEnvdShellProfile           | default=[]                                          |
| `max_file_bytes`                     | false       | integer                                  | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false       | integer                                  | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false       | integer                                  | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false       | integer                                  | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false       | integer                                  | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| Feld         | Pflichtfeld | Typ/Auswahl     | Einschränkungen und Standardwert                     |
| ------------ | ----------- | --------------- | ---------------------------------------------------- |
| `uid`        | false       | integer or null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false       | integer or null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false       | boolean         | default=true                                         |

## `EnvdNetworkConfiguration`

| Feld   | Pflichtfeld | Typ/Auswahl                     | Einschränkungen und Standardwert |
| ------ | ----------- | ------------------------------- | -------------------------------- |
| `mode` | true        | "inherit", "deny", "controlled" | —                                |

## `LocalEnvdMonitoringConfiguration`

Optionale Messwerterfassung des äußeren Daemons, unabhängig von der Ausführungsrichtlinie der Session.

| Feld                  | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert           |
| --------------------- | ----------- | -------------- | ------------------------------------------ |
| `sample_interval_ms`  | false       | integer        | minimum=1000; maximum=60000; default=10000 |
| `filesystems`         | false       | object         | —; default from model factory              |
| `cgroup_v2_directory` | false       | string or null | format="path"; default=null                |

## `LocalEnvdShellProfile`

| Feld               | Pflichtfeld | Typ/Auswahl     | Einschränkungen und Standardwert    |
| ------------------ | ----------- | --------------- | ----------------------------------- |
| `profile_id`       | true        | string          | minLength=1; maxLength=128          |
| `executable`       | true        | string          | format="path"                       |
| `fixed_arguments`  | false       | array of string | default=[]                          |
| `allow_login`      | false       | boolean         | default=false                       |
| `max_script_bytes` | false       | integer         | exclusiveMinimum=0; default=1048576 |

## `DockerEnvironmentConfiguration`

| Feld                          | Pflichtfeld | Typ/Auswahl                          | Einschränkungen und Standardwert                                                 |
| ----------------------------- | ----------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `image`                       | false       | string                               | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" or "envd_http" or "envd_ws" | default="native"                                                                 |
| `desktop`                     | false       | boolean                              | default=false                                                                    |
| `mounts`                      | false       | array of DockerMountConfiguration    | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                 | —; default from model factory                                                    |
| `init_script`                 | false       | string or null                       | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false       | boolean                              | default=false                                                                    |
| `user`                        | false       | string or null                       | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false       | string                               | default="/bin/sh"                                                                |
| `python`                      | false       | string                               | default="python3"                                                                |
| `cpus`                        | false       | number or null                       | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false       | number or null                       | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false       | integer or null                      | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false       | integer                              | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false       | integer                              | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false       | integer                              | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false       | integer                              | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false       | integer                              | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false       | integer                              | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false       | EnvdSettings                         | —; default from model factory                                                    |

## `DockerMountConfiguration`

| Feld        | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ----------- | ----------- | ----------- | -------------------------------- |
| `source`    | true        | string      | —                                |
| `target`    | true        | string      | format="path"                    |
| `read_only` | false       | boolean     | default=true                     |

## `DockerRecipe`

| Feld                          | Pflichtfeld | Typ/Auswahl                          | Einschränkungen und Standardwert                                                 |
| ----------------------------- | ----------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `envd_management`             | false       | "managed", "preinstalled"            | default="preinstalled"                                                           |
| `image`                       | false       | string                               | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" or "envd_http" or "envd_ws" | default="native"                                                                 |
| `desktop`                     | false       | boolean                              | default=false                                                                    |
| `mounts`                      | false       | array of DockerMountConfiguration    | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                 | —; default from model factory                                                    |
| `init_script`                 | false       | string or null                       | maxLength=1048576; format="multiline"; default=null                              |
| `disable_network`             | false       | boolean                              | default=false                                                                    |
| `user`                        | false       | string or null                       | minLength=1; maxLength=128; default=null                                         |
| `shell`                       | false       | string                               | default="/bin/sh"                                                                |
| `python`                      | false       | string                               | default="python3"                                                                |
| `cpus`                        | false       | number or null                       | minimum=0.001; default=null                                                      |
| `memory_gb`                   | false       | number or null                       | minimum=0.006291456; default=null                                                |
| `pids_limit`                  | false       | integer or null                      | exclusiveMinimum=0; default=null                                                 |
| `stop_grace_seconds`          | false       | integer                              | minimum=0; maximum=300; default=10                                               |
| `request_timeout_seconds`     | false       | integer                              | maximum=3600; exclusiveMinimum=0; default=60                                     |
| `max_file_bytes`              | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_query_entries`           | false       | integer                              | exclusiveMinimum=0; default=100000                                               |
| `max_output_preview_bytes`    | false       | integer                              | exclusiveMinimum=0; default=65536                                                |
| `max_output_bytes_per_stream` | false       | integer                              | exclusiveMinimum=0; default=16777216                                             |
| `max_spool_bytes`             | false       | integer                              | exclusiveMinimum=0; default=67108864                                             |
| `max_concurrent_processes`    | false       | integer                              | exclusiveMinimum=0; default=128                                                  |
| `envd`                        | false       | EnvdSettings                         | —; default from model factory                                                    |
| `desktop_assistance`          | false       | boolean                              | default=false                                                                    |
| `desktop_viewer_url`          | false       | string or null                       | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false       | "never", "if_missing"                | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| Feld                        | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert                          |
| --------------------------- | ----------- | -------------------------------- | --------------------------------------------------------- |
| `template`                  | false       | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false       | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false       | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false       | boolean                          | default=false                                             |
| `environment`               | false       | EnvironmentVariables             | —; default from model factory                             |
| `volume_mounts`             | false       | object                           | —; default from model factory                             |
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
| `envd`                      | false       | EnvdSettings                     | —; default from model factory                             |

## `E2BRecipe`

| Feld                        | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert                          |
| --------------------------- | ----------- | -------------------------------- | --------------------------------------------------------- |
| `envd_management`           | false       | "managed", "preinstalled"        | default="preinstalled"                                    |
| `template`                  | false       | string                           | minLength=1; maxLength=256; default="base"                |
| `execution`                 | false       | "native", "envd_http", "envd_ws" | default="native"                                          |
| `preparation`               | false       | "preinstalled", "headless"       | default="preinstalled"                                    |
| `desktop`                   | false       | boolean                          | default=false                                             |
| `environment`               | false       | EnvironmentVariables             | —; default from model factory                             |
| `volume_mounts`             | false       | object                           | —; default from model factory                             |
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
| `envd`                      | false       | EnvdSettings                     | —; default from model factory                             |
| `desktop_assistance`        | false       | boolean                          | default=false                                             |
| `timeout_seconds`           | false       | integer                          | minimum=30; maximum=86400; default=3600                   |

## `DaytonaRecipe`

| Feld                      | Pflichtfeld | Typ/Auswahl                 | Einschränkungen und Standardwert                                                            |
| ------------------------- | ----------- | --------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"   | default="preinstalled"                                                                      |
| `snapshot`                | false       | string                      | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | boolean                     | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"      | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables        | —; default from model factory                                                               |
| `volumes`                 | false       | array of DaytonaVolumeMount | —; default from model factory                                                               |
| `request_timeout_seconds` | false       | number                      | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false       | EnvdSettings                | —; default from model factory                                                               |
| `base_image`              | false       | string or null              | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | boolean                     | default=false                                                                               |

## `DaytonaVolumeMount`

| Feld         | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert |
| ------------ | ----------- | -------------- | -------------------------------- |
| `volume_id`  | true        | string         | minLength=1                      |
| `mount_path` | true        | string         | minLength=1                      |
| `subpath`    | false       | string or null | minLength=1; default=null        |

## `ModalRecipe`

| Feld                      | Pflichtfeld | Typ/Auswahl               | Einschränkungen und Standardwert                                                            |
| ------------------------- | ----------- | ------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled" | default="preinstalled"                                                                      |
| `image`                   | false       | string                    | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | boolean                   | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"    | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables      | —; default from model factory                                                               |
| `volumes`                 | false       | array of ModalVolumeMount | —; default from model factory                                                               |
| `request_timeout_seconds` | false       | number                    | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false       | integer                   | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false       | number                    | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false       | integer                   | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false       | EnvdSettings              | —; default from model factory                                                               |
| `startup_command`         | false       | array of string or null   | minItems=1; default=null                                                                    |
| `base_image`              | false       | string or null            | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | boolean                   | default=false                                                                               |

## `ModalVolumeMount`

| Feld          | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert                         |
| ------------- | ----------- | -------------- | -------------------------------------------------------- |
| `volume_name` | true        | string         | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true        | string         | minLength=1                                              |
| `sub_path`    | false       | string or null | default=null                                             |
| `read_only`   | false       | boolean        | default=false                                            |

## `VercelRecipe`

| Feld                      | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert                                                    |
| ------------------------- | ----------- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"        | default="preinstalled"                                                              |
| `environment`             | false       | EnvironmentVariables             | —; default from model factory                                                       |
| `envd`                    | false       | EnvdSettings                     | —; default from model factory                                                       |
| `root`                    | false       | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false       | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false       | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false       | string or null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | boolean                          | default=false                                                                       |
| `runtime`                 | false       | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | integer                          | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false       | array of string or null          | minItems=1; default=null                                                            |
| `desktop_assistance`      | false       | boolean                          | default=false                                                                       |

## `SpritesRecipe`

| Feld                      | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert                       |
| ------------------------- | ----------- | -------------------------------- | ------------------------------------------------------ |
| `envd_management`         | false       | "managed", "preinstalled"        | default="preinstalled"                                 |
| `environment`             | false       | EnvironmentVariables             | —; default from model factory                          |
| `envd`                    | false       | EnvdSettings                     | —; default from model factory                          |
| `root`                    | false       | string                           | default="/home/sprite"                                 |
| `python`                  | false       | string                           | default="python3"                                      |
| `shell`                   | false       | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false       | string or null                   | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | boolean                          | default=false                                          |
| `desktop_assistance`      | false       | boolean                          | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| Feld                      | Pflichtfeld | Typ/Auswahl                 | Einschränkungen und Standardwert             |
| ------------------------- | ----------- | --------------------------- | -------------------------------------------- |
| `snapshot`                | true        | string                      | minLength=1; maxLength=256                   |
| `desktop`                 | false       | boolean                     | default=false                                |
| `execution`               | false       | "envd_http", "envd_ws"      | default="envd_http"                          |
| `environment`             | false       | EnvironmentVariables        | —; default from model factory                |
| `volumes`                 | false       | array of DaytonaVolumeMount | —; default from model factory                |
| `request_timeout_seconds` | false       | number                      | maximum=600; exclusiveMinimum=0; default=120 |
| `envd`                    | false       | EnvdSettings                | —; default from model factory                |

## `ModalEnvironmentConfiguration`

| Feld                      | Pflichtfeld | Typ/Auswahl               | Einschränkungen und Standardwert             |
| ------------------------- | ----------- | ------------------------- | -------------------------------------------- |
| `image`                   | true        | string                    | minLength=1; maxLength=256                   |
| `desktop`                 | false       | boolean                   | default=false                                |
| `execution`               | false       | "envd_http", "envd_ws"    | default="envd_http"                          |
| `environment`             | false       | EnvironmentVariables      | —; default from model factory                |
| `volumes`                 | false       | array of ModalVolumeMount | —; default from model factory                |
| `request_timeout_seconds` | false       | number                    | maximum=600; exclusiveMinimum=0; default=120 |
| `timeout_seconds`         | false       | integer                   | minimum=300; maximum=86400; default=86400    |
| `cpu`                     | false       | number                    | maximum=64; exclusiveMinimum=0; default=1    |
| `memory`                  | false       | integer                   | minimum=128; maximum=262144; default=1024    |
| `envd`                    | false       | EnvdSettings              | —; default from model factory                |

## `VercelEnvironmentConfiguration`

| Feld                      | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert                                                    |
| ------------------------- | ----------- | -------------------------------- | ----------------------------------------------------------------------------------- |
| `environment`             | false       | EnvironmentVariables             | —; default from model factory                                                       |
| `envd`                    | false       | EnvdSettings                     | —; default from model factory                                                       |
| `root`                    | false       | string                           | default="/vercel/sandbox"                                                           |
| `python`                  | false       | string                           | default="/vercel/runtimes/python/bin/python3"                                       |
| `shell`                   | false       | string                           | default="/bin/bash"                                                                 |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120                                        |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216                              |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000                                   |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576                               |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                                                    |
| `snapshot`                | false       | string or null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | boolean                          | default=false                                                                       |
| `runtime`                 | false       | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | integer                          | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| Feld                      | Pflichtfeld | Typ/Auswahl                      | Einschränkungen und Standardwert                       |
| ------------------------- | ----------- | -------------------------------- | ------------------------------------------------------ |
| `environment`             | false       | EnvironmentVariables             | —; default from model factory                          |
| `envd`                    | false       | EnvdSettings                     | —; default from model factory                          |
| `root`                    | false       | string                           | default="/home/sprite"                                 |
| `python`                  | false       | string                           | default="python3"                                      |
| `shell`                   | false       | string                           | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | number                           | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | integer                          | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | integer                          | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | integer                          | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `region`                  | false       | string or null                   | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | boolean                          | default=false                                          |

## `BoxdEnvironmentConfiguration`

| Feld                             | Pflichtfeld | Typ/Auswahl                          | Einschränkungen und Standardwert                       |
| -------------------------------- | ----------- | ------------------------------------ | ------------------------------------------------------ |
| `environment`                    | false       | EnvironmentVariables                 | —; default from model factory                          |
| `envd`                           | false       | EnvdSettings                         | —; default from model factory                          |
| `root`                           | false       | string                               | default="/home/boxd"                                   |
| `python`                         | false       | string                               | default="python3"                                      |
| `shell`                          | false       | string                               | default="/bin/bash"                                    |
| `request_timeout_seconds`        | false       | number                               | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`                 | false       | integer                              | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`              | false       | integer                              | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`               | false       | integer                              | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                           | false       | "1x4", "2x8", "4x16", "8x32" or null | default=null                                           |
| `from_snapshot`                  | false       | string or null                       | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false       | array of BoxdVolumeMount             | —; default from model factory                          |
| `auto_suspend_timeout_seconds`   | false       | integer                              | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false       | integer                              | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| Feld         | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ------------ | ----------- | ----------- | -------------------------------- |
| `disk_id`    | true        | string      | minLength=1                      |
| `mount_path` | true        | string      | minLength=1                      |
| `read_only`  | false       | boolean     | default=false                    |

## `Kosa8EnvironmentConfiguration`

| Feld                      | Pflichtfeld | Typ/Auswahl                   | Einschränkungen und Standardwert                       |
| ------------------------- | ----------- | ----------------------------- | ------------------------------------------------------ |
| `environment`             | false       | EnvironmentVariables          | —; default from model factory                          |
| `envd`                    | false       | EnvdSettings                  | —; default from model factory                          |
| `root`                    | false       | string                        | default="/workspace"                                   |
| `python`                  | false       | string                        | default="python3"                                      |
| `shell`                   | false       | string                        | default="/bin/bash"                                    |
| `request_timeout_seconds` | false       | number                        | maximum=600; exclusiveMinimum=0; default=120           |
| `max_file_bytes`          | false       | integer                       | maximum=67108864; exclusiveMinimum=0; default=16777216 |
| `max_query_entries`       | false       | integer                       | maximum=100000; exclusiveMinimum=0; default=10000      |
| `max_output_bytes`        | false       | integer                       | maximum=16777216; exclusiveMinimum=0; default=1048576  |
| `size`                    | false       | "2x4", "4x8", "8x16", "16x32" | default="2x4"                                          |
| `region`                  | false       | "us", "us-ash1" or null       | default=null                                           |
| `image`                   | false       | string or null                | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false       | integer or null               | minimum=8; maximum=200; default=null                   |
| `docker`                  | false       | boolean                       | default=false                                          |
| `ttl_seconds`             | false       | integer or null               | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| Feld                | Pflichtfeld | Typ/Auswahl                     | Einschränkungen und Standardwert         |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `session`           | false       | EnvdSessionConfiguration        | —; default from model factory            |
| `expected_boundary` | false       | EnvdBoundaryRequirement or null | default=null                             |
| `working_directory` | false       | string or null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false       | array of string                 | maxItems=128; default=[]                 |

## `HostLocalProviderConfiguration`

| Feld      | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert                       |
| --------- | ----------- | ----------- | ------------------------------------------------------ |
| `host_id` | false       | string      | minLength=1; maxLength=256; default from model factory |

## `DockerConnectionConfiguration`

| Feld          | Pflichtfeld | Typ/Auswahl                     | Einschränkungen und Standardwert        |
| ------------- | ----------- | ------------------------------- | --------------------------------------- |
| `envd_http`   | false       | DockerHttpConfiguration or null | default=null                            |
| `docker_host` | false       | string                          | minLength=1; default from model factory |

## `DockerHttpConfiguration`

| Feld                           | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert                        |
| ------------------------------ | ----------- | -------------- | ------------------------------------------------------- |
| `host`                         | true        | string         | minLength=1; maxLength=253                              |
| `bind_host`                    | false       | string or null | default=null                                            |
| `allow_plaintext_private_link` | false       | boolean        | default=false                                           |
| `credential_file`              | false       | string         | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| Feld      | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert                                           |
| --------- | ----------- | -------------- | -------------------------------------------------------------------------- |
| `domain`  | false       | string         | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url` | false       | string or null | default=null                                                               |

## `E2BCredential`

| Feld      | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| --------- | ----------- | ----------- | -------------------------------- |
| `api_key` | true        | string      | minLength=1; format="password"   |

## `DaytonaConnectionConfiguration`

| Feld              | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert         |
| ----------------- | ----------- | -------------- | ---------------------------------------- |
| `organization_id` | false       | string or null | minLength=1; maxLength=128; default=null |
| `target`          | false       | string         | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| Feld               | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert                     |
| ------------------ | ----------- | -------------- | ---------------------------------------------------- |
| `workspace`        | false       | string or null | minLength=1; maxLength=128; default=null             |
| `app_name`         | false       | string         | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false       | string         | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| Feld           | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| -------------- | ----------- | ----------- | -------------------------------- |
| `token_id`     | true        | string      | minLength=1; format="password"   |
| `token_secret` | true        | string      | minLength=1; format="password"   |

## `VercelConnectionConfiguration`

| Feld         | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ------------ | ----------- | ----------- | -------------------------------- |
| `team_id`    | true        | string      | minLength=1; maxLength=128       |
| `project_id` | true        | string      | minLength=1; maxLength=128       |

## `SpritesConnectionConfiguration`

| Feld           | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| -------------- | ----------- | ----------- | -------------------------------- |
| `organization` | true        | string      | minLength=1; maxLength=128       |

## `BoxdConnectionConfiguration`

| Feld           | Pflichtfeld | Typ/Auswahl    | Einschränkungen und Standardwert         |
| -------------- | ----------- | -------------- | ---------------------------------------- |
| `region`       | true        | "fra", "nyc"   | —                                        |
| `organization` | false       | string or null | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| Feld | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| ---- | ----------- | ----------- | -------------------------------- |

## `TokenCredential`

| Feld      | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert |
| --------- | ----------- | ----------- | -------------------------------- |
| `api_key` | true        | string      | minLength=1; format="password"   |

## `HttpEnvdConnectionConfiguration`

| Feld                           | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert             |
| ------------------------------ | ----------- | ----------- | -------------------------------------------- |
| `initialization_timeout`       | false       | number      | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false       | number      | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false       | integer     | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true        | string      | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false       | boolean     | default=false                                |

## `HttpEnvdCredential`

| Feld      | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert               |
| --------- | ----------- | ----------- | ---------------------------------------------- |
| `headers` | false       | object      | —; default from model factory                  |
| `token`   | true        | string      | minLength=1; maxLength=4096; format="password" |

## `WebSocketEnvdConnectionConfiguration`

| Feld                 | Pflichtfeld | Typ/Auswahl | Einschränkungen und Standardwert            |
| -------------------- | ----------- | ----------- | ------------------------------------------- |
| `connection_timeout` | false       | number      | maximum=300; exclusiveMinimum=0; default=10 |
