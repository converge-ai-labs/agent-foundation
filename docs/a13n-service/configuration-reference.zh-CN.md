---
title: Service 设置参考
sidebarTitle: 设置参考
description: Service 设置的每个字段，及其环境变量、类型、范围和默认值。
---

按配置节找到设置，再从对应行查阅 TOML 键或环境变量，以及接受的类型、范围和默认值。要准备完整的部署配置，请从[配置 Service](configuration.md)开始；该指南介绍优先级、角色与存储要求，以及跨字段校验。

例如，`server.port` 对应 TOML `[server]` 节中的 `port`，也可通过环境变量 `A13N_SERVER__PORT` 设置。标有 **JSON 字段**的行共用一个环境变量：将邮件设置组成 JSON 对象，赋给 `A13N_AUTH__MAIL`。环境变量会替换文件中对应字段的值；嵌套设置会替换整个对象。

这些表格描述当前源码版本的内置设置，密钥默认值已隐藏。下载 [Service 设置 JSON](/reference/service-settings.json) 可获取完整 schema，包括命名枚举和联合定义。发行版专有的扩展设置由该发行版文档介绍。

表格从 `Settings` 生成。贡献者修改定义后，应运行 `uv run --locked python scripts/docs/references.py` 重新生成英文参考，并同步翻译后的表格行。

## `server`

| 设置                       | 环境变量                         | 类型 / 选项   | 约束与默认值                                    |
| -------------------------- | -------------------------------- | ------------- | ----------------------------------------------- |
| `server.host`              | `A13N_SERVER__HOST`              | 字符串        | default="127.0.0.1"                             |
| `server.port`              | `A13N_SERVER__PORT`              | 整数          | minimum=1; maximum=65535; default=8000          |
| `server.public_url`        | `A13N_SERVER__PUBLIC_URL`        | 字符串        | maxLength=2048; default="http://127.0.0.1:8000" |
| `server.control_url`       | `A13N_SERVER__CONTROL_URL`       | 字符串或 null | maxLength=2048; default=null                    |
| `server.trusted_proxies`   | `A13N_SERVER__TRUSTED_PROXIES`   | 字符串数组    | default=[]                                      |
| `server.request_bytes`     | `A13N_SERVER__REQUEST_BYTES`     | 整数          | minimum=1024; maximum=33554432; default=2097152 |
| `server.request_timeout`   | `A13N_SERVER__REQUEST_TIMEOUT`   | 数值          | maximum=60; exclusiveMinimum=0; default=10      |
| `server.readiness_timeout` | `A13N_SERVER__READINESS_TIMEOUT` | 数值          | maximum=30; exclusiveMinimum=0; default=2       |
| `server.shutdown_timeout`  | `A13N_SERVER__SHUTDOWN_TIMEOUT`  | 整数          | minimum=1; maximum=300; default=15              |
| `server.tls_certificate`   | `A13N_SERVER__TLS_CERTIFICATE`   | 字符串或 null | format="path"; default=null                     |
| `server.tls_key`           | `A13N_SERVER__TLS_KEY`           | 字符串或 null | format="path"; default=null                     |

## `database`

| 设置                                          | 环境变量                                            | 类型 / 选项 | 约束与默认值                                      |
| --------------------------------------------- | --------------------------------------------------- | ----------- | ------------------------------------------------- |
| `database.url`                                | `A13N_DATABASE__URL`                                | 字符串      | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `database.auto_migrate`                       | `A13N_DATABASE__AUTO_MIGRATE`                       | 布尔值      | default=true                                      |
| `database.auto_migrate_apps`                  | `A13N_DATABASE__AUTO_MIGRATE_APPS`                  | 布尔值      | default=true                                      |
| `database.pool_size`                          | `A13N_DATABASE__POOL_SIZE`                          | 整数        | minimum=1; maximum=1024; default=32               |
| `database.connect_timeout`                    | `A13N_DATABASE__CONNECT_TIMEOUT`                    | 整数        | minimum=1; maximum=60; default=5                  |
| `database.statement_timeout`                  | `A13N_DATABASE__STATEMENT_TIMEOUT`                  | 整数        | minimum=1; maximum=300; default=10                |
| `database.migration_advisory_lock_timeout`    | `A13N_DATABASE__MIGRATION_ADVISORY_LOCK_TIMEOUT`    | 整数        | minimum=1; maximum=3600; default=900              |
| `database.migration_lock_timeout`             | `A13N_DATABASE__MIGRATION_LOCK_TIMEOUT`             | 整数        | minimum=1; maximum=60; default=3                  |
| `database.migration_statement_timeout`        | `A13N_DATABASE__MIGRATION_STATEMENT_TIMEOUT`        | 整数        | minimum=1; maximum=3600; default=900              |
| `database.migration_idle_transaction_timeout` | `A13N_DATABASE__MIGRATION_IDLE_TRANSACTION_TIMEOUT` | 整数        | minimum=1; maximum=300; default=30                |

## `objects`

| 设置                                   | 环境变量                                     | 类型 / 选项                       | 约束与默认值                                      |
| -------------------------------------- | -------------------------------------------- | --------------------------------- | ------------------------------------------------- |
| `objects.backend`                      | `A13N_OBJECTS__BACKEND`                      | "local", "s3"                     | default="local"                                   |
| `objects.root`                         | `A13N_OBJECTS__ROOT`                         | 字符串                            | format="path"; default="var/service/objects"      |
| `objects.bucket`                       | `A13N_OBJECTS__BUCKET`                       | 字符串或 null                     | default=null                                      |
| `objects.prefix`                       | `A13N_OBJECTS__PREFIX`                       | 字符串                            | default=""                                        |
| `objects.endpoint_url`                 | `A13N_OBJECTS__ENDPOINT_URL`                 | 字符串或 null                     | default=null                                      |
| `objects.path_style`                   | `A13N_OBJECTS__PATH_STYLE`                   | 布尔值                            | default=false                                     |
| `objects.addressing_style`             | `A13N_OBJECTS__ADDRESSING_STYLE`             | "auto", "path", "virtual" 或 null | default=null                                      |
| `objects.region`                       | `A13N_OBJECTS__REGION`                       | 字符串或 null                     | default=null                                      |
| `objects.access_key_id`                | `A13N_OBJECTS__ACCESS_KEY_ID`                | 字符串或 null                     | format="password"; default=null                   |
| `objects.secret_access_key`            | `A13N_OBJECTS__SECRET_ACCESS_KEY`            | 字符串或 null                     | format="password"; default=null                   |
| `objects.max_bytes`                    | `A13N_OBJECTS__MAX_BYTES`                    | 整数                              | minimum=65536; maximum=67108864; default=16777216 |
| `objects.max_pool_connections`         | `A13N_OBJECTS__MAX_POOL_CONNECTIONS`         | 整数                              | minimum=1; maximum=1024; default=32               |
| `objects.cleanup_max_pool_connections` | `A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS` | 整数                              | minimum=1; maximum=1024; default=4                |
| `objects.timeout`                      | `A13N_OBJECTS__TIMEOUT`                      | 数值                              | maximum=60; exclusiveMinimum=0; default=5         |
| `objects.upload_bytes`                 | `A13N_OBJECTS__UPLOAD_BYTES`                 | 整数                              | minimum=1; maximum=33554432; default=8388608      |
| `objects.upload_limit`                 | `A13N_OBJECTS__UPLOAD_LIMIT`                 | 整数                              | minimum=1; maximum=1000; default=60               |
| `objects.upload_window_seconds`        | `A13N_OBJECTS__UPLOAD_WINDOW_SECONDS`        | 整数                              | minimum=1; maximum=3600; default=60               |

## `object_store`

| 设置                                 | 环境变量                                   | 类型 / 可选值 | 约束与默认值                      |
| ------------------------------------ | ------------------------------------------ | ------------- | --------------------------------- |
| `object_store.temporary_ttl_seconds` | `A13N_OBJECT_STORE__TEMPORARY_TTL_SECONDS` | 数值          | exclusiveMinimum=0; default=86400 |
| `object_store.max_temporary_objects` | `A13N_OBJECT_STORE__MAX_TEMPORARY_OBJECTS` | 整数          | minimum=1; default=32             |
| `object_store.max_temporary_bytes`   | `A13N_OBJECT_STORE__MAX_TEMPORARY_BYTES`   | 整数          | minimum=1; default=67108864       |

## `redis`

| 设置            | 环境变量              | 类型 / 选项 | 约束与默认值                                      |
| --------------- | --------------------- | ----------- | ------------------------------------------------- |
| `redis.url`     | `A13N_REDIS__URL`     | 字符串      | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `redis.timeout` | `A13N_REDIS__TIMEOUT` | 数值        | maximum=30; exclusiveMinimum=0; default=2         |

## `auth`

| 设置                             | 环境变量                                              | 类型 / 选项       | 约束与默认值                                  |
| -------------------------------- | ----------------------------------------------------- | ----------------- | --------------------------------------------- |
| `auth.password_enabled`          | `A13N_AUTH__PASSWORD_ENABLED`                         | 布尔值            | default=true                                  |
| `auth.oidc.providers`            | `A13N_AUTH__OIDC`（JSON 字段 `providers`）            | 对象              | —                                             |
| `auth.oidc.defaults`             | `A13N_AUTH__OIDC`（JSON 字段 `defaults`）             | 对象数组          | —                                             |
| `auth.oidc.session_seconds`      | `A13N_AUTH__OIDC`（JSON 字段 `session_seconds`）      | 整数              | minimum=60; maximum=604800; default=43200     |
| `auth.oidc.start_limit`          | `A13N_AUTH__OIDC`（JSON 字段 `start_limit`）          | 整数              | minimum=1; maximum=1000; default=30           |
| `auth.oidc.start_window_seconds` | `A13N_AUTH__OIDC`（JSON 字段 `start_window_seconds`） | 整数              | minimum=1; maximum=3600; default=60           |
| `auth.session_seconds`           | `A13N_AUTH__SESSION_SECONDS`                          | 整数              | minimum=60; maximum=604800; default=43200     |
| `auth.login_limit`               | `A13N_AUTH__LOGIN_LIMIT`                              | 整数              | minimum=1; maximum=1000; default=10           |
| `auth.login_window_seconds`      | `A13N_AUTH__LOGIN_WINDOW_SECONDS`                     | 整数              | minimum=1; maximum=3600; default=60           |
| `auth.invitation_seconds`        | `A13N_AUTH__INVITATION_SECONDS`                       | 整数              | minimum=3600; maximum=2592000; default=604800 |
| `auth.link_seconds`              | `A13N_AUTH__LINK_SECONDS`                             | 整数              | minimum=300; maximum=86400; default=3600      |
| `auth.expiry_scan_seconds`       | `A13N_AUTH__EXPIRY_SCAN_SECONDS`                      | 数值              | maximum=3600; exclusiveMinimum=0; default=60  |
| `auth.mail.smtp_host`            | `A13N_AUTH__MAIL` (JSON 字段 `smtp_host`)             | 字符串或 null     | maxLength=253; default=null                   |
| `auth.mail.smtp_port`            | `A13N_AUTH__MAIL` (JSON 字段 `smtp_port`)             | 整数              | minimum=1; maximum=65535; default=587         |
| `auth.mail.smtp_security`        | `A13N_AUTH__MAIL` (JSON 字段 `smtp_security`)         | "starttls", "tls" | default="starttls"                            |
| `auth.mail.smtp_username`        | `A13N_AUTH__MAIL` (JSON 字段 `smtp_username`)         | 字符串或 null     | maxLength=320; default=null                   |
| `auth.mail.smtp_password`        | `A13N_AUTH__MAIL` (JSON 字段 `smtp_password`)         | 字符串或 null     | format="password"; default=null               |
| `auth.mail.sender`               | `A13N_AUTH__MAIL` (JSON 字段 `sender`)                | 字符串或 null     | maxLength=320; default=null                   |
| `auth.mail.timeout`              | `A13N_AUTH__MAIL` (JSON 字段 `timeout`)               | 数值              | maximum=60; exclusiveMinimum=0; default=10    |

## `encryption`

| 设置                       | 环境变量                         | 类型 / 选项   | 约束与默认值                             |
| -------------------------- | -------------------------------- | ------------- | ---------------------------------------- |
| `encryption.active_key_id` | `A13N_ENCRYPTION__ACTIVE_KEY_ID` | 字符串或 null | minLength=1; maxLength=128; default=null |
| `encryption.keys`          | `A13N_ENCRYPTION__KEYS`          | 对象          | —                                        |
| `encryption.key_file`      | `A13N_ENCRYPTION__KEY_FILE`      | 字符串或 null | format="path"; default=null              |

## `control`

| 设置                                  | 环境变量                                    | 类型 / 选项 | 约束与默认值                                    |
| ------------------------------------- | ------------------------------------------- | ----------- | ----------------------------------------------- |
| `control.realtime_ice_servers`        | `A13N_CONTROL__REALTIME_ICE_SERVERS`        | 对象数组    | default=[]                                      |
| `control.update_notices_enabled`      | `A13N_CONTROL__UPDATE_NOTICES_ENABLED`      | 布尔值      | default=true                                    |
| `control.scan_seconds`                | `A13N_CONTROL__SCAN_SECONDS`                | 数值        | maximum=60; exclusiveMinimum=0; default=1       |
| `control.sweep_batch`                 | `A13N_CONTROL__SWEEP_BATCH`                 | 整数        | minimum=1; maximum=10000; default=100           |
| `control.inbox_count`                 | `A13N_CONTROL__INBOX_COUNT`                 | 整数        | minimum=1; maximum=10000; default=128           |
| `control.inbox_bytes`                 | `A13N_CONTROL__INBOX_BYTES`                 | 整数        | minimum=1024; maximum=16777216; default=2097152 |
| `control.browser_control_min_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MIN_SECONDS` | 整数        | minimum=1; default=60                           |
| `control.browser_control_max_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MAX_SECONDS` | 整数        | minimum=1; maximum=31536000; default=3600       |
| `control.browser_control_seconds`     | `A13N_CONTROL__BROWSER_CONTROL_SECONDS`     | 整数        | minimum=1; default=300                          |
| `control.browser_notice_seconds`      | `A13N_CONTROL__BROWSER_NOTICE_SECONDS`      | 整数        | minimum=60; maximum=604800; default=86400       |
| `control.desktop_control_min_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MIN_SECONDS` | 整数        | minimum=1; default=60                           |
| `control.desktop_control_max_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MAX_SECONDS` | 整数        | minimum=1; maximum=31536000; default=3600       |
| `control.desktop_control_seconds`     | `A13N_CONTROL__DESKTOP_CONTROL_SECONDS`     | 整数        | minimum=1; default=300                          |
| `control.desktop_notice_seconds`      | `A13N_CONTROL__DESKTOP_NOTICE_SECONDS`      | 整数        | minimum=60; maximum=604800; default=86400       |
| `control.subscriptions`               | `A13N_CONTROL__SUBSCRIPTIONS`               | 整数        | minimum=1; maximum=1000; default=32             |
| `control.max_agent_skills`            | `A13N_CONTROL__MAX_AGENT_SKILLS`            | 整数        | minimum=1; maximum=10000; default=2048          |
| `control.webhook_timeout`             | `A13N_CONTROL__WEBHOOK_TIMEOUT`             | 数值        | maximum=30; exclusiveMinimum=0; default=10      |
| `control.import_timeout`              | `A13N_CONTROL__IMPORT_TIMEOUT`              | 数值        | maximum=120; exclusiveMinimum=0; default=30     |
| `control.stream_refresh_seconds`      | `A13N_CONTROL__STREAM_REFRESH_SECONDS`      | 数值        | maximum=60; exclusiveMinimum=0; default=2       |

## `schedules`

| 设置                              | 环境变量                                | 类型 / 选项 | 约束与默认值                               |
| --------------------------------- | --------------------------------------- | ----------- | ------------------------------------------ |
| `schedules.scan_seconds`          | `A13N_SCHEDULES__SCAN_SECONDS`          | 数值        | maximum=300; exclusiveMinimum=0; default=5 |
| `schedules.batch`                 | `A13N_SCHEDULES__BATCH`                 | 整数        | minimum=1; maximum=1000; default=100       |
| `schedules.max_per_workspace`     | `A13N_SCHEDULES__MAX_PER_WORKSPACE`     | 整数        | minimum=1; maximum=100000; default=1000    |
| `schedules.dispatch_max_attempts` | `A13N_SCHEDULES__DISPATCH_MAX_ATTEMPTS` | 整数        | minimum=1; maximum=20; default=5           |

## `outbox`

| 设置                                          | 环境变量                                                          | 类型 / 选项 | 约束与默认值                                   |
| --------------------------------------------- | ----------------------------------------------------------------- | ----------- | ---------------------------------------------- |
| `outbox.purge_interval_seconds`               | `A13N_OUTBOX__PURGE_INTERVAL_SECONDS`                             | 数值        | maximum=3600; exclusiveMinimum=0; default=60   |
| `outbox.purge_batch`                          | `A13N_OUTBOX__PURGE_BATCH`                                        | 整数        | minimum=1; maximum=10000; default=1000         |
| `outbox.purge_budget_seconds`                 | `A13N_OUTBOX__PURGE_BUDGET_SECONDS`                               | 数值        | maximum=60; exclusiveMinimum=0; default=5      |
| `outbox.defaults.delivered_retention_seconds` | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `delivered_retention_seconds`) | 整数        | minimum=1; maximum=31536000; default=86400     |
| `outbox.defaults.dead_retention_seconds`      | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `dead_retention_seconds`)      | 整数        | minimum=1; maximum=31536000; default=1209600   |
| `outbox.defaults.max_attempts`                | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `max_attempts`)                | 整数        | minimum=1; maximum=100; default=12             |
| `outbox.defaults.batch`                       | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `batch`)                       | 整数        | minimum=1; maximum=1000; default=32            |
| `outbox.defaults.parallel`                    | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `parallel`)                    | 整数        | minimum=1; maximum=128; default=8              |
| `outbox.defaults.lease_seconds`               | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `lease_seconds`)               | 数值        | minimum=10; maximum=600; default=60            |
| `outbox.defaults.backlog_count`               | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `backlog_count`)               | 整数        | minimum=1; maximum=1000000; default=10000      |
| `outbox.defaults.backlog_age_seconds`         | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `backlog_age_seconds`)         | 数值        | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.defaults.backlog_alert_seconds`       | `A13N_OUTBOX__DEFAULTS` (JSON 字段 `backlog_alert_seconds`)       | 数值        | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.by_kind`                              | `A13N_OUTBOX__BY_KIND`                                            | 对象        | —                                              |

## `worker`

| 设置                                            | 环境变量                                              | 类型 / 选项 | 约束与默认值                                     |
| ----------------------------------------------- | ----------------------------------------------------- | ----------- | ------------------------------------------------ |
| `worker.realtime_slots`                         | `A13N_WORKER__REALTIME_SLOTS`                         | 整数        | minimum=1; maximum=1024; default=8               |
| `worker.realtime_max_duration_seconds`          | `A13N_WORKER__REALTIME_MAX_DURATION_SECONDS`          | 整数        | minimum=30; maximum=14400; default=1800          |
| `worker.realtime_idle_seconds`                  | `A13N_WORKER__REALTIME_IDLE_SECONDS`                  | 整数        | minimum=0; maximum=3600; default=300             |
| `worker.realtime_call_limit`                    | `A13N_WORKER__REALTIME_CALL_LIMIT`                    | 整数        | minimum=1; default=32                            |
| `worker.realtime_pcm_limit`                     | `A13N_WORKER__REALTIME_PCM_LIMIT`                     | 整数        | minimum=1; default=8                             |
| `worker.realtime_accepted_limit`                | `A13N_WORKER__REALTIME_ACCEPTED_LIMIT`                | 整数        | minimum=1; default=16                            |
| `worker.realtime_ticket_limit`                  | `A13N_WORKER__REALTIME_TICKET_LIMIT`                  | 整数        | minimum=1; default=128                           |
| `worker.slots`                                  | `A13N_WORKER__SLOTS`                                  | 整数        | minimum=1; maximum=1024; default=128             |
| `worker.max_attempts`                           | `A13N_WORKER__MAX_ATTEMPTS`                           | 整数        | minimum=1; maximum=20; default=3                 |
| `worker.model_recovery_max_attempts`            | `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS`            | 整数        | minimum=1; maximum=20; default=8                 |
| `worker.model_recovery_backoff_initial_seconds` | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_INITIAL_SECONDS` | 数值        | minimum=0; maximum=300; default=2.0              |
| `worker.model_recovery_backoff_max_seconds`     | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_MAX_SECONDS`     | 数值        | minimum=0; maximum=600; default=60.0             |
| `worker.lease_seconds`                          | `A13N_WORKER__LEASE_SECONDS`                          | 整数        | minimum=3; maximum=300; default=30               |
| `worker.scan_seconds`                           | `A13N_WORKER__SCAN_SECONDS`                           | 数值        | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.authority_seconds`                      | `A13N_WORKER__AUTHORITY_SECONDS`                      | 数值        | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.drain_seconds`                          | `A13N_WORKER__DRAIN_SECONDS`                          | 数值        | maximum=300; exclusiveMinimum=0; default=10      |
| `worker.post_run_concurrency`                   | `A13N_WORKER__POST_RUN_CONCURRENCY`                   | 整数        | minimum=1; maximum=1024; default=16              |
| `worker.post_run_seconds`                       | `A13N_WORKER__POST_RUN_SECONDS`                       | 数值        | maximum=300; exclusiveMinimum=0; default=30      |
| `worker.delivery_count`                         | `A13N_WORKER__DELIVERY_COUNT`                         | 整数        | minimum=1; maximum=128; default=8                |
| `worker.delivery_bytes`                         | `A13N_WORKER__DELIVERY_BYTES`                         | 整数        | minimum=1024; maximum=16777216; default=262144   |
| `worker.output_bytes`                           | `A13N_WORKER__OUTPUT_BYTES`                           | 整数        | minimum=1024; maximum=16777216; default=1048576  |
| `worker.page_items`                             | `A13N_WORKER__PAGE_ITEMS`                             | 整数        | minimum=16; maximum=4096; default=256            |
| `worker.page_bytes`                             | `A13N_WORKER__PAGE_BYTES`                             | 整数        | minimum=65536; maximum=16777216; default=1048576 |
| `worker.content_bytes`                          | `A13N_WORKER__CONTENT_BYTES`                          | 整数        | minimum=1024; maximum=16777216; default=65536    |
| `worker.compression_level`                      | `A13N_WORKER__COMPRESSION_LEVEL`                      | 整数        | minimum=1; maximum=19; default=3                 |
| `worker.stream_length`                          | `A13N_WORKER__STREAM_LENGTH`                          | 整数        | minimum=16; maximum=100000; default=10000        |
| `worker.stream_ttl`                             | `A13N_WORKER__STREAM_TTL`                             | 整数        | minimum=1; maximum=86400; default=600            |
| `worker.stream_coalesce_seconds`                | `A13N_WORKER__STREAM_COALESCE_SECONDS`                | 数值        | minimum=0; maximum=1; default=0.1                |
| `worker.stream_trim_seconds`                    | `A13N_WORKER__STREAM_TRIM_SECONDS`                    | 数值        | minimum=0; maximum=600; default=10               |
| `worker.child_depth`                            | `A13N_WORKER__CHILD_DEPTH`                            | 整数        | minimum=0; maximum=16; default=4                 |
| `worker.child_count`                            | `A13N_WORKER__CHILD_COUNT`                            | 整数        | minimum=0; maximum=256; default=16               |

## `tool_executions`

| 设置                                          | 环境变量                                            | 类型 / 选项 | 约束与默认值                                |
| --------------------------------------------- | --------------------------------------------------- | ----------- | ------------------------------------------- |
| `tool_executions.max_active`                  | `A13N_TOOL_EXECUTIONS__MAX_ACTIVE`                  | 整数        | minimum=1; maximum=1024; default=64         |
| `tool_executions.foreground_wait_seconds`     | `A13N_TOOL_EXECUTIONS__FOREGROUND_WAIT_SECONDS`     | 数值        | minimum=0; maximum=300; default=5           |
| `tool_executions.delivered_retention_seconds` | `A13N_TOOL_EXECUTIONS__DELIVERED_RETENTION_SECONDS` | 整数        | minimum=1; maximum=31536000; default=3600   |
| `tool_executions.max_retention_seconds`       | `A13N_TOOL_EXECUTIONS__MAX_RETENTION_SECONDS`       | 整数        | minimum=1; maximum=31536000; default=86400  |
| `tool_executions.shutdown_grace_seconds`      | `A13N_TOOL_EXECUTIONS__SHUTDOWN_GRACE_SECONDS`      | 数值        | minimum=0; maximum=3600; default=300        |
| `tool_executions.finalization_seconds`        | `A13N_TOOL_EXECUTIONS__FINALIZATION_SECONDS`        | 数值        | maximum=300; exclusiveMinimum=0; default=10 |

## `run_search`

| 设置                              | 环境变量                                | 类型 / 选项 | 约束与默认值                                   |
| --------------------------------- | --------------------------------------- | ----------- | ---------------------------------------------- |
| `run_search.user_head_bytes`      | `A13N_RUN_SEARCH__USER_HEAD_BYTES`      | 整数        | minimum=256; maximum=6144; default=6144        |
| `run_search.user_tail_bytes`      | `A13N_RUN_SEARCH__USER_TAIL_BYTES`      | 整数        | minimum=256; maximum=2048; default=2048        |
| `run_search.assistant_head_bytes` | `A13N_RUN_SEARCH__ASSISTANT_HEAD_BYTES` | 整数        | minimum=256; maximum=4096; default=4096        |
| `run_search.assistant_tail_bytes` | `A13N_RUN_SEARCH__ASSISTANT_TAIL_BYTES` | 整数        | minimum=256; maximum=12288; default=12288      |
| `run_search.vector_bytes`         | `A13N_RUN_SEARCH__VECTOR_BYTES`         | 整数        | minimum=393216; maximum=786432; default=524288 |
| `run_search.target_bytes`         | `A13N_RUN_SEARCH__TARGET_BYTES`         | 整数        | minimum=327680; maximum=655360; default=393216 |
| `run_search.messages`             | `A13N_RUN_SEARCH__MESSAGES`             | 整数        | minimum=8; maximum=4096; default=512           |

## `environments`

| 设置                                           | 环境变量                                             | 类型 / 选项   | 约束与默认值                                  |
| ---------------------------------------------- | ---------------------------------------------------- | ------------- | --------------------------------------------- |
| `environments.credential_sync_seconds`         | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_SECONDS`         | 数值          | maximum=300; exclusiveMinimum=0; default=10   |
| `environments.credential_sync_timeout_seconds` | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_TIMEOUT_SECONDS` | 数值          | maximum=60; exclusiveMinimum=0; default=10    |
| `environments.credential_sync_batch`           | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_BATCH`           | 整数          | minimum=1; maximum=1000; default=128          |
| `environments.scan_seconds`                    | `A13N_ENVIRONMENTS__SCAN_SECONDS`                    | 数值          | maximum=300; exclusiveMinimum=0; default=5    |
| `environments.batch`                           | `A13N_ENVIRONMENTS__BATCH`                           | 整数          | minimum=1; maximum=1000; default=16           |
| `environments.operation_seconds`               | `A13N_ENVIRONMENTS__OPERATION_SECONDS`               | 数值          | maximum=3600; exclusiveMinimum=0; default=120 |
| `environments.renewal_seconds`                 | `A13N_ENVIRONMENTS__RENEWAL_SECONDS`                 | 数值          | maximum=60; exclusiveMinimum=0; default=20    |
| `environments.wait_seconds`                    | `A13N_ENVIRONMENTS__WAIT_SECONDS`                    | 数值          | maximum=3600; exclusiveMinimum=0; default=300 |
| `environments.managed_count`                   | `A13N_ENVIRONMENTS__MANAGED_COUNT`                   | 整数          | minimum=1; maximum=100000; default=100        |
| `environments.docker_host`                     | `A13N_ENVIRONMENTS__DOCKER_HOST`                     | 字符串或 null | minLength=1; maxLength=2048; default=null     |
| `environments.docker_mount_roots`              | `A13N_ENVIRONMENTS__DOCKER_MOUNT_ROOTS`              | 字符串数组    | maxItems=64; default=[]                       |
| `environments.kubernetes_clusters`             | `A13N_ENVIRONMENTS__KUBERNETES_CLUSTERS`             | 对象          | —                                             |

## `client_environments`

| 设置                                          | 环境变量                                            | 类型 / 选项 | 约束与默认值                                    |
| --------------------------------------------- | --------------------------------------------------- | ----------- | ----------------------------------------------- |
| `client_environments.transfer_seconds`        | `A13N_CLIENT_ENVIRONMENTS__TRANSFER_SECONDS`        | 数值        | maximum=1800; exclusiveMinimum=0; default=120   |
| `client_environments.max_connections`         | `A13N_CLIENT_ENVIRONMENTS__MAX_CONNECTIONS`         | 整数        | minimum=1; maximum=10000; default=128           |
| `client_environments.max_sessions`            | `A13N_CLIENT_ENVIRONMENTS__MAX_SESSIONS`            | 整数        | minimum=1; maximum=10000; default=256           |
| `client_environments.initialization_seconds`  | `A13N_CLIENT_ENVIRONMENTS__INITIALIZATION_SECONDS`  | 数值        | maximum=60; exclusiveMinimum=0; default=10      |
| `client_environments.heartbeat_seconds`       | `A13N_CLIENT_ENVIRONMENTS__HEARTBEAT_SECONDS`       | 数值        | maximum=60; exclusiveMinimum=0; default=5       |
| `client_environments.allow_loopback_ws`       | `A13N_CLIENT_ENVIRONMENTS__ALLOW_LOOPBACK_WS`       | 布尔值      | default=false                                   |
| `client_environments.max_requests`            | `A13N_CLIENT_ENVIRONMENTS__MAX_REQUESTS`            | 整数        | minimum=1; maximum=10000; default=128           |
| `client_environments.message_bytes`           | `A13N_CLIENT_ENVIRONMENTS__MESSAGE_BYTES`           | 整数        | minimum=4096; maximum=33554432; default=4194304 |
| `client_environments.request_seconds`         | `A13N_CLIENT_ENVIRONMENTS__REQUEST_SECONDS`         | 数值        | maximum=3600; exclusiveMinimum=5; default=60    |
| `client_environments.response_margin_seconds` | `A13N_CLIENT_ENVIRONMENTS__RESPONSE_MARGIN_SECONDS` | 数值        | maximum=30; exclusiveMinimum=0; default=2       |

## `browsers`

| 设置                           | 环境变量                             | 类型 / 选项   | 约束与默认值                                  |
| ------------------------------ | ------------------------------------ | ------------- | --------------------------------------------- |
| `browsers.operation_seconds`   | `A13N_BROWSERS__OPERATION_SECONDS`   | 数字          | maximum=3600; exclusiveMinimum=0; default=120 |
| `browsers.root`                | `A13N_BROWSERS__ROOT`                | 字符串或 null | format="path"; default=null                   |
| `browsers.native_enabled`      | `A13N_BROWSERS__NATIVE_ENABLED`      | 布尔值        | default=false                                 |
| `browsers.native_chromium`     | `A13N_BROWSERS__NATIVE_CHROMIUM`     | 字符串        | default="chromium"                            |
| `browsers.kubernetes_clusters` | `A13N_BROWSERS__KUBERNETES_CLUSTERS` | 对象          | —                                             |
| `browsers.docker_host`         | `A13N_BROWSERS__DOCKER_HOST`         | 字符串或 null | default=null                                  |

## `provisioning`

| 设置                               | 环境变量                                                | 类型 / 选项           | 约束与默认值                                                                                                                                                                           |
| ---------------------------------- | ------------------------------------------------------- | --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `provisioning.local.enabled`       | `A13N_PROVISIONING__LOCAL` (JSON 字段 `enabled`)        | 布尔值                | default=false                                                                                                                                                                          |
| `provisioning.local.root`          | `A13N_PROVISIONING__LOCAL` (JSON 字段 `root`)           | 字符串或 null         | format="path"; default=null                                                                                                                                                            |
| `provisioning.docker.enabled`      | `A13N_PROVISIONING__DOCKER` (JSON 字段 `enabled`)       | 布尔值                | default=false                                                                                                                                                                          |
| `provisioning.docker.image`        | `A13N_PROVISIONING__DOCKER` (JSON 字段 `image`)         | 字符串或 null         | minLength=1; maxLength=1024; default=null                                                                                                                                              |
| `provisioning.docker.pull_policy`  | `A13N_PROVISIONING__DOCKER` (JSON 字段 `pull_policy`)   | "never", "if_missing" | default="if_missing"                                                                                                                                                                   |
| `provisioning.cloudflare.enabled`  | `A13N_PROVISIONING__CLOUDFLARE` (JSON field `enabled`)  | 布尔值                | default=false                                                                                                                                                                          |
| `provisioning.cloudflare.wrangler` | `A13N_PROVISIONING__CLOUDFLARE` (JSON field `wrangler`) | 字符串                | format="path"; default="/usr/local/bin/wrangler"                                                                                                                                       |
| `provisioning.cloudflare.regctl`   | `A13N_PROVISIONING__CLOUDFLARE` (JSON field `regctl`)   | 字符串                | format="path"; default="/usr/local/bin/regctl"                                                                                                                                         |
| `provisioning.cloudflare.image`    | `A13N_PROVISIONING__CLOUDFLARE` (JSON field `image`)    | 字符串                | `pattern="^ghcr\\.io/converge-ai-labs/a13n-sandbox(@sha256:[0-9a-f]{64}\|:[0-9]+\\.[0-9]+\\.[0-9]+(-rc\\.[0-9]+)?-slim)$"`; default="ghcr.io/converge-ai-labs/a13n-sandbox:1.2.0-slim" |

## `memory`

| 设置                          | 环境变量                                          | 类型 / 选项   | 约束与默认值                                        |
| ----------------------------- | ------------------------------------------------- | ------------- | --------------------------------------------------- |
| `memory.max_file_bytes`       | `A13N_MEMORY__MAX_FILE_BYTES`                     | 整数          | minimum=1024; maximum=1048576; default=65536        |
| `memory.revisions_per_file`   | `A13N_MEMORY__REVISIONS_PER_FILE`                 | 整数          | minimum=1; maximum=1000; default=10                 |
| `memory.max_total_bytes`      | `A13N_MEMORY__MAX_TOTAL_BYTES`                    | 整数          | minimum=65536; maximum=1073741824; default=33554432 |
| `memory.mounts_per_thread`    | `A13N_MEMORY__MOUNTS_PER_THREAD`                  | 整数          | minimum=1; maximum=32; default=8                    |
| `memory.guide_bytes`          | `A13N_MEMORY__GUIDE_BYTES`                        | 整数          | minimum=256; maximum=65536; default=16384           |
| `memory.context_bytes`        | `A13N_MEMORY__CONTEXT_BYTES`                      | 整数          | minimum=1024; maximum=1048576; default=32768        |
| `memory.always_load_bytes`    | `A13N_MEMORY__ALWAYS_LOAD_BYTES`                  | 整数          | minimum=0; maximum=1048576; default=8192            |
| `memory.description_chars`    | `A13N_MEMORY__DESCRIPTION_CHARS`                  | 整数          | minimum=1; maximum=1000; default=200                |
| `memory.frontmatter_bytes`    | `A13N_MEMORY__FRONTMATTER_BYTES`                  | 整数          | minimum=128; maximum=16384; default=2048            |
| `memory.path_bytes`           | `A13N_MEMORY__PATH_BYTES`                         | 整数          | minimum=16; maximum=1024; default=256               |
| `memory.write_retries`        | `A13N_MEMORY__WRITE_RETRIES`                      | 整数          | minimum=0; maximum=10; default=3                    |
| `memory.recall_limit`         | `A13N_MEMORY__RECALL_LIMIT`                       | 整数          | minimum=1; maximum=50; default=5                    |
| `memory.recall_bytes`         | `A13N_MEMORY__RECALL_BYTES`                       | 整数          | minimum=512; maximum=65536; default=8192            |
| `memory.recall_seconds`       | `A13N_MEMORY__RECALL_SECONDS`                     | 数值          | maximum=30; exclusiveMinimum=0; default=2           |
| `memory.record_chars`         | `A13N_MEMORY__RECORD_CHARS`                       | 整数          | minimum=1; maximum=8000; default=8000               |
| `memory.default_guide.record` | `A13N_MEMORY__DEFAULT_GUIDE` (JSON 字段 `record`) | 字符串或 null | maxLength=65536; default=null                       |

## `providers`

| 设置                                      | 环境变量                                                     | 类型 / 选项                                            | 约束与默认值                                                  |
| ----------------------------------------- | ------------------------------------------------------------ | ------------------------------------------------------ | ------------------------------------------------------------- |
| `providers.auto_prompt_cache`             | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`                          | 对象、布尔值、"5m"、"30m"、"1h"、"12h"、"all" 或 "off" | —                                                             |
| `providers.auto_prompt_cache.default`     | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`（JSON 字段 `default`）   | 布尔值、"5m"、"30m"、"1h"、"12h"、"all" 或 "off"       | default=true                                                  |
| `providers.auto_prompt_cache.anthropic`   | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`（JSON 字段 `anthropic`） | 布尔值、"5m"、"1h"、"all"、"off" 或 null               | default=null                                                  |
| `providers.auto_prompt_cache.openai`      | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`（JSON 字段 `openai`）    | 布尔值、"30m"、"12h"、"all"、"off" 或 null             | default=null                                                  |
| `providers.forward_model_context_headers` | `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS`              | 布尔值                                                 | default=true                                                  |
| `providers.forward_mcp_context_headers`   | `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS`                | 布尔值                                                 | default=true                                                  |
| `providers.direct_tool_grants`            | `A13N_PROVIDERS__DIRECT_TOOL_GRANTS`                         | 对象                                                   | —                                                             |
| `providers.http_origins`                  | `A13N_PROVIDERS__HTTP_ORIGINS`                               | 字符串数组                                             | default=[]                                                    |
| `providers.require_https`                 | `A13N_PROVIDERS__REQUIRE_HTTPS`                              | 布尔值                                                 | default=true                                                  |
| `providers.private_network_access`        | `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`                     | "deny", "allow_local"                                  | default="deny"                                                |
| `providers.return_urls`                   | `A13N_PROVIDERS__RETURN_URLS`                                | 字符串数组                                             | default=[]                                                    |
| `providers.mcp_servers`                   | `A13N_PROVIDERS__MCP_SERVERS`                                | 对象数组                                               | default=[]                                                    |
| `providers.flow_seconds`                  | `A13N_PROVIDERS__FLOW_SECONDS`                               | 整数                                                   | minimum=30; maximum=1800; default=600                         |
| `providers.operation_seconds`             | `A13N_PROVIDERS__OPERATION_SECONDS`                          | 数值                                                   | minimum=2; maximum=30; default=10                             |
| `providers.operation_scan_seconds`        | `A13N_PROVIDERS__OPERATION_SCAN_SECONDS`                     | 数值                                                   | maximum=3600; exclusiveMinimum=0; default=30                  |
| `providers.discovery_ttl`                 | `A13N_PROVIDERS__DISCOVERY_TTL`                              | 整数                                                   | minimum=1; maximum=86400; default=300                         |
| `providers.tool_call_seconds`             | `A13N_PROVIDERS__TOOL_CALL_SECONDS`                          | 数值                                                   | maximum=600; exclusiveMinimum=0; default=60                   |
| `providers.model_timeout`                 | `A13N_PROVIDERS__MODEL_TIMEOUT`                              | 数值                                                   | maximum=3600; exclusiveMinimum=0; default=300                 |
| `providers.response_bytes`                | `A13N_PROVIDERS__RESPONSE_BYTES`                             | 整数                                                   | minimum=65536; maximum=268435456; default=16777216            |
| `providers.chatgpt_client_id`             | `A13N_PROVIDERS__CHATGPT_CLIENT_ID`                          | 字符串或 null                                          | minLength=1; maxLength=256; default=null                      |
| `providers.chatgpt_redirect_uri`          | `A13N_PROVIDERS__CHATGPT_REDIRECT_URI`                       | 字符串                                                 | maxLength=2048; default="http://127.0.0.1:1456/auth/callback" |
| `providers.google_ai_plan_client_id`      | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_ID`                   | 字符串或 null                                          | minLength=1; maxLength=256; default=null                      |
| `providers.google_ai_plan_client_secret`  | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_SECRET`               | 字符串或 null                                          | format="password"; default=null                               |
| `providers.google_ai_plan_redirect_uri`   | `A13N_PROVIDERS__GOOGLE_AI_PLAN_REDIRECT_URI`                | 字符串                                                 | default="http://127.0.0.1:1457/oauth2callback"                |

## `secrets`

| 设置项                        | 环境变量                            | 类型 / 选项 | 约束与默认值                       |
| ----------------------------- | ----------------------------------- | ----------- | ---------------------------------- |
| `secrets.allowed_origins`     | `A13N_SECRETS__ALLOWED_ORIGINS`     | 字符串数组  | default=[]                         |
| `secrets.profiles`            | `A13N_SECRETS__PROFILES`            | 对象        | —                                  |
| `secrets.refresh_seconds`     | `A13N_SECRETS__REFRESH_SECONDS`     | 数字或 null | minimum=1; default=300.0           |
| `secrets.burst_cache_seconds` | `A13N_SECRETS__BURST_CACHE_SECONDS` | 数字        | minimum=0; default=5.0             |
| `secrets.operation_seconds`   | `A13N_SECRETS__OPERATION_SECONDS`   | 数字        | minimum=1; maximum=60; default=5.0 |

## `connector_events`

| Setting                                   | Environment variable                            | 类型 / 选项    | 约束和默认值                                  |
| ----------------------------------------- | ----------------------------------------------- | -------------- | --------------------------------------------- |
| `connector_events.public_url`             | `A13N_CONNECTOR_EVENTS__PUBLIC_URL`             | string or null | maxLength=2048; default=null                  |
| `connector_events.body_bytes`             | `A13N_CONNECTOR_EVENTS__BODY_BYTES`             | integer        | minimum=1024; maximum=1048576; default=262144 |
| `connector_events.pending_per_provider`   | `A13N_CONNECTOR_EVENTS__PENDING_PER_PROVIDER`   | integer        | minimum=1; maximum=1000000; default=10000     |
| `connector_events.unmatched_per_provider` | `A13N_CONNECTOR_EVENTS__UNMATCHED_PER_PROVIDER` | integer        | minimum=1; maximum=10000; default=100         |
| `connector_events.unmatched_seconds`      | `A13N_CONNECTOR_EVENTS__UNMATCHED_SECONDS`      | integer        | minimum=30; maximum=3600; default=300         |
| `connector_events.scan_seconds`           | `A13N_CONNECTOR_EVENTS__SCAN_SECONDS`           | number         | maximum=60; exclusiveMinimum=0; default=1     |
| `connector_events.batch`                  | `A13N_CONNECTOR_EVENTS__BATCH`                  | integer        | minimum=1; maximum=256; default=32            |
| `connector_events.max_attempts`           | `A13N_CONNECTOR_EVENTS__MAX_ATTEMPTS`           | integer        | minimum=1; maximum=100; default=10            |
| `connector_events.payload_days`           | `A13N_CONNECTOR_EVENTS__PAYLOAD_DAYS`           | integer        | minimum=1; maximum=365; default=7             |
| `connector_events.retention_days`         | `A13N_CONNECTOR_EVENTS__RETENTION_DAYS`         | integer        | minimum=1; maximum=3650; default=30           |

## `plugins`

| 设置                             | 环境变量                               | 类型 / 选项 | 约束与默认值 |
| -------------------------------- | -------------------------------------- | ----------- | ------------ |
| `plugins.keys`                   | `A13N_PLUGINS__KEYS`                   | 字符串数组  | default=[]   |
| `plugins.bootstrap_enabled_apps` | `A13N_PLUGINS__BOOTSTRAP_ENABLED_APPS` | 字符串数组  | default=[]   |

## `composer`

| 设置              | 环境变量                | 类型 / 选项 | 约束与默认值                                                                                                                                        |
| ----------------- | ----------------------- | ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `composer.models` | `A13N_COMPOSER__MODELS` | 字符串数组  | default=["claude-opus-5-6", "claude-sonnet-5-6", "gpt-5.6-luna", "claude-sonnet-5-5", "claude-sonnet-5", "deepseek-v4.1-flash", "gemini-3.8-flash"] |

## `telemetry`

| 设置                            | 环境变量                              | 类型 / 选项                         | 约束与默认值                                                    |
| ------------------------------- | ------------------------------------- | ----------------------------------- | --------------------------------------------------------------- |
| `telemetry.log_level`           | `A13N_TELEMETRY__LOG_LEVEL`           | "DEBUG", "INFO", "WARNING", "ERROR" | default="INFO"                                                  |
| `telemetry.log_format`          | `A13N_TELEMETRY__LOG_FORMAT`          | "pretty", "json"                    | default="json"                                                  |
| `telemetry.log_stdout`          | `A13N_TELEMETRY__LOG_STDOUT`          | 布尔值                              | default=true                                                    |
| `telemetry.log_file`            | `A13N_TELEMETRY__LOG_FILE`            | 字符串或 null                       | format="path"; default=null                                     |
| `telemetry.log_file_max_mb`     | `A13N_TELEMETRY__LOG_FILE_MAX_MB`     | 整数                                | minimum=1; maximum=10240; default=100                           |
| `telemetry.log_file_backups`    | `A13N_TELEMETRY__LOG_FILE_BACKUPS`    | 整数                                | minimum=1; maximum=100; default=5                               |
| `telemetry.metrics_port`        | `A13N_TELEMETRY__METRICS_PORT`        | 整数或 null                         | minimum=1; maximum=65535; default=null                          |
| `telemetry.trace_backend`       | `A13N_TELEMETRY__TRACE_BACKEND`       | "none", "langfuse", "logfire"       | default="none"                                                  |
| `telemetry.trace_url`           | `A13N_TELEMETRY__TRACE_URL`           | 字符串或 null                       | maxLength=2048; `pattern="^https?://[^\\s?#@]+$"`; default=null |
| `telemetry.trace_environment`   | `A13N_TELEMETRY__TRACE_ENVIRONMENT`   | 字符串或 null                       | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.trace_release`       | `A13N_TELEMETRY__TRACE_RELEASE`       | 字符串或 null                       | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.langfuse_project_id` | `A13N_TELEMETRY__LANGFUSE_PROJECT_ID` | 字符串或 null                       | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_public_key` | `A13N_TELEMETRY__LANGFUSE_PUBLIC_KEY` | 字符串或 null                       | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_secret_key` | `A13N_TELEMETRY__LANGFUSE_SECRET_KEY` | 字符串或 null                       | format="password"; default=null                                 |
| `telemetry.logfire_write_token` | `A13N_TELEMETRY__LOGFIRE_WRITE_TOKEN` | 字符串或 null                       | format="password"; default=null                                 |
| `telemetry.logfire_read_token`  | `A13N_TELEMETRY__LOGFIRE_READ_TOKEN`  | 字符串或 null                       | format="password"; default=null                                 |
| `telemetry.trace_content`       | `A13N_TELEMETRY__TRACE_CONTENT`       | "none", "standard", "full"          | default="standard"                                              |
| `telemetry.trace_query_timeout` | `A13N_TELEMETRY__TRACE_QUERY_TIMEOUT` | 数值                                | maximum=60; exclusiveMinimum=0; default=10                      |

## `monitoring`

| 设置                                       | 环境变量                                         | 类型 / 选项   | 约束与默认值                                     |
| ------------------------------------------ | ------------------------------------------------ | ------------- | ------------------------------------------------ |
| `monitoring.enabled`                       | `A13N_MONITORING__ENABLED`                       | 布尔值        | default=true                                     |
| `monitoring.allow_loopback_ws`             | `A13N_MONITORING__ALLOW_LOOPBACK_WS`             | 布尔值        | default=false                                    |
| `monitoring.max_devices`                   | `A13N_MONITORING__MAX_DEVICES`                   | 整数          | minimum=1; maximum=512; default=64               |
| `monitoring.poll_seconds`                  | `A13N_MONITORING__POLL_SECONDS`                  | 数值          | minimum=5; maximum=60; default=10                |
| `monitoring.request_seconds`               | `A13N_MONITORING__REQUEST_SECONDS`               | 数值          | minimum=1; maximum=30; default=5                 |
| `monitoring.query_concurrency`             | `A13N_MONITORING__QUERY_CONCURRENCY`             | 整数          | minimum=1; maximum=64; default=8                 |
| `monitoring.query_seconds`                 | `A13N_MONITORING__QUERY_SECONDS`                 | 数值          | minimum=1; maximum=30; default=5                 |
| `monitoring.query_bytes`                   | `A13N_MONITORING__QUERY_BYTES`                   | 整数          | minimum=65536; maximum=16777216; default=4194304 |
| `monitoring.deployment_preset`             | `A13N_MONITORING__DEPLOYMENT_PRESET`             | 对象或 null   | default=null                                     |
| `monitoring.deployment_query_bearer_token` | `A13N_MONITORING__DEPLOYMENT_QUERY_BEARER_TOKEN` | 字符串或 null | format="password"; default=null                  |
| `monitoring.collectors`                    | `A13N_MONITORING__COLLECTORS`                    | 对象          | —                                                |
| `monitoring.collector_seconds`             | `A13N_MONITORING__COLLECTOR_SECONDS`             | 数值          | minimum=10; maximum=300; default=30              |
| `monitoring.collector_targets`             | `A13N_MONITORING__COLLECTOR_TARGETS`             | 整数          | minimum=1; maximum=4096; default=512             |
