---
title: Référence de configuration des fournisseurs
description: Référence générée des paramètres d’exécution Harness, des recettes de gestion Service, des réglages de compte et des identifiants.
---

Choisissez le modèle correspondant au périmètre à configurer. Les paramètres d’exécution Harness décrivent une cible déjà sélectionnée. Les recettes de gestion Service ajoutent la création de la cible et la préparation du bureau. Les réglages de compte et les identifiants sont distincts de ces deux modèles. Consultez [Configurer les fournisseurs](configuration.md) pour les assembler.

Renseignez chaque champ marqué **Obligatoire**. **Valeur par défaut calculée à la construction** signifie que le modèle calcule la valeur au moment d’être construit. Les tableaux décrivent le schéma de chaque champ. Pour la validation entre champs, les réglages automatiques du bureau et les combinaisons admises, suivez le guide de configuration. Pour le JSON du démon autonome, consultez [Configuration d’Envd](../a13n-envd/configuration.md).

Ces tableaux sont générés à partir des modèles intégrés sélectionnés dans `scripts/docs/references.py`. Pour contribuer, régénérez-les avec `uv run --locked python scripts/docs/references.py`, puis synchronisez la page chinoise. Gardez chaque modèle d’exécution distinct de sa recette Service.

## Fournisseurs cloud

Utilisez la colonne d’exécution pour un connecteur Harness à cible fixe ou la colonne de gestion pour un modèle Service. L’image ou le snapshot automatique d’une recette Service est résolu avant l’exécution. Consultez [Configuration et limites des fournisseurs cloud](cloud-providers.md) pour la préparation des cibles et les combinaisons valides pour le bureau.

| Fournisseur    | Exécution Harness                                                   | Gestion Service                                                 | Compte                                                            | Identifiant                         |
| -------------- | ------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------- | ----------------------------------- |
| Docker         | [DockerEnvironmentConfiguration](#dockerenvironmentconfiguration)   | [DockerRecipe](#dockerrecipe)                                   | [DockerConnectionConfiguration](#dockerconnectionconfiguration)   | Authentification Engine             |
| E2B            | [E2BEnvironmentConfiguration](#e2benvironmentconfiguration)         | [E2BRecipe](#e2brecipe)                                         | [E2BConnectionConfiguration](#e2bconnectionconfiguration)         | [E2BCredential](#e2bcredential)     |
| Daytona        | [DaytonaEnvironmentConfiguration](#daytonaenvironmentconfiguration) | [DaytonaRecipe](#daytonarecipe)                                 | [DaytonaConnectionConfiguration](#daytonaconnectionconfiguration) | [TokenCredential](#tokencredential) |
| Modal          | [ModalEnvironmentConfiguration](#modalenvironmentconfiguration)     | [ModalRecipe](#modalrecipe)                                     | [ModalConnectionConfiguration](#modalconnectionconfiguration)     | [ModalCredential](#modalcredential) |
| Vercel Sandbox | [VercelEnvironmentConfiguration](#vercelenvironmentconfiguration)   | [VercelRecipe](#vercelrecipe)                                   | [VercelConnectionConfiguration](#vercelconnectionconfiguration)   | [TokenCredential](#tokencredential) |
| Fly.io Sprites | [SpritesEnvironmentConfiguration](#spritesenvironmentconfiguration) | [SpritesRecipe](#spritesrecipe)                                 | [SpritesConnectionConfiguration](#spritesconnectionconfiguration) | [TokenCredential](#tokencredential) |
| boxd           | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)       | [BoxdEnvironmentConfiguration](#boxdenvironmentconfiguration)   | [BoxdConnectionConfiguration](#boxdconnectionconfiguration)       | [TokenCredential](#tokencredential) |
| kosa8          | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration)     | [Kosa8EnvironmentConfiguration](#kosa8environmentconfiguration) | [Kosa8ConnectionConfiguration](#kosa8connectionconfiguration)     | [TokenCredential](#tokencredential) |

boxd et kosa8 utilisent le même modèle de configuration pour l’exécution et la gestion. Ils n’ont pas de recette de bureau Service distincte.

## `DirectLocalEnvironmentConfiguration`

| Champ                      | Obligatoire | Type ou choix                      | Contraintes et valeur par défaut        |
| -------------------------- | ----------- | ---------------------------------- | --------------------------------------- |
| `root`                     | true        | DirectLocalRootConfiguration       | —                                       |
| `shell_profiles`           | false       | tableau de DirectLocalShellProfile | default=[]                              |
| `allowed_executables`      | false       | tableau de string ou null          | uniqueItems=true; default=[]            |
| `environment`              | false       | EnvironmentVariables               | —; default from model factory           |
| `envd`                     | false       | EnvdSettings                       | —; default from model factory           |
| `inherit_environment`      | false       | boolean                            | default=false                           |
| `allowed_environment_keys` | false       | tableau de string ou null          | uniqueItems=true; default=[]            |
| `allowed_ports`            | false       | tableau de integer                 | uniqueItems=true; default=[]            |
| `max_value_bytes`          | false       | integer                            | exclusiveMinimum=0; default=67108864    |
| `max_concurrent_processes` | false       | integer                            | exclusiveMinimum=0; default=128         |
| `max_wall_time_seconds`    | false       | number                             | default=86400                           |
| `terminate_grace_seconds`  | false       | number                             | default=5.0                             |
| `max_buffer_bytes`         | false       | integer                            | exclusiveMinimum=0; default=1048576     |
| `max_spool_bytes`          | false       | integer                            | exclusiveMinimum=0; default=68719476736 |

## `DirectLocalRootConfiguration`

| Champ  | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ------ | ----------- | ------------- | -------------------------------- |
| `path` | true        | string        | format="path"                    |

## `DirectLocalShellProfile`

| Champ             | Obligatoire | Type ou choix         | Contraintes et valeur par défaut |
| ----------------- | ----------- | --------------------- | -------------------------------- |
| `profile_id`      | true        | string                | minLength=1; maxLength=128       |
| `executable`      | true        | string                | format="path"                    |
| `fixed_arguments` | false       | tableau de string     | default=[]                       |
| `dialect`         | false       | "posix", "powershell" | default="posix"                  |
| `allow_login`     | false       | boolean               | default=false                    |

## `EnvdLimits`

Budgets du démon, avec les mêmes valeurs par défaut et contraintes que dans config.rs.

| Champ                              | Obligatoire | Type ou choix | Contraintes et valeur par défaut                             |
| ---------------------------------- | ----------- | ------------- | ------------------------------------------------------------ |
| `max_device_spool_bytes`           | false       | integer       | minimum=1; maximum=2305843009213693951; default=17179869184  |
| `max_device_spool_objects`         | false       | integer       | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_staged_file_bytes`     | false       | integer       | minimum=1; maximum=2305843009213693951; default=34359738368  |
| `max_device_staged_file_objects`   | false       | integer       | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_device_concurrent_operations` | false       | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_processes`             | false       | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `max_device_operation_records`     | false       | integer       | minimum=1; maximum=2305843009213693951; default=65536        |
| `max_device_process_records`       | false       | integer       | minimum=1; maximum=2305843009213693951; default=4096         |
| `max_device_file_transfers`        | false       | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_device_file_transfer_records` | false       | integer       | minimum=1; maximum=2305843009213693951; default=2048         |
| `max_sessions`                     | false       | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_file_bytes`                   | false       | integer       | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_request_bytes`                | false       | integer       | minimum=1; maximum=2305843009213693951; default=16777216     |
| `max_response_bytes`               | false       | integer       | minimum=4096; maximum=2305843009213693951; default=16777216  |
| `max_concurrent_operations`        | false       | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_processes`                    | false       | integer       | minimum=1; maximum=2305843009213693951; default=128          |
| `max_operation_duration_ms`        | false       | integer       | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_output_preview_bytes`         | false       | integer       | minimum=1; maximum=2305843009213693951; default=2097152      |
| `max_output_bytes_per_stream`      | false       | integer       | minimum=1; maximum=2305843009213693951; default=134217728    |
| `max_spool_bytes`                  | false       | integer       | minimum=1; maximum=2305843009213693951; default=4294967296   |
| `max_spool_objects`                | false       | integer       | minimum=1; maximum=2305843009213693951; default=16384        |
| `max_operation_records`            | false       | integer       | minimum=1; maximum=2305843009213693951; default=16384        |
| `operation_record_ttl_ms`          | false       | integer       | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_process_records`              | false       | integer       | minimum=1; maximum=2305843009213693951; default=1024         |
| `max_transfer_frame_bytes`         | false       | integer       | minimum=131072; maximum=2305843009213693951; default=4194304 |
| `max_concurrent_file_transfers`    | false       | integer       | minimum=1; maximum=2305843009213693951; default=32           |
| `max_file_transfer_records`        | false       | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_record_ttl_ms`      | false       | integer       | minimum=1; maximum=2305843009213693951; default=86400000     |
| `max_staged_file_bytes`            | false       | integer       | minimum=1; maximum=2305843009213693951; default=8589934592   |
| `max_staged_file_objects`          | false       | integer       | minimum=1; maximum=2305843009213693951; default=512          |
| `file_transfer_idle_ttl_ms`        | false       | integer       | minimum=1; maximum=2305843009213693951; default=600000       |
| `max_file_transfer_duration_ms`    | false       | integer       | minimum=1; maximum=2305843009213693951; default=7200000      |

## `EnvdSettings`

| Champ                                | Obligatoire | Type ou choix   | Contraintes et valeur par défaut                              |
| ------------------------------------ | ----------- | --------------- | ------------------------------------------------------------- |
| `limits`                             | false       | EnvdLimits      | —; default from model factory                                 |
| `vm_startup_timeout_ms`              | false       | integer         | minimum=1; maximum=2305843009213693951; default=120000        |
| `computer_use_permission_timeout_ms` | false       | integer         | minimum=1; maximum=2305843009213693951; default=120000        |
| `idle_timeout_ms`                    | false       | integer         | minimum=1; maximum=2305843009213693951; default=3600000       |
| `max_lifetime_ms`                    | false       | integer ou null | maximum=2305843009213693951; exclusiveMinimum=0; default=null |

## `EnvironmentVariables`

Variables par défaut des commandes de l’agent. Cette configuration est lisible ; gardez les secrets dans un stockage distinct. Les variables de la commande remplacent ces valeurs par défaut.

Type accepté : `object`.

## `LocalEnvdEnvironmentConfiguration`

Sélection d’une Session à répertoire de travail fixe. Les règles de démarrage du démon se configurent séparément.

| Champ               | Obligatoire | Type ou choix                   | Contraintes et valeur par défaut         |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `session`           | false       | EnvdSessionConfiguration        | —; default from model factory            |
| `expected_boundary` | false       | EnvdBoundaryRequirement ou null | default=null                             |
| `working_directory` | false       | string ou null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false       | tableau de string               | maxItems=128; default=[]                 |

## `AllowlistDestinations`

| Champ   | Obligatoire | Type ou choix     | Contraintes et valeur par défaut |
| ------- | ----------- | ----------------- | -------------------------------- |
| `mode`  | true        | "allowlist"       | —                                |
| `hosts` | false       | tableau de string | maxItems=256; default=[]         |

## `DisabledSandbox`

| Champ  | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ------ | ----------- | ------------- | -------------------------------- |
| `mode` | true        | "disabled"    | —                                |

## `EgressDestinations`

Choix : `PublicDestinations or AllowlistDestinations`.

## `EgressMode`

Choix : `"inherit", "deny", "controlled"`.

## `EnvdBoundaryRequirement`

Périmètre effectif attendu de la Session.

| Champ                    | Obligatoire | Type ou choix                   | Contraintes et valeur par défaut |
| ------------------------ | ----------- | ------------------------------- | -------------------------------- |
| `sandbox`                | true        | SandboxPolicy                   | —                                |
| `egress`                 | true        | "inherit", "deny", "controlled" | —                                |
| `identity`               | false       | ExecutionIdentity ou null       | default=null                     |
| `privilege_gain_blocked` | false       | boolean ou null                 | default=null                     |

## `EnvdEgressConfiguration`

| Champ          | Obligatoire | Type ou choix                  | Contraintes et valeur par défaut |
| -------------- | ----------- | ------------------------------ | -------------------------------- |
| `destinations` | true        | EgressDestinations             | —                                |
| `secrets`      | false       | tableau de EnvdSecretReference | maxItems=64; default=[]          |

## `EnvdSecretReference`

| Champ          | Obligatoire | Type ou choix               | Contraintes et valeur par défaut                    |
| -------------- | ----------- | --------------------------- | --------------------------------------------------- |
| `env`          | true        | string                      | maxLength=128; `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |
| `source`       | true        | EnvironmentCredentialSource | —                                                   |
| `inject_hosts` | true        | tableau de string           | minItems=1; maxItems=256                            |

## `EnvdSessionConfiguration`

Sélection immuable de la Session. Les références d’identifiants sont résolues à l’acquisition.

| Champ               | Obligatoire | Type ou choix                   | Contraintes et valeur par défaut         |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `working_directory` | false       | string ou null                  | format="eip-absolute-path"; default=null |
| `sandbox`           | false       | SandboxPolicy ou null           | default=null                             |
| `egress_mode`       | false       | EgressMode ou null              | default=null                             |
| `egress`            | false       | EnvdEgressConfiguration ou null | default=null                             |
| `lifecycle`         | false       | SessionLifecyclePolicy ou null  | default=null                             |
| `commands`          | false       | boolean ou null                 | default=null                             |
| `isolation`         | false       | SessionIsolation ou null        | default=null                             |

## `EnvironmentCredentialSource`

| Champ  | Obligatoire | Type ou choix | Contraintes et valeur par défaut     |
| ------ | ----------- | ------------- | ------------------------------------ |
| `kind` | true        | "environment" | —                                    |
| `name` | true        | string        | `pattern="^[A-Za-z_][A-Za-z0-9_]*$"` |

## `ExecutionIdentity`

| Champ | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ----- | ----------- | ------------- | -------------------------------- |
| `uid` | true        | integer       | minimum=0; maximum=4294967295    |
| `gid` | true        | integer       | minimum=0; maximum=4294967295    |

## `FilesystemSandbox`

| Champ    | Obligatoire | Type ou choix           | Contraintes et valeur par défaut |
| -------- | ----------- | ----------------------- | -------------------------------- |
| `mode`   | true        | "filesystem"            | —                                |
| `grants` | false       | tableau de SandboxGrant | default=[]                       |

## `GrantAccess`

Choix : `"read_only", "read_write"`.

## `NativeIsolation`

| Champ  | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ------ | ----------- | ------------- | -------------------------------- |
| `mode` | true        | "native"      | —                                |

## `PublicDestinations`

| Champ  | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ------ | ----------- | ------------- | -------------------------------- |
| `mode` | true        | "public"      | —                                |

## `RestrictedSandbox`

| Champ            | Obligatoire | Type ou choix           | Contraintes et valeur par défaut |
| ---------------- | ----------- | ----------------------- | -------------------------------- |
| `mode`           | true        | "restricted"            | —                                |
| `grants`         | false       | tableau de SandboxGrant | default=[]                       |
| `full_disk_read` | false       | boolean                 | default=false                    |

## `SandboxGrant`

| Champ    | Obligatoire | Type ou choix             | Contraintes et valeur par défaut |
| -------- | ----------- | ------------------------- | -------------------------------- |
| `path`   | true        | string                    | format="eip-absolute-path"       |
| `access` | true        | "read_only", "read_write" | —                                |

## `SandboxPolicy`

Choix : `DisabledSandbox or RestrictedSandbox or FilesystemSandbox`.

## `SessionIsolation`

Choix : `NativeIsolation or VmIsolation`.

## `SessionLifecyclePolicy`

| Champ             | Obligatoire | Type ou choix   | Contraintes et valeur par défaut                      |
| ----------------- | ----------- | --------------- | ----------------------------------------------------- |
| `idle_timeout_ms` | true        | integer         | minimum=1; maximum=18446744073709551615               |
| `max_lifetime_ms` | false       | integer ou null | minimum=1; maximum=18446744073709551615; default=null |

## `VmBackend`

Choix : `"boxlite", "microsandbox"`.

## `VmIsolation`

| Champ        | Obligatoire | Type ou choix             | Contraintes et valeur par défaut |
| ------------ | ----------- | ------------------------- | -------------------------------- |
| `mode`       | true        | "vm"                      | —                                |
| `backend`    | true        | "boxlite", "microsandbox" | —                                |
| `image`      | true        | string                    | minLength=1; maxLength=4096      |
| `cpus`       | true        | integer                   | minimum=1; maximum=255           |
| `memory_mib` | true        | integer                   | minimum=128; maximum=4294967295  |
| `mounts`     | false       | tableau de VmMount        | default=[]                       |

## `VmMount`

| Champ    | Obligatoire | Type ou choix             | Contraintes et valeur par défaut |
| -------- | ----------- | ------------------------- | -------------------------------- |
| `source` | true        | string                    | format="eip-absolute-path"       |
| `target` | true        | string                    | format="eip-absolute-path"       |
| `access` | true        | "read_only", "read_write" | —                                |

## `LocalEnvdLaunchConfiguration`

Configuration de démarrage du démon choisie par l’hôte et commune à toutes les Sessions de cette instance d’exécution.

| Champ                                | Obligatoire | Type ou choix                            | Contraintes et valeur par défaut                    |
| ------------------------------------ | ----------- | ---------------------------------------- | --------------------------------------------------- |
| `execution`                          | false       | EnvdExecutionConfiguration               | —; default from model factory                       |
| `sandbox`                            | false       | SandboxPolicy                            | —; default from model factory                       |
| `egress`                             | false       | EnvdNetworkConfiguration                 | —; default from model factory                       |
| `default_working_directory`          | false       | string ou null                           | format="path"; default=null                         |
| `directory_discovery`                | false       | boolean                                  | default=true                                        |
| `full_control`                       | false       | boolean                                  | default=false                                       |
| `computer_use`                       | false       | boolean                                  | default=false                                       |
| `computer_use_permission_timeout_ms` | false       | integer                                  | exclusiveMinimum=0; default=120000                  |
| `monitoring`                         | false       | LocalEnvdMonitoringConfiguration ou null | default=null                                        |
| `trusted_executable_roots`           | false       | tableau de string                        | default=[]                                          |
| `shell_profiles`                     | false       | tableau de LocalEnvdShellProfile         | default=[]                                          |
| `max_file_bytes`                     | false       | integer                                  | exclusiveMinimum=0; default=16777216                |
| `max_output_preview_bytes`           | false       | integer                                  | maximum=16777216; exclusiveMinimum=0; default=65536 |
| `max_output_bytes_per_stream`        | false       | integer                                  | exclusiveMinimum=0; default=268435456               |
| `max_spool_bytes`                    | false       | integer                                  | exclusiveMinimum=0; default=1073741824              |
| `max_device_spool_bytes`             | false       | integer                                  | exclusiveMinimum=0; default=4294967296              |

## `EnvdExecutionConfiguration`

| Champ        | Obligatoire | Type ou choix   | Contraintes et valeur par défaut                     |
| ------------ | ----------- | --------------- | ---------------------------------------------------- |
| `uid`        | false       | integer ou null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `gid`        | false       | integer ou null | minimum=0; exclusiveMaximum=4294967295; default=null |
| `allow_sudo` | false       | boolean         | default=true                                         |

## `EnvdNetworkConfiguration`

| Champ  | Obligatoire | Type ou choix                   | Contraintes et valeur par défaut |
| ------ | ----------- | ------------------------------- | -------------------------------- |
| `mode` | true        | "inherit", "deny", "controlled" | —                                |

## `LocalEnvdMonitoringConfiguration`

Échantillonnage facultatif du démon externe, indépendant des règles d’exécution de la Session.

| Champ                 | Obligatoire | Type ou choix  | Contraintes et valeur par défaut           |
| --------------------- | ----------- | -------------- | ------------------------------------------ |
| `sample_interval_ms`  | false       | integer        | minimum=1000; maximum=60000; default=10000 |
| `filesystems`         | false       | object         | —; default from model factory              |
| `cgroup_v2_directory` | false       | string ou null | format="path"; default=null                |

## `LocalEnvdShellProfile`

| Champ              | Obligatoire | Type ou choix     | Contraintes et valeur par défaut    |
| ------------------ | ----------- | ----------------- | ----------------------------------- |
| `profile_id`       | true        | string            | minLength=1; maxLength=128          |
| `executable`       | true        | string            | format="path"                       |
| `fixed_arguments`  | false       | tableau de string | default=[]                          |
| `allow_login`      | false       | boolean           | default=false                       |
| `max_script_bytes` | false       | integer           | exclusiveMinimum=0; default=1048576 |

## `DockerEnvironmentConfiguration`

| Champ                         | Obligatoire | Type ou choix                        | Contraintes et valeur par défaut                                                 |
| ----------------------------- | ----------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `image`                       | false       | string                               | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" ou "envd_http" ou "envd_ws" | default="native"                                                                 |
| `desktop`                     | false       | boolean                              | default=false                                                                    |
| `mounts`                      | false       | tableau de DockerMountConfiguration  | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                 | —; default from model factory                                                    |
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
| `envd`                        | false       | EnvdSettings                         | —; default from model factory                                                    |

## `DockerMountConfiguration`

| Champ       | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ----------- | ----------- | ------------- | -------------------------------- |
| `source`    | true        | string        | —                                |
| `target`    | true        | string        | format="path"                    |
| `read_only` | false       | boolean       | default=true                     |

## `DockerRecipe`

| Champ                         | Obligatoire | Type ou choix                        | Contraintes et valeur par défaut                                                 |
| ----------------------------- | ----------- | ------------------------------------ | -------------------------------------------------------------------------------- |
| `envd_management`             | false       | "managed", "preinstalled"            | default="preinstalled"                                                           |
| `image`                       | false       | string                               | minLength=1; maxLength=1024; default="ghcr.io/converge-ai-labs/a13n-sandbox:dev" |
| `execution`                   | false       | "native" ou "envd_http" ou "envd_ws" | default="native"                                                                 |
| `desktop`                     | false       | boolean                              | default=false                                                                    |
| `mounts`                      | false       | tableau de DockerMountConfiguration  | default=[]                                                                       |
| `environment`                 | false       | EnvironmentVariables                 | —; default from model factory                                                    |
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
| `envd`                        | false       | EnvdSettings                         | —; default from model factory                                                    |
| `desktop_assistance`          | false       | boolean                              | default=false                                                                    |
| `desktop_viewer_url`          | false       | string ou null                       | maxLength=2048; default=null                                                     |
| `pull_policy`                 | false       | "never", "if_missing"                | default="if_missing"                                                             |

## `E2BEnvironmentConfiguration`

| Champ                       | Obligatoire | Type ou choix                    | Contraintes et valeur par défaut                          |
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

| Champ                       | Obligatoire | Type ou choix                    | Contraintes et valeur par défaut                          |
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

| Champ                     | Obligatoire | Type ou choix                 | Contraintes et valeur par défaut                                                            |
| ------------------------- | ----------- | ----------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"     | default="preinstalled"                                                                      |
| `snapshot`                | false       | string                        | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | boolean                       | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"        | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables          | —; default from model factory                                                               |
| `volumes`                 | false       | tableau de DaytonaVolumeMount | —; default from model factory                                                               |
| `request_timeout_seconds` | false       | number                        | maximum=600; exclusiveMinimum=0; default=120                                                |
| `envd`                    | false       | EnvdSettings                  | —; default from model factory                                                               |
| `base_image`              | false       | string ou null                | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | boolean                       | default=false                                                                               |

## `DaytonaVolumeMount`

| Champ        | Obligatoire | Type ou choix  | Contraintes et valeur par défaut |
| ------------ | ----------- | -------------- | -------------------------------- |
| `volume_id`  | true        | string         | minLength=1                      |
| `mount_path` | true        | string         | minLength=1                      |
| `subpath`    | false       | string ou null | minLength=1; default=null        |

## `ModalRecipe`

| Champ                     | Obligatoire | Type ou choix               | Contraintes et valeur par défaut                                                            |
| ------------------------- | ----------- | --------------------------- | ------------------------------------------------------------------------------------------- |
| `envd_management`         | false       | "managed", "preinstalled"   | default="preinstalled"                                                                      |
| `image`                   | false       | string                      | minLength=1; maxLength=256; default="auto"                                                  |
| `desktop`                 | false       | boolean                     | default=false                                                                               |
| `execution`               | false       | "envd_http", "envd_ws"      | default="envd_http"                                                                         |
| `environment`             | false       | EnvironmentVariables        | —; default from model factory                                                               |
| `volumes`                 | false       | tableau de ModalVolumeMount | —; default from model factory                                                               |
| `request_timeout_seconds` | false       | number                      | maximum=600; exclusiveMinimum=0; default=120                                                |
| `timeout_seconds`         | false       | integer                     | minimum=300; maximum=86400; default=86400                                                   |
| `cpu`                     | false       | number                      | maximum=64; exclusiveMinimum=0; default=1                                                   |
| `memory`                  | false       | integer                     | minimum=128; maximum=262144; default=1024                                                   |
| `envd`                    | false       | EnvdSettings                | —; default from model factory                                                               |
| `startup_command`         | false       | tableau de string ou null   | minItems=1; default=null                                                                    |
| `base_image`              | false       | string ou null              | maxLength=512; `pattern="^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[a-f0-9]{64}$"`; default=null |
| `desktop_assistance`      | false       | boolean                     | default=false                                                                               |

## `ModalVolumeMount`

| Champ         | Obligatoire | Type ou choix  | Contraintes et valeur par défaut                         |
| ------------- | ----------- | -------------- | -------------------------------------------------------- |
| `volume_name` | true        | string         | minLength=1; maxLength=64; `pattern="^[a-zA-Z0-9._-]+$"` |
| `mount_path`  | true        | string         | minLength=1                                              |
| `sub_path`    | false       | string ou null | default=null                                             |
| `read_only`   | false       | boolean        | default=false                                            |

## `VercelRecipe`

| Champ                     | Obligatoire | Type ou choix                    | Contraintes et valeur par défaut                                                    |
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
| `snapshot`                | false       | string ou null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | boolean                          | default=false                                                                       |
| `runtime`                 | false       | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | integer                          | minimum=2; maximum=8; default=2                                                     |
| `startup_command`         | false       | tableau de string ou null        | minItems=1; default=null                                                            |
| `desktop_assistance`      | false       | boolean                          | default=false                                                                       |

## `SpritesRecipe`

| Champ                     | Obligatoire | Type ou choix                    | Contraintes et valeur par défaut                       |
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
| `region`                  | false       | string ou null                   | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | boolean                          | default=false                                          |
| `desktop_assistance`      | false       | boolean                          | default=false                                          |

## `DaytonaEnvironmentConfiguration`

| Champ                     | Obligatoire | Type ou choix                 | Contraintes et valeur par défaut             |
| ------------------------- | ----------- | ----------------------------- | -------------------------------------------- |
| `snapshot`                | true        | string                        | minLength=1; maxLength=256                   |
| `desktop`                 | false       | boolean                       | default=false                                |
| `execution`               | false       | "envd_http", "envd_ws"        | default="envd_http"                          |
| `environment`             | false       | EnvironmentVariables          | —; default from model factory                |
| `volumes`                 | false       | tableau de DaytonaVolumeMount | —; default from model factory                |
| `request_timeout_seconds` | false       | number                        | maximum=600; exclusiveMinimum=0; default=120 |
| `envd`                    | false       | EnvdSettings                  | —; default from model factory                |

## `ModalEnvironmentConfiguration`

| Champ                     | Obligatoire | Type ou choix               | Contraintes et valeur par défaut             |
| ------------------------- | ----------- | --------------------------- | -------------------------------------------- |
| `image`                   | true        | string                      | minLength=1; maxLength=256                   |
| `desktop`                 | false       | boolean                     | default=false                                |
| `execution`               | false       | "envd_http", "envd_ws"      | default="envd_http"                          |
| `environment`             | false       | EnvironmentVariables        | —; default from model factory                |
| `volumes`                 | false       | tableau de ModalVolumeMount | —; default from model factory                |
| `request_timeout_seconds` | false       | number                      | maximum=600; exclusiveMinimum=0; default=120 |
| `timeout_seconds`         | false       | integer                     | minimum=300; maximum=86400; default=86400    |
| `cpu`                     | false       | number                      | maximum=64; exclusiveMinimum=0; default=1    |
| `memory`                  | false       | integer                     | minimum=128; maximum=262144; default=1024    |
| `envd`                    | false       | EnvdSettings                | —; default from model factory                |

## `VercelEnvironmentConfiguration`

| Champ                     | Obligatoire | Type ou choix                    | Contraintes et valeur par défaut                                                    |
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
| `snapshot`                | false       | string ou null                   | minLength=1; maxLength=256; `pattern="^(auto\|snap_[A-Za-z0-9_-]+)$"`; default=null |
| `desktop`                 | false       | boolean                          | default=false                                                                       |
| `runtime`                 | false       | string                           | minLength=1; maxLength=128; default="python3.13"                                    |
| `timeout_seconds`         | false       | integer                          | minimum=300; maximum=18000; default=3600                                            |
| `vcpus`                   | false       | integer                          | minimum=2; maximum=8; default=2                                                     |

## `SpritesEnvironmentConfiguration`

| Champ                     | Obligatoire | Type ou choix                    | Contraintes et valeur par défaut                       |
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
| `region`                  | false       | string ou null                   | maxLength=64; default=null                             |
| `execution`               | false       | "native", "envd_http", "envd_ws" | default="native"                                       |
| `desktop`                 | false       | boolean                          | default=false                                          |

## `BoxdEnvironmentConfiguration`

| Champ                            | Obligatoire | Type ou choix                        | Contraintes et valeur par défaut                       |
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
| `size`                           | false       | "1x4", "2x8", "4x16", "8x32" ou null | default=null                                           |
| `from_snapshot`                  | false       | string ou null                       | minLength=1; maxLength=128; default=null               |
| `volumes`                        | false       | tableau de BoxdVolumeMount           | —; default from model factory                          |
| `auto_suspend_timeout_seconds`   | false       | integer                              | minimum=0; maximum=86400; default=0                    |
| `auto_hibernate_timeout_seconds` | false       | integer                              | minimum=0; maximum=604800; default=0                   |

## `BoxdVolumeMount`

| Champ        | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ------------ | ----------- | ------------- | -------------------------------- |
| `disk_id`    | true        | string        | minLength=1                      |
| `mount_path` | true        | string        | minLength=1                      |
| `read_only`  | false       | boolean       | default=false                    |

## `Kosa8EnvironmentConfiguration`

| Champ                     | Obligatoire | Type ou choix                 | Contraintes et valeur par défaut                       |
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
| `region`                  | false       | "us", "us-ash1" ou null       | default=null                                           |
| `image`                   | false       | string ou null                | minLength=1; maxLength=256; default=null               |
| `disk_gb`                 | false       | integer ou null               | minimum=8; maximum=200; default=null                   |
| `docker`                  | false       | boolean                       | default=false                                          |
| `ttl_seconds`             | false       | integer ou null               | minimum=60; maximum=7776000; default=null              |

## `RemoteEnvdEnvironmentConfiguration`

| Champ               | Obligatoire | Type ou choix                   | Contraintes et valeur par défaut         |
| ------------------- | ----------- | ------------------------------- | ---------------------------------------- |
| `session`           | false       | EnvdSessionConfiguration        | —; default from model factory            |
| `expected_boundary` | false       | EnvdBoundaryRequirement ou null | default=null                             |
| `working_directory` | false       | string ou null                  | format="eip-absolute-path"; default=null |
| `required_methods`  | false       | tableau de string               | maxItems=128; default=[]                 |

## `HostLocalProviderConfiguration`

| Champ     | Obligatoire | Type ou choix | Contraintes et valeur par défaut                       |
| --------- | ----------- | ------------- | ------------------------------------------------------ |
| `host_id` | false       | string        | minLength=1; maxLength=256; default from model factory |

## `DockerConnectionConfiguration`

| Champ         | Obligatoire | Type ou choix                   | Contraintes et valeur par défaut        |
| ------------- | ----------- | ------------------------------- | --------------------------------------- |
| `envd_http`   | false       | DockerHttpConfiguration ou null | default=null                            |
| `docker_host` | false       | string                          | minLength=1; default from model factory |

## `DockerHttpConfiguration`

| Champ                          | Obligatoire | Type ou choix  | Contraintes et valeur par défaut                        |
| ------------------------------ | ----------- | -------------- | ------------------------------------------------------- |
| `host`                         | true        | string         | minLength=1; maxLength=253                              |
| `bind_host`                    | false       | string ou null | default=null                                            |
| `allow_plaintext_private_link` | false       | boolean        | default=false                                           |
| `credential_file`              | false       | string         | maxLength=4096; default="/var/lib/a13n-envd/http-token" |

## `E2BConnectionConfiguration`

| Champ     | Obligatoire | Type ou choix  | Contraintes et valeur par défaut                                           |
| --------- | ----------- | -------------- | -------------------------------------------------------------------------- |
| `domain`  | false       | string         | `pattern="^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?$"`; default="e2b.dev" |
| `api_url` | false       | string ou null | default=null                                                               |

## `E2BCredential`

| Champ     | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| --------- | ----------- | ------------- | -------------------------------- |
| `api_key` | true        | string        | minLength=1; format="password"   |

## `DaytonaConnectionConfiguration`

| Champ             | Obligatoire | Type ou choix  | Contraintes et valeur par défaut         |
| ----------------- | ----------- | -------------- | ---------------------------------------- |
| `organization_id` | false       | string ou null | minLength=1; maxLength=128; default=null |
| `target`          | false       | string         | minLength=1; maxLength=64; default="us"  |

## `ModalConnectionConfiguration`

| Champ              | Obligatoire | Type ou choix  | Contraintes et valeur par défaut                     |
| ------------------ | ----------- | -------------- | ---------------------------------------------------- |
| `workspace`        | false       | string ou null | minLength=1; maxLength=128; default=null             |
| `app_name`         | false       | string         | minLength=1; maxLength=128; default="a13n-sandboxes" |
| `environment_name` | false       | string         | minLength=1; maxLength=128; default="main"           |

## `ModalCredential`

| Champ          | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| -------------- | ----------- | ------------- | -------------------------------- |
| `token_id`     | true        | string        | minLength=1; format="password"   |
| `token_secret` | true        | string        | minLength=1; format="password"   |

## `VercelConnectionConfiguration`

| Champ        | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ------------ | ----------- | ------------- | -------------------------------- |
| `team_id`    | true        | string        | minLength=1; maxLength=128       |
| `project_id` | true        | string        | minLength=1; maxLength=128       |

## `SpritesConnectionConfiguration`

| Champ          | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| -------------- | ----------- | ------------- | -------------------------------- |
| `organization` | true        | string        | minLength=1; maxLength=128       |

## `BoxdConnectionConfiguration`

| Champ          | Obligatoire | Type ou choix  | Contraintes et valeur par défaut         |
| -------------- | ----------- | -------------- | ---------------------------------------- |
| `region`       | true        | "fra", "nyc"   | —                                        |
| `organization` | false       | string ou null | minLength=1; maxLength=128; default=null |

## `Kosa8ConnectionConfiguration`

| Champ | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| ----- | ----------- | ------------- | -------------------------------- |

## `TokenCredential`

| Champ     | Obligatoire | Type ou choix | Contraintes et valeur par défaut |
| --------- | ----------- | ------------- | -------------------------------- |
| `api_key` | true        | string        | minLength=1; format="password"   |

## `HttpEnvdConnectionConfiguration`

| Champ                          | Obligatoire | Type ou choix | Contraintes et valeur par défaut             |
| ------------------------------ | ----------- | ------------- | -------------------------------------------- |
| `initialization_timeout`       | false       | number        | maximum=300; exclusiveMinimum=0; default=10  |
| `request_timeout`              | false       | number        | maximum=3600; exclusiveMinimum=0; default=30 |
| `max_in_flight`                | false       | integer       | minimum=1; maximum=1024; default=32          |
| `endpoint`                     | true        | string        | minLength=1; maxLength=2048                  |
| `allow_plaintext_private_link` | false       | boolean       | default=false                                |

## `HttpEnvdCredential`

| Champ     | Obligatoire | Type ou choix | Contraintes et valeur par défaut               |
| --------- | ----------- | ------------- | ---------------------------------------------- |
| `headers` | false       | object        | —; default from model factory                  |
| `token`   | true        | string        | minLength=1; maxLength=4096; format="password" |

## `WebSocketEnvdConnectionConfiguration`

| Champ                | Obligatoire | Type ou choix | Contraintes et valeur par défaut            |
| -------------------- | ----------- | ------------- | ------------------------------------------- |
| `connection_timeout` | false       | number        | maximum=300; exclusiveMinimum=0; default=10 |
