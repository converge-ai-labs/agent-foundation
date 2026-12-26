---
title: Service 設定リファレンス
sidebarTitle: 設定リファレンス
description: Service の設定項目を網羅し、それぞれの環境変数、型、制約、デフォルト値を確認できます。
---

設定項目をセクションから探し、表で対応する TOML キーや環境変数、指定できる型、制約、デフォルト値を確認してください。デプロイ全体の構成については、優先順位、ロールとストレージの要件、複数の項目にまたがる検証をまとめた [Service の設定](configuration.md) を参照してください。

たとえば `server.port` は、TOML では `[server]` セクションの `port`、環境変数では `A13N_SERVER__PORT` で指定します。**JSON フィールド**とある行は、複数の項目で 1 つの環境変数を共有します。たとえば `A13N_AUTH__MAIL` にはメール設定をまとめた JSON オブジェクトを指定します。環境変数を指定すると、設定ファイルの対応する値を置き換えます。ネストされた設定では、オブジェクト全体が置き換わります。

各表には、このソースバージョンの組み込み設定を掲載しています。シークレットのデフォルト値はマスクしています。名前付きの列挙型や共用体を含む完全なスキーマは、[Service 設定の JSON スキーマ](/reference/service-settings.json) からダウンロードできます。ディストリビューション固有の拡張設定は、それぞれのドキュメントを参照してください。

これらの表は `Settings` から生成しています。定義を変更した場合は、`uv run --locked python scripts/docs/references.py` で英語版リファレンスを再生成し、翻訳版の該当行も更新してください。

## `server`

| 設定項目                   | 環境変数                         | 型・選択肢         | 制約とデフォルト値                              |
| -------------------------- | -------------------------------- | ------------------ | ----------------------------------------------- |
| `server.host`              | `A13N_SERVER__HOST`              | 文字列             | default="127.0.0.1"                             |
| `server.port`              | `A13N_SERVER__PORT`              | 整数               | minimum=1; maximum=65535; default=8000          |
| `server.public_url`        | `A13N_SERVER__PUBLIC_URL`        | 文字列             | maxLength=2048; default="http://127.0.0.1:8000" |
| `server.control_url`       | `A13N_SERVER__CONTROL_URL`       | 文字列 または null | maxLength=2048; default=null                    |
| `server.trusted_proxies`   | `A13N_SERVER__TRUSTED_PROXIES`   | 文字列 の配列      | default=[]                                      |
| `server.request_bytes`     | `A13N_SERVER__REQUEST_BYTES`     | 整数               | minimum=1024; maximum=33554432; default=2097152 |
| `server.request_timeout`   | `A13N_SERVER__REQUEST_TIMEOUT`   | 数値               | maximum=60; exclusiveMinimum=0; default=10      |
| `server.readiness_timeout` | `A13N_SERVER__READINESS_TIMEOUT` | 数値               | maximum=30; exclusiveMinimum=0; default=2       |
| `server.shutdown_timeout`  | `A13N_SERVER__SHUTDOWN_TIMEOUT`  | 整数               | minimum=1; maximum=300; default=15              |
| `server.tls_certificate`   | `A13N_SERVER__TLS_CERTIFICATE`   | 文字列 または null | format="path"; default=null                     |
| `server.tls_key`           | `A13N_SERVER__TLS_KEY`           | 文字列 または null | format="path"; default=null                     |

## `database`

| 設定項目                                      | 環境変数                                            | 型・選択肢 | 制約とデフォルト値                                |
| --------------------------------------------- | --------------------------------------------------- | ---------- | ------------------------------------------------- |
| `database.url`                                | `A13N_DATABASE__URL`                                | 文字列     | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `database.auto_migrate`                       | `A13N_DATABASE__AUTO_MIGRATE`                       | 真偽値     | default=true                                      |
| `database.auto_migrate_apps`                  | `A13N_DATABASE__AUTO_MIGRATE_APPS`                  | 真偽値     | default=true                                      |
| `database.pool_size`                          | `A13N_DATABASE__POOL_SIZE`                          | 整数       | minimum=1; maximum=1024; default=32               |
| `database.connect_timeout`                    | `A13N_DATABASE__CONNECT_TIMEOUT`                    | 整数       | minimum=1; maximum=60; default=5                  |
| `database.statement_timeout`                  | `A13N_DATABASE__STATEMENT_TIMEOUT`                  | 整数       | minimum=1; maximum=300; default=10                |
| `database.migration_advisory_lock_timeout`    | `A13N_DATABASE__MIGRATION_ADVISORY_LOCK_TIMEOUT`    | 整数       | minimum=1; maximum=3600; default=900              |
| `database.migration_lock_timeout`             | `A13N_DATABASE__MIGRATION_LOCK_TIMEOUT`             | 整数       | minimum=1; maximum=60; default=3                  |
| `database.migration_statement_timeout`        | `A13N_DATABASE__MIGRATION_STATEMENT_TIMEOUT`        | 整数       | minimum=1; maximum=3600; default=900              |
| `database.migration_idle_transaction_timeout` | `A13N_DATABASE__MIGRATION_IDLE_TRANSACTION_TIMEOUT` | 整数       | minimum=1; maximum=300; default=30                |

## `objects`

| 設定項目                               | 環境変数                                     | 型・選択肢                            | 制約とデフォルト値                                |
| -------------------------------------- | -------------------------------------------- | ------------------------------------- | ------------------------------------------------- |
| `objects.backend`                      | `A13N_OBJECTS__BACKEND`                      | "local", "s3"                         | default="local"                                   |
| `objects.root`                         | `A13N_OBJECTS__ROOT`                         | 文字列                                | format="path"; default="var/service/objects"      |
| `objects.bucket`                       | `A13N_OBJECTS__BUCKET`                       | 文字列 または null                    | default=null                                      |
| `objects.prefix`                       | `A13N_OBJECTS__PREFIX`                       | 文字列                                | default=""                                        |
| `objects.endpoint_url`                 | `A13N_OBJECTS__ENDPOINT_URL`                 | 文字列 または null                    | default=null                                      |
| `objects.path_style`                   | `A13N_OBJECTS__PATH_STYLE`                   | 真偽値                                | default=false                                     |
| `objects.addressing_style`             | `A13N_OBJECTS__ADDRESSING_STYLE`             | "auto", "path", "virtual" または null | default=null                                      |
| `objects.region`                       | `A13N_OBJECTS__REGION`                       | 文字列 または null                    | default=null                                      |
| `objects.access_key_id`                | `A13N_OBJECTS__ACCESS_KEY_ID`                | 文字列 または null                    | format="password"; default=null                   |
| `objects.secret_access_key`            | `A13N_OBJECTS__SECRET_ACCESS_KEY`            | 文字列 または null                    | format="password"; default=null                   |
| `objects.max_bytes`                    | `A13N_OBJECTS__MAX_BYTES`                    | 整数                                  | minimum=65536; maximum=67108864; default=16777216 |
| `objects.max_pool_connections`         | `A13N_OBJECTS__MAX_POOL_CONNECTIONS`         | 整数                                  | minimum=1; maximum=1024; default=32               |
| `objects.cleanup_max_pool_connections` | `A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS` | 整数                                  | minimum=1; maximum=1024; default=4                |
| `objects.timeout`                      | `A13N_OBJECTS__TIMEOUT`                      | 数値                                  | maximum=60; exclusiveMinimum=0; default=5         |
| `objects.upload_bytes`                 | `A13N_OBJECTS__UPLOAD_BYTES`                 | 整数                                  | minimum=1; maximum=33554432; default=8388608      |
| `objects.upload_limit`                 | `A13N_OBJECTS__UPLOAD_LIMIT`                 | 整数                                  | minimum=1; maximum=1000; default=60               |
| `objects.upload_window_seconds`        | `A13N_OBJECTS__UPLOAD_WINDOW_SECONDS`        | 整数                                  | minimum=1; maximum=3600; default=60               |

## `object_store`

| 設定項目                             | 環境変数                                   | 型・選択肢 | 制約とデフォルト値                |
| ------------------------------------ | ------------------------------------------ | ---------- | --------------------------------- |
| `object_store.temporary_ttl_seconds` | `A13N_OBJECT_STORE__TEMPORARY_TTL_SECONDS` | 数値       | exclusiveMinimum=0; default=86400 |
| `object_store.max_temporary_objects` | `A13N_OBJECT_STORE__MAX_TEMPORARY_OBJECTS` | 整数       | minimum=1; default=32             |
| `object_store.max_temporary_bytes`   | `A13N_OBJECT_STORE__MAX_TEMPORARY_BYTES`   | 整数       | minimum=1; default=67108864       |

## `redis`

| 設定項目        | 環境変数              | 型・選択肢 | 制約とデフォルト値                                |
| --------------- | --------------------- | ---------- | ------------------------------------------------- |
| `redis.url`     | `A13N_REDIS__URL`     | 文字列     | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `redis.timeout` | `A13N_REDIS__TIMEOUT` | 数値       | maximum=30; exclusiveMinimum=0; default=2         |

## `auth`

| 設定項目                         | 環境変数                                                     | 型・選択肢          | 制約とデフォルト値                            |
| -------------------------------- | ------------------------------------------------------------ | ------------------- | --------------------------------------------- |
| `auth.password_enabled`          | `A13N_AUTH__PASSWORD_ENABLED`                                | 真偽値              | default=true                                  |
| `auth.oidc.providers`            | `A13N_AUTH__OIDC` （JSON フィールド `providers`）            | オブジェクト        | —                                             |
| `auth.oidc.defaults`             | `A13N_AUTH__OIDC` （JSON フィールド `defaults`）             | オブジェクト の配列 | —                                             |
| `auth.oidc.session_seconds`      | `A13N_AUTH__OIDC` （JSON フィールド `session_seconds`）      | 整数                | minimum=60; maximum=604800; default=43200     |
| `auth.oidc.start_limit`          | `A13N_AUTH__OIDC` （JSON フィールド `start_limit`）          | 整数                | minimum=1; maximum=1000; default=30           |
| `auth.oidc.start_window_seconds` | `A13N_AUTH__OIDC` （JSON フィールド `start_window_seconds`） | 整数                | minimum=1; maximum=3600; default=60           |
| `auth.session_seconds`           | `A13N_AUTH__SESSION_SECONDS`                                 | 整数                | minimum=60; maximum=604800; default=43200     |
| `auth.login_limit`               | `A13N_AUTH__LOGIN_LIMIT`                                     | 整数                | minimum=1; maximum=1000; default=10           |
| `auth.login_window_seconds`      | `A13N_AUTH__LOGIN_WINDOW_SECONDS`                            | 整数                | minimum=1; maximum=3600; default=60           |
| `auth.invitation_seconds`        | `A13N_AUTH__INVITATION_SECONDS`                              | 整数                | minimum=3600; maximum=2592000; default=604800 |
| `auth.link_seconds`              | `A13N_AUTH__LINK_SECONDS`                                    | 整数                | minimum=300; maximum=86400; default=3600      |
| `auth.expiry_scan_seconds`       | `A13N_AUTH__EXPIRY_SCAN_SECONDS`                             | 数値                | maximum=3600; exclusiveMinimum=0; default=60  |
| `auth.mail.smtp_host`            | `A13N_AUTH__MAIL` （JSON フィールド `smtp_host`）            | 文字列 または null  | maxLength=253; default=null                   |
| `auth.mail.smtp_port`            | `A13N_AUTH__MAIL` （JSON フィールド `smtp_port`）            | 整数                | minimum=1; maximum=65535; default=587         |
| `auth.mail.smtp_security`        | `A13N_AUTH__MAIL` （JSON フィールド `smtp_security`）        | "starttls", "tls"   | default="starttls"                            |
| `auth.mail.smtp_username`        | `A13N_AUTH__MAIL` （JSON フィールド `smtp_username`）        | 文字列 または null  | maxLength=320; default=null                   |
| `auth.mail.smtp_password`        | `A13N_AUTH__MAIL` （JSON フィールド `smtp_password`）        | 文字列 または null  | format="password"; default=null               |
| `auth.mail.sender`               | `A13N_AUTH__MAIL` （JSON フィールド `sender`）               | 文字列 または null  | maxLength=320; default=null                   |
| `auth.mail.timeout`              | `A13N_AUTH__MAIL` （JSON フィールド `timeout`）              | 数値                | maximum=60; exclusiveMinimum=0; default=10    |

## `encryption`

| 設定項目                   | 環境変数                         | 型・選択肢         | 制約とデフォルト値                       |
| -------------------------- | -------------------------------- | ------------------ | ---------------------------------------- |
| `encryption.active_key_id` | `A13N_ENCRYPTION__ACTIVE_KEY_ID` | 文字列 または null | minLength=1; maxLength=128; default=null |
| `encryption.keys`          | `A13N_ENCRYPTION__KEYS`          | オブジェクト       | —                                        |
| `encryption.key_file`      | `A13N_ENCRYPTION__KEY_FILE`      | 文字列 または null | format="path"; default=null              |

## `control`

| 設定項目                              | 環境変数                                    | 型・選択肢          | 制約とデフォルト値                              |
| ------------------------------------- | ------------------------------------------- | ------------------- | ----------------------------------------------- |
| `control.realtime_ice_servers`        | `A13N_CONTROL__REALTIME_ICE_SERVERS`        | オブジェクト の配列 | default=[]                                      |
| `control.update_notices_enabled`      | `A13N_CONTROL__UPDATE_NOTICES_ENABLED`      | 真偽値              | default=true                                    |
| `control.scan_seconds`                | `A13N_CONTROL__SCAN_SECONDS`                | 数値                | maximum=60; exclusiveMinimum=0; default=1       |
| `control.sweep_batch`                 | `A13N_CONTROL__SWEEP_BATCH`                 | 整数                | minimum=1; maximum=10000; default=100           |
| `control.inbox_count`                 | `A13N_CONTROL__INBOX_COUNT`                 | 整数                | minimum=1; maximum=10000; default=128           |
| `control.inbox_bytes`                 | `A13N_CONTROL__INBOX_BYTES`                 | 整数                | minimum=1024; maximum=16777216; default=2097152 |
| `control.browser_control_min_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MIN_SECONDS` | 整数                | minimum=1; default=60                           |
| `control.browser_control_max_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MAX_SECONDS` | 整数                | minimum=1; maximum=31536000; default=3600       |
| `control.browser_control_seconds`     | `A13N_CONTROL__BROWSER_CONTROL_SECONDS`     | 整数                | minimum=1; default=300                          |
| `control.browser_notice_seconds`      | `A13N_CONTROL__BROWSER_NOTICE_SECONDS`      | 整数                | minimum=60; maximum=604800; default=86400       |
| `control.desktop_control_min_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MIN_SECONDS` | 整数                | minimum=1; default=60                           |
| `control.desktop_control_max_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MAX_SECONDS` | 整数                | minimum=1; maximum=31536000; default=3600       |
| `control.desktop_control_seconds`     | `A13N_CONTROL__DESKTOP_CONTROL_SECONDS`     | 整数                | minimum=1; default=300                          |
| `control.desktop_notice_seconds`      | `A13N_CONTROL__DESKTOP_NOTICE_SECONDS`      | 整数                | minimum=60; maximum=604800; default=86400       |
| `control.subscriptions`               | `A13N_CONTROL__SUBSCRIPTIONS`               | 整数                | minimum=1; maximum=1000; default=32             |
| `control.max_agent_skills`            | `A13N_CONTROL__MAX_AGENT_SKILLS`            | 整数                | minimum=1; maximum=10000; default=2048          |
| `control.webhook_timeout`             | `A13N_CONTROL__WEBHOOK_TIMEOUT`             | 数値                | maximum=30; exclusiveMinimum=0; default=10      |
| `control.import_timeout`              | `A13N_CONTROL__IMPORT_TIMEOUT`              | 数値                | maximum=120; exclusiveMinimum=0; default=30     |
| `control.stream_refresh_seconds`      | `A13N_CONTROL__STREAM_REFRESH_SECONDS`      | 数値                | maximum=60; exclusiveMinimum=0; default=2       |

## `schedules`

| 設定項目                          | 環境変数                                | 型・選択肢 | 制約とデフォルト値                         |
| --------------------------------- | --------------------------------------- | ---------- | ------------------------------------------ |
| `schedules.scan_seconds`          | `A13N_SCHEDULES__SCAN_SECONDS`          | 数値       | maximum=300; exclusiveMinimum=0; default=5 |
| `schedules.batch`                 | `A13N_SCHEDULES__BATCH`                 | 整数       | minimum=1; maximum=1000; default=100       |
| `schedules.max_per_workspace`     | `A13N_SCHEDULES__MAX_PER_WORKSPACE`     | 整数       | minimum=1; maximum=100000; default=1000    |
| `schedules.dispatch_max_attempts` | `A13N_SCHEDULES__DISPATCH_MAX_ATTEMPTS` | 整数       | minimum=1; maximum=20; default=5           |

## `outbox`

| 設定項目                                      | 環境変数                                                                  | 型・選択肢   | 制約とデフォルト値                             |
| --------------------------------------------- | ------------------------------------------------------------------------- | ------------ | ---------------------------------------------- |
| `outbox.purge_interval_seconds`               | `A13N_OUTBOX__PURGE_INTERVAL_SECONDS`                                     | 数値         | maximum=3600; exclusiveMinimum=0; default=60   |
| `outbox.purge_batch`                          | `A13N_OUTBOX__PURGE_BATCH`                                                | 整数         | minimum=1; maximum=10000; default=1000         |
| `outbox.purge_budget_seconds`                 | `A13N_OUTBOX__PURGE_BUDGET_SECONDS`                                       | 数値         | maximum=60; exclusiveMinimum=0; default=5      |
| `outbox.defaults.delivered_retention_seconds` | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `delivered_retention_seconds`） | 整数         | minimum=1; maximum=31536000; default=86400     |
| `outbox.defaults.dead_retention_seconds`      | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `dead_retention_seconds`）      | 整数         | minimum=1; maximum=31536000; default=1209600   |
| `outbox.defaults.max_attempts`                | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `max_attempts`）                | 整数         | minimum=1; maximum=100; default=12             |
| `outbox.defaults.batch`                       | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `batch`）                       | 整数         | minimum=1; maximum=1000; default=32            |
| `outbox.defaults.parallel`                    | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `parallel`）                    | 整数         | minimum=1; maximum=128; default=8              |
| `outbox.defaults.lease_seconds`               | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `lease_seconds`）               | 数値         | minimum=10; maximum=600; default=60            |
| `outbox.defaults.backlog_count`               | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `backlog_count`）               | 整数         | minimum=1; maximum=1000000; default=10000      |
| `outbox.defaults.backlog_age_seconds`         | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `backlog_age_seconds`）         | 数値         | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.defaults.backlog_alert_seconds`       | `A13N_OUTBOX__DEFAULTS` （JSON フィールド `backlog_alert_seconds`）       | 数値         | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.by_kind`                              | `A13N_OUTBOX__BY_KIND`                                                    | オブジェクト | —                                              |

## `worker`

| 設定項目                                        | 環境変数                                              | 型・選択肢 | 制約とデフォルト値                               |
| ----------------------------------------------- | ----------------------------------------------------- | ---------- | ------------------------------------------------ |
| `worker.realtime_slots`                         | `A13N_WORKER__REALTIME_SLOTS`                         | 整数       | minimum=1; maximum=1024; default=8               |
| `worker.realtime_max_duration_seconds`          | `A13N_WORKER__REALTIME_MAX_DURATION_SECONDS`          | 整数       | minimum=30; maximum=14400; default=1800          |
| `worker.realtime_idle_seconds`                  | `A13N_WORKER__REALTIME_IDLE_SECONDS`                  | 整数       | minimum=0; maximum=3600; default=300             |
| `worker.realtime_call_limit`                    | `A13N_WORKER__REALTIME_CALL_LIMIT`                    | 整数       | minimum=1; default=32                            |
| `worker.realtime_pcm_limit`                     | `A13N_WORKER__REALTIME_PCM_LIMIT`                     | 整数       | minimum=1; default=8                             |
| `worker.realtime_accepted_limit`                | `A13N_WORKER__REALTIME_ACCEPTED_LIMIT`                | 整数       | minimum=1; default=16                            |
| `worker.realtime_ticket_limit`                  | `A13N_WORKER__REALTIME_TICKET_LIMIT`                  | 整数       | minimum=1; default=128                           |
| `worker.slots`                                  | `A13N_WORKER__SLOTS`                                  | 整数       | minimum=1; maximum=1024; default=128             |
| `worker.max_attempts`                           | `A13N_WORKER__MAX_ATTEMPTS`                           | 整数       | minimum=1; maximum=20; default=3                 |
| `worker.model_recovery_max_attempts`            | `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS`            | 整数       | minimum=1; maximum=20; default=8                 |
| `worker.model_recovery_backoff_initial_seconds` | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_INITIAL_SECONDS` | 数値       | minimum=0; maximum=300; default=2.0              |
| `worker.model_recovery_backoff_max_seconds`     | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_MAX_SECONDS`     | 数値       | minimum=0; maximum=600; default=60.0             |
| `worker.lease_seconds`                          | `A13N_WORKER__LEASE_SECONDS`                          | 整数       | minimum=3; maximum=300; default=30               |
| `worker.scan_seconds`                           | `A13N_WORKER__SCAN_SECONDS`                           | 数値       | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.authority_seconds`                      | `A13N_WORKER__AUTHORITY_SECONDS`                      | 数値       | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.drain_seconds`                          | `A13N_WORKER__DRAIN_SECONDS`                          | 数値       | maximum=300; exclusiveMinimum=0; default=10      |
| `worker.post_run_concurrency`                   | `A13N_WORKER__POST_RUN_CONCURRENCY`                   | 整数       | minimum=1; maximum=1024; default=16              |
| `worker.post_run_seconds`                       | `A13N_WORKER__POST_RUN_SECONDS`                       | 数値       | maximum=300; exclusiveMinimum=0; default=30      |
| `worker.delivery_count`                         | `A13N_WORKER__DELIVERY_COUNT`                         | 整数       | minimum=1; maximum=128; default=8                |
| `worker.delivery_bytes`                         | `A13N_WORKER__DELIVERY_BYTES`                         | 整数       | minimum=1024; maximum=16777216; default=262144   |
| `worker.output_bytes`                           | `A13N_WORKER__OUTPUT_BYTES`                           | 整数       | minimum=1024; maximum=16777216; default=1048576  |
| `worker.page_items`                             | `A13N_WORKER__PAGE_ITEMS`                             | 整数       | minimum=16; maximum=4096; default=256            |
| `worker.page_bytes`                             | `A13N_WORKER__PAGE_BYTES`                             | 整数       | minimum=65536; maximum=16777216; default=1048576 |
| `worker.content_bytes`                          | `A13N_WORKER__CONTENT_BYTES`                          | 整数       | minimum=1024; maximum=16777216; default=65536    |
| `worker.compression_level`                      | `A13N_WORKER__COMPRESSION_LEVEL`                      | 整数       | minimum=1; maximum=19; default=3                 |
| `worker.stream_length`                          | `A13N_WORKER__STREAM_LENGTH`                          | 整数       | minimum=16; maximum=100000; default=10000        |
| `worker.stream_ttl`                             | `A13N_WORKER__STREAM_TTL`                             | 整数       | minimum=1; maximum=86400; default=600            |
| `worker.stream_coalesce_seconds`                | `A13N_WORKER__STREAM_COALESCE_SECONDS`                | 数値       | minimum=0; maximum=1; default=0.1                |
| `worker.stream_trim_seconds`                    | `A13N_WORKER__STREAM_TRIM_SECONDS`                    | 数値       | minimum=0; maximum=600; default=10               |
| `worker.child_depth`                            | `A13N_WORKER__CHILD_DEPTH`                            | 整数       | minimum=0; maximum=16; default=4                 |
| `worker.child_count`                            | `A13N_WORKER__CHILD_COUNT`                            | 整数       | minimum=0; maximum=256; default=16               |

## `tool_executions`

| 設定項目                                      | 環境変数                                            | 型・選択肢 | 制約とデフォルト値                          |
| --------------------------------------------- | --------------------------------------------------- | ---------- | ------------------------------------------- |
| `tool_executions.max_active`                  | `A13N_TOOL_EXECUTIONS__MAX_ACTIVE`                  | 整数       | minimum=1; maximum=1024; default=64         |
| `tool_executions.foreground_wait_seconds`     | `A13N_TOOL_EXECUTIONS__FOREGROUND_WAIT_SECONDS`     | 数値       | minimum=0; maximum=300; default=5           |
| `tool_executions.delivered_retention_seconds` | `A13N_TOOL_EXECUTIONS__DELIVERED_RETENTION_SECONDS` | 整数       | minimum=1; maximum=31536000; default=3600   |
| `tool_executions.max_retention_seconds`       | `A13N_TOOL_EXECUTIONS__MAX_RETENTION_SECONDS`       | 整数       | minimum=1; maximum=31536000; default=86400  |
| `tool_executions.shutdown_grace_seconds`      | `A13N_TOOL_EXECUTIONS__SHUTDOWN_GRACE_SECONDS`      | 数値       | minimum=0; maximum=3600; default=300        |
| `tool_executions.finalization_seconds`        | `A13N_TOOL_EXECUTIONS__FINALIZATION_SECONDS`        | 数値       | maximum=300; exclusiveMinimum=0; default=10 |

## `run_search`

| 設定項目                          | 環境変数                                | 型・選択肢 | 制約とデフォルト値                             |
| --------------------------------- | --------------------------------------- | ---------- | ---------------------------------------------- |
| `run_search.user_head_bytes`      | `A13N_RUN_SEARCH__USER_HEAD_BYTES`      | 整数       | minimum=256; maximum=6144; default=6144        |
| `run_search.user_tail_bytes`      | `A13N_RUN_SEARCH__USER_TAIL_BYTES`      | 整数       | minimum=256; maximum=2048; default=2048        |
| `run_search.assistant_head_bytes` | `A13N_RUN_SEARCH__ASSISTANT_HEAD_BYTES` | 整数       | minimum=256; maximum=4096; default=4096        |
| `run_search.assistant_tail_bytes` | `A13N_RUN_SEARCH__ASSISTANT_TAIL_BYTES` | 整数       | minimum=256; maximum=12288; default=12288      |
| `run_search.vector_bytes`         | `A13N_RUN_SEARCH__VECTOR_BYTES`         | 整数       | minimum=393216; maximum=786432; default=524288 |
| `run_search.target_bytes`         | `A13N_RUN_SEARCH__TARGET_BYTES`         | 整数       | minimum=327680; maximum=655360; default=393216 |
| `run_search.messages`             | `A13N_RUN_SEARCH__MESSAGES`             | 整数       | minimum=8; maximum=4096; default=512           |

## `environments`

| 設定項目                                       | 環境変数                                             | 型・選択肢         | 制約とデフォルト値                            |
| ---------------------------------------------- | ---------------------------------------------------- | ------------------ | --------------------------------------------- |
| `environments.credential_sync_seconds`         | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_SECONDS`         | 数値               | maximum=300; exclusiveMinimum=0; default=10   |
| `environments.credential_sync_timeout_seconds` | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_TIMEOUT_SECONDS` | 数値               | maximum=60; exclusiveMinimum=0; default=10    |
| `environments.credential_sync_batch`           | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_BATCH`           | 整数               | minimum=1; maximum=1000; default=128          |
| `environments.scan_seconds`                    | `A13N_ENVIRONMENTS__SCAN_SECONDS`                    | 数値               | maximum=300; exclusiveMinimum=0; default=5    |
| `environments.batch`                           | `A13N_ENVIRONMENTS__BATCH`                           | 整数               | minimum=1; maximum=1000; default=16           |
| `environments.operation_seconds`               | `A13N_ENVIRONMENTS__OPERATION_SECONDS`               | 数値               | maximum=3600; exclusiveMinimum=0; default=120 |
| `environments.renewal_seconds`                 | `A13N_ENVIRONMENTS__RENEWAL_SECONDS`                 | 数値               | maximum=60; exclusiveMinimum=0; default=20    |
| `environments.wait_seconds`                    | `A13N_ENVIRONMENTS__WAIT_SECONDS`                    | 数値               | maximum=3600; exclusiveMinimum=0; default=300 |
| `environments.managed_count`                   | `A13N_ENVIRONMENTS__MANAGED_COUNT`                   | 整数               | minimum=1; maximum=100000; default=100        |
| `environments.docker_host`                     | `A13N_ENVIRONMENTS__DOCKER_HOST`                     | 文字列 または null | minLength=1; maxLength=2048; default=null     |
| `environments.docker_mount_roots`              | `A13N_ENVIRONMENTS__DOCKER_MOUNT_ROOTS`              | 文字列 の配列      | maxItems=64; default=[]                       |
| `environments.kubernetes_clusters`             | `A13N_ENVIRONMENTS__KUBERNETES_CLUSTERS`             | オブジェクト       | —                                             |

## `client_environments`

| 設定項目                                      | 環境変数                                            | 型・選択肢 | 制約とデフォルト値                              |
| --------------------------------------------- | --------------------------------------------------- | ---------- | ----------------------------------------------- |
| `client_environments.transfer_seconds`        | `A13N_CLIENT_ENVIRONMENTS__TRANSFER_SECONDS`        | 数値       | maximum=1800; exclusiveMinimum=0; default=120   |
| `client_environments.max_connections`         | `A13N_CLIENT_ENVIRONMENTS__MAX_CONNECTIONS`         | 整数       | minimum=1; maximum=10000; default=128           |
| `client_environments.max_sessions`            | `A13N_CLIENT_ENVIRONMENTS__MAX_SESSIONS`            | 整数       | minimum=1; maximum=10000; default=256           |
| `client_environments.initialization_seconds`  | `A13N_CLIENT_ENVIRONMENTS__INITIALIZATION_SECONDS`  | 数値       | maximum=60; exclusiveMinimum=0; default=10      |
| `client_environments.heartbeat_seconds`       | `A13N_CLIENT_ENVIRONMENTS__HEARTBEAT_SECONDS`       | 数値       | maximum=60; exclusiveMinimum=0; default=5       |
| `client_environments.allow_loopback_ws`       | `A13N_CLIENT_ENVIRONMENTS__ALLOW_LOOPBACK_WS`       | 真偽値     | default=false                                   |
| `client_environments.max_requests`            | `A13N_CLIENT_ENVIRONMENTS__MAX_REQUESTS`            | 整数       | minimum=1; maximum=10000; default=128           |
| `client_environments.message_bytes`           | `A13N_CLIENT_ENVIRONMENTS__MESSAGE_BYTES`           | 整数       | minimum=4096; maximum=33554432; default=4194304 |
| `client_environments.request_seconds`         | `A13N_CLIENT_ENVIRONMENTS__REQUEST_SECONDS`         | 数値       | maximum=3600; exclusiveMinimum=5; default=60    |
| `client_environments.response_margin_seconds` | `A13N_CLIENT_ENVIRONMENTS__RESPONSE_MARGIN_SECONDS` | 数値       | maximum=30; exclusiveMinimum=0; default=2       |

## `browsers`

| 設定項目                       | 環境変数                             | 型・選択肢         | 制約とデフォルト値                            |
| ------------------------------ | ------------------------------------ | ------------------ | --------------------------------------------- |
| `browsers.operation_seconds`   | `A13N_BROWSERS__OPERATION_SECONDS`   | 数値               | maximum=3600; exclusiveMinimum=0; default=120 |
| `browsers.root`                | `A13N_BROWSERS__ROOT`                | 文字列 または null | format="path"; default=null                   |
| `browsers.native_enabled`      | `A13N_BROWSERS__NATIVE_ENABLED`      | 真偽値             | default=false                                 |
| `browsers.native_chromium`     | `A13N_BROWSERS__NATIVE_CHROMIUM`     | 文字列             | default="chromium"                            |
| `browsers.kubernetes_clusters` | `A13N_BROWSERS__KUBERNETES_CLUSTERS` | オブジェクト       | —                                             |
| `browsers.docker_host`         | `A13N_BROWSERS__DOCKER_HOST`         | 文字列 または null | default=null                                  |

## `provisioning`

| 設定項目                           | 環境変数                                                       | 型・選択肢            | 制約とデフォルト値                                                                                                                                                                     |
| ---------------------------------- | -------------------------------------------------------------- | --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `provisioning.local.enabled`       | `A13N_PROVISIONING__LOCAL` （JSON フィールド `enabled`）       | 真偽値                | default=false                                                                                                                                                                          |
| `provisioning.local.root`          | `A13N_PROVISIONING__LOCAL` （JSON フィールド `root`）          | 文字列 または null    | format="path"; default=null                                                                                                                                                            |
| `provisioning.docker.enabled`      | `A13N_PROVISIONING__DOCKER` （JSON フィールド `enabled`）      | 真偽値                | default=false                                                                                                                                                                          |
| `provisioning.docker.image`        | `A13N_PROVISIONING__DOCKER` （JSON フィールド `image`）        | 文字列 または null    | minLength=1; maxLength=1024; default=null                                                                                                                                              |
| `provisioning.docker.pull_policy`  | `A13N_PROVISIONING__DOCKER` （JSON フィールド `pull_policy`）  | "never", "if_missing" | default="if_missing"                                                                                                                                                                   |
| `provisioning.cloudflare.enabled`  | `A13N_PROVISIONING__CLOUDFLARE` （JSON フィールド `enabled`）  | 真偽値                | default=false                                                                                                                                                                          |
| `provisioning.cloudflare.wrangler` | `A13N_PROVISIONING__CLOUDFLARE` （JSON フィールド `wrangler`） | 文字列                | format="path"; default="/usr/local/bin/wrangler"                                                                                                                                       |
| `provisioning.cloudflare.regctl`   | `A13N_PROVISIONING__CLOUDFLARE` （JSON フィールド `regctl`）   | 文字列                | format="path"; default="/usr/local/bin/regctl"                                                                                                                                         |
| `provisioning.cloudflare.image`    | `A13N_PROVISIONING__CLOUDFLARE` （JSON フィールド `image`）    | 文字列                | `pattern="^ghcr\\.io/converge-ai-labs/a13n-sandbox(@sha256:[0-9a-f]{64}\|:[0-9]+\\.[0-9]+\\.[0-9]+(-rc\\.[0-9]+)?-slim)$"`; default="ghcr.io/converge-ai-labs/a13n-sandbox:1.2.0-slim" |

## `memory`

| 設定項目                      | 環境変数                                                  | 型・選択肢         | 制約とデフォルト値                                  |
| ----------------------------- | --------------------------------------------------------- | ------------------ | --------------------------------------------------- |
| `memory.max_file_bytes`       | `A13N_MEMORY__MAX_FILE_BYTES`                             | 整数               | minimum=1024; maximum=1048576; default=65536        |
| `memory.revisions_per_file`   | `A13N_MEMORY__REVISIONS_PER_FILE`                         | 整数               | minimum=1; maximum=1000; default=10                 |
| `memory.max_total_bytes`      | `A13N_MEMORY__MAX_TOTAL_BYTES`                            | 整数               | minimum=65536; maximum=1073741824; default=33554432 |
| `memory.mounts_per_thread`    | `A13N_MEMORY__MOUNTS_PER_THREAD`                          | 整数               | minimum=1; maximum=32; default=8                    |
| `memory.guide_bytes`          | `A13N_MEMORY__GUIDE_BYTES`                                | 整数               | minimum=256; maximum=65536; default=16384           |
| `memory.context_bytes`        | `A13N_MEMORY__CONTEXT_BYTES`                              | 整数               | minimum=1024; maximum=1048576; default=32768        |
| `memory.always_load_bytes`    | `A13N_MEMORY__ALWAYS_LOAD_BYTES`                          | 整数               | minimum=0; maximum=1048576; default=8192            |
| `memory.description_chars`    | `A13N_MEMORY__DESCRIPTION_CHARS`                          | 整数               | minimum=1; maximum=1000; default=200                |
| `memory.frontmatter_bytes`    | `A13N_MEMORY__FRONTMATTER_BYTES`                          | 整数               | minimum=128; maximum=16384; default=2048            |
| `memory.path_bytes`           | `A13N_MEMORY__PATH_BYTES`                                 | 整数               | minimum=16; maximum=1024; default=256               |
| `memory.write_retries`        | `A13N_MEMORY__WRITE_RETRIES`                              | 整数               | minimum=0; maximum=10; default=3                    |
| `memory.recall_limit`         | `A13N_MEMORY__RECALL_LIMIT`                               | 整数               | minimum=1; maximum=50; default=5                    |
| `memory.recall_bytes`         | `A13N_MEMORY__RECALL_BYTES`                               | 整数               | minimum=512; maximum=65536; default=8192            |
| `memory.recall_seconds`       | `A13N_MEMORY__RECALL_SECONDS`                             | 数値               | maximum=30; exclusiveMinimum=0; default=2           |
| `memory.record_chars`         | `A13N_MEMORY__RECORD_CHARS`                               | 整数               | minimum=1; maximum=8000; default=8000               |
| `memory.default_guide.record` | `A13N_MEMORY__DEFAULT_GUIDE` （JSON フィールド `record`） | 文字列 または null | maxLength=65536; default=null                       |

## `providers`

| 設定項目                                  | 環境変数                                                            | 型・選択肢                                                                     | 制約とデフォルト値                                            |
| ----------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------ | ------------------------------------------------------------- |
| `providers.auto_prompt_cache`             | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`                                 | オブジェクト または 真偽値 または "5m", "30m", "1h", "12h" または "all", "off" | —                                                             |
| `providers.auto_prompt_cache.default`     | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` （JSON フィールド `default`）   | 真偽値 または "5m", "30m", "1h", "12h" または "all", "off"                     | default=true                                                  |
| `providers.auto_prompt_cache.anthropic`   | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` （JSON フィールド `anthropic`） | 真偽値 または "5m", "1h" または "all", "off" または null                       | default=null                                                  |
| `providers.auto_prompt_cache.openai`      | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` （JSON フィールド `openai`）    | 真偽値 または "30m", "12h" または "all", "off" または null                     | default=null                                                  |
| `providers.forward_model_context_headers` | `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS`                     | 真偽値                                                                         | default=true                                                  |
| `providers.forward_mcp_context_headers`   | `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS`                       | 真偽値                                                                         | default=true                                                  |
| `providers.direct_tool_grants`            | `A13N_PROVIDERS__DIRECT_TOOL_GRANTS`                                | オブジェクト                                                                   | —                                                             |
| `providers.http_origins`                  | `A13N_PROVIDERS__HTTP_ORIGINS`                                      | 文字列 の配列                                                                  | default=[]                                                    |
| `providers.require_https`                 | `A13N_PROVIDERS__REQUIRE_HTTPS`                                     | 真偽値                                                                         | default=true                                                  |
| `providers.private_network_access`        | `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`                            | "deny", "allow_local"                                                          | default="deny"                                                |
| `providers.return_urls`                   | `A13N_PROVIDERS__RETURN_URLS`                                       | 文字列 の配列                                                                  | default=[]                                                    |
| `providers.mcp_servers`                   | `A13N_PROVIDERS__MCP_SERVERS`                                       | オブジェクト の配列                                                            | default=[]                                                    |
| `providers.flow_seconds`                  | `A13N_PROVIDERS__FLOW_SECONDS`                                      | 整数                                                                           | minimum=30; maximum=1800; default=600                         |
| `providers.operation_seconds`             | `A13N_PROVIDERS__OPERATION_SECONDS`                                 | 数値                                                                           | minimum=2; maximum=30; default=10                             |
| `providers.operation_scan_seconds`        | `A13N_PROVIDERS__OPERATION_SCAN_SECONDS`                            | 数値                                                                           | maximum=3600; exclusiveMinimum=0; default=30                  |
| `providers.discovery_ttl`                 | `A13N_PROVIDERS__DISCOVERY_TTL`                                     | 整数                                                                           | minimum=1; maximum=86400; default=300                         |
| `providers.tool_call_seconds`             | `A13N_PROVIDERS__TOOL_CALL_SECONDS`                                 | 数値                                                                           | maximum=600; exclusiveMinimum=0; default=60                   |
| `providers.model_timeout`                 | `A13N_PROVIDERS__MODEL_TIMEOUT`                                     | 数値                                                                           | maximum=3600; exclusiveMinimum=0; default=300                 |
| `providers.response_bytes`                | `A13N_PROVIDERS__RESPONSE_BYTES`                                    | 整数                                                                           | minimum=65536; maximum=268435456; default=16777216            |
| `providers.chatgpt_client_id`             | `A13N_PROVIDERS__CHATGPT_CLIENT_ID`                                 | 文字列 または null                                                             | minLength=1; maxLength=256; default=null                      |
| `providers.chatgpt_redirect_uri`          | `A13N_PROVIDERS__CHATGPT_REDIRECT_URI`                              | 文字列                                                                         | maxLength=2048; default="http://127.0.0.1:1456/auth/callback" |
| `providers.google_ai_plan_client_id`      | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_ID`                          | 文字列 または null                                                             | minLength=1; maxLength=256; default=null                      |
| `providers.google_ai_plan_client_secret`  | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_SECRET`                      | 文字列 または null                                                             | format="password"; default=null                               |
| `providers.google_ai_plan_redirect_uri`   | `A13N_PROVIDERS__GOOGLE_AI_PLAN_REDIRECT_URI`                       | 文字列                                                                         | default="http://127.0.0.1:1457/oauth2callback"                |

## `secrets`

| 設定項目                      | 環境変数                            | 型・選択肢      | 制約とデフォルト値                 |
| ----------------------------- | ----------------------------------- | --------------- | ---------------------------------- |
| `secrets.allowed_origins`     | `A13N_SECRETS__ALLOWED_ORIGINS`     | 文字列の配列    | default=[]                         |
| `secrets.profiles`            | `A13N_SECRETS__PROFILES`            | オブジェクト    | —                                  |
| `secrets.refresh_seconds`     | `A13N_SECRETS__REFRESH_SECONDS`     | 数値または null | minimum=1; default=300.0           |
| `secrets.burst_cache_seconds` | `A13N_SECRETS__BURST_CACHE_SECONDS` | 数値            | minimum=0; default=5.0             |
| `secrets.operation_seconds`   | `A13N_SECRETS__OPERATION_SECONDS`   | 数値            | minimum=1; maximum=60; default=5.0 |

## `connector_events`

| 設定項目                                  | 環境変数                                        | 型・選択肢         | 制約とデフォルト値                            |
| ----------------------------------------- | ----------------------------------------------- | ------------------ | --------------------------------------------- |
| `connector_events.public_url`             | `A13N_CONNECTOR_EVENTS__PUBLIC_URL`             | 文字列 または null | maxLength=2048; default=null                  |
| `connector_events.body_bytes`             | `A13N_CONNECTOR_EVENTS__BODY_BYTES`             | 整数               | minimum=1024; maximum=1048576; default=262144 |
| `connector_events.pending_per_provider`   | `A13N_CONNECTOR_EVENTS__PENDING_PER_PROVIDER`   | 整数               | minimum=1; maximum=1000000; default=10000     |
| `connector_events.unmatched_per_provider` | `A13N_CONNECTOR_EVENTS__UNMATCHED_PER_PROVIDER` | 整数               | minimum=1; maximum=10000; default=100         |
| `connector_events.unmatched_seconds`      | `A13N_CONNECTOR_EVENTS__UNMATCHED_SECONDS`      | 整数               | minimum=30; maximum=3600; default=300         |
| `connector_events.scan_seconds`           | `A13N_CONNECTOR_EVENTS__SCAN_SECONDS`           | 数値               | maximum=60; exclusiveMinimum=0; default=1     |
| `connector_events.batch`                  | `A13N_CONNECTOR_EVENTS__BATCH`                  | 整数               | minimum=1; maximum=256; default=32            |
| `connector_events.max_attempts`           | `A13N_CONNECTOR_EVENTS__MAX_ATTEMPTS`           | 整数               | minimum=1; maximum=100; default=10            |
| `connector_events.payload_days`           | `A13N_CONNECTOR_EVENTS__PAYLOAD_DAYS`           | 整数               | minimum=1; maximum=365; default=7             |
| `connector_events.retention_days`         | `A13N_CONNECTOR_EVENTS__RETENTION_DAYS`         | 整数               | minimum=1; maximum=3650; default=30           |

## `plugins`

| 設定項目                         | 環境変数                               | 型・選択肢    | 制約とデフォルト値 |
| -------------------------------- | -------------------------------------- | ------------- | ------------------ |
| `plugins.keys`                   | `A13N_PLUGINS__KEYS`                   | 文字列 の配列 | default=[]         |
| `plugins.bootstrap_enabled_apps` | `A13N_PLUGINS__BOOTSTRAP_ENABLED_APPS` | 文字列 の配列 | default=[]         |

## `composer`

| 設定項目          | 環境変数                | 型・選択肢    | 制約とデフォルト値                                                                                                                                  |
| ----------------- | ----------------------- | ------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `composer.models` | `A13N_COMPOSER__MODELS` | 文字列 の配列 | default=["claude-opus-5-6", "claude-sonnet-5-6", "gpt-5.6-luna", "claude-sonnet-5-5", "claude-sonnet-5", "deepseek-v4.1-flash", "gemini-3.8-flash"] |

## `telemetry`

| 設定項目                        | 環境変数                              | 型・選択肢                          | 制約とデフォルト値                                              |
| ------------------------------- | ------------------------------------- | ----------------------------------- | --------------------------------------------------------------- |
| `telemetry.log_level`           | `A13N_TELEMETRY__LOG_LEVEL`           | "DEBUG", "INFO", "WARNING", "ERROR" | default="INFO"                                                  |
| `telemetry.log_format`          | `A13N_TELEMETRY__LOG_FORMAT`          | "pretty", "json"                    | default="json"                                                  |
| `telemetry.log_stdout`          | `A13N_TELEMETRY__LOG_STDOUT`          | 真偽値                              | default=true                                                    |
| `telemetry.log_file`            | `A13N_TELEMETRY__LOG_FILE`            | 文字列 または null                  | format="path"; default=null                                     |
| `telemetry.log_file_max_mb`     | `A13N_TELEMETRY__LOG_FILE_MAX_MB`     | 整数                                | minimum=1; maximum=10240; default=100                           |
| `telemetry.log_file_backups`    | `A13N_TELEMETRY__LOG_FILE_BACKUPS`    | 整数                                | minimum=1; maximum=100; default=5                               |
| `telemetry.metrics_port`        | `A13N_TELEMETRY__METRICS_PORT`        | 整数 または null                    | minimum=1; maximum=65535; default=null                          |
| `telemetry.trace_backend`       | `A13N_TELEMETRY__TRACE_BACKEND`       | "none", "langfuse", "logfire"       | default="none"                                                  |
| `telemetry.trace_url`           | `A13N_TELEMETRY__TRACE_URL`           | 文字列 または null                  | maxLength=2048; `pattern="^https?://[^\\s?#@]+$"`; default=null |
| `telemetry.trace_environment`   | `A13N_TELEMETRY__TRACE_ENVIRONMENT`   | 文字列 または null                  | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.trace_release`       | `A13N_TELEMETRY__TRACE_RELEASE`       | 文字列 または null                  | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.langfuse_project_id` | `A13N_TELEMETRY__LANGFUSE_PROJECT_ID` | 文字列 または null                  | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_public_key` | `A13N_TELEMETRY__LANGFUSE_PUBLIC_KEY` | 文字列 または null                  | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_secret_key` | `A13N_TELEMETRY__LANGFUSE_SECRET_KEY` | 文字列 または null                  | format="password"; default=null                                 |
| `telemetry.logfire_write_token` | `A13N_TELEMETRY__LOGFIRE_WRITE_TOKEN` | 文字列 または null                  | format="password"; default=null                                 |
| `telemetry.logfire_read_token`  | `A13N_TELEMETRY__LOGFIRE_READ_TOKEN`  | 文字列 または null                  | format="password"; default=null                                 |
| `telemetry.trace_content`       | `A13N_TELEMETRY__TRACE_CONTENT`       | "none", "standard", "full"          | default="standard"                                              |
| `telemetry.trace_query_timeout` | `A13N_TELEMETRY__TRACE_QUERY_TIMEOUT` | 数値                                | maximum=60; exclusiveMinimum=0; default=10                      |

## `monitoring`

| 設定項目                                   | 環境変数                                         | 型・選択肢               | 制約とデフォルト値                               |
| ------------------------------------------ | ------------------------------------------------ | ------------------------ | ------------------------------------------------ |
| `monitoring.enabled`                       | `A13N_MONITORING__ENABLED`                       | 真偽値                   | default=true                                     |
| `monitoring.allow_loopback_ws`             | `A13N_MONITORING__ALLOW_LOOPBACK_WS`             | 真偽値                   | default=false                                    |
| `monitoring.max_devices`                   | `A13N_MONITORING__MAX_DEVICES`                   | 整数                     | minimum=1; maximum=512; default=64               |
| `monitoring.poll_seconds`                  | `A13N_MONITORING__POLL_SECONDS`                  | 数値                     | minimum=5; maximum=60; default=10                |
| `monitoring.request_seconds`               | `A13N_MONITORING__REQUEST_SECONDS`               | 数値                     | minimum=1; maximum=30; default=5                 |
| `monitoring.query_concurrency`             | `A13N_MONITORING__QUERY_CONCURRENCY`             | 整数                     | minimum=1; maximum=64; default=8                 |
| `monitoring.query_seconds`                 | `A13N_MONITORING__QUERY_SECONDS`                 | 数値                     | minimum=1; maximum=30; default=5                 |
| `monitoring.query_bytes`                   | `A13N_MONITORING__QUERY_BYTES`                   | 整数                     | minimum=65536; maximum=16777216; default=4194304 |
| `monitoring.deployment_preset`             | `A13N_MONITORING__DEPLOYMENT_PRESET`             | オブジェクト または null | default=null                                     |
| `monitoring.deployment_query_bearer_token` | `A13N_MONITORING__DEPLOYMENT_QUERY_BEARER_TOKEN` | 文字列 または null       | format="password"; default=null                  |
| `monitoring.collectors`                    | `A13N_MONITORING__COLLECTORS`                    | オブジェクト             | —                                                |
| `monitoring.collector_seconds`             | `A13N_MONITORING__COLLECTOR_SECONDS`             | 数値                     | minimum=10; maximum=300; default=30              |
| `monitoring.collector_targets`             | `A13N_MONITORING__COLLECTOR_TARGETS`             | 整数                     | minimum=1; maximum=4096; default=512             |
