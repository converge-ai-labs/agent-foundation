---
title: Service 설정 레퍼런스
sidebarTitle: 설정 레퍼런스
description: Service의 모든 설정 필드에 해당하는 환경 변수, 타입, 제약 조건, 기본값을 확인합니다.
---

섹션별로 설정을 찾아 TOML 키와 환경 변수, 허용되는 타입과 범위, 기본값을 확인합니다. 배포를 구성하려면 [Service 구성](configuration.md)에서 설정 우선순위, 역할과 스토리지 요구 사항, 필드 간 검증 규칙을 참고합니다.

예를 들어 `server.port`는 TOML의 `[server]` 섹션에서 `port`로 설정하거나 환경 변수 `A13N_SERVER__PORT`로 설정합니다. **JSON 필드**로 표시한 항목은 같은 환경 변수의 JSON 객체에 함께 지정합니다. 예를 들어 `A13N_AUTH__MAIL`에는 메일 설정을 담은 JSON 객체를 지정합니다. 환경 변수 값은 파일에 지정한 해당 필드의 값을 대체합니다. 중첩 설정의 경우 객체 전체를 대체합니다.

다음 표는 이 소스 버전의 내장 설정을 설명합니다. 시크릿의 기본값은 가려서 표시합니다. 이름이 지정된 열거형과 유니언 정의를 포함한 전체 스키마는 [Service 설정 JSON](/reference/service-settings.json)을 내려받아 확인하세요. 배포판별 확장 설정은 각 배포판 문서를 참고하세요.

이 표는 `Settings`에서 생성합니다. 설정 정의를 변경했다면 `uv run --locked python scripts/docs/references.py`로 영어 레퍼런스를 다시 생성한 다음 번역된 행도 그에 맞게 갱신합니다.

## `server`

| 설정                       | 환경 변수                        | 타입 / 선택지    | 제약 조건 및 기본값                             |
| -------------------------- | -------------------------------- | ---------------- | ----------------------------------------------- |
| `server.host`              | `A13N_SERVER__HOST`              | 문자열           | default="127.0.0.1"                             |
| `server.port`              | `A13N_SERVER__PORT`              | 정수             | minimum=1; maximum=65535; default=8000          |
| `server.public_url`        | `A13N_SERVER__PUBLIC_URL`        | 문자열           | maxLength=2048; default="http://127.0.0.1:8000" |
| `server.control_url`       | `A13N_SERVER__CONTROL_URL`       | 문자열 또는 null | maxLength=2048; default=null                    |
| `server.trusted_proxies`   | `A13N_SERVER__TRUSTED_PROXIES`   | 문자열 배열      | default=[]                                      |
| `server.request_bytes`     | `A13N_SERVER__REQUEST_BYTES`     | 정수             | minimum=1024; maximum=33554432; default=2097152 |
| `server.request_timeout`   | `A13N_SERVER__REQUEST_TIMEOUT`   | 수               | maximum=60; exclusiveMinimum=0; default=10      |
| `server.readiness_timeout` | `A13N_SERVER__READINESS_TIMEOUT` | 수               | maximum=30; exclusiveMinimum=0; default=2       |
| `server.shutdown_timeout`  | `A13N_SERVER__SHUTDOWN_TIMEOUT`  | 정수             | minimum=1; maximum=300; default=15              |
| `server.tls_certificate`   | `A13N_SERVER__TLS_CERTIFICATE`   | 문자열 또는 null | format="path"; default=null                     |
| `server.tls_key`           | `A13N_SERVER__TLS_KEY`           | 문자열 또는 null | format="path"; default=null                     |

## `database`

| 설정                                          | 환경 변수                                           | 타입 / 선택지 | 제약 조건 및 기본값                               |
| --------------------------------------------- | --------------------------------------------------- | ------------- | ------------------------------------------------- |
| `database.url`                                | `A13N_DATABASE__URL`                                | 문자열        | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `database.auto_migrate`                       | `A13N_DATABASE__AUTO_MIGRATE`                       | 불리언        | default=true                                      |
| `database.auto_migrate_apps`                  | `A13N_DATABASE__AUTO_MIGRATE_APPS`                  | 불리언        | default=true                                      |
| `database.pool_size`                          | `A13N_DATABASE__POOL_SIZE`                          | 정수          | minimum=1; maximum=1024; default=32               |
| `database.connect_timeout`                    | `A13N_DATABASE__CONNECT_TIMEOUT`                    | 정수          | minimum=1; maximum=60; default=5                  |
| `database.statement_timeout`                  | `A13N_DATABASE__STATEMENT_TIMEOUT`                  | 정수          | minimum=1; maximum=300; default=10                |
| `database.migration_advisory_lock_timeout`    | `A13N_DATABASE__MIGRATION_ADVISORY_LOCK_TIMEOUT`    | 정수          | minimum=1; maximum=3600; default=900              |
| `database.migration_lock_timeout`             | `A13N_DATABASE__MIGRATION_LOCK_TIMEOUT`             | 정수          | minimum=1; maximum=60; default=3                  |
| `database.migration_statement_timeout`        | `A13N_DATABASE__MIGRATION_STATEMENT_TIMEOUT`        | 정수          | minimum=1; maximum=3600; default=900              |
| `database.migration_idle_transaction_timeout` | `A13N_DATABASE__MIGRATION_IDLE_TRANSACTION_TIMEOUT` | 정수          | minimum=1; maximum=300; default=30                |

## `objects`

| 설정                                   | 환경 변수                                    | 타입 / 선택지                       | 제약 조건 및 기본값                               |
| -------------------------------------- | -------------------------------------------- | ----------------------------------- | ------------------------------------------------- |
| `objects.backend`                      | `A13N_OBJECTS__BACKEND`                      | "local", "s3"                       | default="local"                                   |
| `objects.root`                         | `A13N_OBJECTS__ROOT`                         | 문자열                              | format="path"; default="var/service/objects"      |
| `objects.bucket`                       | `A13N_OBJECTS__BUCKET`                       | 문자열 또는 null                    | default=null                                      |
| `objects.prefix`                       | `A13N_OBJECTS__PREFIX`                       | 문자열                              | default=""                                        |
| `objects.endpoint_url`                 | `A13N_OBJECTS__ENDPOINT_URL`                 | 문자열 또는 null                    | default=null                                      |
| `objects.path_style`                   | `A13N_OBJECTS__PATH_STYLE`                   | 불리언                              | default=false                                     |
| `objects.addressing_style`             | `A13N_OBJECTS__ADDRESSING_STYLE`             | "auto", "path", "virtual" 또는 null | default=null                                      |
| `objects.region`                       | `A13N_OBJECTS__REGION`                       | 문자열 또는 null                    | default=null                                      |
| `objects.access_key_id`                | `A13N_OBJECTS__ACCESS_KEY_ID`                | 문자열 또는 null                    | format="password"; default=null                   |
| `objects.secret_access_key`            | `A13N_OBJECTS__SECRET_ACCESS_KEY`            | 문자열 또는 null                    | format="password"; default=null                   |
| `objects.max_bytes`                    | `A13N_OBJECTS__MAX_BYTES`                    | 정수                                | minimum=65536; maximum=67108864; default=16777216 |
| `objects.max_pool_connections`         | `A13N_OBJECTS__MAX_POOL_CONNECTIONS`         | 정수                                | minimum=1; maximum=1024; default=32               |
| `objects.cleanup_max_pool_connections` | `A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS` | 정수                                | minimum=1; maximum=1024; default=4                |
| `objects.timeout`                      | `A13N_OBJECTS__TIMEOUT`                      | 수                                  | maximum=60; exclusiveMinimum=0; default=5         |
| `objects.upload_bytes`                 | `A13N_OBJECTS__UPLOAD_BYTES`                 | 정수                                | minimum=1; maximum=33554432; default=8388608      |
| `objects.upload_limit`                 | `A13N_OBJECTS__UPLOAD_LIMIT`                 | 정수                                | minimum=1; maximum=1000; default=60               |
| `objects.upload_window_seconds`        | `A13N_OBJECTS__UPLOAD_WINDOW_SECONDS`        | 정수                                | minimum=1; maximum=3600; default=60               |

## `object_store`

| 설정                                 | 환경 변수                                  | 타입 / 선택지 | 제약 조건 및 기본값               |
| ------------------------------------ | ------------------------------------------ | ------------- | --------------------------------- |
| `object_store.temporary_ttl_seconds` | `A13N_OBJECT_STORE__TEMPORARY_TTL_SECONDS` | 수            | exclusiveMinimum=0; default=86400 |
| `object_store.max_temporary_objects` | `A13N_OBJECT_STORE__MAX_TEMPORARY_OBJECTS` | 정수          | minimum=1; default=32             |
| `object_store.max_temporary_bytes`   | `A13N_OBJECT_STORE__MAX_TEMPORARY_BYTES`   | 정수          | minimum=1; default=67108864       |

## `redis`

| 설정            | 환경 변수             | 타입 / 선택지 | 제약 조건 및 기본값                               |
| --------------- | --------------------- | ------------- | ------------------------------------------------- |
| `redis.url`     | `A13N_REDIS__URL`     | 문자열        | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `redis.timeout` | `A13N_REDIS__TIMEOUT` | 수            | maximum=30; exclusiveMinimum=0; default=2         |

## `auth`

| 설정                             | 환경 변수                                            | 타입 / 선택지     | 제약 조건 및 기본값                           |
| -------------------------------- | ---------------------------------------------------- | ----------------- | --------------------------------------------- |
| `auth.password_enabled`          | `A13N_AUTH__PASSWORD_ENABLED`                        | 불리언            | default=true                                  |
| `auth.oidc.providers`            | `A13N_AUTH__OIDC` (JSON 필드 `providers`)            | 객체              | —                                             |
| `auth.oidc.defaults`             | `A13N_AUTH__OIDC` (JSON 필드 `defaults`)             | 객체 배열         | —                                             |
| `auth.oidc.session_seconds`      | `A13N_AUTH__OIDC` (JSON 필드 `session_seconds`)      | 정수              | minimum=60; maximum=604800; default=43200     |
| `auth.oidc.start_limit`          | `A13N_AUTH__OIDC` (JSON 필드 `start_limit`)          | 정수              | minimum=1; maximum=1000; default=30           |
| `auth.oidc.start_window_seconds` | `A13N_AUTH__OIDC` (JSON 필드 `start_window_seconds`) | 정수              | minimum=1; maximum=3600; default=60           |
| `auth.session_seconds`           | `A13N_AUTH__SESSION_SECONDS`                         | 정수              | minimum=60; maximum=604800; default=43200     |
| `auth.login_limit`               | `A13N_AUTH__LOGIN_LIMIT`                             | 정수              | minimum=1; maximum=1000; default=10           |
| `auth.login_window_seconds`      | `A13N_AUTH__LOGIN_WINDOW_SECONDS`                    | 정수              | minimum=1; maximum=3600; default=60           |
| `auth.invitation_seconds`        | `A13N_AUTH__INVITATION_SECONDS`                      | 정수              | minimum=3600; maximum=2592000; default=604800 |
| `auth.link_seconds`              | `A13N_AUTH__LINK_SECONDS`                            | 정수              | minimum=300; maximum=86400; default=3600      |
| `auth.expiry_scan_seconds`       | `A13N_AUTH__EXPIRY_SCAN_SECONDS`                     | 수                | maximum=3600; exclusiveMinimum=0; default=60  |
| `auth.mail.smtp_host`            | `A13N_AUTH__MAIL` (JSON 필드 `smtp_host`)            | 문자열 또는 null  | maxLength=253; default=null                   |
| `auth.mail.smtp_port`            | `A13N_AUTH__MAIL` (JSON 필드 `smtp_port`)            | 정수              | minimum=1; maximum=65535; default=587         |
| `auth.mail.smtp_security`        | `A13N_AUTH__MAIL` (JSON 필드 `smtp_security`)        | "starttls", "tls" | default="starttls"                            |
| `auth.mail.smtp_username`        | `A13N_AUTH__MAIL` (JSON 필드 `smtp_username`)        | 문자열 또는 null  | maxLength=320; default=null                   |
| `auth.mail.smtp_password`        | `A13N_AUTH__MAIL` (JSON 필드 `smtp_password`)        | 문자열 또는 null  | format="password"; default=null               |
| `auth.mail.sender`               | `A13N_AUTH__MAIL` (JSON 필드 `sender`)               | 문자열 또는 null  | maxLength=320; default=null                   |
| `auth.mail.timeout`              | `A13N_AUTH__MAIL` (JSON 필드 `timeout`)              | 수                | maximum=60; exclusiveMinimum=0; default=10    |

## `encryption`

| 설정                       | 환경 변수                        | 타입 / 선택지    | 제약 조건 및 기본값                      |
| -------------------------- | -------------------------------- | ---------------- | ---------------------------------------- |
| `encryption.active_key_id` | `A13N_ENCRYPTION__ACTIVE_KEY_ID` | 문자열 또는 null | minLength=1; maxLength=128; default=null |
| `encryption.keys`          | `A13N_ENCRYPTION__KEYS`          | 객체             | —                                        |
| `encryption.key_file`      | `A13N_ENCRYPTION__KEY_FILE`      | 문자열 또는 null | format="path"; default=null              |

## `control`

| 설정                                  | 환경 변수                                   | 타입 / 선택지 | 제약 조건 및 기본값                             |
| ------------------------------------- | ------------------------------------------- | ------------- | ----------------------------------------------- |
| `control.realtime_ice_servers`        | `A13N_CONTROL__REALTIME_ICE_SERVERS`        | 객체 배열     | default=[]                                      |
| `control.update_notices_enabled`      | `A13N_CONTROL__UPDATE_NOTICES_ENABLED`      | 불리언        | default=true                                    |
| `control.scan_seconds`                | `A13N_CONTROL__SCAN_SECONDS`                | 수            | maximum=60; exclusiveMinimum=0; default=1       |
| `control.sweep_batch`                 | `A13N_CONTROL__SWEEP_BATCH`                 | 정수          | minimum=1; maximum=10000; default=100           |
| `control.inbox_count`                 | `A13N_CONTROL__INBOX_COUNT`                 | 정수          | minimum=1; maximum=10000; default=128           |
| `control.inbox_bytes`                 | `A13N_CONTROL__INBOX_BYTES`                 | 정수          | minimum=1024; maximum=16777216; default=2097152 |
| `control.browser_control_min_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MIN_SECONDS` | 정수          | minimum=1; default=60                           |
| `control.browser_control_max_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MAX_SECONDS` | 정수          | minimum=1; maximum=31536000; default=3600       |
| `control.browser_control_seconds`     | `A13N_CONTROL__BROWSER_CONTROL_SECONDS`     | 정수          | minimum=1; default=300                          |
| `control.browser_notice_seconds`      | `A13N_CONTROL__BROWSER_NOTICE_SECONDS`      | 정수          | minimum=60; maximum=604800; default=86400       |
| `control.desktop_control_min_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MIN_SECONDS` | 정수          | minimum=1; default=60                           |
| `control.desktop_control_max_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MAX_SECONDS` | 정수          | minimum=1; maximum=31536000; default=3600       |
| `control.desktop_control_seconds`     | `A13N_CONTROL__DESKTOP_CONTROL_SECONDS`     | 정수          | minimum=1; default=300                          |
| `control.desktop_notice_seconds`      | `A13N_CONTROL__DESKTOP_NOTICE_SECONDS`      | 정수          | minimum=60; maximum=604800; default=86400       |
| `control.subscriptions`               | `A13N_CONTROL__SUBSCRIPTIONS`               | 정수          | minimum=1; maximum=1000; default=32             |
| `control.max_agent_skills`            | `A13N_CONTROL__MAX_AGENT_SKILLS`            | 정수          | minimum=1; maximum=10000; default=2048          |
| `control.webhook_timeout`             | `A13N_CONTROL__WEBHOOK_TIMEOUT`             | 수            | maximum=30; exclusiveMinimum=0; default=10      |
| `control.import_timeout`              | `A13N_CONTROL__IMPORT_TIMEOUT`              | 수            | maximum=120; exclusiveMinimum=0; default=30     |
| `control.stream_refresh_seconds`      | `A13N_CONTROL__STREAM_REFRESH_SECONDS`      | 수            | maximum=60; exclusiveMinimum=0; default=2       |

## `schedules`

| 설정                              | 환경 변수                               | 타입 / 선택지 | 제약 조건 및 기본값                        |
| --------------------------------- | --------------------------------------- | ------------- | ------------------------------------------ |
| `schedules.scan_seconds`          | `A13N_SCHEDULES__SCAN_SECONDS`          | 수            | maximum=300; exclusiveMinimum=0; default=5 |
| `schedules.batch`                 | `A13N_SCHEDULES__BATCH`                 | 정수          | minimum=1; maximum=1000; default=100       |
| `schedules.max_per_workspace`     | `A13N_SCHEDULES__MAX_PER_WORKSPACE`     | 정수          | minimum=1; maximum=100000; default=1000    |
| `schedules.dispatch_max_attempts` | `A13N_SCHEDULES__DISPATCH_MAX_ATTEMPTS` | 정수          | minimum=1; maximum=20; default=5           |

## `outbox`

| 설정                                          | 환경 변수                                                         | 타입 / 선택지 | 제약 조건 및 기본값                            |
| --------------------------------------------- | ----------------------------------------------------------------- | ------------- | ---------------------------------------------- |
| `outbox.purge_interval_seconds`               | `A13N_OUTBOX__PURGE_INTERVAL_SECONDS`                             | 수            | maximum=3600; exclusiveMinimum=0; default=60   |
| `outbox.purge_batch`                          | `A13N_OUTBOX__PURGE_BATCH`                                        | 정수          | minimum=1; maximum=10000; default=1000         |
| `outbox.purge_budget_seconds`                 | `A13N_OUTBOX__PURGE_BUDGET_SECONDS`                               | 수            | maximum=60; exclusiveMinimum=0; default=5      |
| `outbox.defaults.delivered_retention_seconds` | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `delivered_retention_seconds`) | 정수          | minimum=1; maximum=31536000; default=86400     |
| `outbox.defaults.dead_retention_seconds`      | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `dead_retention_seconds`)      | 정수          | minimum=1; maximum=31536000; default=1209600   |
| `outbox.defaults.max_attempts`                | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `max_attempts`)                | 정수          | minimum=1; maximum=100; default=12             |
| `outbox.defaults.batch`                       | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `batch`)                       | 정수          | minimum=1; maximum=1000; default=32            |
| `outbox.defaults.parallel`                    | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `parallel`)                    | 정수          | minimum=1; maximum=128; default=8              |
| `outbox.defaults.lease_seconds`               | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `lease_seconds`)               | 수            | minimum=10; maximum=600; default=60            |
| `outbox.defaults.backlog_count`               | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `backlog_count`)               | 정수          | minimum=1; maximum=1000000; default=10000      |
| `outbox.defaults.backlog_age_seconds`         | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `backlog_age_seconds`)         | 수            | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.defaults.backlog_alert_seconds`       | `A13N_OUTBOX__DEFAULTS` (JSON 필드 `backlog_alert_seconds`)       | 수            | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.by_kind`                              | `A13N_OUTBOX__BY_KIND`                                            | 객체          | —                                              |

## `worker`

| 설정                                            | 환경 변수                                             | 타입 / 선택지 | 제약 조건 및 기본값                              |
| ----------------------------------------------- | ----------------------------------------------------- | ------------- | ------------------------------------------------ |
| `worker.realtime_slots`                         | `A13N_WORKER__REALTIME_SLOTS`                         | 정수          | minimum=1; maximum=1024; default=8               |
| `worker.realtime_max_duration_seconds`          | `A13N_WORKER__REALTIME_MAX_DURATION_SECONDS`          | 정수          | minimum=30; maximum=14400; default=1800          |
| `worker.realtime_idle_seconds`                  | `A13N_WORKER__REALTIME_IDLE_SECONDS`                  | 정수          | minimum=0; maximum=3600; default=300             |
| `worker.realtime_call_limit`                    | `A13N_WORKER__REALTIME_CALL_LIMIT`                    | 정수          | minimum=1; default=32                            |
| `worker.realtime_pcm_limit`                     | `A13N_WORKER__REALTIME_PCM_LIMIT`                     | 정수          | minimum=1; default=8                             |
| `worker.realtime_accepted_limit`                | `A13N_WORKER__REALTIME_ACCEPTED_LIMIT`                | 정수          | minimum=1; default=16                            |
| `worker.realtime_ticket_limit`                  | `A13N_WORKER__REALTIME_TICKET_LIMIT`                  | 정수          | minimum=1; default=128                           |
| `worker.slots`                                  | `A13N_WORKER__SLOTS`                                  | 정수          | minimum=1; maximum=1024; default=128             |
| `worker.max_attempts`                           | `A13N_WORKER__MAX_ATTEMPTS`                           | 정수          | minimum=1; maximum=20; default=3                 |
| `worker.model_recovery_max_attempts`            | `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS`            | 정수          | minimum=1; maximum=20; default=8                 |
| `worker.model_recovery_backoff_initial_seconds` | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_INITIAL_SECONDS` | 수            | minimum=0; maximum=300; default=2.0              |
| `worker.model_recovery_backoff_max_seconds`     | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_MAX_SECONDS`     | 수            | minimum=0; maximum=600; default=60.0             |
| `worker.lease_seconds`                          | `A13N_WORKER__LEASE_SECONDS`                          | 정수          | minimum=3; maximum=300; default=30               |
| `worker.scan_seconds`                           | `A13N_WORKER__SCAN_SECONDS`                           | 수            | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.authority_seconds`                      | `A13N_WORKER__AUTHORITY_SECONDS`                      | 수            | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.drain_seconds`                          | `A13N_WORKER__DRAIN_SECONDS`                          | 수            | maximum=300; exclusiveMinimum=0; default=10      |
| `worker.post_run_concurrency`                   | `A13N_WORKER__POST_RUN_CONCURRENCY`                   | 정수          | minimum=1; maximum=1024; default=16              |
| `worker.post_run_seconds`                       | `A13N_WORKER__POST_RUN_SECONDS`                       | 수            | maximum=300; exclusiveMinimum=0; default=30      |
| `worker.delivery_count`                         | `A13N_WORKER__DELIVERY_COUNT`                         | 정수          | minimum=1; maximum=128; default=8                |
| `worker.delivery_bytes`                         | `A13N_WORKER__DELIVERY_BYTES`                         | 정수          | minimum=1024; maximum=16777216; default=262144   |
| `worker.output_bytes`                           | `A13N_WORKER__OUTPUT_BYTES`                           | 정수          | minimum=1024; maximum=16777216; default=1048576  |
| `worker.page_items`                             | `A13N_WORKER__PAGE_ITEMS`                             | 정수          | minimum=16; maximum=4096; default=256            |
| `worker.page_bytes`                             | `A13N_WORKER__PAGE_BYTES`                             | 정수          | minimum=65536; maximum=16777216; default=1048576 |
| `worker.content_bytes`                          | `A13N_WORKER__CONTENT_BYTES`                          | 정수          | minimum=1024; maximum=16777216; default=65536    |
| `worker.compression_level`                      | `A13N_WORKER__COMPRESSION_LEVEL`                      | 정수          | minimum=1; maximum=19; default=3                 |
| `worker.stream_length`                          | `A13N_WORKER__STREAM_LENGTH`                          | 정수          | minimum=16; maximum=100000; default=10000        |
| `worker.stream_ttl`                             | `A13N_WORKER__STREAM_TTL`                             | 정수          | minimum=1; maximum=86400; default=600            |
| `worker.stream_coalesce_seconds`                | `A13N_WORKER__STREAM_COALESCE_SECONDS`                | 수            | minimum=0; maximum=1; default=0.1                |
| `worker.stream_trim_seconds`                    | `A13N_WORKER__STREAM_TRIM_SECONDS`                    | 수            | minimum=0; maximum=600; default=10               |
| `worker.child_depth`                            | `A13N_WORKER__CHILD_DEPTH`                            | 정수          | minimum=0; maximum=16; default=4                 |
| `worker.child_count`                            | `A13N_WORKER__CHILD_COUNT`                            | 정수          | minimum=0; maximum=256; default=16               |

## `tool_executions`

| 설정                                          | 환경 변수                                           | 타입 / 선택지 | 제약 조건 및 기본값                         |
| --------------------------------------------- | --------------------------------------------------- | ------------- | ------------------------------------------- |
| `tool_executions.max_active`                  | `A13N_TOOL_EXECUTIONS__MAX_ACTIVE`                  | 정수          | minimum=1; maximum=1024; default=64         |
| `tool_executions.foreground_wait_seconds`     | `A13N_TOOL_EXECUTIONS__FOREGROUND_WAIT_SECONDS`     | 수            | minimum=0; maximum=300; default=5           |
| `tool_executions.delivered_retention_seconds` | `A13N_TOOL_EXECUTIONS__DELIVERED_RETENTION_SECONDS` | 정수          | minimum=1; maximum=31536000; default=3600   |
| `tool_executions.max_retention_seconds`       | `A13N_TOOL_EXECUTIONS__MAX_RETENTION_SECONDS`       | 정수          | minimum=1; maximum=31536000; default=86400  |
| `tool_executions.shutdown_grace_seconds`      | `A13N_TOOL_EXECUTIONS__SHUTDOWN_GRACE_SECONDS`      | 수            | minimum=0; maximum=3600; default=300        |
| `tool_executions.finalization_seconds`        | `A13N_TOOL_EXECUTIONS__FINALIZATION_SECONDS`        | 수            | maximum=300; exclusiveMinimum=0; default=10 |

## `run_search`

| 설정                              | 환경 변수                               | 타입 / 선택지 | 제약 조건 및 기본값                            |
| --------------------------------- | --------------------------------------- | ------------- | ---------------------------------------------- |
| `run_search.user_head_bytes`      | `A13N_RUN_SEARCH__USER_HEAD_BYTES`      | 정수          | minimum=256; maximum=6144; default=6144        |
| `run_search.user_tail_bytes`      | `A13N_RUN_SEARCH__USER_TAIL_BYTES`      | 정수          | minimum=256; maximum=2048; default=2048        |
| `run_search.assistant_head_bytes` | `A13N_RUN_SEARCH__ASSISTANT_HEAD_BYTES` | 정수          | minimum=256; maximum=4096; default=4096        |
| `run_search.assistant_tail_bytes` | `A13N_RUN_SEARCH__ASSISTANT_TAIL_BYTES` | 정수          | minimum=256; maximum=12288; default=12288      |
| `run_search.vector_bytes`         | `A13N_RUN_SEARCH__VECTOR_BYTES`         | 정수          | minimum=393216; maximum=786432; default=524288 |
| `run_search.target_bytes`         | `A13N_RUN_SEARCH__TARGET_BYTES`         | 정수          | minimum=327680; maximum=655360; default=393216 |
| `run_search.messages`             | `A13N_RUN_SEARCH__MESSAGES`             | 정수          | minimum=8; maximum=4096; default=512           |

## `environments`

| 설정                                           | 환경 변수                                            | 타입 / 선택지    | 제약 조건 및 기본값                           |
| ---------------------------------------------- | ---------------------------------------------------- | ---------------- | --------------------------------------------- |
| `environments.credential_sync_seconds`         | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_SECONDS`         | 수               | maximum=300; exclusiveMinimum=0; default=10   |
| `environments.credential_sync_timeout_seconds` | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_TIMEOUT_SECONDS` | 수               | maximum=60; exclusiveMinimum=0; default=10    |
| `environments.credential_sync_batch`           | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_BATCH`           | 정수             | minimum=1; maximum=1000; default=128          |
| `environments.scan_seconds`                    | `A13N_ENVIRONMENTS__SCAN_SECONDS`                    | 수               | maximum=300; exclusiveMinimum=0; default=5    |
| `environments.batch`                           | `A13N_ENVIRONMENTS__BATCH`                           | 정수             | minimum=1; maximum=1000; default=16           |
| `environments.operation_seconds`               | `A13N_ENVIRONMENTS__OPERATION_SECONDS`               | 수               | maximum=3600; exclusiveMinimum=0; default=120 |
| `environments.renewal_seconds`                 | `A13N_ENVIRONMENTS__RENEWAL_SECONDS`                 | 수               | maximum=60; exclusiveMinimum=0; default=20    |
| `environments.wait_seconds`                    | `A13N_ENVIRONMENTS__WAIT_SECONDS`                    | 수               | maximum=3600; exclusiveMinimum=0; default=300 |
| `environments.managed_count`                   | `A13N_ENVIRONMENTS__MANAGED_COUNT`                   | 정수             | minimum=1; maximum=100000; default=100        |
| `environments.docker_host`                     | `A13N_ENVIRONMENTS__DOCKER_HOST`                     | 문자열 또는 null | minLength=1; maxLength=2048; default=null     |
| `environments.docker_mount_roots`              | `A13N_ENVIRONMENTS__DOCKER_MOUNT_ROOTS`              | 문자열 배열      | maxItems=64; default=[]                       |
| `environments.kubernetes_clusters`             | `A13N_ENVIRONMENTS__KUBERNETES_CLUSTERS`             | 객체             | —                                             |

## `client_environments`

| 설정                                          | 환경 변수                                           | 타입 / 선택지 | 제약 조건 및 기본값                             |
| --------------------------------------------- | --------------------------------------------------- | ------------- | ----------------------------------------------- |
| `client_environments.transfer_seconds`        | `A13N_CLIENT_ENVIRONMENTS__TRANSFER_SECONDS`        | 수            | maximum=1800; exclusiveMinimum=0; default=120   |
| `client_environments.max_connections`         | `A13N_CLIENT_ENVIRONMENTS__MAX_CONNECTIONS`         | 정수          | minimum=1; maximum=10000; default=128           |
| `client_environments.max_sessions`            | `A13N_CLIENT_ENVIRONMENTS__MAX_SESSIONS`            | 정수          | minimum=1; maximum=10000; default=256           |
| `client_environments.initialization_seconds`  | `A13N_CLIENT_ENVIRONMENTS__INITIALIZATION_SECONDS`  | 수            | maximum=60; exclusiveMinimum=0; default=10      |
| `client_environments.heartbeat_seconds`       | `A13N_CLIENT_ENVIRONMENTS__HEARTBEAT_SECONDS`       | 수            | maximum=60; exclusiveMinimum=0; default=5       |
| `client_environments.allow_loopback_ws`       | `A13N_CLIENT_ENVIRONMENTS__ALLOW_LOOPBACK_WS`       | 불리언        | default=false                                   |
| `client_environments.max_requests`            | `A13N_CLIENT_ENVIRONMENTS__MAX_REQUESTS`            | 정수          | minimum=1; maximum=10000; default=128           |
| `client_environments.message_bytes`           | `A13N_CLIENT_ENVIRONMENTS__MESSAGE_BYTES`           | 정수          | minimum=4096; maximum=33554432; default=4194304 |
| `client_environments.request_seconds`         | `A13N_CLIENT_ENVIRONMENTS__REQUEST_SECONDS`         | 수            | maximum=3600; exclusiveMinimum=5; default=60    |
| `client_environments.response_margin_seconds` | `A13N_CLIENT_ENVIRONMENTS__RESPONSE_MARGIN_SECONDS` | 수            | maximum=30; exclusiveMinimum=0; default=2       |

## `browsers`

| 설정                           | 환경 변수                            | 타입 / 선택지    | 제약 조건 및 기본값                           |
| ------------------------------ | ------------------------------------ | ---------------- | --------------------------------------------- |
| `browsers.operation_seconds`   | `A13N_BROWSERS__OPERATION_SECONDS`   | 수               | maximum=3600; exclusiveMinimum=0; default=120 |
| `browsers.root`                | `A13N_BROWSERS__ROOT`                | 문자열 또는 null | format="path"; default=null                   |
| `browsers.native_enabled`      | `A13N_BROWSERS__NATIVE_ENABLED`      | 불리언           | default=false                                 |
| `browsers.native_chromium`     | `A13N_BROWSERS__NATIVE_CHROMIUM`     | 문자열           | default="chromium"                            |
| `browsers.kubernetes_clusters` | `A13N_BROWSERS__KUBERNETES_CLUSTERS` | 객체             | —                                             |
| `browsers.docker_host`         | `A13N_BROWSERS__DOCKER_HOST`         | 문자열 또는 null | default=null                                  |

## `provisioning`

| 설정                               | 환경 변수                                              | 타입 / 선택지         | 제약 조건 및 기본값                                                                                                                                                                    |
| ---------------------------------- | ------------------------------------------------------ | --------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `provisioning.local.enabled`       | `A13N_PROVISIONING__LOCAL` (JSON 필드 `enabled`)       | 불리언                | default=false                                                                                                                                                                          |
| `provisioning.local.root`          | `A13N_PROVISIONING__LOCAL` (JSON 필드 `root`)          | 문자열 또는 null      | format="path"; default=null                                                                                                                                                            |
| `provisioning.docker.enabled`      | `A13N_PROVISIONING__DOCKER` (JSON 필드 `enabled`)      | 불리언                | default=false                                                                                                                                                                          |
| `provisioning.docker.image`        | `A13N_PROVISIONING__DOCKER` (JSON 필드 `image`)        | 문자열 또는 null      | minLength=1; maxLength=1024; default=null                                                                                                                                              |
| `provisioning.docker.pull_policy`  | `A13N_PROVISIONING__DOCKER` (JSON 필드 `pull_policy`)  | "never", "if_missing" | default="if_missing"                                                                                                                                                                   |
| `provisioning.cloudflare.enabled`  | `A13N_PROVISIONING__CLOUDFLARE` (JSON 필드 `enabled`)  | 불리언                | default=false                                                                                                                                                                          |
| `provisioning.cloudflare.wrangler` | `A13N_PROVISIONING__CLOUDFLARE` (JSON 필드 `wrangler`) | 문자열                | format="path"; default="/usr/local/bin/wrangler"                                                                                                                                       |
| `provisioning.cloudflare.regctl`   | `A13N_PROVISIONING__CLOUDFLARE` (JSON 필드 `regctl`)   | 문자열                | format="path"; default="/usr/local/bin/regctl"                                                                                                                                         |
| `provisioning.cloudflare.image`    | `A13N_PROVISIONING__CLOUDFLARE` (JSON 필드 `image`)    | 문자열                | `pattern="^ghcr\\.io/converge-ai-labs/a13n-sandbox(@sha256:[0-9a-f]{64}\|:[0-9]+\\.[0-9]+\\.[0-9]+(-rc\\.[0-9]+)?-slim)$"`; default="ghcr.io/converge-ai-labs/a13n-sandbox:1.2.0-slim" |

## `memory`

| 설정                          | 환경 변수                                         | 타입 / 선택지    | 제약 조건 및 기본값                                 |
| ----------------------------- | ------------------------------------------------- | ---------------- | --------------------------------------------------- |
| `memory.max_file_bytes`       | `A13N_MEMORY__MAX_FILE_BYTES`                     | 정수             | minimum=1024; maximum=1048576; default=65536        |
| `memory.revisions_per_file`   | `A13N_MEMORY__REVISIONS_PER_FILE`                 | 정수             | minimum=1; maximum=1000; default=10                 |
| `memory.max_total_bytes`      | `A13N_MEMORY__MAX_TOTAL_BYTES`                    | 정수             | minimum=65536; maximum=1073741824; default=33554432 |
| `memory.mounts_per_thread`    | `A13N_MEMORY__MOUNTS_PER_THREAD`                  | 정수             | minimum=1; maximum=32; default=8                    |
| `memory.guide_bytes`          | `A13N_MEMORY__GUIDE_BYTES`                        | 정수             | minimum=256; maximum=65536; default=16384           |
| `memory.context_bytes`        | `A13N_MEMORY__CONTEXT_BYTES`                      | 정수             | minimum=1024; maximum=1048576; default=32768        |
| `memory.always_load_bytes`    | `A13N_MEMORY__ALWAYS_LOAD_BYTES`                  | 정수             | minimum=0; maximum=1048576; default=8192            |
| `memory.description_chars`    | `A13N_MEMORY__DESCRIPTION_CHARS`                  | 정수             | minimum=1; maximum=1000; default=200                |
| `memory.frontmatter_bytes`    | `A13N_MEMORY__FRONTMATTER_BYTES`                  | 정수             | minimum=128; maximum=16384; default=2048            |
| `memory.path_bytes`           | `A13N_MEMORY__PATH_BYTES`                         | 정수             | minimum=16; maximum=1024; default=256               |
| `memory.write_retries`        | `A13N_MEMORY__WRITE_RETRIES`                      | 정수             | minimum=0; maximum=10; default=3                    |
| `memory.recall_limit`         | `A13N_MEMORY__RECALL_LIMIT`                       | 정수             | minimum=1; maximum=50; default=5                    |
| `memory.recall_bytes`         | `A13N_MEMORY__RECALL_BYTES`                       | 정수             | minimum=512; maximum=65536; default=8192            |
| `memory.recall_seconds`       | `A13N_MEMORY__RECALL_SECONDS`                     | 수               | maximum=30; exclusiveMinimum=0; default=2           |
| `memory.record_chars`         | `A13N_MEMORY__RECORD_CHARS`                       | 정수             | minimum=1; maximum=8000; default=8000               |
| `memory.default_guide.record` | `A13N_MEMORY__DEFAULT_GUIDE` (JSON 필드 `record`) | 문자열 또는 null | maxLength=65536; default=null                       |

## `providers`

| 설정                                      | 환경 변수                                                   | 타입 / 선택지                                                    | 제약 조건 및 기본값                                           |
| ----------------------------------------- | ----------------------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------- |
| `providers.auto_prompt_cache`             | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`                         | 객체 또는 불리언 또는 "5m", "30m", "1h", "12h" 또는 "all", "off" | —                                                             |
| `providers.auto_prompt_cache.default`     | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (JSON 필드 `default`)   | 불리언 또는 "5m", "30m", "1h", "12h" 또는 "all", "off"           | default=true                                                  |
| `providers.auto_prompt_cache.anthropic`   | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (JSON 필드 `anthropic`) | 불리언 또는 "5m", "1h" 또는 "all", "off" 또는 null               | default=null                                                  |
| `providers.auto_prompt_cache.openai`      | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (JSON 필드 `openai`)    | 불리언 또는 "30m", "12h" 또는 "all", "off" 또는 null             | default=null                                                  |
| `providers.forward_model_context_headers` | `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS`             | 불리언                                                           | default=true                                                  |
| `providers.forward_mcp_context_headers`   | `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS`               | 불리언                                                           | default=true                                                  |
| `providers.direct_tool_grants`            | `A13N_PROVIDERS__DIRECT_TOOL_GRANTS`                        | 객체                                                             | —                                                             |
| `providers.http_origins`                  | `A13N_PROVIDERS__HTTP_ORIGINS`                              | 문자열 배열                                                      | default=[]                                                    |
| `providers.require_https`                 | `A13N_PROVIDERS__REQUIRE_HTTPS`                             | 불리언                                                           | default=true                                                  |
| `providers.private_network_access`        | `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`                    | "deny", "allow_local"                                            | default="deny"                                                |
| `providers.return_urls`                   | `A13N_PROVIDERS__RETURN_URLS`                               | 문자열 배열                                                      | default=[]                                                    |
| `providers.mcp_servers`                   | `A13N_PROVIDERS__MCP_SERVERS`                               | 객체 배열                                                        | default=[]                                                    |
| `providers.flow_seconds`                  | `A13N_PROVIDERS__FLOW_SECONDS`                              | 정수                                                             | minimum=30; maximum=1800; default=600                         |
| `providers.operation_seconds`             | `A13N_PROVIDERS__OPERATION_SECONDS`                         | 수                                                               | minimum=2; maximum=30; default=10                             |
| `providers.operation_scan_seconds`        | `A13N_PROVIDERS__OPERATION_SCAN_SECONDS`                    | 수                                                               | maximum=3600; exclusiveMinimum=0; default=30                  |
| `providers.discovery_ttl`                 | `A13N_PROVIDERS__DISCOVERY_TTL`                             | 정수                                                             | minimum=1; maximum=86400; default=300                         |
| `providers.tool_call_seconds`             | `A13N_PROVIDERS__TOOL_CALL_SECONDS`                         | 수                                                               | maximum=600; exclusiveMinimum=0; default=60                   |
| `providers.model_timeout`                 | `A13N_PROVIDERS__MODEL_TIMEOUT`                             | 수                                                               | maximum=3600; exclusiveMinimum=0; default=300                 |
| `providers.response_bytes`                | `A13N_PROVIDERS__RESPONSE_BYTES`                            | 정수                                                             | minimum=65536; maximum=268435456; default=16777216            |
| `providers.chatgpt_client_id`             | `A13N_PROVIDERS__CHATGPT_CLIENT_ID`                         | 문자열 또는 null                                                 | minLength=1; maxLength=256; default=null                      |
| `providers.chatgpt_redirect_uri`          | `A13N_PROVIDERS__CHATGPT_REDIRECT_URI`                      | 문자열                                                           | maxLength=2048; default="http://127.0.0.1:1456/auth/callback" |
| `providers.google_ai_plan_client_id`      | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_ID`                  | 문자열 또는 null                                                 | minLength=1; maxLength=256; default=null                      |
| `providers.google_ai_plan_client_secret`  | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_SECRET`              | 문자열 또는 null                                                 | format="password"; default=null                               |
| `providers.google_ai_plan_redirect_uri`   | `A13N_PROVIDERS__GOOGLE_AI_PLAN_REDIRECT_URI`               | 문자열                                                           | default="http://127.0.0.1:1457/oauth2callback"                |

## `secrets`

| 설정                          | 환경 변수                           | 타입 / 선택지  | 제약 조건 및 기본값                |
| ----------------------------- | ----------------------------------- | -------------- | ---------------------------------- |
| `secrets.allowed_origins`     | `A13N_SECRETS__ALLOWED_ORIGINS`     | 문자열 배열    | default=[]                         |
| `secrets.profiles`            | `A13N_SECRETS__PROFILES`            | 객체           | —                                  |
| `secrets.refresh_seconds`     | `A13N_SECRETS__REFRESH_SECONDS`     | 숫자 또는 null | minimum=1; default=300.0           |
| `secrets.burst_cache_seconds` | `A13N_SECRETS__BURST_CACHE_SECONDS` | 숫자           | minimum=0; default=5.0             |
| `secrets.operation_seconds`   | `A13N_SECRETS__OPERATION_SECONDS`   | 숫자           | minimum=1; maximum=60; default=5.0 |

## `connector_events`

| 설정                                      | 환경 변수                                       | 타입 / 선택지    | 제약 조건 및 기본값                           |
| ----------------------------------------- | ----------------------------------------------- | ---------------- | --------------------------------------------- |
| `connector_events.public_url`             | `A13N_CONNECTOR_EVENTS__PUBLIC_URL`             | 문자열 또는 null | maxLength=2048; default=null                  |
| `connector_events.body_bytes`             | `A13N_CONNECTOR_EVENTS__BODY_BYTES`             | 정수             | minimum=1024; maximum=1048576; default=262144 |
| `connector_events.pending_per_provider`   | `A13N_CONNECTOR_EVENTS__PENDING_PER_PROVIDER`   | 정수             | minimum=1; maximum=1000000; default=10000     |
| `connector_events.unmatched_per_provider` | `A13N_CONNECTOR_EVENTS__UNMATCHED_PER_PROVIDER` | 정수             | minimum=1; maximum=10000; default=100         |
| `connector_events.unmatched_seconds`      | `A13N_CONNECTOR_EVENTS__UNMATCHED_SECONDS`      | 정수             | minimum=30; maximum=3600; default=300         |
| `connector_events.scan_seconds`           | `A13N_CONNECTOR_EVENTS__SCAN_SECONDS`           | 수               | maximum=60; exclusiveMinimum=0; default=1     |
| `connector_events.batch`                  | `A13N_CONNECTOR_EVENTS__BATCH`                  | 정수             | minimum=1; maximum=256; default=32            |
| `connector_events.max_attempts`           | `A13N_CONNECTOR_EVENTS__MAX_ATTEMPTS`           | 정수             | minimum=1; maximum=100; default=10            |
| `connector_events.payload_days`           | `A13N_CONNECTOR_EVENTS__PAYLOAD_DAYS`           | 정수             | minimum=1; maximum=365; default=7             |
| `connector_events.retention_days`         | `A13N_CONNECTOR_EVENTS__RETENTION_DAYS`         | 정수             | minimum=1; maximum=3650; default=30           |

## `plugins`

| 설정                             | 환경 변수                              | 타입 / 선택지 | 제약 조건 및 기본값 |
| -------------------------------- | -------------------------------------- | ------------- | ------------------- |
| `plugins.keys`                   | `A13N_PLUGINS__KEYS`                   | 문자열 배열   | default=[]          |
| `plugins.bootstrap_enabled_apps` | `A13N_PLUGINS__BOOTSTRAP_ENABLED_APPS` | 문자열 배열   | default=[]          |

## `composer`

| 설정              | 환경 변수               | 타입 / 선택지 | 제약 조건 및 기본값                                                                                                                                 |
| ----------------- | ----------------------- | ------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `composer.models` | `A13N_COMPOSER__MODELS` | 문자열 배열   | default=["claude-opus-5-6", "claude-sonnet-5-6", "gpt-5.6-luna", "claude-sonnet-5-5", "claude-sonnet-5", "deepseek-v4.1-flash", "gemini-3.8-flash"] |

## `telemetry`

| 설정                            | 환경 변수                             | 타입 / 선택지                       | 제약 조건 및 기본값                                             |
| ------------------------------- | ------------------------------------- | ----------------------------------- | --------------------------------------------------------------- |
| `telemetry.log_level`           | `A13N_TELEMETRY__LOG_LEVEL`           | "DEBUG", "INFO", "WARNING", "ERROR" | default="INFO"                                                  |
| `telemetry.log_format`          | `A13N_TELEMETRY__LOG_FORMAT`          | "pretty", "json"                    | default="json"                                                  |
| `telemetry.log_stdout`          | `A13N_TELEMETRY__LOG_STDOUT`          | 불리언                              | default=true                                                    |
| `telemetry.log_file`            | `A13N_TELEMETRY__LOG_FILE`            | 문자열 또는 null                    | format="path"; default=null                                     |
| `telemetry.log_file_max_mb`     | `A13N_TELEMETRY__LOG_FILE_MAX_MB`     | 정수                                | minimum=1; maximum=10240; default=100                           |
| `telemetry.log_file_backups`    | `A13N_TELEMETRY__LOG_FILE_BACKUPS`    | 정수                                | minimum=1; maximum=100; default=5                               |
| `telemetry.metrics_port`        | `A13N_TELEMETRY__METRICS_PORT`        | 정수 또는 null                      | minimum=1; maximum=65535; default=null                          |
| `telemetry.trace_backend`       | `A13N_TELEMETRY__TRACE_BACKEND`       | "none", "langfuse", "logfire"       | default="none"                                                  |
| `telemetry.trace_url`           | `A13N_TELEMETRY__TRACE_URL`           | 문자열 또는 null                    | maxLength=2048; `pattern="^https?://[^\\s?#@]+$"`; default=null |
| `telemetry.trace_environment`   | `A13N_TELEMETRY__TRACE_ENVIRONMENT`   | 문자열 또는 null                    | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.trace_release`       | `A13N_TELEMETRY__TRACE_RELEASE`       | 문자열 또는 null                    | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.langfuse_project_id` | `A13N_TELEMETRY__LANGFUSE_PROJECT_ID` | 문자열 또는 null                    | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_public_key` | `A13N_TELEMETRY__LANGFUSE_PUBLIC_KEY` | 문자열 또는 null                    | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_secret_key` | `A13N_TELEMETRY__LANGFUSE_SECRET_KEY` | 문자열 또는 null                    | format="password"; default=null                                 |
| `telemetry.logfire_write_token` | `A13N_TELEMETRY__LOGFIRE_WRITE_TOKEN` | 문자열 또는 null                    | format="password"; default=null                                 |
| `telemetry.logfire_read_token`  | `A13N_TELEMETRY__LOGFIRE_READ_TOKEN`  | 문자열 또는 null                    | format="password"; default=null                                 |
| `telemetry.trace_content`       | `A13N_TELEMETRY__TRACE_CONTENT`       | "none", "standard", "full"          | default="standard"                                              |
| `telemetry.trace_query_timeout` | `A13N_TELEMETRY__TRACE_QUERY_TIMEOUT` | 수                                  | maximum=60; exclusiveMinimum=0; default=10                      |

## `monitoring`

| 설정                                       | 환경 변수                                        | 타입 / 선택지    | 제약 조건 및 기본값                              |
| ------------------------------------------ | ------------------------------------------------ | ---------------- | ------------------------------------------------ |
| `monitoring.enabled`                       | `A13N_MONITORING__ENABLED`                       | 불리언           | default=true                                     |
| `monitoring.allow_loopback_ws`             | `A13N_MONITORING__ALLOW_LOOPBACK_WS`             | 불리언           | default=false                                    |
| `monitoring.max_devices`                   | `A13N_MONITORING__MAX_DEVICES`                   | 정수             | minimum=1; maximum=512; default=64               |
| `monitoring.poll_seconds`                  | `A13N_MONITORING__POLL_SECONDS`                  | 수               | minimum=5; maximum=60; default=10                |
| `monitoring.request_seconds`               | `A13N_MONITORING__REQUEST_SECONDS`               | 수               | minimum=1; maximum=30; default=5                 |
| `monitoring.query_concurrency`             | `A13N_MONITORING__QUERY_CONCURRENCY`             | 정수             | minimum=1; maximum=64; default=8                 |
| `monitoring.query_seconds`                 | `A13N_MONITORING__QUERY_SECONDS`                 | 수               | minimum=1; maximum=30; default=5                 |
| `monitoring.query_bytes`                   | `A13N_MONITORING__QUERY_BYTES`                   | 정수             | minimum=65536; maximum=16777216; default=4194304 |
| `monitoring.deployment_preset`             | `A13N_MONITORING__DEPLOYMENT_PRESET`             | 객체 또는 null   | default=null                                     |
| `monitoring.deployment_query_bearer_token` | `A13N_MONITORING__DEPLOYMENT_QUERY_BEARER_TOKEN` | 문자열 또는 null | format="password"; default=null                  |
| `monitoring.collectors`                    | `A13N_MONITORING__COLLECTORS`                    | 객체             | —                                                |
| `monitoring.collector_seconds`             | `A13N_MONITORING__COLLECTOR_SECONDS`             | 수               | minimum=10; maximum=300; default=30              |
| `monitoring.collector_targets`             | `A13N_MONITORING__COLLECTOR_TARGETS`             | 정수             | minimum=1; maximum=4096; default=512             |
