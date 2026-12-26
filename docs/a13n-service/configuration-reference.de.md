---
title: Referenz der Service-Einstellungen
sidebarTitle: Einstellungsreferenz
description: Alle Service-Einstellungen mit Umgebungsvariablen, Datentypen, Grenzwerten und Standardwerten.
---

Suche die Einstellung im passenden Abschnitt. In der jeweiligen Tabellenzeile findest du den TOML-Schlüssel, die Umgebungsvariable, den zulässigen Typ, die Grenzwerte und den Standardwert. Für eine vollständige Deployment-Konfiguration beginne mit [Service konfigurieren](configuration.md). Die Anleitung behandelt die Rangfolge der Konfigurationsquellen, die Anforderungen an Rollen und Speicher sowie feldübergreifende Prüfungen.

`server.port` heißt in TOML beispielsweise `port` im Abschnitt `[server]` und als Umgebungsvariable `A13N_SERVER__PORT`. Zeilen mit der Kennzeichnung **JSON-Feld** verwenden eine gemeinsame Umgebungsvariable: Setze `A13N_AUTH__MAIL` auf ein JSON-Objekt mit den Mail-Einstellungen. Ein Wert aus der Umgebung ersetzt den Wert aus der Datei für dieses Feld. Bei verschachtelten Einstellungen ersetzt er das gesamte Objekt.

Die Tabellen dokumentieren die integrierten Einstellungen des vorliegenden Quellstands. Geheime Standardwerte sind maskiert. Das vollständige Schema einschließlich benannter Enum- und Union-Definitionen steht als [JSON-Schema der Service-Einstellungen](/reference/service-settings.json) zum Download bereit. Einstellungen für distributionsspezifische Erweiterungen findest du in der Dokumentation der jeweiligen Distribution.

Die Tabellen werden aus `Settings` generiert. Wer diese Definitionen ändert, generiert die englische Referenz mit `uv run --locked python scripts/docs/references.py` neu und gleicht die übersetzten Zeilen ab.

## `server`

| Einstellung                | Umgebungsvariable                | Typ / Werte             | Einschränkungen und Standardwert                |
| -------------------------- | -------------------------------- | ----------------------- | ----------------------------------------------- |
| `server.host`              | `A13N_SERVER__HOST`              | Zeichenkette            | default="127.0.0.1"                             |
| `server.port`              | `A13N_SERVER__PORT`              | Ganzzahl                | minimum=1; maximum=65535; default=8000          |
| `server.public_url`        | `A13N_SERVER__PUBLIC_URL`        | Zeichenkette            | maxLength=2048; default="http://127.0.0.1:8000" |
| `server.control_url`       | `A13N_SERVER__CONTROL_URL`       | Zeichenkette oder null  | maxLength=2048; default=null                    |
| `server.trusted_proxies`   | `A13N_SERVER__TRUSTED_PROXIES`   | Array von Zeichenketten | default=[]                                      |
| `server.request_bytes`     | `A13N_SERVER__REQUEST_BYTES`     | Ganzzahl                | minimum=1024; maximum=33554432; default=2097152 |
| `server.request_timeout`   | `A13N_SERVER__REQUEST_TIMEOUT`   | Zahl                    | maximum=60; exclusiveMinimum=0; default=10      |
| `server.readiness_timeout` | `A13N_SERVER__READINESS_TIMEOUT` | Zahl                    | maximum=30; exclusiveMinimum=0; default=2       |
| `server.shutdown_timeout`  | `A13N_SERVER__SHUTDOWN_TIMEOUT`  | Ganzzahl                | minimum=1; maximum=300; default=15              |
| `server.tls_certificate`   | `A13N_SERVER__TLS_CERTIFICATE`   | Zeichenkette oder null  | format="path"; default=null                     |
| `server.tls_key`           | `A13N_SERVER__TLS_KEY`           | Zeichenkette oder null  | format="path"; default=null                     |

## `database`

| Einstellung                                   | Umgebungsvariable                                   | Typ / Werte  | Einschränkungen und Standardwert                  |
| --------------------------------------------- | --------------------------------------------------- | ------------ | ------------------------------------------------- |
| `database.url`                                | `A13N_DATABASE__URL`                                | Zeichenkette | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `database.auto_migrate`                       | `A13N_DATABASE__AUTO_MIGRATE`                       | boolesch     | default=true                                      |
| `database.auto_migrate_apps`                  | `A13N_DATABASE__AUTO_MIGRATE_APPS`                  | boolesch     | default=true                                      |
| `database.pool_size`                          | `A13N_DATABASE__POOL_SIZE`                          | Ganzzahl     | minimum=1; maximum=1024; default=32               |
| `database.connect_timeout`                    | `A13N_DATABASE__CONNECT_TIMEOUT`                    | Ganzzahl     | minimum=1; maximum=60; default=5                  |
| `database.statement_timeout`                  | `A13N_DATABASE__STATEMENT_TIMEOUT`                  | Ganzzahl     | minimum=1; maximum=300; default=10                |
| `database.migration_advisory_lock_timeout`    | `A13N_DATABASE__MIGRATION_ADVISORY_LOCK_TIMEOUT`    | Ganzzahl     | minimum=1; maximum=3600; default=900              |
| `database.migration_lock_timeout`             | `A13N_DATABASE__MIGRATION_LOCK_TIMEOUT`             | Ganzzahl     | minimum=1; maximum=60; default=3                  |
| `database.migration_statement_timeout`        | `A13N_DATABASE__MIGRATION_STATEMENT_TIMEOUT`        | Ganzzahl     | minimum=1; maximum=3600; default=900              |
| `database.migration_idle_transaction_timeout` | `A13N_DATABASE__MIGRATION_IDLE_TRANSACTION_TIMEOUT` | Ganzzahl     | minimum=1; maximum=300; default=30                |

## `objects`

| Einstellung                            | Umgebungsvariable                            | Typ / Werte                         | Einschränkungen und Standardwert                  |
| -------------------------------------- | -------------------------------------------- | ----------------------------------- | ------------------------------------------------- |
| `objects.backend`                      | `A13N_OBJECTS__BACKEND`                      | "local", "s3"                       | default="local"                                   |
| `objects.root`                         | `A13N_OBJECTS__ROOT`                         | Zeichenkette                        | format="path"; default="var/service/objects"      |
| `objects.bucket`                       | `A13N_OBJECTS__BUCKET`                       | Zeichenkette oder null              | default=null                                      |
| `objects.prefix`                       | `A13N_OBJECTS__PREFIX`                       | Zeichenkette                        | default=""                                        |
| `objects.endpoint_url`                 | `A13N_OBJECTS__ENDPOINT_URL`                 | Zeichenkette oder null              | default=null                                      |
| `objects.path_style`                   | `A13N_OBJECTS__PATH_STYLE`                   | boolesch                            | default=false                                     |
| `objects.addressing_style`             | `A13N_OBJECTS__ADDRESSING_STYLE`             | "auto", "path", "virtual" oder null | default=null                                      |
| `objects.region`                       | `A13N_OBJECTS__REGION`                       | Zeichenkette oder null              | default=null                                      |
| `objects.access_key_id`                | `A13N_OBJECTS__ACCESS_KEY_ID`                | Zeichenkette oder null              | format="password"; default=null                   |
| `objects.secret_access_key`            | `A13N_OBJECTS__SECRET_ACCESS_KEY`            | Zeichenkette oder null              | format="password"; default=null                   |
| `objects.max_bytes`                    | `A13N_OBJECTS__MAX_BYTES`                    | Ganzzahl                            | minimum=65536; maximum=67108864; default=16777216 |
| `objects.max_pool_connections`         | `A13N_OBJECTS__MAX_POOL_CONNECTIONS`         | Ganzzahl                            | minimum=1; maximum=1024; default=32               |
| `objects.cleanup_max_pool_connections` | `A13N_OBJECTS__CLEANUP_MAX_POOL_CONNECTIONS` | Ganzzahl                            | minimum=1; maximum=1024; default=4                |
| `objects.timeout`                      | `A13N_OBJECTS__TIMEOUT`                      | Zahl                                | maximum=60; exclusiveMinimum=0; default=5         |
| `objects.upload_bytes`                 | `A13N_OBJECTS__UPLOAD_BYTES`                 | Ganzzahl                            | minimum=1; maximum=33554432; default=8388608      |
| `objects.upload_limit`                 | `A13N_OBJECTS__UPLOAD_LIMIT`                 | Ganzzahl                            | minimum=1; maximum=1000; default=60               |
| `objects.upload_window_seconds`        | `A13N_OBJECTS__UPLOAD_WINDOW_SECONDS`        | Ganzzahl                            | minimum=1; maximum=3600; default=60               |

## `object_store`

| Einstellung                          | Umgebungsvariable                          | Typ / Werte | Einschränkungen und Standardwert  |
| ------------------------------------ | ------------------------------------------ | ----------- | --------------------------------- |
| `object_store.temporary_ttl_seconds` | `A13N_OBJECT_STORE__TEMPORARY_TTL_SECONDS` | Zahl        | exclusiveMinimum=0; default=86400 |
| `object_store.max_temporary_objects` | `A13N_OBJECT_STORE__MAX_TEMPORARY_OBJECTS` | Ganzzahl    | minimum=1; default=32             |
| `object_store.max_temporary_bytes`   | `A13N_OBJECT_STORE__MAX_TEMPORARY_BYTES`   | Ganzzahl    | minimum=1; default=67108864       |

## `redis`

| Einstellung     | Umgebungsvariable     | Typ / Werte  | Einschränkungen und Standardwert                  |
| --------------- | --------------------- | ------------ | ------------------------------------------------- |
| `redis.url`     | `A13N_REDIS__URL`     | Zeichenkette | format="password"; default="\*\*\*\*\*\*\*\*\*\*" |
| `redis.timeout` | `A13N_REDIS__TIMEOUT` | Zahl         | maximum=30; exclusiveMinimum=0; default=2         |

## `auth`

| Einstellung                      | Umgebungsvariable                                    | Typ / Werte            | Einschränkungen und Standardwert              |
| -------------------------------- | ---------------------------------------------------- | ---------------------- | --------------------------------------------- |
| `auth.password_enabled`          | `A13N_AUTH__PASSWORD_ENABLED`                        | boolesch               | default=true                                  |
| `auth.oidc.providers`            | `A13N_AUTH__OIDC` (JSON-Feld `providers`)            | Objekt                 | —                                             |
| `auth.oidc.defaults`             | `A13N_AUTH__OIDC` (JSON-Feld `defaults`)             | Array von Objekten     | —                                             |
| `auth.oidc.session_seconds`      | `A13N_AUTH__OIDC` (JSON-Feld `session_seconds`)      | Ganzzahl               | minimum=60; maximum=604800; default=43200     |
| `auth.oidc.start_limit`          | `A13N_AUTH__OIDC` (JSON-Feld `start_limit`)          | Ganzzahl               | minimum=1; maximum=1000; default=30           |
| `auth.oidc.start_window_seconds` | `A13N_AUTH__OIDC` (JSON-Feld `start_window_seconds`) | Ganzzahl               | minimum=1; maximum=3600; default=60           |
| `auth.session_seconds`           | `A13N_AUTH__SESSION_SECONDS`                         | Ganzzahl               | minimum=60; maximum=604800; default=43200     |
| `auth.login_limit`               | `A13N_AUTH__LOGIN_LIMIT`                             | Ganzzahl               | minimum=1; maximum=1000; default=10           |
| `auth.login_window_seconds`      | `A13N_AUTH__LOGIN_WINDOW_SECONDS`                    | Ganzzahl               | minimum=1; maximum=3600; default=60           |
| `auth.invitation_seconds`        | `A13N_AUTH__INVITATION_SECONDS`                      | Ganzzahl               | minimum=3600; maximum=2592000; default=604800 |
| `auth.link_seconds`              | `A13N_AUTH__LINK_SECONDS`                            | Ganzzahl               | minimum=300; maximum=86400; default=3600      |
| `auth.expiry_scan_seconds`       | `A13N_AUTH__EXPIRY_SCAN_SECONDS`                     | Zahl                   | maximum=3600; exclusiveMinimum=0; default=60  |
| `auth.mail.smtp_host`            | `A13N_AUTH__MAIL` (JSON-Feld `smtp_host`)            | Zeichenkette oder null | maxLength=253; default=null                   |
| `auth.mail.smtp_port`            | `A13N_AUTH__MAIL` (JSON-Feld `smtp_port`)            | Ganzzahl               | minimum=1; maximum=65535; default=587         |
| `auth.mail.smtp_security`        | `A13N_AUTH__MAIL` (JSON-Feld `smtp_security`)        | "starttls", "tls"      | default="starttls"                            |
| `auth.mail.smtp_username`        | `A13N_AUTH__MAIL` (JSON-Feld `smtp_username`)        | Zeichenkette oder null | maxLength=320; default=null                   |
| `auth.mail.smtp_password`        | `A13N_AUTH__MAIL` (JSON-Feld `smtp_password`)        | Zeichenkette oder null | format="password"; default=null               |
| `auth.mail.sender`               | `A13N_AUTH__MAIL` (JSON-Feld `sender`)               | Zeichenkette oder null | maxLength=320; default=null                   |
| `auth.mail.timeout`              | `A13N_AUTH__MAIL` (JSON-Feld `timeout`)              | Zahl                   | maximum=60; exclusiveMinimum=0; default=10    |

## `encryption`

| Einstellung                | Umgebungsvariable                | Typ / Werte            | Einschränkungen und Standardwert         |
| -------------------------- | -------------------------------- | ---------------------- | ---------------------------------------- |
| `encryption.active_key_id` | `A13N_ENCRYPTION__ACTIVE_KEY_ID` | Zeichenkette oder null | minLength=1; maxLength=128; default=null |
| `encryption.keys`          | `A13N_ENCRYPTION__KEYS`          | Objekt                 | —                                        |
| `encryption.key_file`      | `A13N_ENCRYPTION__KEY_FILE`      | Zeichenkette oder null | format="path"; default=null              |

## `control`

| Einstellung                           | Umgebungsvariable                           | Typ / Werte        | Einschränkungen und Standardwert                |
| ------------------------------------- | ------------------------------------------- | ------------------ | ----------------------------------------------- |
| `control.realtime_ice_servers`        | `A13N_CONTROL__REALTIME_ICE_SERVERS`        | Array von Objekten | default=[]                                      |
| `control.update_notices_enabled`      | `A13N_CONTROL__UPDATE_NOTICES_ENABLED`      | boolesch           | default=true                                    |
| `control.scan_seconds`                | `A13N_CONTROL__SCAN_SECONDS`                | Zahl               | maximum=60; exclusiveMinimum=0; default=1       |
| `control.sweep_batch`                 | `A13N_CONTROL__SWEEP_BATCH`                 | Ganzzahl           | minimum=1; maximum=10000; default=100           |
| `control.inbox_count`                 | `A13N_CONTROL__INBOX_COUNT`                 | Ganzzahl           | minimum=1; maximum=10000; default=128           |
| `control.inbox_bytes`                 | `A13N_CONTROL__INBOX_BYTES`                 | Ganzzahl           | minimum=1024; maximum=16777216; default=2097152 |
| `control.browser_control_min_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MIN_SECONDS` | Ganzzahl           | minimum=1; default=60                           |
| `control.browser_control_max_seconds` | `A13N_CONTROL__BROWSER_CONTROL_MAX_SECONDS` | Ganzzahl           | minimum=1; maximum=31536000; default=3600       |
| `control.browser_control_seconds`     | `A13N_CONTROL__BROWSER_CONTROL_SECONDS`     | Ganzzahl           | minimum=1; default=300                          |
| `control.browser_notice_seconds`      | `A13N_CONTROL__BROWSER_NOTICE_SECONDS`      | Ganzzahl           | minimum=60; maximum=604800; default=86400       |
| `control.desktop_control_min_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MIN_SECONDS` | Ganzzahl           | minimum=1; default=60                           |
| `control.desktop_control_max_seconds` | `A13N_CONTROL__DESKTOP_CONTROL_MAX_SECONDS` | Ganzzahl           | minimum=1; maximum=31536000; default=3600       |
| `control.desktop_control_seconds`     | `A13N_CONTROL__DESKTOP_CONTROL_SECONDS`     | Ganzzahl           | minimum=1; default=300                          |
| `control.desktop_notice_seconds`      | `A13N_CONTROL__DESKTOP_NOTICE_SECONDS`      | Ganzzahl           | minimum=60; maximum=604800; default=86400       |
| `control.subscriptions`               | `A13N_CONTROL__SUBSCRIPTIONS`               | Ganzzahl           | minimum=1; maximum=1000; default=32             |
| `control.max_agent_skills`            | `A13N_CONTROL__MAX_AGENT_SKILLS`            | Ganzzahl           | minimum=1; maximum=10000; default=2048          |
| `control.webhook_timeout`             | `A13N_CONTROL__WEBHOOK_TIMEOUT`             | Zahl               | maximum=30; exclusiveMinimum=0; default=10      |
| `control.import_timeout`              | `A13N_CONTROL__IMPORT_TIMEOUT`              | Zahl               | maximum=120; exclusiveMinimum=0; default=30     |
| `control.stream_refresh_seconds`      | `A13N_CONTROL__STREAM_REFRESH_SECONDS`      | Zahl               | maximum=60; exclusiveMinimum=0; default=2       |

## `schedules`

| Einstellung                       | Umgebungsvariable                       | Typ / Werte | Einschränkungen und Standardwert           |
| --------------------------------- | --------------------------------------- | ----------- | ------------------------------------------ |
| `schedules.scan_seconds`          | `A13N_SCHEDULES__SCAN_SECONDS`          | Zahl        | maximum=300; exclusiveMinimum=0; default=5 |
| `schedules.batch`                 | `A13N_SCHEDULES__BATCH`                 | Ganzzahl    | minimum=1; maximum=1000; default=100       |
| `schedules.max_per_workspace`     | `A13N_SCHEDULES__MAX_PER_WORKSPACE`     | Ganzzahl    | minimum=1; maximum=100000; default=1000    |
| `schedules.dispatch_max_attempts` | `A13N_SCHEDULES__DISPATCH_MAX_ATTEMPTS` | Ganzzahl    | minimum=1; maximum=20; default=5           |

## `outbox`

| Einstellung                                   | Umgebungsvariable                                                 | Typ / Werte | Einschränkungen und Standardwert               |
| --------------------------------------------- | ----------------------------------------------------------------- | ----------- | ---------------------------------------------- |
| `outbox.purge_interval_seconds`               | `A13N_OUTBOX__PURGE_INTERVAL_SECONDS`                             | Zahl        | maximum=3600; exclusiveMinimum=0; default=60   |
| `outbox.purge_batch`                          | `A13N_OUTBOX__PURGE_BATCH`                                        | Ganzzahl    | minimum=1; maximum=10000; default=1000         |
| `outbox.purge_budget_seconds`                 | `A13N_OUTBOX__PURGE_BUDGET_SECONDS`                               | Zahl        | maximum=60; exclusiveMinimum=0; default=5      |
| `outbox.defaults.delivered_retention_seconds` | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `delivered_retention_seconds`) | Ganzzahl    | minimum=1; maximum=31536000; default=86400     |
| `outbox.defaults.dead_retention_seconds`      | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `dead_retention_seconds`)      | Ganzzahl    | minimum=1; maximum=31536000; default=1209600   |
| `outbox.defaults.max_attempts`                | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `max_attempts`)                | Ganzzahl    | minimum=1; maximum=100; default=12             |
| `outbox.defaults.batch`                       | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `batch`)                       | Ganzzahl    | minimum=1; maximum=1000; default=32            |
| `outbox.defaults.parallel`                    | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `parallel`)                    | Ganzzahl    | minimum=1; maximum=128; default=8              |
| `outbox.defaults.lease_seconds`               | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `lease_seconds`)               | Zahl        | minimum=10; maximum=600; default=60            |
| `outbox.defaults.backlog_count`               | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `backlog_count`)               | Ganzzahl    | minimum=1; maximum=1000000; default=10000      |
| `outbox.defaults.backlog_age_seconds`         | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `backlog_age_seconds`)         | Zahl        | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.defaults.backlog_alert_seconds`       | `A13N_OUTBOX__DEFAULTS` (JSON-Feld `backlog_alert_seconds`)       | Zahl        | maximum=86400; exclusiveMinimum=0; default=300 |
| `outbox.by_kind`                              | `A13N_OUTBOX__BY_KIND`                                            | Objekt      | —                                              |

## `worker`

| Einstellung                                     | Umgebungsvariable                                     | Typ / Werte | Einschränkungen und Standardwert                 |
| ----------------------------------------------- | ----------------------------------------------------- | ----------- | ------------------------------------------------ |
| `worker.realtime_slots`                         | `A13N_WORKER__REALTIME_SLOTS`                         | Ganzzahl    | minimum=1; maximum=1024; default=8               |
| `worker.realtime_max_duration_seconds`          | `A13N_WORKER__REALTIME_MAX_DURATION_SECONDS`          | Ganzzahl    | minimum=30; maximum=14400; default=1800          |
| `worker.realtime_idle_seconds`                  | `A13N_WORKER__REALTIME_IDLE_SECONDS`                  | Ganzzahl    | minimum=0; maximum=3600; default=300             |
| `worker.realtime_call_limit`                    | `A13N_WORKER__REALTIME_CALL_LIMIT`                    | Ganzzahl    | minimum=1; default=32                            |
| `worker.realtime_pcm_limit`                     | `A13N_WORKER__REALTIME_PCM_LIMIT`                     | Ganzzahl    | minimum=1; default=8                             |
| `worker.realtime_accepted_limit`                | `A13N_WORKER__REALTIME_ACCEPTED_LIMIT`                | Ganzzahl    | minimum=1; default=16                            |
| `worker.realtime_ticket_limit`                  | `A13N_WORKER__REALTIME_TICKET_LIMIT`                  | Ganzzahl    | minimum=1; default=128                           |
| `worker.slots`                                  | `A13N_WORKER__SLOTS`                                  | Ganzzahl    | minimum=1; maximum=1024; default=128             |
| `worker.max_attempts`                           | `A13N_WORKER__MAX_ATTEMPTS`                           | Ganzzahl    | minimum=1; maximum=20; default=3                 |
| `worker.model_recovery_max_attempts`            | `A13N_WORKER__MODEL_RECOVERY_MAX_ATTEMPTS`            | Ganzzahl    | minimum=1; maximum=20; default=8                 |
| `worker.model_recovery_backoff_initial_seconds` | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_INITIAL_SECONDS` | Zahl        | minimum=0; maximum=300; default=2.0              |
| `worker.model_recovery_backoff_max_seconds`     | `A13N_WORKER__MODEL_RECOVERY_BACKOFF_MAX_SECONDS`     | Zahl        | minimum=0; maximum=600; default=60.0             |
| `worker.lease_seconds`                          | `A13N_WORKER__LEASE_SECONDS`                          | Ganzzahl    | minimum=3; maximum=300; default=30               |
| `worker.scan_seconds`                           | `A13N_WORKER__SCAN_SECONDS`                           | Zahl        | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.authority_seconds`                      | `A13N_WORKER__AUTHORITY_SECONDS`                      | Zahl        | maximum=30; exclusiveMinimum=0; default=1        |
| `worker.drain_seconds`                          | `A13N_WORKER__DRAIN_SECONDS`                          | Zahl        | maximum=300; exclusiveMinimum=0; default=10      |
| `worker.post_run_concurrency`                   | `A13N_WORKER__POST_RUN_CONCURRENCY`                   | Ganzzahl    | minimum=1; maximum=1024; default=16              |
| `worker.post_run_seconds`                       | `A13N_WORKER__POST_RUN_SECONDS`                       | Zahl        | maximum=300; exclusiveMinimum=0; default=30      |
| `worker.delivery_count`                         | `A13N_WORKER__DELIVERY_COUNT`                         | Ganzzahl    | minimum=1; maximum=128; default=8                |
| `worker.delivery_bytes`                         | `A13N_WORKER__DELIVERY_BYTES`                         | Ganzzahl    | minimum=1024; maximum=16777216; default=262144   |
| `worker.output_bytes`                           | `A13N_WORKER__OUTPUT_BYTES`                           | Ganzzahl    | minimum=1024; maximum=16777216; default=1048576  |
| `worker.page_items`                             | `A13N_WORKER__PAGE_ITEMS`                             | Ganzzahl    | minimum=16; maximum=4096; default=256            |
| `worker.page_bytes`                             | `A13N_WORKER__PAGE_BYTES`                             | Ganzzahl    | minimum=65536; maximum=16777216; default=1048576 |
| `worker.content_bytes`                          | `A13N_WORKER__CONTENT_BYTES`                          | Ganzzahl    | minimum=1024; maximum=16777216; default=65536    |
| `worker.compression_level`                      | `A13N_WORKER__COMPRESSION_LEVEL`                      | Ganzzahl    | minimum=1; maximum=19; default=3                 |
| `worker.stream_length`                          | `A13N_WORKER__STREAM_LENGTH`                          | Ganzzahl    | minimum=16; maximum=100000; default=10000        |
| `worker.stream_ttl`                             | `A13N_WORKER__STREAM_TTL`                             | Ganzzahl    | minimum=1; maximum=86400; default=600            |
| `worker.stream_coalesce_seconds`                | `A13N_WORKER__STREAM_COALESCE_SECONDS`                | Zahl        | minimum=0; maximum=1; default=0.1                |
| `worker.stream_trim_seconds`                    | `A13N_WORKER__STREAM_TRIM_SECONDS`                    | Zahl        | minimum=0; maximum=600; default=10               |
| `worker.child_depth`                            | `A13N_WORKER__CHILD_DEPTH`                            | Ganzzahl    | minimum=0; maximum=16; default=4                 |
| `worker.child_count`                            | `A13N_WORKER__CHILD_COUNT`                            | Ganzzahl    | minimum=0; maximum=256; default=16               |

## `tool_executions`

| Einstellung                                   | Umgebungsvariable                                   | Typ / Werte | Einschränkungen und Standardwert            |
| --------------------------------------------- | --------------------------------------------------- | ----------- | ------------------------------------------- |
| `tool_executions.max_active`                  | `A13N_TOOL_EXECUTIONS__MAX_ACTIVE`                  | Ganzzahl    | minimum=1; maximum=1024; default=64         |
| `tool_executions.foreground_wait_seconds`     | `A13N_TOOL_EXECUTIONS__FOREGROUND_WAIT_SECONDS`     | Zahl        | minimum=0; maximum=300; default=5           |
| `tool_executions.delivered_retention_seconds` | `A13N_TOOL_EXECUTIONS__DELIVERED_RETENTION_SECONDS` | Ganzzahl    | minimum=1; maximum=31536000; default=3600   |
| `tool_executions.max_retention_seconds`       | `A13N_TOOL_EXECUTIONS__MAX_RETENTION_SECONDS`       | Ganzzahl    | minimum=1; maximum=31536000; default=86400  |
| `tool_executions.shutdown_grace_seconds`      | `A13N_TOOL_EXECUTIONS__SHUTDOWN_GRACE_SECONDS`      | Zahl        | minimum=0; maximum=3600; default=300        |
| `tool_executions.finalization_seconds`        | `A13N_TOOL_EXECUTIONS__FINALIZATION_SECONDS`        | Zahl        | maximum=300; exclusiveMinimum=0; default=10 |

## `run_search`

| Einstellung                       | Umgebungsvariable                       | Typ / Werte | Einschränkungen und Standardwert               |
| --------------------------------- | --------------------------------------- | ----------- | ---------------------------------------------- |
| `run_search.user_head_bytes`      | `A13N_RUN_SEARCH__USER_HEAD_BYTES`      | Ganzzahl    | minimum=256; maximum=6144; default=6144        |
| `run_search.user_tail_bytes`      | `A13N_RUN_SEARCH__USER_TAIL_BYTES`      | Ganzzahl    | minimum=256; maximum=2048; default=2048        |
| `run_search.assistant_head_bytes` | `A13N_RUN_SEARCH__ASSISTANT_HEAD_BYTES` | Ganzzahl    | minimum=256; maximum=4096; default=4096        |
| `run_search.assistant_tail_bytes` | `A13N_RUN_SEARCH__ASSISTANT_TAIL_BYTES` | Ganzzahl    | minimum=256; maximum=12288; default=12288      |
| `run_search.vector_bytes`         | `A13N_RUN_SEARCH__VECTOR_BYTES`         | Ganzzahl    | minimum=393216; maximum=786432; default=524288 |
| `run_search.target_bytes`         | `A13N_RUN_SEARCH__TARGET_BYTES`         | Ganzzahl    | minimum=327680; maximum=655360; default=393216 |
| `run_search.messages`             | `A13N_RUN_SEARCH__MESSAGES`             | Ganzzahl    | minimum=8; maximum=4096; default=512           |

## `environments`

| Einstellung                                    | Umgebungsvariable                                    | Typ / Werte             | Einschränkungen und Standardwert              |
| ---------------------------------------------- | ---------------------------------------------------- | ----------------------- | --------------------------------------------- |
| `environments.credential_sync_seconds`         | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_SECONDS`         | Zahl                    | maximum=300; exclusiveMinimum=0; default=10   |
| `environments.credential_sync_timeout_seconds` | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_TIMEOUT_SECONDS` | Zahl                    | maximum=60; exclusiveMinimum=0; default=10    |
| `environments.credential_sync_batch`           | `A13N_ENVIRONMENTS__CREDENTIAL_SYNC_BATCH`           | Ganzzahl                | minimum=1; maximum=1000; default=128          |
| `environments.scan_seconds`                    | `A13N_ENVIRONMENTS__SCAN_SECONDS`                    | Zahl                    | maximum=300; exclusiveMinimum=0; default=5    |
| `environments.batch`                           | `A13N_ENVIRONMENTS__BATCH`                           | Ganzzahl                | minimum=1; maximum=1000; default=16           |
| `environments.operation_seconds`               | `A13N_ENVIRONMENTS__OPERATION_SECONDS`               | Zahl                    | maximum=3600; exclusiveMinimum=0; default=120 |
| `environments.renewal_seconds`                 | `A13N_ENVIRONMENTS__RENEWAL_SECONDS`                 | Zahl                    | maximum=60; exclusiveMinimum=0; default=20    |
| `environments.wait_seconds`                    | `A13N_ENVIRONMENTS__WAIT_SECONDS`                    | Zahl                    | maximum=3600; exclusiveMinimum=0; default=300 |
| `environments.managed_count`                   | `A13N_ENVIRONMENTS__MANAGED_COUNT`                   | Ganzzahl                | minimum=1; maximum=100000; default=100        |
| `environments.docker_host`                     | `A13N_ENVIRONMENTS__DOCKER_HOST`                     | Zeichenkette oder null  | minLength=1; maxLength=2048; default=null     |
| `environments.docker_mount_roots`              | `A13N_ENVIRONMENTS__DOCKER_MOUNT_ROOTS`              | Array von Zeichenketten | maxItems=64; default=[]                       |
| `environments.kubernetes_clusters`             | `A13N_ENVIRONMENTS__KUBERNETES_CLUSTERS`             | Objekt                  | —                                             |

## `client_environments`

| Einstellung                                   | Umgebungsvariable                                   | Typ / Werte | Einschränkungen und Standardwert                |
| --------------------------------------------- | --------------------------------------------------- | ----------- | ----------------------------------------------- |
| `client_environments.transfer_seconds`        | `A13N_CLIENT_ENVIRONMENTS__TRANSFER_SECONDS`        | Zahl        | maximum=1800; exclusiveMinimum=0; default=120   |
| `client_environments.max_connections`         | `A13N_CLIENT_ENVIRONMENTS__MAX_CONNECTIONS`         | Ganzzahl    | minimum=1; maximum=10000; default=128           |
| `client_environments.max_sessions`            | `A13N_CLIENT_ENVIRONMENTS__MAX_SESSIONS`            | Ganzzahl    | minimum=1; maximum=10000; default=256           |
| `client_environments.initialization_seconds`  | `A13N_CLIENT_ENVIRONMENTS__INITIALIZATION_SECONDS`  | Zahl        | maximum=60; exclusiveMinimum=0; default=10      |
| `client_environments.heartbeat_seconds`       | `A13N_CLIENT_ENVIRONMENTS__HEARTBEAT_SECONDS`       | Zahl        | maximum=60; exclusiveMinimum=0; default=5       |
| `client_environments.allow_loopback_ws`       | `A13N_CLIENT_ENVIRONMENTS__ALLOW_LOOPBACK_WS`       | boolesch    | default=false                                   |
| `client_environments.max_requests`            | `A13N_CLIENT_ENVIRONMENTS__MAX_REQUESTS`            | Ganzzahl    | minimum=1; maximum=10000; default=128           |
| `client_environments.message_bytes`           | `A13N_CLIENT_ENVIRONMENTS__MESSAGE_BYTES`           | Ganzzahl    | minimum=4096; maximum=33554432; default=4194304 |
| `client_environments.request_seconds`         | `A13N_CLIENT_ENVIRONMENTS__REQUEST_SECONDS`         | Zahl        | maximum=3600; exclusiveMinimum=5; default=60    |
| `client_environments.response_margin_seconds` | `A13N_CLIENT_ENVIRONMENTS__RESPONSE_MARGIN_SECONDS` | Zahl        | maximum=30; exclusiveMinimum=0; default=2       |

## `browsers`

| Einstellung                    | Umgebungsvariable                    | Typ / Werte            | Einschränkungen und Standardwert              |
| ------------------------------ | ------------------------------------ | ---------------------- | --------------------------------------------- |
| `browsers.operation_seconds`   | `A13N_BROWSERS__OPERATION_SECONDS`   | Zahl                   | maximum=3600; exclusiveMinimum=0; default=120 |
| `browsers.root`                | `A13N_BROWSERS__ROOT`                | Zeichenkette oder null | format="path"; default=null                   |
| `browsers.native_enabled`      | `A13N_BROWSERS__NATIVE_ENABLED`      | boolesch               | default=false                                 |
| `browsers.native_chromium`     | `A13N_BROWSERS__NATIVE_CHROMIUM`     | Zeichenkette           | default="chromium"                            |
| `browsers.kubernetes_clusters` | `A13N_BROWSERS__KUBERNETES_CLUSTERS` | Objekt                 | —                                             |
| `browsers.docker_host`         | `A13N_BROWSERS__DOCKER_HOST`         | Zeichenkette oder null | default=null                                  |

## `provisioning`

| Einstellung                        | Umgebungsvariable                                      | Typ / Werte            | Einschränkungen und Standardwert                                                                                                                                                       |
| ---------------------------------- | ------------------------------------------------------ | ---------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `provisioning.local.enabled`       | `A13N_PROVISIONING__LOCAL` (JSON-Feld `enabled`)       | boolesch               | default=false                                                                                                                                                                          |
| `provisioning.local.root`          | `A13N_PROVISIONING__LOCAL` (JSON-Feld `root`)          | Zeichenkette oder null | format="path"; default=null                                                                                                                                                            |
| `provisioning.docker.enabled`      | `A13N_PROVISIONING__DOCKER` (JSON-Feld `enabled`)      | boolesch               | default=false                                                                                                                                                                          |
| `provisioning.docker.image`        | `A13N_PROVISIONING__DOCKER` (JSON-Feld `image`)        | Zeichenkette oder null | minLength=1; maxLength=1024; default=null                                                                                                                                              |
| `provisioning.docker.pull_policy`  | `A13N_PROVISIONING__DOCKER` (JSON-Feld `pull_policy`)  | "never", "if_missing"  | default="if_missing"                                                                                                                                                                   |
| `provisioning.cloudflare.enabled`  | `A13N_PROVISIONING__CLOUDFLARE` (JSON-Feld `enabled`)  | boolesch               | default=false                                                                                                                                                                          |
| `provisioning.cloudflare.wrangler` | `A13N_PROVISIONING__CLOUDFLARE` (JSON-Feld `wrangler`) | Zeichenkette           | format="path"; default="/usr/local/bin/wrangler"                                                                                                                                       |
| `provisioning.cloudflare.regctl`   | `A13N_PROVISIONING__CLOUDFLARE` (JSON-Feld `regctl`)   | Zeichenkette           | format="path"; default="/usr/local/bin/regctl"                                                                                                                                         |
| `provisioning.cloudflare.image`    | `A13N_PROVISIONING__CLOUDFLARE` (JSON-Feld `image`)    | Zeichenkette           | `pattern="^ghcr\\.io/converge-ai-labs/a13n-sandbox(@sha256:[0-9a-f]{64}\|:[0-9]+\\.[0-9]+\\.[0-9]+(-rc\\.[0-9]+)?-slim)$"`; default="ghcr.io/converge-ai-labs/a13n-sandbox:1.2.0-slim" |

## `memory`

| Einstellung                   | Umgebungsvariable                                 | Typ / Werte            | Einschränkungen und Standardwert                    |
| ----------------------------- | ------------------------------------------------- | ---------------------- | --------------------------------------------------- |
| `memory.max_file_bytes`       | `A13N_MEMORY__MAX_FILE_BYTES`                     | Ganzzahl               | minimum=1024; maximum=1048576; default=65536        |
| `memory.revisions_per_file`   | `A13N_MEMORY__REVISIONS_PER_FILE`                 | Ganzzahl               | minimum=1; maximum=1000; default=10                 |
| `memory.max_total_bytes`      | `A13N_MEMORY__MAX_TOTAL_BYTES`                    | Ganzzahl               | minimum=65536; maximum=1073741824; default=33554432 |
| `memory.mounts_per_thread`    | `A13N_MEMORY__MOUNTS_PER_THREAD`                  | Ganzzahl               | minimum=1; maximum=32; default=8                    |
| `memory.guide_bytes`          | `A13N_MEMORY__GUIDE_BYTES`                        | Ganzzahl               | minimum=256; maximum=65536; default=16384           |
| `memory.context_bytes`        | `A13N_MEMORY__CONTEXT_BYTES`                      | Ganzzahl               | minimum=1024; maximum=1048576; default=32768        |
| `memory.always_load_bytes`    | `A13N_MEMORY__ALWAYS_LOAD_BYTES`                  | Ganzzahl               | minimum=0; maximum=1048576; default=8192            |
| `memory.description_chars`    | `A13N_MEMORY__DESCRIPTION_CHARS`                  | Ganzzahl               | minimum=1; maximum=1000; default=200                |
| `memory.frontmatter_bytes`    | `A13N_MEMORY__FRONTMATTER_BYTES`                  | Ganzzahl               | minimum=128; maximum=16384; default=2048            |
| `memory.path_bytes`           | `A13N_MEMORY__PATH_BYTES`                         | Ganzzahl               | minimum=16; maximum=1024; default=256               |
| `memory.write_retries`        | `A13N_MEMORY__WRITE_RETRIES`                      | Ganzzahl               | minimum=0; maximum=10; default=3                    |
| `memory.recall_limit`         | `A13N_MEMORY__RECALL_LIMIT`                       | Ganzzahl               | minimum=1; maximum=50; default=5                    |
| `memory.recall_bytes`         | `A13N_MEMORY__RECALL_BYTES`                       | Ganzzahl               | minimum=512; maximum=65536; default=8192            |
| `memory.recall_seconds`       | `A13N_MEMORY__RECALL_SECONDS`                     | Zahl                   | maximum=30; exclusiveMinimum=0; default=2           |
| `memory.record_chars`         | `A13N_MEMORY__RECORD_CHARS`                       | Ganzzahl               | minimum=1; maximum=8000; default=8000               |
| `memory.default_guide.record` | `A13N_MEMORY__DEFAULT_GUIDE` (JSON-Feld `record`) | Zeichenkette oder null | maxLength=65536; default=null                       |

## `providers`

| Einstellung                               | Umgebungsvariable                                           | Typ / Werte                                                          | Einschränkungen und Standardwert                              |
| ----------------------------------------- | ----------------------------------------------------------- | -------------------------------------------------------------------- | ------------------------------------------------------------- |
| `providers.auto_prompt_cache`             | `A13N_PROVIDERS__AUTO_PROMPT_CACHE`                         | Objekt oder boolesch oder "5m", "30m", "1h", "12h" oder "all", "off" | —                                                             |
| `providers.auto_prompt_cache.default`     | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (JSON-Feld `default`)   | boolesch oder "5m", "30m", "1h", "12h" oder "all", "off"             | default=true                                                  |
| `providers.auto_prompt_cache.anthropic`   | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (JSON-Feld `anthropic`) | boolesch oder "5m", "1h" oder "all", "off" oder null                 | default=null                                                  |
| `providers.auto_prompt_cache.openai`      | `A13N_PROVIDERS__AUTO_PROMPT_CACHE` (JSON-Feld `openai`)    | boolesch oder "30m", "12h" oder "all", "off" oder null               | default=null                                                  |
| `providers.forward_model_context_headers` | `A13N_PROVIDERS__FORWARD_MODEL_CONTEXT_HEADERS`             | boolesch                                                             | default=true                                                  |
| `providers.forward_mcp_context_headers`   | `A13N_PROVIDERS__FORWARD_MCP_CONTEXT_HEADERS`               | boolesch                                                             | default=true                                                  |
| `providers.direct_tool_grants`            | `A13N_PROVIDERS__DIRECT_TOOL_GRANTS`                        | Objekt                                                               | —                                                             |
| `providers.http_origins`                  | `A13N_PROVIDERS__HTTP_ORIGINS`                              | Array von Zeichenketten                                              | default=[]                                                    |
| `providers.require_https`                 | `A13N_PROVIDERS__REQUIRE_HTTPS`                             | boolesch                                                             | default=true                                                  |
| `providers.private_network_access`        | `A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS`                    | "deny", "allow_local"                                                | default="deny"                                                |
| `providers.return_urls`                   | `A13N_PROVIDERS__RETURN_URLS`                               | Array von Zeichenketten                                              | default=[]                                                    |
| `providers.mcp_servers`                   | `A13N_PROVIDERS__MCP_SERVERS`                               | Array von Objekten                                                   | default=[]                                                    |
| `providers.flow_seconds`                  | `A13N_PROVIDERS__FLOW_SECONDS`                              | Ganzzahl                                                             | minimum=30; maximum=1800; default=600                         |
| `providers.operation_seconds`             | `A13N_PROVIDERS__OPERATION_SECONDS`                         | Zahl                                                                 | minimum=2; maximum=30; default=10                             |
| `providers.operation_scan_seconds`        | `A13N_PROVIDERS__OPERATION_SCAN_SECONDS`                    | Zahl                                                                 | maximum=3600; exclusiveMinimum=0; default=30                  |
| `providers.discovery_ttl`                 | `A13N_PROVIDERS__DISCOVERY_TTL`                             | Ganzzahl                                                             | minimum=1; maximum=86400; default=300                         |
| `providers.tool_call_seconds`             | `A13N_PROVIDERS__TOOL_CALL_SECONDS`                         | Zahl                                                                 | maximum=600; exclusiveMinimum=0; default=60                   |
| `providers.model_timeout`                 | `A13N_PROVIDERS__MODEL_TIMEOUT`                             | Zahl                                                                 | maximum=3600; exclusiveMinimum=0; default=300                 |
| `providers.response_bytes`                | `A13N_PROVIDERS__RESPONSE_BYTES`                            | Ganzzahl                                                             | minimum=65536; maximum=268435456; default=16777216            |
| `providers.chatgpt_client_id`             | `A13N_PROVIDERS__CHATGPT_CLIENT_ID`                         | Zeichenkette oder null                                               | minLength=1; maxLength=256; default=null                      |
| `providers.chatgpt_redirect_uri`          | `A13N_PROVIDERS__CHATGPT_REDIRECT_URI`                      | Zeichenkette                                                         | maxLength=2048; default="http://127.0.0.1:1456/auth/callback" |
| `providers.google_ai_plan_client_id`      | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_ID`                  | Zeichenkette oder null                                               | minLength=1; maxLength=256; default=null                      |
| `providers.google_ai_plan_client_secret`  | `A13N_PROVIDERS__GOOGLE_AI_PLAN_CLIENT_SECRET`              | Zeichenkette oder null                                               | format="password"; default=null                               |
| `providers.google_ai_plan_redirect_uri`   | `A13N_PROVIDERS__GOOGLE_AI_PLAN_REDIRECT_URI`               | Zeichenkette                                                         | default="http://127.0.0.1:1457/oauth2callback"                |

## `secrets`

| Einstellung                   | Umgebungsvariable                   | Typ / Werte             | Einschränkungen und Standardwert   |
| ----------------------------- | ----------------------------------- | ----------------------- | ---------------------------------- |
| `secrets.allowed_origins`     | `A13N_SECRETS__ALLOWED_ORIGINS`     | Array von Zeichenketten | default=[]                         |
| `secrets.profiles`            | `A13N_SECRETS__PROFILES`            | Objekt                  | —                                  |
| `secrets.refresh_seconds`     | `A13N_SECRETS__REFRESH_SECONDS`     | Zahl oder null          | minimum=1; default=300.0           |
| `secrets.burst_cache_seconds` | `A13N_SECRETS__BURST_CACHE_SECONDS` | Zahl                    | minimum=0; default=5.0             |
| `secrets.operation_seconds`   | `A13N_SECRETS__OPERATION_SECONDS`   | Zahl                    | minimum=1; maximum=60; default=5.0 |

## `connector_events`

| Einstellung                               | Umgebungsvariable                               | Typ / Werte            | Einschränkungen und Standardwert              |
| ----------------------------------------- | ----------------------------------------------- | ---------------------- | --------------------------------------------- |
| `connector_events.public_url`             | `A13N_CONNECTOR_EVENTS__PUBLIC_URL`             | Zeichenkette oder null | maxLength=2048; default=null                  |
| `connector_events.body_bytes`             | `A13N_CONNECTOR_EVENTS__BODY_BYTES`             | Ganzzahl               | minimum=1024; maximum=1048576; default=262144 |
| `connector_events.pending_per_provider`   | `A13N_CONNECTOR_EVENTS__PENDING_PER_PROVIDER`   | Ganzzahl               | minimum=1; maximum=1000000; default=10000     |
| `connector_events.unmatched_per_provider` | `A13N_CONNECTOR_EVENTS__UNMATCHED_PER_PROVIDER` | Ganzzahl               | minimum=1; maximum=10000; default=100         |
| `connector_events.unmatched_seconds`      | `A13N_CONNECTOR_EVENTS__UNMATCHED_SECONDS`      | Ganzzahl               | minimum=30; maximum=3600; default=300         |
| `connector_events.scan_seconds`           | `A13N_CONNECTOR_EVENTS__SCAN_SECONDS`           | Zahl                   | maximum=60; exclusiveMinimum=0; default=1     |
| `connector_events.batch`                  | `A13N_CONNECTOR_EVENTS__BATCH`                  | Ganzzahl               | minimum=1; maximum=256; default=32            |
| `connector_events.max_attempts`           | `A13N_CONNECTOR_EVENTS__MAX_ATTEMPTS`           | Ganzzahl               | minimum=1; maximum=100; default=10            |
| `connector_events.payload_days`           | `A13N_CONNECTOR_EVENTS__PAYLOAD_DAYS`           | Ganzzahl               | minimum=1; maximum=365; default=7             |
| `connector_events.retention_days`         | `A13N_CONNECTOR_EVENTS__RETENTION_DAYS`         | Ganzzahl               | minimum=1; maximum=3650; default=30           |

## `plugins`

| Einstellung                      | Umgebungsvariable                      | Typ / Werte             | Einschränkungen und Standardwert |
| -------------------------------- | -------------------------------------- | ----------------------- | -------------------------------- |
| `plugins.keys`                   | `A13N_PLUGINS__KEYS`                   | Array von Zeichenketten | default=[]                       |
| `plugins.bootstrap_enabled_apps` | `A13N_PLUGINS__BOOTSTRAP_ENABLED_APPS` | Array von Zeichenketten | default=[]                       |

## `composer`

| Einstellung       | Umgebungsvariable       | Typ / Werte             | Einschränkungen und Standardwert                                                                                                                    |
| ----------------- | ----------------------- | ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `composer.models` | `A13N_COMPOSER__MODELS` | Array von Zeichenketten | default=["claude-opus-5-6", "claude-sonnet-5-6", "gpt-5.6-luna", "claude-sonnet-5-5", "claude-sonnet-5", "deepseek-v4.1-flash", "gemini-3.8-flash"] |

## `telemetry`

| Einstellung                     | Umgebungsvariable                     | Typ / Werte                         | Einschränkungen und Standardwert                                |
| ------------------------------- | ------------------------------------- | ----------------------------------- | --------------------------------------------------------------- |
| `telemetry.log_level`           | `A13N_TELEMETRY__LOG_LEVEL`           | "DEBUG", "INFO", "WARNING", "ERROR" | default="INFO"                                                  |
| `telemetry.log_format`          | `A13N_TELEMETRY__LOG_FORMAT`          | "pretty", "json"                    | default="json"                                                  |
| `telemetry.log_stdout`          | `A13N_TELEMETRY__LOG_STDOUT`          | boolesch                            | default=true                                                    |
| `telemetry.log_file`            | `A13N_TELEMETRY__LOG_FILE`            | Zeichenkette oder null              | format="path"; default=null                                     |
| `telemetry.log_file_max_mb`     | `A13N_TELEMETRY__LOG_FILE_MAX_MB`     | Ganzzahl                            | minimum=1; maximum=10240; default=100                           |
| `telemetry.log_file_backups`    | `A13N_TELEMETRY__LOG_FILE_BACKUPS`    | Ganzzahl                            | minimum=1; maximum=100; default=5                               |
| `telemetry.metrics_port`        | `A13N_TELEMETRY__METRICS_PORT`        | Ganzzahl oder null                  | minimum=1; maximum=65535; default=null                          |
| `telemetry.trace_backend`       | `A13N_TELEMETRY__TRACE_BACKEND`       | "none", "langfuse", "logfire"       | default="none"                                                  |
| `telemetry.trace_url`           | `A13N_TELEMETRY__TRACE_URL`           | Zeichenkette oder null              | maxLength=2048; `pattern="^https?://[^\\s?#@]+$"`; default=null |
| `telemetry.trace_environment`   | `A13N_TELEMETRY__TRACE_ENVIRONMENT`   | Zeichenkette oder null              | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.trace_release`       | `A13N_TELEMETRY__TRACE_RELEASE`       | Zeichenkette oder null              | maxLength=256; `pattern="\\S"`; default=null                    |
| `telemetry.langfuse_project_id` | `A13N_TELEMETRY__LANGFUSE_PROJECT_ID` | Zeichenkette oder null              | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_public_key` | `A13N_TELEMETRY__LANGFUSE_PUBLIC_KEY` | Zeichenkette oder null              | maxLength=256; `pattern="^\\S+$"`; default=null                 |
| `telemetry.langfuse_secret_key` | `A13N_TELEMETRY__LANGFUSE_SECRET_KEY` | Zeichenkette oder null              | format="password"; default=null                                 |
| `telemetry.logfire_write_token` | `A13N_TELEMETRY__LOGFIRE_WRITE_TOKEN` | Zeichenkette oder null              | format="password"; default=null                                 |
| `telemetry.logfire_read_token`  | `A13N_TELEMETRY__LOGFIRE_READ_TOKEN`  | Zeichenkette oder null              | format="password"; default=null                                 |
| `telemetry.trace_content`       | `A13N_TELEMETRY__TRACE_CONTENT`       | "none", "standard", "full"          | default="standard"                                              |
| `telemetry.trace_query_timeout` | `A13N_TELEMETRY__TRACE_QUERY_TIMEOUT` | Zahl                                | maximum=60; exclusiveMinimum=0; default=10                      |

## `monitoring`

| Einstellung                                | Umgebungsvariable                                | Typ / Werte            | Einschränkungen und Standardwert                 |
| ------------------------------------------ | ------------------------------------------------ | ---------------------- | ------------------------------------------------ |
| `monitoring.enabled`                       | `A13N_MONITORING__ENABLED`                       | boolesch               | default=true                                     |
| `monitoring.allow_loopback_ws`             | `A13N_MONITORING__ALLOW_LOOPBACK_WS`             | boolesch               | default=false                                    |
| `monitoring.max_devices`                   | `A13N_MONITORING__MAX_DEVICES`                   | Ganzzahl               | minimum=1; maximum=512; default=64               |
| `monitoring.poll_seconds`                  | `A13N_MONITORING__POLL_SECONDS`                  | Zahl                   | minimum=5; maximum=60; default=10                |
| `monitoring.request_seconds`               | `A13N_MONITORING__REQUEST_SECONDS`               | Zahl                   | minimum=1; maximum=30; default=5                 |
| `monitoring.query_concurrency`             | `A13N_MONITORING__QUERY_CONCURRENCY`             | Ganzzahl               | minimum=1; maximum=64; default=8                 |
| `monitoring.query_seconds`                 | `A13N_MONITORING__QUERY_SECONDS`                 | Zahl                   | minimum=1; maximum=30; default=5                 |
| `monitoring.query_bytes`                   | `A13N_MONITORING__QUERY_BYTES`                   | Ganzzahl               | minimum=65536; maximum=16777216; default=4194304 |
| `monitoring.deployment_preset`             | `A13N_MONITORING__DEPLOYMENT_PRESET`             | Objekt oder null       | default=null                                     |
| `monitoring.deployment_query_bearer_token` | `A13N_MONITORING__DEPLOYMENT_QUERY_BEARER_TOKEN` | Zeichenkette oder null | format="password"; default=null                  |
| `monitoring.collectors`                    | `A13N_MONITORING__COLLECTORS`                    | Objekt                 | —                                                |
| `monitoring.collector_seconds`             | `A13N_MONITORING__COLLECTOR_SECONDS`             | Zahl                   | minimum=10; maximum=300; default=30              |
| `monitoring.collector_targets`             | `A13N_MONITORING__COLLECTOR_TARGETS`             | Ganzzahl               | minimum=1; maximum=4096; default=512             |
