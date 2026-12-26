---
title: Référence des paramètres Service
sidebarTitle: Référence des paramètres
description: Tous les champs de configuration de Service avec leur variable d’environnement, leur type, leurs contraintes et leur valeur par défaut.
---

Trouvez un paramètre par section, puis utilisez sa ligne pour connaître la clé TOML ou la variable d’environnement, le type et la plage acceptés, ainsi que la valeur par défaut. Pour configurer un déploiement complet, commencez par [Configurer Service](configuration.md) : ce guide couvre l’ordre de priorité, les exigences par rôle et de stockage, ainsi que la validation croisée entre champs.

Par exemple, `server.port` correspond à `port` dans `[server]` en TOML, ou à la variable d’environnement `A13N_SERVER__PORT`. Les lignes marquées **champ JSON** partagent une même variable d’environnement : regroupez les paramètres de messagerie dans un objet JSON sous `A13N_AUTH__MAIL`. Une variable d’environnement remplace la valeur du fichier pour ce champ ; un paramètre imbriqué remplace l’objet entier.

Ces tableaux décrivent les paramètres intégrés de cette version du code source. Les valeurs par défaut des secrets sont masquées. Téléchargez le [JSON des paramètres Service](/reference/service-settings.json) pour obtenir le schéma complet, y compris les énumérations nommées et les définitions d’union. Les paramètres d’extension propres à une distribution sont documentés avec cette distribution.

Les tableaux sont générés à partir de `Settings`. Les contributeurs qui modifient ces définitions régénèrent la référence anglaise avec `uv run --locked python scripts/docs/references.py` et mettent à jour les lignes traduites correspondantes.

## `server`

| Paramètre                  | Variable d’environnement         | Type / choix       | Contraintes et valeur par défaut                |
| -------------------------- | -------------------------------- | ------------------ | ----------------------------------------------- |
| `server.host`              | `A13N_SERVER__HOST`              | chaîne             | default="127.0.0.1"                             |
| `server.port`              | `A13N_SERVER__PORT`              | entier             | minimum=1; maximum=65535; default=8000          |
| `server.public_url`        | `A13N_SERVER__PUBLIC_URL`        | chaîne             | maxLength=2048; default="http://127.0.0.1:8000" |
| `server.control_url`       | `A13N_SERVER__CONTROL_URL`       | chaîne ou null     | maxLength=2048; default=null                    |
| `server.trusted_proxies`   | `A13N_SERVER__TRUSTED_PROXIES`   | tableau de chaînes | default=[]                                      |
| `server.request_bytes`     | `A13N_SERVER__REQUEST_BYTES`     | entier             | minimum=1024; maximum=33554432; default=2097152 |
| `server.request_timeout`   | `A13N_SERVER__REQUEST_TIMEOUT`   | nombre             | maximum=60; exclusiveMinimum=0; default=10      |
| `server.readiness_timeout` | `A13N_SERVER__READINESS_TIMEOUT` | nombre             | maximum=30; exclusiveMinimum=0; default=2       |
| `server.shutdown_timeout`  | `A13N_SERVER__SHUTDOWN_TIMEOUT`  | entier             | minimum=1; maximum=300; default=15              |
| `server.tls_certificate`   | `A13N_SERVER__TLS_CERTIFICATE`   | chaîne ou null     | format="path"; default=null                     |
| `server.tls_key`           | `A13N_SERVER__TLS_KEY`           | chaîne ou null     | format="path"; default=null                     |

## `database`

| Paramètre                                     | Variable d’environnement                            | Type / choix | Contraintes et valeur par défaut                  |
| --------------------------------------------- | --------------------------------------------------- | ------------ | ------------------------------------------------- |
| `database.url`                                | `A13N_DATABASE__URL`                                | chaîne       | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `database.auto_migrate`                       | `A13N_DATABASE__AUTO_MIGRATE`                       | booléen      | default=true                                      |
| `database.auto_migrate_apps`                  | `A13N_DATABASE__AUTO_MIGRATE_APPS`                  | booléen      | default=true                                      |
| `database.pool_size`                          | `A13N_DATABASE__POOL_SIZE`                          | entier       | minimum=1; maximum=1024; default=32               |
| `database.connect_timeout`                    | `A13N_DATABASE__CONNECT_TIMEOUT`                    | entier       | minimum=1; maximum=60; default=5                  |
| `database.statement_timeout`                  | `A13N_DATABASE__STATEMENT_TIMEOUT`                  | entier       | minimum=1; maximum=300; default=10                |
| `database.migration_advisory_lock_timeout`    | `A13N_DATABASE__MIGRATION_ADVISORY_LOCK_TIMEOUT`    | entier       | minimum=1; maximum=3600; default=900              |
| `database.migration_lock_timeout`             | `A13N_DATABASE__MIGRATION_LOCK_TIMEOUT`             | entier       | minimum=1; maximum=60; default=3                  |
| `database.migration_statement_timeout`        | `A13N_DATABASE__MIGRATION_STATEMENT_TIMEOUT`        | entier       | minimum=1; maximum=3600; default=900              |
| `database.migration_idle_transaction_timeout` | `A13N_DATABASE__MIGRATION_IDLE_TRANSACTION_TIMEOUT` | entier       | minimum=1; maximum=300; default=30                |

## `objects`

| Paramètre                              | Variable d’environnement                     | Type / choix                      | Contraintes et valeur par défaut                  |
| -------------------------------------- | -------------------------------------------- | --------------------------------- | ------------------------------------------------- |
| `objects.backend`                      | `A13N_OBJECTS__BACKEND`                      | "local", "s3"                     | default="local"                                   |
| `objects.root`                         | `A13N_OBJECTS__ROOT`                         | chaîne                            | format="path"; default="var/service/objects"      |
| `objects.bucket`                       | `A13N_OBJECTS__BUCKET`                       | chaîne ou null                    | default=null                                      |
| `objects.prefix`                       | `A13N_OBJECTS__PREFIX`                       | chaîne                            | default=""                                        |
| `objects.endpoint_url`                 | `A13N_OBJECTS__ENDPOINT_URL`                 | chaîne ou null                    | default=null                                      |
| `objects.path_style`                   | `A13N_OBJECTS__PATH_STYLE`                   | booléen                           | default=false                                     |
| `objects.addressing_style`             | `A13N_OBJECTS__ADDRESSING_STYLE`             | "auto", "path", "virtual" ou null | default=null                                      |
| `objects.region`                       | `A13N_OBJECTS__REGION`                       | chaîne ou null                    | default=null                                      |
| `objects.access_key_id`                | `A13N_OBJECTS__ACCESS_KEY_ID`                | chaîne ou null                    | format="password"; default=null                   |
| `objects.secret_access_key`            | `A13N_OBJECTS__SECRET_ACCESS_KEY`            | chaîne ou null                    | format="password"; default=null                   |
| `objects.max_bytes`                    | `A13N_OBJECTS__MAX_BYTES`                    | entier                            | minimum=65536; maximum=67108864; default=16777216 |
| `objects.max_pool_connections`         | `A13N_OBJECTS__MAX_POOL_CONNECTIONS`         | entier                            | minimum=1; maximum=1024; default=32               |
| `objects.cleanup_max_pool_connections` | `A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS` | entier                            | minimum=1; maximum=1024; default=4                |
| `objects.timeout`                      | `A13N_OBJECTS__TIMEOUT`                      | nombre                            | maximum=60; exclusiveMinimum=0; default=5         |
| `objects.upload_bytes`                 | `A13N_OBJECTS__UPLOAD_BYTES`                 | entier                            | minimum=1; maximum=33554432; default=8388608      |
| `objects.upload_limit`                 | `A13N_OBJECTS__UPLOAD_LIMIT`                 | entier                            | minimum=1; maximum=1000; default=60               |
| `objects.upload_window_seconds`        | `A13N_OBJECTS__UPLOAD_WINDOW_SECONDS`        | entier                            | minimum=1; maximum=3600; default=60               |

## `object_store`

| Paramètre                            | Variable d’environnement                   | Type / choix | Contraintes et valeur par défaut  |
| ------------------------------------ | ------------------------------------------ | ------------ | --------------------------------- |
| `object_store.temporary_ttl_seconds` | `A13N_OBJECT_STORE__TEMPORARY_TTL_SECONDS` | nombre       | exclusiveMinimum=0; default=86400 |
| `object_store.max_temporary_objects` | `A13N_OBJECT_STORE__MAX_TEMPORARY_OBJECTS` | entier       | minimum=1; default=32             |
| `object_store.max_temporary_bytes`   | `A13N_OBJECT_STORE__MAX_TEMPORARY_BYTES`   | entier       | minimum=1; default=67108864       |

## `redis`

| Paramètre       | Variable d’environnement | Type / choix | Contraintes et valeur par défaut                  |
| --------------- | ------------------------ | ------------ | ------------------------------------------------- |
| `redis.url`     | `A13N_REDIS__URL`        | chaîne       | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `redis.timeout` | `A13N_REDIS__TIMEOUT`    | nombre       | maximum=30; exclusiveMinimum=0; default=2         |

## `auth`

| Paramètre                        | Variable d’environnement                              | Type / choix      | Contraintes et valeur par défaut              |
| -------------------------------- | ----------------------------------------------------- | ----------------- | --------------------------------------------- |
| `auth.password_enabled`          | `A13N_AUTH__PASSWORD_ENABLED`                         | booléen           | default=true                                  |
| `auth.oidc.providers`            | `A13N_AUTH__OIDC` (champ JSON `providers`)            | objet             | —                                             |
| `auth.oidc.defaults`             | `A13N_AUTH__OIDC` (champ JSON `defaults`)             | tableau d’objets  | —                                             |
| `auth.oidc.session_seconds`      | `A13N_AUTH__OIDC` (champ JSON `session_seconds`)      | entier            | minimum=60; maximum=604800; default=43200     |
| `auth.oidc.start_limit`          | `A13N_AUTH__OIDC` (champ JSON `start_limit`)          | entier            | minimum=1; maximum=1000; default=30           |
| `auth.oidc.start_window_seconds` | `A13N_AUTH__OIDC` (champ JSON `start_window_seconds`) | entier            | minimum=1; maximum=3600; default=60           |
| `auth.session_seconds`           | `A13N_AUTH__SESSION_SECONDS`                          | entier            | minimum=60; maximum=604800; default=43200     |
| `auth.login_limit`               | `A13N_AUTH__LOGIN_LIMIT`                              | entier            | minimum=1; maximum=1000; default=10           |
| `auth.login_window_seconds`      | `A13N_AUTH__LOGIN_WINDOW_SECONDS`                     | entier            | minimum=1; maximum=3600; default=60           |
| `auth.invitation_seconds`        | `A13N_AUTH__INVITATION_SECONDS`                       | entier            | minimum=3600; maximum=2592000; default=604800 |
| `auth.link_seconds`              | `A13N_AUTH__LINK_SECONDS`                             | entier            | minimum=300; maximum=86400; default=3600      |
| `auth.expiry_scan_seconds`       | `A13N_AUTH__EXPIRY_SCAN_SECONDS`                      | nombre            | maximum=3600; exclusiveMinimum=0; default=60  |
| `auth.mail.smtp_host`            | `A13N_AUTH__MAIL` (champ JSON `smtp_host`)            | chaîne ou null    | maxLength=253; default=null                   |
| `auth.mail.smtp_port`            | `A13N_AUTH__MAIL` (champ JSON `smtp_port`)            | entier            | minimum=1; maximum=65535; default=587         |
| `auth.mail.smtp_security`        | `A13N_AUTH__MAIL` (champ JSON `smtp_security`)        | "starttls", "tls" | default="starttls"                            |
| `auth.mail.smtp_username`        | `A13N_AUTH__MAIL` (champ JSON `smtp_username`)        | chaîne ou null    | maxLength=320; default=null                   |
| `auth.mail.smtp_password`        | `A13N_AUTH__MAIL` (champ JSON `smtp_password`)        | chaîne ou null    | format="password"; default=null               |
| `auth.mail.sender`               | `A13N_AUTH__MAIL` (champ JSON `sender`)               | chaîne ou null    | maxLength=320; default=null                   |
| `auth.mail.timeout`              | `A13N_AUTH__MAIL` (champ JSON `timeout`)              | nombre            | maximum=60; exclusiveMinimum=0; default=10    |

## `encryption`

| Paramètre                  | Variable d’environnement         | Type / choix   | Contraintes et valeur par défaut         |
| -------------------------- | -------------------------------- | -------------- | ---------------------------------------- |
| `encryption.active_key_id` | `A13N_ENCRYPTION__ACTIVE_KEY_ID` | chaîne ou null | minLength=1; maxLength=128; default=null |
| `encryption.keys`          | `A13N_ENCRYPTION__KEYS`          | objet          | —                                        |
| `encryption.key_file`      | `A13N_ENCRYPTION__KEY_FILE`      | chaîne ou null | format="path"; default=null              |

## `control`

| Paramètre                             | Variable d’environnement                    | Type / choix     | Contraintes et valeur par défaut                |
| ------------------------------------- | ------------------------------------------- | ---------------- | ----------------------------------------------- |
| `control.realtime_ice_servers`        | `A13N_CONTROL__REALTIME_ICE_SERVERS`        | tableau d’objets | default=[]                                      |
| `control.update_notices_enabled`      | `A13N_CONTROL__UPDATE_NOTICES_ENABLED`      | booléen          | default=true                                    |
| `control.scan_seconds`                | `A13N_CONTROL__SCAN_SECONDS`                | nombre           | maximum=60; exclusiveMinimum=0; default=1       |
| `control.sweep_batch`                 | `A13N_CONTROL__SWEEP_BATCH`                 | entier           | minimum=1; maximum=10000; default=100           |
| `control.inbox_count`                 | `A13N_CONTROL__INBOX_COUNT`                 | entier           | minimum=1; maximum=10000; default=128           |
| `control.inbox_bytes`                 | `A13N_CONTROL__INBOX_BYTES`                 | entier           | minimum=1024; maximum=16777216; default=2097152 |
| `control.browser_control_min_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MIN_SECONDS` | entier           | minimum=1; default=60                           |
| `control.browser_control_max_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MAX_SECONDS` | entier           | minimum=1; maximum=31536000; default=3600       |
| `control.browser_control_seconds`     | `A13N_CONTROL__BROWSER_CONTROL_SECONDS`     | entier           | minimum=1; default=300                          |
| `control.browser_notice_seconds`      | `A13N_CONTROL__BROWSER_NOTICE_SECONDS`      | entier           | minimum=60; maximum=604800; default=86400       |
| `control.desktop_control_min_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MIN_SECONDS` | entier           | minimum=1; default=60                           |
| `control.desktop_control_max_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MAX_SECONDS` | entier           | minimum=1; maximum=31536000; default=3600       |
| `control.desktop_control_seconds`     | `A13N_CONTROL__DESKTOP_CONTROL_SECONDS`     | entier           | minimum=1; default=300                          |
| `control.desktop_notice_seconds`      | `A13N_CONTROL__DESKTOP_NOTICE_SECONDS`      | entier           | minimum=60; maximum=604800; default=86400       |
| `control.subscriptions`               | `A13N_CONTROL__SUBSCRIPTIONS`               | entier           | minimum=1; maximum=1000; default=32             |
| `control.max_agent_skills`            | `A13N_CONTROL__MAX_AGENT_SKILLS`            | entier           | minimum=1; maximum=10000; default=2048          |
| `control.webhook_timeout`             | `A13N_CONTROL__WEBHOOK_TIMEOUT`             | nombre           | maximum=30; exclusiveMinimum=0; default=10      |
| `control.import_timeout`              | `A13N_CONTROL__IMPORT_TIMEOUT`              | nombre           | maximum=120; exclusiveMinimum=0; default=30     |
| `control.stream_refresh_seconds`      | `A13N_CONTROL__STREAM_REFRESH_SECONDS`      | nombre           | maximum=60; exclusiveMinimum=0; default=2       |

## `schedules`

| Paramètre                         | Variable d’environnement                | Type / choix | Contraintes et valeur par défaut           |
| --------------------------------- | --------------------------------------- | ------------ | ------------------------------------------ |
| `schedules.scan_seconds`          | `A13N_SCHEDULES__SCAN_SECONDS`          | nombre       | maximum=300; exclusiveMinimum=0; default=5 |
| `schedules.batch`                 | `A13N_SCHEDULES__BATCH`                 | entier       | minimum=1; maximum=1000; default=100       |
| `schedules.max_per_workspace`     | `A13N_SCHEDULES__MAX_PER_WORKSPACE`     | entier       | minimum=1; maximum=100000; default=1000    |
| `schedules.dispatch_max_attempts` | `A13N_SCHEDULES__DISPATCH_MAX_ATTEMPTS` | entier       | minimum=1; maximum=20; default=5           |

## `outbox`

| Paramètre                                     | Variable d’environnement                                           | Type / choix | Contraintes et valeur par défaut               |
| --------------------------------------------- | ------------------------------------------------------------------ | ------------ | ---------------------------------------------- |
| `outbox.purge_interval_seconds`               | `A13N_OUTBOX__PURGE_INTERVAL_SECONDS`                              | nombre       | maximum=3600; exclusiveMinimum=0; default=60   |
| `outbox.purge_batch`                          | `A13N_OUTBOX__PURGE_BATCH`                                         | entier       | minimum=1; maximum=10000; default=1000         |
| `outbox.purge_budget_seconds`                 | `A13N_OUTBOX__PURGE_BUDGET_SECONDS`                                | nombre       | maximum=60; exclusiveMinimum=0; default=5      |
| `outbox.defaults.delivered_retention_seconds` | `A13N_OUTBOX__DEFAULTS` (champ JSON `delivered_retention_seconds`) | entier       | minimum=1; maximum=31536000; default=86400     |
| `outbox.defaults.dead_retention_seconds`      | `A13N_OUTBOX__DEFAULTS` (champ JSON `dead_retention_seconds`)      | entier       | minimum=1; maximum=31536000; default=1209600   |
| `outbox.defaults.max_attempts`                | `A13N_OUTBOX__DEFAULTS` (champ JSON `max_attempts`)                | entier       | minimum=1; maximum=100; default=12             |
| `outbox.defaults.batch`                       | `A13N_OUTBOX__DEFAULTS` (champ JSON `batch`)                       | entier       | minimum=1; maximum=1000; default=32            |
| `outbox.defaults.parallel`                    | `A13N_OUTBOX__DEFAULTS` (champ JSON `parallel`)                    | entier       | minimum=1; maximum=128; default=8              |
| `outbox.defaults.lease_seconds`               | `A13N_OUTBOX__DEFAULTS` (champ JSON `lease_seconds`)               | nombre       | minimum=10; maximum=600; default=60            |
| `outbox.defaults.backlog_count`               | `A13N_OUTBOX__DEFAULTS` (champ JSON `backlog_count`)               | entier       | minimum=1; maximum=1000000; default=10000      |
| `outbox.defaults.backlog_age_seconds`         | `A13N_OUTBOX__DEFAULTS` (champ JSON `backlog_age_seconds`)         | nombre       | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.defaults.backlog_alert_seconds`       | `A13N_OUTBOX__DEFAULTS` (champ JSON `backlog_alert_seconds`)       | nombre       | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.by_kind`                              | `A13N_OUTBOX__BY_KIND`                                             | objet        | —                                              |

## `worker`

| Paramètre                                       | Variable d’environnement                              | Type / choix | Contraintes et valeur par défaut                 |
| ----------------------------------------------- | ----------------------------------------------------- | ------------ | ------------------------------------------------ |
| `worker.realtime_slots`                         | `A13N_WORKER__REALTIME_SLOTS`                         | entier       | minimum=1; maximum=1024; default=8               |
| `worker.realtime_max_duration_seconds`          | `A13N_WORKER__REALTIME_MAX_DURATION_SECONDS`          | entier       | minimum=30; maximum=14400; default=1800          |
| `worker.realtime_idle_seconds`                  | `A13N_WORKER__REALTIME_IDLE_SECONDS`                  | entier       | minimum=0; maximum=3600; default=300             |
| `worker.realtime_call_limit`                    | `A13N_WORKER__REALTIME_CALL_LIMIT`                    | entier       | minimum=1; default=32                            |
| `worker.realtime_pcm_limit`                     | `A13N_WORKER__REALTIME_PCM_LIMIT`                     | entier       | minimum=1; default=8                             |
| `worker.realtime_accepted_limit`                | `A13N_WORKER__REALTIME_ACCEPTED_LIMIT`                | entier       | minimum=1; default=16                            |
| `worker.realtime_ticket_limit`                  | `A13N_WORKER__REALTIME_TICKET_LIMIT`                  | entier       | minimum=1; default=128                           |
| `worker.slots`                                  | `A13N_WORKER__SLOTS`                                  | entier       | minimum=1; maximum=1024; default=128             |
| `worker.max_attempts`                           | `A13N_WORKER__MAX_ATTEMPTS`                           | entier       | minimum=1; maximum=20; default=3                 |
| `worker.model_recovery_max_attempts`            | `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS`            | entier       | minimum=1; maximum=20; default=8                 |
| `worker.model_recovery_backoff_initial_seconds` | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_INITIAL_SECONDS` | nombre       | minimum=0; maximum=300; default=2.0              |
| `worker.model_recovery_backoff_max_seconds`     | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_MAX_SECONDS`     | nombre       | minimum=0; maximum=600; default=60.0             |
| `worker.lease_seconds`                          | `A13N_WORKER__LEASE_SECONDS`                          | entier       | minimum=3; maximum=300; default=30               |
| `worker.scan_seconds`                           | `A13N_WORKER__SCAN_SECONDS`                           | nombre       | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.authority_seconds`                      | `A13N_WORKER__AUTHORITY_SECONDS`                      | nombre       | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.drain_seconds`                          | `A13N_WORKER__DRAIN_SECONDS`                          | nombre       | maximum=300; exclusiveMinimum=0; default=10      |
| `worker.post_run_concurrency`                   | `A13N_WORKER__POST_RUN_CONCURRENCY`                   | entier       | minimum=1; maximum=1024; default=16              |
| `worker.post_run_seconds`                       | `A13N_WORKER__POST_RUN_SECONDS`                       | nombre       | maximum=300; exclusiveMinimum=0; default=30      |
| `worker.delivery_count`                         | `A13N_WORKER__DELIVERY_COUNT`                         | entier       | minimum=1; maximum=128; default=8                |
| `worker.delivery_bytes`                         | `A13N_WORKER__DELIVERY_BYTES`                         | entier       | minimum=1024; maximum=16777216; default=262144   |
| `worker.output_bytes`                           | `A13N_WORKER__OUTPUT_BYTES`                           | entier       | minimum=1024; maximum=16777216; default=1048576  |
| `worker.page_items`                             | `A13N_WORKER__PAGE_ITEMS`                             | entier       | minimum=16; maximum=4096; default=256            |
| `worker.page_bytes`                             | `A13N_WORKER__PAGE_BYTES`                             | entier       | minimum=65536; maximum=16777216; default=1048576 |
| `worker.content_bytes`                          | `A13N_WORKER__CONTENT_BYTES`                          | entier       | minimum=1024; maximum=16777216; default=65536    |
| `worker.compression_level`                      | `A13N_WORKER__COMPRESSION_LEVEL`                      | entier       | minimum=1; maximum=19; default=3                 |
| `worker.stream_length`                          | `A13N_WORKER__STREAM_LENGTH`                          | entier       | minimum=16; maximum=100000; default=10000        |
| `worker.stream_ttl`                             | `A13N_WORKER__STREAM_TTL`                             | entier       | minimum=1; maximum=86400; default=600            |
| `worker.stream_coalesce_seconds`                | `A13N_WORKER__STREAM_COALESCE_SECONDS`                | nombre       | minimum=0; maximum=1; default=0.1                |
| `worker.stream_trim_seconds`                    | `A13N_WORKER__STREAM_TRIM_SECONDS`                    | nombre       | minimum=0; maximum=600; default=10               |
| `worker.child_depth`                            | `A13N_WORKER__CHILD_DEPTH`                            | entier       | minimum=0; maximum=16; default=4                 |
| `worker.child_count`                            | `A13N_WORKER__CHILD_COUNT`                            | entier       | minimum=0; maximum=256; default=16               |

## `tool_executions`

| Paramètre                                     | Variable d’environnement                            | Type / choix | Contraintes et valeur par défaut            |
| --------------------------------------------- | --------------------------------------------------- | ------------ | ------------------------------------------- |
| `tool_executions.max_active`                  | `A13N_TOOL_EXECUTIONS__MAX_ACTIVE`                  | entier       | minimum=1; maximum=1024; default=64         |
| `tool_executions.foreground_wait_seconds`     | `A13N_TOOL_EXECUTIONS__FOREGROUND_WAIT_SECONDS`     | nombre       | minimum=0; maximum=300; default=5           |
| `tool_executions.delivered_retention_seconds` | `A13N_TOOL_EXECUTIONS__DELIVERED_RETENTION_SECONDS` | entier       | minimum=1; maximum=31536000; default=3600   |
| `tool_executions.max_retention_seconds`       | `A13N_TOOL_EXECUTIONS__MAX_RETENTION_SECONDS`       | entier       | minimum=1; maximum=31536000; default=86400  |
| `tool_executions.shutdown_grace_seconds`      | `A13N_TOOL_EXECUTIONS__SHUTDOWN_GRACE_SECONDS`      | nombre       | minimum=0; maximum=3600; default=300        |
| `tool_executions.finalization_seconds`        | `A13N_TOOL_EXECUTIONS__FINALIZATION_SECONDS`        | nombre       | maximum=300; exclusiveMinimum=0; default=10 |

## `run_search`

| Paramètre                         | Variable d’environnement                | Type / choix | Contraintes et valeur par défaut               |
| --------------------------------- | --------------------------------------- | ------------ | ---------------------------------------------- |
| `run_search.user_head_bytes`      | `A13N_RUN_SEARCH__USER_HEAD_BYTES`      | entier       | minimum=256; maximum=6144; default=6144        |
| `run_search.user_tail_bytes`      | `A13N_RUN_SEARCH__USER_TAIL_BYTES`      | entier       | minimum=256; maximum=2048; default=2048        |
| `run_search.assistant_head_bytes` | `A13N_RUN_SEARCH__ASSISTANT_HEAD_BYTES` | entier       | minimum=256; maximum=4096; default=4096        |
| `run_search.assistant_tail_bytes` | `A13N_RUN_SEARCH__ASSISTANT_TAIL_BYTES` | entier       | minimum=256; maximum=12288; default=12288      |
| `run_search.vector_bytes`         | `A13N_RUN_SEARCH__VECTOR_BYTES`         | entier       | minimum=393216; maximum=786432; default=524288 |
| `run_search.target_bytes`         | `A13N_RUN_SEARCH__TARGET_BYTES`         | entier       | minimum=327680; maximum=655360; default=393216 |
| `run_search.messages`             | `A13N_RUN_SEARCH__MESSAGES`             | entier       | minimum=8; maximum=4096; default=512           |

## `environments`

| Paramètre                                      | Variable d’environnement                             | Type / choix       | Contraintes et valeur par défaut              |
| ---------------------------------------------- | ---------------------------------------------------- | ------------------ | --------------------------------------------- |
| `environments.credential_sync_seconds`         | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_SECONDS`         | nombre             | maximum=300; exclusiveMinimum=0; default=10   |
| `environments.credential_sync_timeout_seconds` | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_TIMEOUT_SECONDS` | nombre             | maximum=60; exclusiveMinimum=0; default=10    |
| `environments.credential_sync_batch`           | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_BATCH`           | entier             | minimum=1; maximum=1000; default=128          |
| `environments.scan_seconds`                    | `A13N_ENVIRONMENTS__SCAN_SECONDS`                    | nombre             | maximum=300; exclusiveMinimum=0; default=5    |
| `environments.batch`                           | `A13N_ENVIRONMENTS__BATCH`                           | entier             | minimum=1; maximum=1000; default=16           |
| `environments.operation_seconds`               | `A13N_ENVIRONMENTS__OPERATION_SECONDS`               | nombre             | maximum=3600; exclusiveMinimum=0; default=120 |
| `environments.renewal_seconds`                 | `A13N_ENVIRONMENTS__RENEWAL_SECONDS`                 | nombre             | maximum=60; exclusiveMinimum=0; default=20    |
| `environments.wait_seconds`                    | `A13N_ENVIRONMENTS__WAIT_SECONDS`                    | nombre             | maximum=3600; exclusiveMinimum=0; default=300 |
| `environments.managed_count`                   | `A13N_ENVIRONMENTS__MANAGED_COUNT`                   | entier             | minimum=1; maximum=100000; default=100        |
| `environments.docker_host`                     | `A13N_ENVIRONMENTS__DOCKER_HOST`                     | chaîne ou null     | minLength=1; maxLength=2048; default=null     |
| `environments.docker_mount_roots`              | `A13N_ENVIRONMENTS__DOCKER_MOUNT_ROOTS`              | tableau de chaînes | maxItems=64; default=[]                       |
| `environments.kubernetes_clusters`             | `A13N_ENVIRONMENTS__KUBERNETES_CLUSTERS`             | objet              | —                                             |

## `client_environments`

| Paramètre                                     | Variable d’environnement                            | Type / choix | Contraintes et valeur par défaut                |
| --------------------------------------------- | --------------------------------------------------- | ------------ | ----------------------------------------------- |
| `client_environments.transfer_seconds`        | `A13N_CLIENT_ENVIRONMENTS__TRANSFER_SECONDS`        | nombre       | maximum=1800; exclusiveMinimum=0; default=120   |
| `client_environments.max_connections`         | `A13N_CLIENT_ENVIRONMENTS__MAX_CONNECTIONS`         | entier       | minimum=1; maximum=10000; default=128           |
| `client_environments.max_sessions`            | `A13N_CLIENT_ENVIRONMENTS__MAX_SESSIONS`            | entier       | minimum=1; maximum=10000; default=256           |
| `client_environments.initialization_seconds`  | `A13N_CLIENT_ENVIRONMENTS__INITIALIZATION_SECONDS`  | nombre       | maximum=60; exclusiveMinimum=0; default=10      |
| `client_environments.heartbeat_seconds`       | `A13N_CLIENT_ENVIRONMENTS__HEARTBEAT_SECONDS`       | nombre       | maximum=60; exclusiveMinimum=0; default=5       |
| `client_environments.allow_loopback_ws`       | `A13N_CLIENT_ENVIRONMENTS__ALLOW_LOOPBACK_WS`       | booléen      | default=false                                   |
| `client_environments.max_requests`            | `A13N_CLIENT_ENVIRONMENTS__MAX_REQUESTS`            | entier       | minimum=1; maximum=10000; default=128           |
| `client_environments.message_bytes`           | `A13N_CLIENT_ENVIRONMENTS__MESSAGE_BYTES`           | entier       | minimum=4096; maximum=33554432; default=4194304 |
| `client_environments.request_seconds`         | `A13N_CLIENT_ENVIRONMENTS__REQUEST_SECONDS`         | nombre       | maximum=3600; exclusiveMinimum=5; default=60    |
| `client_environments.response_margin_seconds` | `A13N_CLIENT_ENVIRONMENTS__RESPONSE_MARGIN_SECONDS` | nombre       | maximum=30; exclusiveMinimum=0; default=2       |

## `browsers`

| Paramètre                      | Variable d’environnement             | Type / choix   | Contraintes et valeur par défaut              |
| ------------------------------ | ------------------------------------ | -------------- | --------------------------------------------- |
| `browsers.operation_seconds`   | `A13N_BROWSERS__OPERATION_SECONDS`   | nombre         | maximum=3600; exclusiveMinimum=0; default=120 |
| `browsers.root`                | `A13N_BROWSERS__ROOT`                | chaîne ou null | format="path"; default=null                   |
| `browsers.native_enabled`      | `A13N_BROWSERS__NATIVE_ENABLED`      | booléen        | default=false                                 |
| `browsers.native_chromium`     | `A13N_BROWSERS__NATIVE_CHROMIUM`     | chaîne         | default="chromium"                            |
| `browsers.kubernetes_clusters` | `A13N_BROWSERS__KUBERNETES_CLUSTERS` | objet          | —                                             |
| `browsers.docker_host`         | `A13N_BROWSERS__DOCKER_HOST`         | chaîne ou null | default=null                                  |

## `provisioning`

| Paramètre                          | Variable d’environnement                                | Type / choix          | Contraintes et valeur par défaut                                                                                                                                                       |
| ---------------------------------- | ------------------------------------------------------- | --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `provisioning.local.enabled`       | `A13N_PROVISIONING__LOCAL` (champ JSON `enabled`)       | booléen               | default=false                                                                                                                                                                          |
| `provisioning.local.root`          | `A13N_PROVISIONING__LOCAL` (champ JSON `root`)          | chaîne ou null        | format="path"; default=null                                                                                                                                                            |
| `provisioning.docker.enabled`      | `A13N_PROVISIONING__DOCKER` (champ JSON `enabled`)      | booléen               | default=false                                                                                                                                                                          |
| `provisioning.docker.image`        | `A13N_PROVISIONING__DOCKER` (champ JSON `image`)        | chaîne ou null        | minLength=1; maxLength=1024; default=null                                                                                                                                              |
| `provisioning.docker.pull_policy`  | `A13N_PROVISIONING__DOCKER` (champ JSON `pull_policy`)  | "never", "if_missing" | default="if_missing"                                                                                                                                                                   |
| `provisioning.cloudflare.enabled`  | `A13N_PROVISIONING__CLOUDFLARE` (champ JSON `enabled`)  | booléen               | default=false                                                                                                                                                                          |
| `provisioning.cloudflare.wrangler` | `A13N_PROVISIONING__CLOUDFLARE` (champ JSON `wrangler`) | chaîne                | format="path"; default="/usr/local/bin/wrangler"                                                                                                                                       |
| `provisioning.cloudflare.regctl`   | `A13N_PROVISIONING__CLOUDFLARE` (champ JSON `regctl`)   | chaîne                | format="path"; default="/usr/local/bin/regctl"                                                                                                                                         |
| `provisioning.cloudflare.image`    | `A13N_PROVISIONING__CLOUDFLARE` (champ JSON `image`)    | chaîne                | `pattern="^ghcr\\.io/converge-ai-labs/a13n-sandbox(@sha256:[0-9a-f]{64}\|:[0-9]+\\.[0-9]+\\.[0-9]+(-rc\\.[0-9]+)?-slim)$"`; default="ghcr.io/converge-ai-labs/a13n-sandbox:1.2.0-slim" |

## `memory`

| Paramètre                     | Variable d’environnement                           | Type / choix   | Contraintes et valeur par défaut                    |
| ----------------------------- | -------------------------------------------------- | -------------- | --------------------------------------------------- |
| `memory.max_file_bytes`       | `A13N_MEMORY__MAX_FILE_BYTES`                      | entier         | minimum=1024; maximum=1048576; default=65536        |
| `memory.revisions_per_file`   | `A13N_MEMORY__REVISIONS_PER_FILE`                  | entier         | minimum=1; maximum=1000; default=10                 |
| `memory.max_total_bytes`      | `A13N_MEMORY__MAX_TOTAL_BYTES`                     | entier         | minimum=65536; maximum=1073741824; default=33554432 |
| `memory.mounts_per_thread`    | `A13N_MEMORY__MOUNTS_PER_THREAD`                   | entier         | minimum=1; maximum=32; default=8                    |
| `memory.guide_bytes`          | `A13N_MEMORY__GUIDE_BYTES`                         | entier         | minimum=256; maximum=65536; default=16384           |
| `memory.context_bytes`        | `A13N_MEMORY__CONTEXT_BYTES`                       | entier         | minimum=1024; maximum=1048576; default=32768        |
| `memory.always_load_bytes`    | `A13N_MEMORY__ALWAYS_LOAD_BYTES`                   | entier         | minimum=0; maximum=1048576; default=8192            |
| `memory.description_chars`    | `A13N_MEMORY__DESCRIPTION_CHARS`                   | entier         | minimum=1; maximum=1000; default=200                |
| `memory.frontmatter_bytes`    | `A13N_MEMORY__FRONTMATTER_BYTES`                   | entier         | minimum=128; maximum=16384; default=2048            |
| `memory.path_bytes`           | `A13N_MEMORY__PATH_BYTES`                          | entier         | minimum=16; maximum=1024; default=256               |
| `memory.write_retries`        | `A13N_MEMORY__WRITE_RETRIES`                       | entier         | minimum=0; maximum=10; default=3                    |
| `memory.recall_limit`         | `A13N_MEMORY__RECALL_LIMIT`                        | entier         | minimum=1; maximum=50; default=5                    |
| `memory.recall_bytes`         | `A13N_MEMORY__RECALL_BYTES`                        | entier         | minimum=512; maximum=65536; default=8192            |
| `memory.recall_seconds`       | `A13N_MEMORY__RECALL_SECONDS`                      | nombre         | maximum=30; exclusiveMinimum=0; default=2           |
| `memory.record_chars`         | `A13N_MEMORY__RECORD_CHARS`                        | entier         | minimum=1; maximum=8000; default=8000               |
| `memory.default_guide.record` | `A13N_MEMORY__DEFAULT_GUIDE` (champ JSON `record`) | chaîne ou null | maxLength=65536; default=null                       |

## `providers`

| Paramètre                                 | Variable d’environnement                                     | Type / choix                                                 | Contraintes et valeur par défaut                              |
| ----------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------------ | ------------------------------------------------------------- |
| `providers.auto_prompt_cache`             | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`                          | objet ou booléen ou "5m", "30m", "1h", "12h" ou "all", "off" | —                                                             |
| `providers.auto_prompt_cache.default`     | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (champ JSON `default`)   | booléen ou "5m", "30m", "1h", "12h" ou "all", "off"          | default=true                                                  |
| `providers.auto_prompt_cache.anthropic`   | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (champ JSON `anthropic`) | booléen ou "5m", "1h" ou "all", "off" ou null                | default=null                                                  |
| `providers.auto_prompt_cache.openai`      | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (champ JSON `openai`)    | booléen ou "30m", "12h" ou "all", "off" ou null              | default=null                                                  |
| `providers.forward_model_context_headers` | `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS`              | booléen                                                      | default=true                                                  |
| `providers.forward_mcp_context_headers`   | `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS`                | booléen                                                      | default=true                                                  |
| `providers.direct_tool_grants`            | `A13N_PROVIDERS__DIRECT_TOOL_GRANTS`                         | objet                                                        | —                                                             |
| `providers.http_origins`                  | `A13N_PROVIDERS__HTTP_ORIGINS`                               | tableau de chaînes                                           | default=[]                                                    |
| `providers.require_https`                 | `A13N_PROVIDERS__REQUIRE_HTTPS`                              | booléen                                                      | default=true                                                  |
| `providers.private_network_access`        | `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`                     | "deny", "allow_local"                                        | default="deny"                                                |
| `providers.return_urls`                   | `A13N_PROVIDERS__RETURN_URLS`                                | tableau de chaînes                                           | default=[]                                                    |
| `providers.mcp_servers`                   | `A13N_PROVIDERS__MCP_SERVERS`                                | tableau d’objets                                             | default=[]                                                    |
| `providers.flow_seconds`                  | `A13N_PROVIDERS__FLOW_SECONDS`                               | entier                                                       | minimum=30; maximum=1800; default=600                         |
| `providers.operation_seconds`             | `A13N_PROVIDERS__OPERATION_SECONDS`                          | nombre                                                       | minimum=2; maximum=30; default=10                             |
| `providers.operation_scan_seconds`        | `A13N_PROVIDERS__OPERATION_SCAN_SECONDS`                     | nombre                                                       | maximum=3600; exclusiveMinimum=0; default=30                  |
| `providers.discovery_ttl`                 | `A13N_PROVIDERS__DISCOVERY_TTL`                              | entier                                                       | minimum=1; maximum=86400; default=300                         |
| `providers.tool_call_seconds`             | `A13N_PROVIDERS__TOOL_CALL_SECONDS`                          | nombre                                                       | maximum=600; exclusiveMinimum=0; default=60                   |
| `providers.model_timeout`                 | `A13N_PROVIDERS__MODEL_TIMEOUT`                              | nombre                                                       | maximum=3600; exclusiveMinimum=0; default=300                 |
| `providers.response_bytes`                | `A13N_PROVIDERS__RESPONSE_BYTES`                             | entier                                                       | minimum=65536; maximum=268435456; default=16777216            |
| `providers.chatgpt_client_id`             | `A13N_PROVIDERS__CHATGPT_CLIENT_ID`                          | chaîne ou null                                               | minLength=1; maxLength=256; default=null                      |
| `providers.chatgpt_redirect_uri`          | `A13N_PROVIDERS__CHATGPT_REDIRECT_URI`                       | chaîne                                                       | maxLength=2048; default="http://127.0.0.1:1456/auth/callback" |
| `providers.google_ai_plan_client_id`      | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_ID`                   | chaîne ou null                                               | minLength=1; maxLength=256; default=null                      |
| `providers.google_ai_plan_client_secret`  | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_SECRET`               | chaîne ou null                                               | format="password"; default=null                               |
| `providers.google_ai_plan_redirect_uri`   | `A13N_PROVIDERS__GOOGLE_AI_PLAN_REDIRECT_URI`                | chaîne                                                       | default="http://127.0.0.1:1457/oauth2callback"                |

## `secrets`

| Paramètre                     | Variable d’environnement            | Type / choix       | Contraintes et valeur par défaut   |
| ----------------------------- | ----------------------------------- | ------------------ | ---------------------------------- |
| `secrets.allowed_origins`     | `A13N_SECRETS__ALLOWED_ORIGINS`     | tableau de chaînes | default=[]                         |
| `secrets.profiles`            | `A13N_SECRETS__PROFILES`            | objet              | —                                  |
| `secrets.refresh_seconds`     | `A13N_SECRETS__REFRESH_SECONDS`     | nombre ou null     | minimum=1; default=300.0           |
| `secrets.burst_cache_seconds` | `A13N_SECRETS__BURST_CACHE_SECONDS` | nombre             | minimum=0; default=5.0             |
| `secrets.operation_seconds`   | `A13N_SECRETS__OPERATION_SECONDS`   | nombre             | minimum=1; maximum=60; default=5.0 |

## `connector_events`

| Paramètre                                 | Variable d’environnement                        | Type / choix   | Contraintes et valeur par défaut              |
| ----------------------------------------- | ----------------------------------------------- | -------------- | --------------------------------------------- |
| `connector_events.public_url`             | `A13N_CONNECTOR_EVENTS__PUBLIC_URL`             | chaîne ou null | maxLength=2048; default=null                  |
| `connector_events.body_bytes`             | `A13N_CONNECTOR_EVENTS__BODY_BYTES`             | entier         | minimum=1024; maximum=1048576; default=262144 |
| `connector_events.pending_per_provider`   | `A13N_CONNECTOR_EVENTS__PENDING_PER_PROVIDER`   | entier         | minimum=1; maximum=1000000; default=10000     |
| `connector_events.unmatched_per_provider` | `A13N_CONNECTOR_EVENTS__UNMATCHED_PER_PROVIDER` | entier         | minimum=1; maximum=10000; default=100         |
| `connector_events.unmatched_seconds`      | `A13N_CONNECTOR_EVENTS__UNMATCHED_SECONDS`      | entier         | minimum=30; maximum=3600; default=300         |
| `connector_events.scan_seconds`           | `A13N_CONNECTOR_EVENTS__SCAN_SECONDS`           | nombre         | maximum=60; exclusiveMinimum=0; default=1     |
| `connector_events.batch`                  | `A13N_CONNECTOR_EVENTS__BATCH`                  | entier         | minimum=1; maximum=256; default=32            |
| `connector_events.max_attempts`           | `A13N_CONNECTOR_EVENTS__MAX_ATTEMPTS`           | entier         | minimum=1; maximum=100; default=10            |
| `connector_events.payload_days`           | `A13N_CONNECTOR_EVENTS__PAYLOAD_DAYS`           | entier         | minimum=1; maximum=365; default=7             |
| `connector_events.retention_days`         | `A13N_CONNECTOR_EVENTS__RETENTION_DAYS`         | entier         | minimum=1; maximum=3650; default=30           |

## `plugins`

| Paramètre                        | Variable d’environnement               | Type / choix       | Contraintes et valeur par défaut |
| -------------------------------- | -------------------------------------- | ------------------ | -------------------------------- |
| `plugins.keys`                   | `A13N_PLUGINS__KEYS`                   | tableau de chaînes | default=[]                       |
| `plugins.bootstrap_enabled_apps` | `A13N_PLUGINS__BOOTSTRAP_ENABLED_APPS` | tableau de chaînes | default=[]                       |

## `composer`

| Paramètre         | Variable d’environnement | Type / choix       | Contraintes et valeur par défaut                                                                                                                    |
| ----------------- | ------------------------ | ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `composer.models` | `A13N_COMPOSER__MODELS`  | tableau de chaînes | default=["claude-opus-5-6", "claude-sonnet-5-6", "gpt-5.6-luna", "claude-sonnet-5-5", "claude-sonnet-5", "deepseek-v4.1-flash", "gemini-3.8-flash"] |

## `telemetry`

| Paramètre                       | Variable d’environnement              | Type / choix                        | Contraintes et valeur par défaut                                |
| ------------------------------- | ------------------------------------- | ----------------------------------- | --------------------------------------------------------------- |
| `telemetry.log_level`           | `A13N_TELEMETRY__LOG_LEVEL`           | "DEBUG", "INFO", "WARNING", "ERROR" | default="INFO"                                                  |
| `telemetry.log_format`          | `A13N_TELEMETRY__LOG_FORMAT`          | "pretty", "json"                    | default="json"                                                  |
| `telemetry.log_stdout`          | `A13N_TELEMETRY__LOG_STDOUT`          | booléen                             | default=true                                                    |
| `telemetry.log_file`            | `A13N_TELEMETRY__LOG_FILE`            | chaîne ou null                      | format="path"; default=null                                     |
| `telemetry.log_file_max_mb`     | `A13N_TELEMETRY__LOG_FILE_MAX_MB`     | entier                              | minimum=1; maximum=10240; default=100                           |
| `telemetry.log_file_backups`    | `A13N_TELEMETRY__LOG_FILE_BACKUPS`    | entier                              | minimum=1; maximum=100; default=5                               |
| `telemetry.metrics_port`        | `A13N_TELEMETRY__METRICS_PORT`        | entier ou null                      | minimum=1; maximum=65535; default=null                          |
| `telemetry.trace_backend`       | `A13N_TELEMETRY__TRACE_BACKEND`       | "none", "langfuse", "logfire"       | default="none"                                                  |
| `telemetry.trace_url`           | `A13N_TELEMETRY__TRACE_URL`           | chaîne ou null                      | maxLength=2048; `pattern="^https?://[^\\s?#@]+$"`; default=null |
| `telemetry.trace_environment`   | `A13N_TELEMETRY__TRACE_ENVIRONMENT`   | chaîne ou null                      | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.trace_release`       | `A13N_TELEMETRY__TRACE_RELEASE`       | chaîne ou null                      | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.langfuse_project_id` | `A13N_TELEMETRY__LANGFUSE_PROJECT_ID` | chaîne ou null                      | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_public_key` | `A13N_TELEMETRY__LANGFUSE_PUBLIC_KEY` | chaîne ou null                      | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_secret_key` | `A13N_TELEMETRY__LANGFUSE_SECRET_KEY` | chaîne ou null                      | format="password"; default=null                                 |
| `telemetry.logfire_write_token` | `A13N_TELEMETRY__LOGFIRE_WRITE_TOKEN` | chaîne ou null                      | format="password"; default=null                                 |
| `telemetry.logfire_read_token`  | `A13N_TELEMETRY__LOGFIRE_READ_TOKEN`  | chaîne ou null                      | format="password"; default=null                                 |
| `telemetry.trace_content`       | `A13N_TELEMETRY__TRACE_CONTENT`       | "none", "standard", "full"          | default="standard"                                              |
| `telemetry.trace_query_timeout` | `A13N_TELEMETRY__TRACE_QUERY_TIMEOUT` | nombre                              | maximum=60; exclusiveMinimum=0; default=10                      |

## `monitoring`

| Paramètre                                  | Variable d’environnement                         | Type / choix   | Contraintes et valeur par défaut                 |
| ------------------------------------------ | ------------------------------------------------ | -------------- | ------------------------------------------------ |
| `monitoring.enabled`                       | `A13N_MONITORING__ENABLED`                       | booléen        | default=true                                     |
| `monitoring.allow_loopback_ws`             | `A13N_MONITORING__ALLOW_LOOPBACK_WS`             | booléen        | default=false                                    |
| `monitoring.max_devices`                   | `A13N_MONITORING__MAX_DEVICES`                   | entier         | minimum=1; maximum=512; default=64               |
| `monitoring.poll_seconds`                  | `A13N_MONITORING__POLL_SECONDS`                  | nombre         | minimum=5; maximum=60; default=10                |
| `monitoring.request_seconds`               | `A13N_MONITORING__REQUEST_SECONDS`               | nombre         | minimum=1; maximum=30; default=5                 |
| `monitoring.query_concurrency`             | `A13N_MONITORING__QUERY_CONCURRENCY`             | entier         | minimum=1; maximum=64; default=8                 |
| `monitoring.query_seconds`                 | `A13N_MONITORING__QUERY_SECONDS`                 | nombre         | minimum=1; maximum=30; default=5                 |
| `monitoring.query_bytes`                   | `A13N_MONITORING__QUERY_BYTES`                   | entier         | minimum=65536; maximum=16777216; default=4194304 |
| `monitoring.deployment_preset`             | `A13N_MONITORING__DEPLOYMENT_PRESET`             | objet ou null  | default=null                                     |
| `monitoring.deployment_query_bearer_token` | `A13N_MONITORING__DEPLOYMENT_QUERY_BEARER_TOKEN` | chaîne ou null | format="password"; default=null                  |
| `monitoring.collectors`                    | `A13N_MONITORING__COLLECTORS`                    | objet          | —                                                |
| `monitoring.collector_seconds`             | `A13N_MONITORING__COLLECTOR_SECONDS`             | nombre         | minimum=10; maximum=300; default=30              |
| `monitoring.collector_targets`             | `A13N_MONITORING__COLLECTOR_TARGETS`             | entier         | minimum=1; maximum=4096; default=512             |
