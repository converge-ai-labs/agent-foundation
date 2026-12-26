# Runtime and composition

This chapter owns the Service's processes: the roles one image runs, the command line, startup, readiness and shutdown, schema migration authority, settings and operational limits, HTTP ingress, the use of Redis, background sweeps, the worker's process loop and claim wakeups, and how a distribution assembles and extends the Service.

It does not own the rules those processes execute. The claim transaction, leases, heartbeats and recovery are in [05: runs](05-runs.md#claim-heartbeat-and-authority); outbox delivery semantics, objects and the session stream in [07](07-facts-and-delivery.md); environment maintenance in [06](06-environments.md#one-outstanding-external-operation); routes and the error envelope in [10](10-api.md); package boundaries in [02](02-layout.md).

## Roles

One non-root image carries one executable, `a13n-service`:

| Command                                                   | Does                                                                                                                           |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `run --role all` (default)                                | the API, the control sweeps and the worker in one process; development and single-host deployments                             |
| `run --role control`                                      | the API, session streams and the control sweeps                                                                                |
| `run --role worker`                                       | claims and executes runs; serves only health and readiness                                                                     |
| `migrate [--no-apps]`                                     | upgrades Core, then all installed App histories by default ([Schema migrations](#schema-migrations))                           |
| `apps db init/revision/check/status/upgrade [--app ID]`   | authors, verifies and explicitly applies independent [App persistence](15-app-plugins.md#app-persistence) histories            |
| `bootstrap --email EMAIL [--password-stdin]`              | creates the first organization and administrator ([03](03-tenancy.md#bootstrap)); exits with status 3 when already initialized |
| `user disable --email EMAIL`, `user enable --email EMAIL` | the operator's switch for a user account ([03](03-tenancy.md#disabling))                                                       |
| `user reset-password --email EMAIL [--password-stdin]`    | the operator's emergency password reset for an active local-password user ([03](03-tenancy.md#account-management))             |

The executable takes an optional `--config PATH` settings file before the command, as in `a13n-service --config PATH run`. `bootstrap` and `user` first require the schema at this build's head. An invalid configuration fails before anything runs and reports only the error type, because validation messages can contain secrets. The executable configures logging once and, for `run` when `telemetry.metrics_port` is set, serves metrics ([12](12-observability.md)); libraries only use namespaced `a13n-logging` loggers. Internal platform MCP clients use operator-controlled `server.control_url`, falling back to `server.public_url`; split Worker deployments must configure a reachable control address. These clients belong to the Attempt's retained resource scope, inject short-lived Run or retained-execution credentials before requests, refuse redirects and do not replay writes. The HTTP host remains the configured public host accepted by MCP ingress. The builtin Skill files ship with Service and require no user Environment.

The server listens on `server.host` and `server.port`, with TLS when `server.tls_certificate` and `server.tls_key` are set, and trusts forwarded client addresses and schemes only from `server.trusted_proxies`.

What each role runs:

| Component                                                                                | `all` | `control` | `worker` |
| ---------------------------------------------------------------------------------------- | ----- | --------- | -------- |
| API routes, `/api/v1/openapi.json`, API docs                                             | yes   | yes       | no       |
| MCP management and bundled documentation search ([10](10-api.md#mcp-management-surface)) | yes   | yes       | no       |
| [Console](#console)                                                                      | yes   | yes       | no       |
| Session stream hub ([07](07-facts-and-delivery.md#the-session-stream))                   | yes   | yes       | no       |
| Control [sweeps](#sweeps)                                                                | yes   | yes       | no       |
| [Worker](#worker)                                                                        | yes   | no        | yes      |
| Automatic migration when `database.auto_migrate`                                         | yes   | yes       | never    |
| Harness trace export                                                                     | yes   | no        | yes      |
| `/healthz`, `/readyz`                                                                    | yes   | yes       | yes      |
| `/metrics` on `telemetry.metrics_port` ([12](12-observability.md#metrics))               | yes   | yes       | yes      |

Every replica of a role runs the same components; replicas coordinate only through PostgreSQL rows. The `a13n-service` executable assembles the built-in distribution. Another distribution provides its own entry point that loads settings with its sections, builds its application with `build_app(distribution, role=...)` and runs the migration runner with its composed graph ([Assembly](#assembly)).

## Startup, readiness and shutdown

A process starts in this order and serves nothing until it finishes:

1. Assembly checks ([Assembly](#assembly)): an invalid distribution fails here.

2. `all` and `control` upgrade Core when `database.auto_migrate` is true, then all installed App histories unless `database.auto_migrate_apps` is false. Organization enablement does not change migration inventory.

3. The process opens its runtime: the primary database pool (`database.pool_size` connections and no overflow; `database.connect_timeout` also bounds the wait for a pooled connection; `database.statement_timeout` bounds each statement), the Redis client (`redis.timeout` for connecting and every call), the object store, the encryption key ring ([03](03-tenancy.md#credential-encryption)), the provider registry, the access configuration, the installed Harness plugin factories (`plugins.keys`), the admission policy, the trace backend that queries read (none when tracing is off) and, on executing roles, trace export. The registry offers environment types by `provisioning.local.enabled`, `environments.docker_host` and `environments.docker_mount_roots` ([08](08-providers.md#registry)) and derives each calling API's settings schema as it is assembled. An invalid key ring, an `encryption.key_file` that cannot be read or created, or an invalid plugin key fails startup.

   The `all` and `worker` roles add a dedicated two-connection pool for Attempt and retained tool execution lease supervision. Both pools use the same connection and statement timeouts and allow no overflow, so an executing process can use up to `database.pool_size + 2` runtime database connections.

4. Within `server.readiness_timeout` the process checks that the database is exactly at its build's migration head; otherwise startup fails with an instruction to run `a13n-service migrate`.

5. The `all` role awaits one [workspace provisioning](#workspace-provisioning) catch-up after schema validation.

6. API-serving roles validate their fixed platform-tool catalog and enter both stateless MCP transport lifespans against the existing Runtime, before readiness becomes true. Shutdown closes both transports before shared Runtime clients. MCP starts no second Runtime and owns no durable session state or worker; replicas need no sticky MCP sessions. Its mounted requests retain the parent request limits and error boundary, with Host/Origin protection configured from `server.public_url`.

7. The role's background tasks start: session stream hub and sweeps, worker. API-serving roles also create the empty [model catalog](08-providers.md#model-catalog), which the first read fills.

`GET /healthz` answers 200 `{"status": "ok", "role": ...}` whenever the process serves HTTP; it is liveness only. `GET /readyz` answers 200 `{"status": "ready", "role": ...}` when startup completed, every background task of the role is still running and the schema check passes within `server.readiness_timeout`; otherwise it answers 503 `{"status": "unavailable", "dependency": "runtime" | "database"}`. A replica that cannot reach Redis stays ready and adds `"degraded": ["redis"]`, because Redis failure degrades features that use ephemeral coordination while ordinary Run execution continues ([Redis](#redis)). Readiness never migrates and never calls a provider.

| Dependency                  | Used by                                            | While unavailable                                                                                                                                                                                                                                 |
| --------------------------- | -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PostgreSQL                  | every role                                         | startup fails; readiness reports `database`; requests answer `unavailable` ([HTTP ingress](#http-ingress-and-escaping-failures)); sweep passes fail and run again at their next interval; the worker retries claiming after `worker.scan_seconds` |
| Redis                       | every role                                         | readiness stays ready and reports `degraded`; rate limits are not enforced; claims fall back to the periodic scan; session streams report lost output and send only committed state, and durable reads keep working ([Redis](#redis))             |
| Object store                | every role                                         | object reads and writes fail with their owners' errors ([07](07-facts-and-delivery.md#objects)); the local backend requires every process to see the same `objects.root`                                                                          |
| SMTP (`auth.mail`)          | `all`, `control`                                   | email outbox rows retry and eventually dead-letter ([07](07-facts-and-delivery.md#outbox))                                                                                                                                                        |
| Trace backend (`telemetry`) | export: `all`, `worker`; queries: `all`, `control` | export runs in background batches and never delays execution; trace queries fail ([08](08-providers.md))                                                                                                                                          |

S3 control/all runtimes own two object clients: the ordinary pool and the reserved checkpoint-cleanup pool described in [object reclamation](07-facts-and-delivery.md#objects). Worker runtimes open only the ordinary client. Both clients close after background services and their children stop, including partial-startup failure through the runtime's exit stack. The local backend reuses its store.

**Shutdown.** On termination the server stops accepting connections and waits up to `server.shutdown_timeout` for open requests. The process then cancels its background tasks: sweeps and the stream hub stop at once; the worker stops claiming, asks each running attempt to hand off at its next safe boundary and waits up to `worker.drain_seconds`, which must be shorter than `server.shutdown_timeout`. Before cancelling remaining attempts, the worker yields recoverable native Shell supervision and relinquishes its execution leases, allowing another worker to attach to the original processes. Attempts still running after the drain are cancelled and recovered through lease expiry ([05](05-runs.md#claim-heartbeat-and-authority)). One process owner manages background services and environment preparation children. After the Attempt drain, the worker gives retained tools `tool_executions.shutdown_grace_seconds` (300 seconds by default) to complete naturally while owner heartbeats and routing stay live. It then requests cancellation and allows `tool_executions.finalization_seconds` for terminal publication and cleanup. Unfinished cleanup forces process exit; control-side lease reconciliation marks surviving records lost. The background-task shutdown budget is at least the sum of worker drain, retained grace and finalization, independently of the unchanged HTTP request timeout. It stops services first, then remaining children before shared clients close; an already-cancelled child is not cancelled again during its cleanup. A Run interrupt or handoff signals its preparation child and returns without waiting for that cleanup. If process shutdown exhausts the deadline, durable environment operation fencing and expiry still recover an interrupted publication. Checkpoint reclamation uses durable outbox intents; shutdown interrupts the sender and an expired claim is retried ([07](07-facts-and-delivery.md#objects)). Trace export flushes for at most 10 seconds.

**Compatibility across builds.** Every process requires the schema exactly at its build's head: startup fails on any other schema, and readiness reports `database` once a migration moves the schema away. A process already running keeps working, claiming included, until it is replaced. A rolling upgrade therefore migrates before new-build processes start and uses migrations that the previous build tolerates until its processes are gone. Checkpoint compatibility is separate from schema compatibility: a worker claims only runs whose committed checkpoint format it can continue, and leaves the rest for a compatible worker ([05](05-runs.md#claim-heartbeat-and-authority)). `run_attempts.worker_build` records the package version for diagnosis; it is not a compatibility test.

The pre-Service-0.1 internal platform-tool replacement is a breaking cutover and does not support mixed old/new Control and Worker builds or recovery of old Runs. Operators stop admission and scheduled/manual dispatch, then drain active Runs and resolve pending approvals, waiting Runs and external-operation outcomes before shutting down the old deployment. All Control and Worker processes move together; developers migrate or reauthor existing data before resuming admission. A schema-compatible database or matching checkpoint format does not establish compatibility of old Agent configurations or tool calls with this replacement.

The introduction of inline environments and instance-scoped idle policies requires a coordinated cutover. Pre-upgrade Control replicas use template timers when sweeping instances and cannot honor a new idle override; pre-upgrade Workers cannot execute inline instances. Stop the old `all`, `control` and `worker` processes before migrating and admitting work on the new build. Downgrade refuses inline environments, idle overrides and accepted recipes that still need to be materialized on live reservations.

Deploy the Secret Store migration and replace every Control and Worker process before creating or rotating to an external egress credential. Existing inline credentials remain usable through the rollout; earlier processes cannot resolve external rows. To roll back to a build without Secret Stores, first rotate active external credentials to inline or revoke them.

When adding a Secret Store type, deploy the build that supplies it to every Control and Worker process before enabling its profiles or using its stores. Before rolling back to a build without that type, remove the affected profiles from deployment configuration and rotate or revoke active credentials referencing those stores.

Background compaction generation belongs to `all` and `worker`, independently of Attempt slots and parent model clients. Process-owned tasks keep it alive through the worker drain, then cancel remaining generation before shared clients close. Cancellation attempts bounded failure publication and usage flush; an unreported owner loss is reconciled by lease expiry. Control replicas observe and retire durable operations through `reconcile_compactions`, every `control.scan_seconds`, with at most `control.sweep_batch` candidates and a 60-second pass deadline. They never execute or replay summary generation. [Compaction facts](07-facts-and-delivery.md#background-compaction-facts) own retention and settlement.

## Schema migrations

The Core schema is one Alembic graph composed from the distribution's migration directories and table metadata. The graph must have exactly one head, and every process requires the database at that head. Installed Apps can declare independent [public-schema persistence](15-app-plugins.md#app-persistence) with separate namespaces, histories and version tables. App histories never merge into the Core graph. Plain `migrate` upgrades Core first, then installed App histories; `--no-apps` upgrades Core only. Startup auto migration includes installed Apps by default, independently of organization enablement, with `database.auto_migrate_apps=false` as its opt-out. Every role validates all installed App bindings and exact heads before any App startup callback, and readiness repeats that check without DDL.

- **Authority.** `a13n-service migrate` upgrades the database; deployments with a dedicated migration job set `database.auto_migrate = false`. Otherwise `all` and `control` upgrade at startup. The worker role never migrates.
- **Coordination.** A migration runs on a dedicated connection outside the pool, holding a session-level PostgreSQL advisory lock for its whole duration. A concurrent migrator waits for that lock for at most `database.migration_advisory_lock_timeout` and fails when the wait runs out; once it holds the lock it finds the schema at head and changes nothing. Under the lock, statements run with `lock_timeout = database.migration_lock_timeout`, `statement_timeout = database.migration_statement_timeout` and `idle_in_transaction_session_timeout = database.migration_idle_transaction_timeout`. Closing the connection releases the lock after success or failure.
- **Checking.** `a13n-service migrate --check` fails unless the database is at head and the revisions match the composed metadata; deployments use it to wait for a migration job without migrating.
- **Generation.** Revisions are generated with `migrate --generate MESSAGE` against a disposable database and reviewed; they are never written by hand. Rules that declarative constraints cannot express (the version stamp, immutability and identity guards, transition and pointer guards) are declared by each table next to its constraints. The generated revision that creates a table also creates its rules, and the first revision creates the shared trigger functions. Tests build schemas from the same metadata and rules and check the revisions against both.

## Workspace provisioning

`provisioning/` owns automatic preparation of initial environment resources on a single host. The generic configuration disables both components. `provisioning.local.enabled` also controls whether the registry offers Local execution; enabling it requires an absolute normalized `provisioning.local.root`. `provisioning.docker.enabled` controls only automatic registration: manually configured Docker providers remain available. The default Docker template pins the [Service-reviewed sandbox image](08-providers.md#environment-providers) and uses `pull_policy = "if_missing"`, so a missing image is pulled when an instance is created. An operator may set `provisioning.docker.image` and `pull_policy` explicitly. Initialization itself never pulls an image or creates a container.

Only the `all` role wires the initializer. Workspace insertion is shared by bootstrap and ordinary workspace creation. Its post-commit callback runs after the session closes and awaits the first initialization attempt before returning. CLI bootstrap uses the same insertion path; the next `all` startup supplies initialization. Startup traverses existing active workspaces once in bounded pages and skips components already completed. `control` and `worker` never auto-provision; a split deployment explicitly configures shared execution resources. No periodic discovery, worker capability advertisement or new outbox delivery exists.

Each enabled component prepares independently. Local supplies `Local` plus `Local Workspace`, whose recipe contains the configured root and the `/bin/sh` shell profile; the Local adapter later creates `<root>/<environment_id>`. Docker first pings the operator's Engine with a three-second bound, using the existing `environments.docker_host` or process Docker environment. It supplies `Docker` with empty account configuration (inherit the operator's Engine) plus `Linux Sandbox` with the explicit image and pull policy. Neither initializer allocates an environment, pulls an image or creates a container. Templates use the ordinary idle-policy defaults.

The initializer uses resource-owned validation, insertion and auditing. Under a short workspace row lock, it rechecks active scope and completion, inserts the provider and template, and records completion in the same transaction. External preparation holds no database session. System creation records `created_by_id`, `updated_by_id` and audit `actor_id` as null. Concurrent calls produce at most one pair per component; manually created resources are never adopted by name.

```
workspace_provisioning
  organization_id  workspace_id  component  provider_id  template_id  created_at
  PRIMARY KEY (workspace_id, component)
  FOREIGN KEY (organization_id, workspace_id) -> workspaces (organization_id, id)
  CHECK component IN ('local', 'docker')
  append-only
```

The provider/template IDs are historical identifiers without resource foreign keys. A completed component stays completed when a user edits, disables or deletes its defaults. Initialization never reconciles those resources back to operator settings. Disabling provisioning deletes nothing; disabling Local removes the execution capability for future uses but does not interrupt commands already in progress.

A failed component rolls back its resource transaction, logs its reason and retries twice in process-owned tasks after one and five seconds. Failure does not undo the committed workspace or bootstrap. Process shutdown cancels outstanding retries; the next startup retries unfinished components. A restart is also the explicit rediscovery trigger after the bounded retry window. No retry counters or intermediate initialization states are persisted.

## Settings

Settings are loaded and validated once per process into frozen, typed sections:

- An optional TOML file is named by `--config` or `A13N_SETTINGS_FILE`.
- An environment variable `A13N_<SECTION>__<FIELD>` replaces one field of the file; it is not merged with the file's value. A field that takes a list, map or section is given as JSON, as in `A13N_PLUGINS__KEYS='["…"]'`, `A13N_COMPOSER__MODELS`, `A13N_ENCRYPTION__KEYS` or `A13N_AUTH__MAIL`; a nested section is set whole, never field by field.
- Unknown sections, fields and variable names fail loading.
- The core sections are `server`, `database`, `objects`, `object_store`, `redis`, `auth` (with `auth.mail`), `encryption`, `control`, `schedules`, `outbox`, `worker`, `tool_executions`, `run_search`, `environments`, `client_environments`, `browsers`, `provisioning`, `memory` (with `memory.default_guide`), `providers`, `secrets`, `connector_events`, `plugins`, `composer`, `telemetry` and `monitoring`.
- A distribution can declare additional sections. A name collision with a core section fails loading and identifies the conflicting name.

`secrets.allowed_origins` shares trust for exact HTTPS or HTTP loopback origins with workspace-created stores. `secrets.profiles` defines operator-owned backend configuration and credentials; each profile also trusts its own configured origin. Each profile must declare a key-prefix template containing `{workspace_id}` or explicit, disjoint workspace bindings. Startup validates every profile and rejects invalid or unscoped configuration. Discovery only shows profiles usable in the requesting workspace.

`secrets.operation_seconds` defaults to five seconds and bounds resolution and authentication probes. `secrets.refresh_seconds` defaults to 300 seconds; null disables periodic polling. Only active Session owners' active external credentials are polled. A Redis `SET NX EX` claim bounds polling across processes, with a jittered local threshold when Redis is unavailable. Periodic polling wakes Session owners only when the tag changes. `secrets.burst_cache_seconds` defaults to five seconds; zero disables the positive cache while retaining in-flight deduplication. A timeout or resolution error never falls back to expired plaintext.

The generated [configuration reference](../../docs/a13n-service/configuration-reference.md) lists every field with its default and range. Beyond per-field ranges, loading refuses:

- a `database.url` that does not use `postgresql+psycopg`;
- the `s3` object backend without `objects.bucket`;
- an unsupported `objects.addressing_style`, or `objects.path_style=true` together with an explicit addressing style other than `path`; omitting the style preserves the existing `path_style` selection (`true` means `path`, `false` means `auto`);
- incomplete SMTP settings (a sender is required with `auth.mail.smtp_host`; username and password come together; neither without a host), or SMTP without `encryption.active_key_id` or `encryption.key_file`, because queued mail carries encrypted links;
- `encryption.key_file` together with `encryption.active_key_id` or `encryption.keys`;
- a trace backend without its URL and keys;
- `telemetry.log_stdout = false` without `telemetry.log_file`, or a `telemetry.metrics_port` equal to `server.port`;
- an `environments.docker_mount_roots` entry that is not an absolute path or contains `..`;
- bounds that do not nest:

| Inner bound, with its margin                                            | Must stay below                               | Why                                                                                         |
| ----------------------------------------------------------------------- | --------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `worker.scan_seconds`                                                   | `redis.timeout`                               | the blocking wake wait returns before the client times out                                  |
| the session stream's 1-second block                                     | `redis.timeout`                               | the same, for stream reads                                                                  |
| 3 × `worker.authority_seconds`                                          | `worker.lease_seconds`                        | an attempt survives one failed renewal                                                      |
| 3 × `objects.timeout`                                                   | `worker.lease_seconds`                        | an object write fits before the lease runs out                                              |
| 2 × `control.webhook_timeout`                                           | the kind's `lease_seconds`                    | a sender finishes and settles within its claim                                              |
| 2 × `auth.mail.timeout`                                                 | the kind's `lease_seconds`                    | the same, for mail                                                                          |
| 2 × `providers.operation_seconds`                                       | the kind's `lease_seconds`                    | the same, for a memory namespace purge ([11](11-memory.md#namespace-purge))                 |
| 2 × `objects.timeout`                                                   | the checkpoint cleanup kind's `lease_seconds` | a reclamation pass leaves time to settle                                                    |
| `worker.drain_seconds`                                                  | `server.shutdown_timeout`                     | draining workers hand off before shutdown stops waiting                                     |
| `worker.output_bytes` + 65536                                           | `control.inbox_bytes`                         | a child result always fits its parent's empty inbox ([07](07-facts-and-delivery.md#outbox)) |
| `environments.scan_seconds` + 2 × `environments.renewal_seconds` + 10 s | 150 s, half the 300-second renewal horizon    | a due renewal finishes before the sandbox ends ([06](06-environments.md#renewal))           |
| `memory.always_load_bytes`, inclusive                                   | `memory.context_bytes`                        | always-loaded files fit the run's memory context budget ([11](11-memory.md#settings))       |
| `memory.frontmatter_bytes`                                              | `memory.max_file_bytes`                       | a file's frontmatter leaves room for its body                                               |
| `memory.max_file_bytes`, inclusive                                      | `memory.max_total_bytes`                      | one file always fits its memory                                                             |
| `memory.default_guide.record`, inclusive                                | `memory.guide_bytes`                          | the deployment's guides obey the bound a memory's own guide does                            |

### Operational limits

Every limit is finite and visible: a setting or a fixed bound in code. Reaching one returns a typed error or stops work with retained evidence; it never silently drops accepted input. Each limit belongs to the chapter that owns its rule:

| Limit                                                                                                                | Settings                                                                                                                                                                 | Owner                                                    |
| -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------- |
| request body size and arrival time                                                                                   | `server.request_bytes`, `server.request_timeout`                                                                                                                         | [HTTP ingress](#http-ingress-and-escaping-failures)      |
| credential attempts; session, invitation and link lifetimes                                                          | `auth.login_limit`, `auth.login_window_seconds`, `auth.session_seconds`, `auth.invitation_seconds`, `auth.link_seconds`                                                  | [03](03-tenancy.md#authentication)                       |
| upload size and rate                                                                                                 | `objects.upload_bytes`, `objects.upload_limit`, `objects.upload_window_seconds`                                                                                          | [04](04-resources.md)                                    |
| object size and store call deadline                                                                                  | `objects.max_bytes`, `objects.timeout`                                                                                                                                   | [07](07-facts-and-delivery.md#objects)                   |
| outstanding inbox entries and bytes per thread                                                                       | `control.inbox_count`, `control.inbox_bytes`                                                                                                                             | [05](05-runs.md#inbox-capacity)                          |
| subscriptions per workspace                                                                                          | `control.subscriptions`                                                                                                                                                  | [07](07-facts-and-delivery.md#lifecycle-webhooks)        |
| outbox claims per pass, attempts, claim lease, retention, webhook POST                                               | `outbox.defaults`, `outbox.by_kind`, `outbox.purge_interval_seconds`, `outbox.purge_batch`, `outbox.purge_budget_seconds`, `control.webhook_timeout`                     | [07](07-facts-and-delivery.md#outbox)                    |
| sweep batch                                                                                                          | `control.sweep_batch`                                                                                                                                                    | [Sweeps](#sweeps)                                        |
| skill import request deadline                                                                                        | `control.import_timeout`                                                                                                                                                 | [04](04-resources.md)                                    |
| stream authority refresh; fragment coalescing; covered-entry retention; length and idle lifetime                     | `control.stream_refresh_seconds`, `worker.stream_coalesce_seconds`, `worker.stream_trim_seconds`, `worker.stream_length`, `worker.stream_ttl`                            | [07](07-facts-and-delivery.md#the-session-stream)        |
| worker slots and drain                                                                                               | `worker.slots`, `worker.drain_seconds`                                                                                                                                   | [Worker](#worker)                                        |
| attempts, lease, authority interval, steer batch, child depth and count                                              | `worker.max_attempts`, `worker.lease_seconds`, `worker.authority_seconds`, `worker.delivery_count`, `worker.delivery_bytes`, `worker.child_depth`, `worker.child_count`  | [05](05-runs.md)                                         |
| output bytes per run; display page size; saved content size; run object compression                                  | `worker.output_bytes`, `worker.page_items`, `worker.page_bytes`, `worker.content_bytes`, `worker.compression_level`                                                      | [05](05-runs.md), [07](07-facts-and-delivery.md#objects) |
| environment maintenance batch, operation and renewal deadlines, first-use readiness wait                             | `environments.batch`, `environments.operation_seconds`, `environments.renewal_seconds`, `environments.wait_seconds`                                                      | [06](06-environments.md)                                 |
| managed environments per workspace                                                                                   | `environments.managed_count`                                                                                                                                             | [06](06-environments.md#mounts)                          |
| memory file format, history, byte total, mounts per thread, guides, record length, a run's memory context and recall | `memory.*`                                                                                                                                                               | [11](11-memory.md#settings)                              |
| provider operations, tool calls, model reads, response bytes, authorization flows, discovery cache                   | `providers.operation_seconds`, `providers.tool_call_seconds`, `providers.model_timeout`, `providers.response_bytes`, `providers.flow_seconds`, `providers.discovery_ttl` | [04](04-resources.md), [08](08-providers.md)             |
| automatic prompt-cache defaults                                                                                      | [`providers.auto_prompt_cache`](04-resources.md#request-overrides)                                                                                                       |                                                          |
| trace query deadline                                                                                                 | `telemetry.trace_query_timeout`                                                                                                                                          | [08](08-providers.md)                                    |
| one whole SMTP send                                                                                                  | `auth.mail.timeout`                                                                                                                                                      | [07](07-facts-and-delivery.md#outbox)                    |

A provider call, a credential refresh, an environment operation and an object write have separate deadlines; no single timeout makes them all recoverable.

## App plugins

[15: App plugins](15-app-plugins.md) owns dedicated installed entry-point discovery, organization policy, accepted activation and business dispatch. Assembly discovers definitions before extension settings, translates their allowed registrations into existing runtime facilities and keeps executable callbacks above business layers. App definitions can declare independent business persistence; Distribution retains ownership of the artifact's Core registry and migration graph.

## Console

The package carries the Console production build under `a13n_service/static/`; a wheel or sdist without it fails to build. The [release image installs that wheel](../repository-model.md#release-identity), while the development image builds Console from source. API-serving roles answer what no route matched from it: `GET` and `HEAD` of `/assets/...` return the content-hashed file with `Cache-Control: public, max-age=31536000, immutable`, and any other browser path returns `index.html` with `Cache-Control: no-store`, since the Console routes in the browser. Paths under `/api`, other methods and missing assets keep the router's own answers ([HTTP ingress](#http-ingress-and-escaping-failures)), so the API behaves identically with or without a build. A source checkout has no build and serves the API only; the Console development server proxies `/api` to it.

### Realtime conversations

The Realtime API is Alpha. The versioned [Realtime stream schema](../../proto/a13n-service/realtime-stream.schema.json) describes the client and Service JSON control frames and the binary PCM16 framing negotiated with `a13n.realtime.v1`. The client connects to an API-serving replica (`control` or `all`). A Worker claims the Run through PostgreSQL and connects outbound to Redis and the model provider. PostgreSQL owns ticket redemption, Thread eligibility, Attempt leases, checkpoints and Run status.

Console uses its cookie and the existing HTTP CSRF protections. An application backend uses a workspace API key with `run` authority. Both call `POST /api/v1/realtime/sessions` with the Agent, optional revision and Thread, transport, audio preference and optional opening draft. The caller can supply revision overrides, execution settings and a request limit in `options`. A new conversation also accepts initial environment and memory mounts and Session memory settings. A fork inherits the source Run options. The response carries the preallocated Service Session, Thread and Run IDs alongside a 30-second single-use ticket and WebSocket path. PostgreSQL stores the digest, credential reference, authority ceiling and start parameters. For a voice branch, `fork_run_id` selects a sealed realtime Run in place of `thread_id`. The ticket names its Session and a new Thread. Redemption forks the selected checkpoint using its Agent revision and Run options, shares memory mounts, and honors `fresh_environments` under the ordinary fork rules. New resources become visible when redemption commits. WSS accepts the protocol and ticket as subprotocols, with a loopback development exception. For WebRTC the client first supplies a bounded audio-only SDP offer. Redemption rechecks authority, locks the workspace and Thread, enforces concurrency limits and starts the Run in one transaction.

Each process has separate Redis subscriptions for control wakeups and binary PCM, with a dedicated realtime pool of up to 128 connections. When the pool is full, each borrower waits up to `redis.timeout` for a connection. Each active call uses two bounded, expiring control Streams for ordered SDP, text, approvals, stop and receipts. The sender appends before waking the peer. Receivers read on attachment, read batches on wakeups and scan periodically. The Worker includes the connected model profile’s `supports_interruption` flag in `ready` so clients can offer manual interruption. Control and Attempt identities fence both lanes. Peer heartbeat keys expire independently of media. Disconnect or revocation sets a separate close key. Redis failure refuses new redemptions and closes active calls. Batch Runs keep their own connections and ordinary slots.

WebRTC carries client-provider audio directly. The Worker records the protected provider call ID before delivering the answer, attaches the sideband, then sends `ready`. Once a Run seals, Control retains its protected provider call ID until hangup succeeds. A short database claim coordinates concurrent cleanup and expires if the sweeping replica stops. Hangup retries require a usable provider endpoint and a credential authorized for the original call.

If provider call creation succeeds and the Worker dies before the call ID commits, the client has not received an answer. Service has no durable ID with which to hang up that provider call. A live Worker attempts hangup on registration failure; recovery after process loss depends on the provider. Service guarantees no time or billing bound for that interval.

The client waits for both media and control readiness. WebSocket PCM uses mono little-endian PCM16 after `ready`. The model profile supplies separate `audio_input_hz` and `audio_output_hz` fields; Gemini Live uses 16 kHz input and 24 kHz output. The legacy PCM `audio_hz` field aliases `audio_output_hz`. The bridge sequences frames and fences playback epochs. On an input discontinuity the client is notified and the segment is reset or the call ends if the adapter cannot reset it. Barge-in stops local playback, and the adapter profile determines cancellation and history truncation. PCM reports played bytes. GPT-Live retains the provider transcript. Transcript updates replace the prior text at the same message ID. The Worker retains the latest non-final snapshot per message ID and role during `worker.stream_coalesce_seconds`; zero emits every snapshot immediately. A final transcript replaces a pending snapshot for the same message ID and role. Other pending snapshots precede final transcripts and other ordered control frames; the Worker also flushes them at turn completion and output close. Each direction retains up to 512 Redis control entries. A sequence gap or local control queue overflow closes the call.

A [native Live reconnect](../a13n-harness/16-input-model-and-output.md#native-live-input-and-output) keeps the same Attempt. The Worker discards queued WebSocket PCM. A WebRTC sideband reconnect keeps the existing media negotiation and sends no new `answer` or `ready`. When a lost turn returns a desktop from Control to Guide, the Worker reports `desktop_control_lost` as a recoverable error.

A command interrupted during delivery after readiness produces a recoverable `delivery_unconfirmed` error without replay or a success receipt. Only a client interrupt advances the WebSocket playback epoch. If its delivery is unconfirmed, the client receives the error before the bridge releases buffered PCM for that epoch.

File memory is available at startup. Typed input permits bounded recall before submission. Final spoken transcripts start bounded background searches. Completed results enter at a safe boundary as silent, untrusted context identified by mount, query and turn. Typed and spoken recall share one byte budget for the live Run. Each confirmed source, key and content hash is delivered once within the connection, and the budget counts the UTF-8 bytes of the injected text including spoken-turn metadata.

A Worker claims a realtime Run in a dedicated slot. Each Run with this trigger has at most one Attempt. A startup deadline, lost lease or failed bridge ends the call. A new call on an eligible Thread continues its committed history. Hangup closes the live stream; retained tools and asynchronous subagents keep their independent leases. An idle Thread keeps their notices pending for the next call. The Worker takes one bounded startup batch and, when it contains notices, waits for native delivery of the opening input before emitting `ready`. The microphone can open while the Agent generates or plays its opening reply. Later notices join an idle turn. A checkpoint commit consumes the stable Inbox IDs incorporated in its history. On any terminal outcome unconsumed background notices return to pending, or are withdrawn on archive.

#### Native model providers

Service connects to the official OpenAI Realtime and GPT-Live, Azure OpenAI Realtime, Google Gemini Live, and xAI Grok Voice endpoints using Provider API keys. Azure uses `azure_openai` with a `resource_endpoint` on `*.openai.azure.com`. Gemini uses `google_gemini` and `generativelanguage.googleapis.com`. OpenAI and Azure offer both WebSocket PCM and WebRTC; Gemini and xAI offer WebSocket PCM. The public Alpha input protocol accepts text, audio, and asset-backed images on image-capable models. `GET /api/v1/realtime` reports `accepts_images`, `supported_image_types`, and `max_images_per_input` for the selected model.

#### Image input

Stage files through `/api/v1/uploads` and create assets through `/api/v1/assets`. The ticket accepts up to four `draft_asset_ids` alongside the optional opening `draft`; ticket creation validates the selected model’s image count and MIME types and checks asset metadata. Once ready, the client sends `{"type":"input","text":"…","asset_ids":["ast_…"],"respond":true}`. The command requires non-blank text or at least one asset, with up to 8,192 characters and four asset IDs. `respond` defaults to `true`. The `text` command remains a shorthand for a text-only turn.

The Worker uses the Run's principal and Workspace to read active image assets, bounded to 4 MiB each. OpenAI and Azure Realtime accept up to four PNG or JPEG images; Gemini Live accepts one JPEG frame per input. GPT-Live and Grok Voice do not accept Service image input. The control relay carries only the text and asset IDs; the Worker reads the image bytes directly from the asset store. The Session display and saved transcript group the input text and asset references in one user message. Raw images do not accumulate in the Service Live checkpoint. Invalid in-call assets receive `error` with `code: "invalid_argument"` and `recoverable: true`; the connection stays open and the input is not delivered. An invalid opening asset is rejected when requesting the ticket, or fails startup if the asset becomes unavailable after ticket issuance.

Gemini Live resolves the native profile using the Run's thinking settings. Gemini 4 Live uses the base profile for `MINIMAL` and asynchronous tools without response scheduling for `LOW`, `MEDIUM`, and `HIGH`.

A realtime root with Computer tools selects its first mount that permits observation, preferring `workspace`. The share uses Control when both the mount and the Agent permit at least one individual Computer mutation. Otherwise it uses Guide. Overlay is available in both modes. Providers that support silent video receive desktop frames without starting a response or retaining raw frames in the checkpoint. For native targets, the Worker closes capture during human control, registers for handback, and restarts capture when automation resumes. [Computer control](06a-environment-management.md#computer-only-desktop-control) owns admission and post-handback evidence.

Desktop annotations are full transient snapshots. A turn-based Run starts with the first mount that permits observation, preferring `workspace`, as its overlay target (`target_id=null`, `share_epoch=0`). A realtime root updates the target with the active share. The Worker publishes a `CUSTOM` event named `a13n.desktop.overlay` on the live Session and Thread SSE streams; realtime clients can also receive `desktop_overlay` on `a13n.realtime.v1`. Annotations are absent from persisted display items and history. [Desktop viewers](06a-environment-management.md#computer-only-desktop-control) own presentation during handoff.

Service checks both the HTTP endpoint and the derived WebSocket destination against its outbound EndpointPolicy. Realtime accepts no custom gateway, Provider headers, or session-affinity header. The upstream realtime WebSocket clients do not expose authorization of redirects before following them.

#### Tool approvals

Each pending approval belongs to one live Attempt and one tool `call_id`. The Worker sends `approval_required` with the ID, tool name and arguments. Several requests can be pending at once.

| Event                                                 | Worker and client behavior                                                                                                                                                                  |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Client sends `approval` with a matching pending ID    | Accept at most one decision. An explicit rejection records `denied`. Approval allows native argument revalidation and a dispatch check against the current lease, authority and connection. |
| Provider reconnects without restoring in-flight state | `approval_expired` identifies each invalidated prompt by `call_id`. The client removes those prompts and keeps the call open.                                                               |
| Call disconnects or seals                             | The client clears all prompts for that connection. A new Run requires its own approvals.                                                                                                    |

Sending a decision dismisses the local prompt. Clients use the recorded tool outcome to determine what executed.

A call that loses its opportunity to dispatch is displayed as `expired`, including one approved immediately before close. Unfinished foreground work past the dispatch check is `interrupted` and may have external effects. A settled result keeps its recorded outcome. Tools that request approval inside their implementation must do so before the first irreversible action: native approval can re-enter the function. An expired approval prevents that authorized execution; it cannot undo an earlier action by the tool.

#### Call termination

The client stops media on hangup or on an `ending` frame. The Worker closes the provider session, flushes state and commits the seal before sending `sealed` with the Run ID, status and optional reason. Clients missing the receipt read the Run and check Thread eligibility. Provider settings come from the selected realtime API schema.

- `worker.realtime_max_duration_seconds` sets the wall-clock limit after provider startup (1,800 by default; 30–14,400). Provider startup has a separate deadline. A ticket can request a shorter limit of at least 30 seconds. The Worker warns once with `limit_warning` when 60 seconds remain on a cap over 60 seconds, then closes and completes with `duration_limit`.
- `worker.realtime_idle_seconds` sets a semantic idle deadline (300 by default; 0 disables; maximum 3,600). Speech onset and speech parts, valid user text or images, foreground tool calls and results, and approval decisions count as activity on both transports. Raw PCM packets do not count as activity. Pending approvals and in-flight foreground tools suspend idle expiry. The Worker closes and completes with `idle_timeout` when the deadline expires.
- Run admission covers startup, native request limits apply during execution, and paid tools retain normal dispatch checks. An opt-in soft-budget policy checks committed turn usage in a short SQL transaction after attribution. Work already in flight can still incur charges. A refusal closes the connection gracefully and seals the Run as failed with `usage_limit_exceeded`. Policies requiring strict per-dispatch model reservations cannot admit a transport without a pre-dispatch hook.

## Update notices

Each `control` or `all` process refreshes a process-local snapshot at startup in the background and refreshes each source independently every 24 hours. `control.update_notices_enabled` defaults to `true`; set `A13N_CONTROL__UPDATE_NOTICES_ENABLED=false` to disable both checks. A `worker` does not check. Unversioned source builds (`0.0.0`) and prerelease builds do not check.

The process reads `a13n-service` release metadata from PyPI and published security advisories from the Agent Foundation repository on GitHub. It compares Python package versions, requires both a non-yanked distribution and a published stable GitHub Release, and matches only high or critical, non-withdrawn advisories with a `pip` / `a13n-service` affected range containing the installed version. Requests contain no Service version, instance, tenant, or trace metadata and hold no database session. On failure the process keeps the last successful result from that source and retries it after one hour. A source without a successful result contributes no notices. The check does not affect startup, readiness, or the other source.

`GET /api/v1/organizations/{organization_id}/update-notices` requires `admin` at the named organization. Every organization sees the same process-local observations through this scoped endpoint. It returns `current_version`, `latest_stable` (version, release URL and `is_newer`, or `null`), and `advisories` (advisory ID, plain-text summary, severity, GitHub URL, and upstream revision timestamp when available). Reads do not trigger a refresh. Disabled and not-yet-checked snapshots contain the current version, a null release and an empty advisory list. This operational view is excluded from MCP.

## HTTP ingress and escaping failures

Every HTTP request body is read completely before routing, JSON parsing or database work. The general byte limit is `server.request_bytes` (2 MiB by default). `POST /api/v1/uploads` has a separate limit of the effective [file size limit](04-resources.md#uploads-and-assets) plus 2 MiB for multipart overhead (10 MiB by default). Connector webhook callbacks retain the smaller of `server.request_bytes` and `connector_events.body_bytes`.

A body that exceeds its byte limit is refused with `payload_too_large` (413, `details.limit`). A body that has not arrived within `server.request_timeout` (10 seconds by default) is refused with `request_timeout` (408). Both responses close the connection. A client that disconnects while sending gets no response.

Failures that escape a route answer in the error envelope ([10](10-api.md#errors)), whose codes are listed in [02](02-layout.md#error-codes):

| Escaping failure                                                                 | Response                                                                                                                   |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| a `ServiceError`                                                                 | its own code and details                                                                                                   |
| request validation                                                               | `invalid_argument` with `details.fields` ([10](10-api.md#errors))                                                          |
| a body that cannot be parsed                                                     | `invalid_argument`, `field` `body`, `reason` `unparsable`                                                                  |
| no route for the path, or a method the path does not accept                      | 404 `not_found`, kind `route` ([10](10-api.md#errors))                                                                     |
| database unreachable or too slow (connection and interface errors, pool timeout) | 503 `unavailable`, `details.dependency = "database"`                                                                       |
| a Redis error                                                                    | 503 `unavailable`, `details.dependency = "redis"`                                                                          |
| anything else                                                                    | 500 `internal` with a fixed message; safe exception details are logged ([12](12-observability.md#signals)), never returned |

Every HTTP response, a 500 or an ingress refusal included, carries exactly one Service-generated `X-Request-Id` (never taken from the caller), which error bodies repeat as `request_id` and logs of escaping failures record; it correlates diagnostics and grants nothing. Error responses carry the headers [10](10-api.md#errors) lists. Route dependencies return detached values and never yield a database session, so no session outlives its operation or stays open on a streaming response.

## Redis

Redis accelerates work and coordinates ephemeral observations; it grants no domain authority. PostgreSQL decides durable work ownership and state. Redis loss affects each use as listed below, including skipped rate limits and lost hints; every call is bounded by `redis.timeout`. Each deployment uses its own Redis logical database. Deployments sharing a Redis server select different databases; where only database 0 is supported, each deployment uses a dedicated instance.

| Use                                                                                         | When Redis fails                                                                                                                          |
| ------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| the claim wake marker `a13n:wake`                                                           | workers find due runs by the periodic scan ([Worker claim wakeups](#worker-claim-wakeups))                                                |
| worker membership (`a13n:workers:<scope hash>`, expiring sorted set)                        | claim batches fall back to at most eight per pool; PostgreSQL leases remain authoritative ([Worker claim wakeups](#worker-claim-wakeups)) |
| App Run seal hints ([15](15-app-plugins.md#dispatch-boundary))                              | hints may be lost; each App reconciles durable state with its own organization sweep                                                      |
| rate-limit counters (fixed windows per hashed identity)                                     | the limit is not enforced and each skipped check is logged                                                                                |
| session streams ([07](07-facts-and-delivery.md#the-session-stream))                         | provisional output is lost and readers are told; committed display and run state are unaffected                                           |
| connection tool and connector catalog caches (`providers.discovery_ttl`)                    | results are fetched again from the provider ([04](04-resources.md))                                                                       |
| retained Shell live output cache (`a13n:tool-output:*`, bounded snapshots with a short TTL) | reads fall back to the original owner; cache loss does not imply termination or erase durable results                                     |
| realtime frame relay ([Realtime conversations](#realtime-conversations))                    | new connections cannot open and active exchanges end; committed Run and Thread state stays available                                      |
| retained shell owner request/reply                                                          | control is unavailable or its outcome unknown; durable results remain readable; mutations are never automatically resent                  |

[Environment monitoring](13-environment-monitoring.md#proxy-collection-and-temporary-history) also uses Redis for temporary collection-owner tokens and bounded cross-replica request/reply routing. Coordination loss discards or interrupts temporary observations without affecting Runs, lifecycle operations, native export or external history queries. Its bounded collector, ownership renewal, query router and export worker are control-role lifespan services; their history remains process-local.

Retained shell routing uses deployment-trusted channels with bounded concurrency, request expiry and reply size. Caller identifiers carry routing and eligibility context, not an additional authentication exchange; deployments control access to this transport. A caller subscribes before publishing once; Redis transport retries are disabled for this path. PostgreSQL supplies owner identity and both caller and owner authority. The original worker retains the native handle; a lost reply never permits a replacement invocation. Retained owner heartbeats are independent of Attempt slots. When renewal cannot be confirmed and less than a third of the owner lease remains, the worker requests local cancellation; unfinished work at expiry forces process exit before another process reconciles it.

## Budget maintenance

The `control` and `all` roles evaluate enabled budgets in bounded batches at the control scan cadence. A threshold record and its webhook deliveries commit atomically. Admission reads the projection directly and takes effect independently of the alert sweep. The periodic retention sweep deletes old projection rows in bounded batches; it does not delete raw usage or alert records.

## Sweeps

Background work consists of named sweeps. Each pass does a bounded amount of work over durable evidence and finds that work with an indexed query. The scheduler adds only timing: a sweep's first pass starts after a random delay of up to one interval, so replicas started together spread out, and each later pass starts one interval after the previous one ended. A pass that exceeds its deadline is cancelled. A failed or cancelled pass is logged with the sweep's name and error type, and the next pass runs on schedule. Sweep names are unique; a duplicate fails the startup of a process that runs sweeps before any pass runs.

Sweeps run on every `all` and `control` replica at once. Coordination belongs to each sweep, never to a process-wide lock: rows are claimed with `SKIP LOCKED` or operation tokens, and state is rechecked under row locks. No sweep holds a database session, row lock or advisory lock across external I/O.

| Sweep                           | Owner                                                              | Interval                           | Work per pass                                                                                          | Pass deadline                               |
| ------------------------------- | ------------------------------------------------------------------ | ---------------------------------- | ------------------------------------------------------------------------------------------------------ | ------------------------------------------- |
| `dispatch_schedules`            | [13](13-schedules.md#periodic-scanning)                            | `schedules.scan_seconds` (5 s)     | `schedules.batch` pending attempts and due schedules each                                              | 30 s                                        |
| `advance_threads`               | [05](05-runs.md#seal-and-successor-scheduling)                     | `control.scan_seconds`             | `control.sweep_batch` threads, in rotating ID order                                                    | max(30 s, 10 × `control.scan_seconds`)      |
| `organize_memory_spaces`        | [11](11-memory.md#organization-lifecycle)                          | 10 s                               | `control.sweep_batch` due Spaces                                                                       | 30 s                                        |
| `expire_leases`                 | [05](05-runs.md#claim-heartbeat-and-authority)                     | `worker.authority_seconds`         | `control.sweep_batch` expired attempts, in rotating expiry and ID order                                | max(30 s, `worker.lease_seconds`)           |
| `maintain_desktop_control`      | [06a](06a-environment-management.md#computer-only-desktop-control) | 2 s                                | `control.sweep_batch` due controls and expired read-only viewer records; bounded claimed provider work | 30 s                                        |
| `reconcile_tool_executions`     | [05](05-runs.md#retained-tool-executions)                          | `worker.authority_seconds`         | `control.sweep_batch` expired owner leases                                                             | max(30 s, `worker.lease_seconds`)           |
| `prune_tool_results`            | [05](05-runs.md#results-and-delivery)                              | `control.scan_seconds`             | `control.sweep_batch` expired payloads                                                                 | 60 s                                        |
| `expire_credentials`            | [03](03-tenancy.md#expiry)                                         | `auth.expiry_scan_seconds`         | `control.sweep_batch` rows per table                                                                   | 60 s                                        |
| `maintain_environments`         | [06](06-environments.md#one-outstanding-external-operation)        | `environments.scan_seconds`        | `environments.batch` per phase                                                                         | 2 × `environments.operation_seconds` + 30 s |
| `renew_environments`            | [06](06-environments.md#renewal)                                   | `environments.scan_seconds`        | `environments.batch` due renewals, earliest first                                                      | `environments.renewal_seconds` + 40 s       |
| `recover_connection_operations` | [04](04-resources.md#connections)                                  | `providers.operation_scan_seconds` | `control.sweep_batch` operations past their deadline, failed as `outcome_unknown`                      | 60 s                                        |
| `deliver_outbox:<kind>`         | [07](07-facts-and-delivery.md#outbox)                              | `control.scan_seconds`             | up to the kind's `batch` claims                                                                        | 2 × the kind's `lease_seconds`              |
| `purge_outbox`                  | [07](07-facts-and-delivery.md#outbox)                              | `outbox.purge_interval_seconds`    | `outbox.purge_batch` settled rows per transaction, by kind and settlement age                          | 60 s                                        |
| `report_backlog`                | [12](12-observability.md#metrics)                                  | 15 s                               | one bounded count per queue ([12](12-observability.md#metrics))                                        | 10 s                                        |

Each `deliver_outbox:<kind>` sweep has its own cadence, deadline and failure boundary. The [outbox contract](07-facts-and-delivery.md#outbox) owns per-kind claims, retries, backoff and dead-lettering.

Browser lifecycle/control reconciliation is owned by [Browsers](14-browsers.md#api-and-runtime) and runs on the control role in bounded rotating batches. Renewable control uses database time and row locks on the current Browser episode, independent of the API replica serving a keepalive. Control replicas use committed claims around supplier I/O and fence completion; provider same-grant monotonicity and permanent revocation fencing protect overlapping external requests. Browser handback commits finite notification expiry and outbox together, then reuses `deliver_outbox:browser_handback` and `advance_threads`, without another mailbox receiver, leader or Agent loop. Process-local mailbox hints are not control authority.

## Worker

Each executing process runs one claim loop with `worker.slots` local slots and a worker ID, `wrk_` plus 32 hex characters, new for each worker incarnation and recorded on each attempt; `run_attempts.worker_build` records its package version. The start log names the worker ID, host and build separately. The loop reserves capacity before claiming: it asks for at most as many runs as it has free slots, and a full worker waits for a slot to free before scanning again. [05](05-runs.md#claim-heartbeat-and-authority) owns the claim transaction. A claim that fails, for example during a database outage, is logged and tried again after `worker.scan_seconds`; running attempts keep their slots and leases.

Each claimed attempt runs as its own task. The Attempt supervisor renews leases and checks cancellation and each principal's authority every `worker.authority_seconds` ([05](05-runs.md#claim-heartbeat-and-authority)). Retained tool executions use a separate heartbeat loop with the same cadence and its own deadline. An error that escapes an attempt is logged and left to lease expiry and recovery. Shutdown drains the worker as described in [Startup, readiness and shutdown](#startup-readiness-and-shutdown); the supervisor keeps renewing while it drains.

[App plugin post-run hooks](15-app-plugins.md#worker-post-run-hooks) have their own process capacity and timeout. They run after commit outside the Worker attempt slots.

A separate bounded scanner runs every `worker.scan_seconds` for [recoverable native Shells](05-runs.md#native-shell-recovery), independently of Attempt slots and the originating Run's terminal state. It claims relinquished or expired supervision under the Thread execution context, restores the original native resource and retains ordinary owner heartbeats and routing. Control-side owner-loss reconciliation skips these native executions; other expired invocations become `lost`.

### Model attempt recovery

The worker enables [Harness model attempt recovery](../a13n-harness/06-execution-context-and-lifecycle.md#model-attempt-recovery) for the primary agent and its inline subagents. Named async and dynamic subagent runs use the executing worker's policy when it builds their definitions. The policy controls recovery within a run attempt; `worker.max_attempts` separately bounds worker attempts.

| Setting                                         | Default                                                                 | Range |
| ----------------------------------------------- | ----------------------------------------------------------------------- | ----- |
| `worker.model_recovery_max_attempts`            | 8 (initial attempt plus up to 7 retries per consecutive failure streak) | 1–20  |
| `worker.model_recovery_backoff_initial_seconds` | 2.0                                                                     | 0–300 |
| `worker.model_recovery_backoff_max_seconds`     | 60.0                                                                    | 0–600 |

Both backoff settings are in seconds. The initial value must be at most the maximum when both are positive. Either value set to zero removes the wait between attempts. The defaults give a first retry delay of 1–2 seconds and 91–182 seconds of pure backoff across seven consecutive retries.

Set these fields in the TOML `[worker]` section or override them individually through `A13N_WORKER__MODEL_RECOVERY_*`.

### Worker claim wakeups

The periodic claim scan is the mechanism; a Redis marker only makes it run sooner. PostgreSQL remains the ownership authority, and nothing is claimed by notification.

1. The marker means "look now". It carries no run ID; the database claim decides ownership.
2. The deployment-wide list `a13n:wake` holds at most one marker: `wake()` runs `RPUSH` then `LTRIM -1 -1` in one `MULTI` within `redis.timeout` and ignores failure.
3. A worker takes a marker only when it has a free slot; a full worker leaves it for another worker.
4. The marker wait is the periodic timer: `BLPOP` with a timeout of `worker.scan_seconds`. A Redis error sleeps for the same interval.

Workers publish expiring membership in Redis before each scan, including while all slots are occupied. The sorted set `a13n:workers:<sha256(database URL without password)>` contains incarnation IDs and Redis-clock expiry timestamps. URL query options, including an explicit schema search path, are part of the scope; workers using different connection identities or aliases are separate groups. Refresh atomically prunes expired members, updates this worker and counts the survivors. Its lifetime is the greater of `worker.lease_seconds` and three scan intervals. Graceful shutdown removes membership before draining; a crashed worker disappears on expiry. Membership never grants or revokes a PostgreSQL lease.

Workers claim ordinary and realtime Runs from separate slot pools. Within each pool, with `N > 1` observed members and `F` free local slots, a worker counts at most `F * N` due, eligible accepted runs (`Q`) and claims at most `min(F, ceil(Q / N))`. The count is an unlocked snapshot; the existing `FOR UPDATE SKIP LOCKED` claim still decides ownership. A successful multi-member batch waits one scan interval before another claim, even if a wake marker is available. This discourages one worker from consuming a whole burst, without promising equal counts, rebalancing running work, or accounting for different worker speeds. Busy members are counted too. A lone observed worker retains the original claim limit.

Redis membership calls are bounded by `redis.timeout`. If refresh fails, the worker claims at most eight tasks per pool per scan until Redis recovers; it does not assume it is alone. A stale or incomplete membership view can affect fairness and queue latency, but cannot duplicate ownership. Mixed-version workers do not participate equally: this policy is intended for workers running the same version. Membership transitions and nonempty batch counts are logged; no database session survives a Redis call or wait.

Run creation and handoff register `wake()` after commit when the Run is immediately due. A successful multi-worker claim also registers a wake when its eligible backlog count exceeds the number it claimed, giving a peer an early scan. The separate native Shell recovery scanner also uses the marker when a released Shell becomes immediately claimable. A run whose backoff is pending is found by the scan once due. After-commit callbacks run only after a successful commit, and their failures are logged without affecting the committed state. A crash between commit and callback delays the run by at most one scan interval. A burst of wakes coalesces into one marker; workers not woken find the remaining runs within one interval. One loop per worker means scans never overlap within a worker, startup begins with a scan and shutdown cancels the wait. No database session survives a Redis call or wait.

## Assembly

A distribution lists what a build contributes explicitly; there is no package scanning and no import-time registration:

```python
@dataclass(frozen=True)
class Distribution:                                   # the composition contract
    name: str
    routers: tuple[APIRouter, ...] = ()
    tables: tuple[type[Base], ...] = ()
    migrations: tuple[Path, ...] = ()                 # revision directories of one graph
    settings: Mapping[str, type[Section]] = {}        # additional settings sections by name
    sweeps: tuple[Callable[[Runtime], Sweep], ...] = ()
    providers: tuple[ProviderDefinition, ...] = ()
    admission: AdmissionPolicy | None = None
    authenticator: Authenticator | None = None        # None keeps the local authenticator
    grant_sources: tuple[GrantSource, ...] = ()
    roles: Mapping[str, frozenset[Verb]] = {}         # role name to the verbs it grants

    def extend(self, extension: "Distribution") -> "Distribution": ...

def build_app(distribution: Distribution = OSS, *, role: ProcessRole = "all", settings: Settings | None = None) -> FastAPI: ...
```

`OSS` is the built-in distribution: every core table, router, migration directory, sweep, the built-in provider definitions and the four built-in roles. A distribution extends it with `OSS.extend(Distribution(...))`, which concatenates the tuples and merges the maps. Sweeps are factories because background work needs the assembled runtime; outbox delivery handlers are wired inside the core sweeps, because the outbox kinds are closed by a database CHECK ([07](07-facts-and-delivery.md#outbox)).

Assembly fails, before anything is served, on:

- a settings section or role name that two extended distributions both declare, or a second authenticator or admission policy in `extend` (a section named like a core section fails settings loading, [Settings](#settings));
- an invalid role definition ([03](03-tenancy.md#roles-and-grant-sources));
- a duplicate table, or a migration graph with more than one head;
- a duplicate provider type within a provider kind, or an unsupported kind ([08](08-providers.md));
- a router entry that is not a plain HTTP route, or a duplicate method and path, including the health, readiness, OpenAPI and docs paths. An extension can never shadow a core operation silently.

Every role applies these checks, although only API roles install the routers.

## Extension points

Core validation and authorization cannot be replaced. What a distribution adds can only restrict what core checks allow:

| Need                             | Boundary                                                                                                                        |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| shared foundations for editions  | the distribution's routers, tables, migrations, settings sections, sweeps and provider definitions, assembled with the core     |
| replacing authentication         | one `Authenticator` returning validated identity and confinement; management services stay ([03](03-tenancy.md#authentication)) |
| external grants and custom roles | grant sources and additional role definitions ([03](03-tenancy.md#roles-and-grant-sources))                                     |
| additional run admission         | `AdmissionPolicy.accept`, called by `start_run` for every run-creation path                                                     |
| spend budgets                    | `AdmissionPolicy.proceed`, called before every paid dispatch                                                                    |

```python
class AcceptedIntent:            # conceptual
    organization_id: str; workspace_id: str; session_id: str; thread_id: str; run_id: str
    principal_id: str; agent_id: str; agent_revision_id: str | None; trigger: str; root_run_id: str

class CallContext:               # conceptual; one paid dispatch, identified before it is sent
    organization_id: str; workspace_id: str; session_id: str; thread_id: str
    run_id: str; run_attempt_id: str; root_run_id: str
    call_id: str; source: str
    provider_id: str | None      # None for a call served by no provider resource, such as a remote MCP tool
    model_id: str | None; connection_id: str | None; tool_name: str | None
    price_snapshot: dict | None  # None means the price is unknown; the policy decides how to treat that

class AdmissionPolicy(Protocol):
    async def accept(self, session: AsyncSession, intent: AcceptedIntent) -> None: ...
    async def proceed(self, session: AsyncSession, call: CallContext) -> None: ...
```

Both methods run in a short transaction the Service owns and refuse by raising a `ServiceError`. They are SQL-only, short, cancellation-safe and idempotent: they may read and write the policy's own tables in that transaction, but never commit it, contact another service or invoke the Harness. External policy data is prepared outside the transaction with an explicit validity period. Policy row locks follow the core's domain and resource locks.

- `accept` runs inside `start_run` after the run's revision, overrides and mounts are validated and its ID allocated, before the run is written, so every creation path passes it: submission, automatic advancement, resume, fork, child spawn and child-result successors. A refusal rolls back the whole creation, including a primary environment reserved for it ([05](05-runs.md#submit-and-accept)).
- `proceed` runs before every paid dispatch of an attempt: every model request, including inline subagents, every connection tool call and every web search or scrape. It runs after the attempt's cancellation and lease checks and, for a model request, the run's request limit ([05](05-runs.md#execute)). A refusal ends the run with a failure carrying the error's code, or a `conflict`'s reason; an `unavailable` error is a dependency failure, not a refusal.
- `call_id` is established before dispatch, and the usage records of that call carry the same identity ([07](07-facts-and-delivery.md#usage-records)), so a policy can correlate what it allowed with what was charged, including concurrent calls and late reports. A child run carries its root run's identity; creating a new run never yields a fresh allowance.

Direct MCP App tool actions use an optional `proceed_app(session, AppCallContext)` method on the installed policy. It receives the requesting principal, workspace, original Run and App IDs, connection, tool name and new call ID, with no fabricated attempt. It is SQL-only, short and idempotent like `proceed`, and runs before each native dispatch round. An installed policy without this method refuses direct App actions. Refusal is returned to the App caller and never changes the original Run's outcome. HTML reads do not dispatch tools and do not use this hook.

The built-in distribution installs no admission policy. Its built-in limits are the per-run request limit and the structural capacity limits; it keeps no monetary ledger.

## Trade-offs

- **Best-effort rate limits.** Credential-guessing and upload limits live in Redis. During a Redis outage they are not enforced, which keeps login available at the cost of unenforced attempt limits.
- **Soft budgets.** Recorded-usage budgets checked by `proceed` are soft limits. Concurrent calls can all pass before any of their usage arrives, and late reports can exceed a threshold by more than one call. Serializing the checks alone does not reserve allowance, so no one-call or fixed monetary overshoot bound is promised. Structural limits such as worker slots and inbox capacity are unaffected.
- **Exact schema match.** Requiring the exact head makes an incompatible schema visible immediately, at the cost of previous-build processes turning unready as soon as a migration lands.

## Invariants

- PostgreSQL alone decides run ownership; a lost or failed wakeup delays a due run by at most one scan interval.
- No sweep, claim or delivery holds a database session, row lock or advisory lock across external I/O.
- The worker role never migrates, and no process serves or claims on a schema other than its build's head.
- Duplicate routes, tables, settings sections, roles and provider types, and a second authenticator or admission policy, fail assembly or settings loading.
- Every operational limit is a finite setting or a fixed bound in code, and nested bounds are validated at load.
- Every creation path passes `accept`; every paid attempt dispatch passes `proceed` with a `call_id` its usage records share. Direct App tool actions pass `proceed_app` when admission is installed.

## Connector event maintenance

Control/all receives [Connector callbacks](16-connector-events.md) and runs bounded event delivery/retention and remote-operation recovery sweeps. `connector_events` settings own HTTPS callback origin, body/backlog bounds, retry budgets and retention; `providers` settings continue to bound external HTTP operations. Worker executes ordinary admitted Runs.
