# Observability: logs, metrics and traces

This chapter owns what the Service records about its own operation: which signal answers which question, the fields and events it logs, the metrics it serves, and how exported traces correlate with runs. Trace backends are [08](08-providers.md#trace-backends)'s, trace queries [07](07-facts-and-delivery.md#trace-query)'s, and the Harness's own instruments [the Harness observation model](../a13n-harness/19-observation-model.md)'s.

## Signals

Each signal answers one kind of question:

| Question                                                         | Signal                                                       |
| ---------------------------------------------------------------- | ------------------------------------------------------------ |
| What happened to this request or run?                            | [logs](#logs), searched by `request_id` or `run_id`          |
| Is the Service healthy, backed up or failing?                    | [metrics](#metrics), which alerts are written against        |
| What did the agent do inside an attempt?                         | the attempt's [trace](#traces) in the trace backend          |
| How much did a tenant use, and what did its runs do over a week? | PostgreSQL facts: `runs`, `run_attempts` and `usage_records` |

PostgreSQL facts are authoritative for every per-tenant and per-object number. Metrics carry global rates and distributions only, so no metric is labelled with a tenant, principal, run or other object. Observations are recorded at their owning boundaries, including HTTP requests, realtime connections, attempts, sweep passes and outbox deliveries. A fact such as an accepted or sealed run is logged and counted only after the transaction that records it commits, so a rollback leaves no record.

Service disables FastAPI's built-in OpenTelemetry instrumentation so that Service alone controls HTTP request metrics, traces and logs, including field selection and redaction.

Logs and metrics never carry credentials, request or response bodies, URLs or query strings; paths and query strings can carry identifiers and authorization codes. Service failure handlers record `exception_details`: bounded exception types, stack locations (file, line and function), cause and group relationships, and numeric HTTP status or OS error codes when available. Exception messages, notes, source lines and locals are excluded, including for defects ([09](09-runtime.md#http-ingress-and-escaping-failures)). Expected refusals can log their stable reason alone.

## Logs

The executable configures logging once, for the `a13n_service` and `a13n_harness` loggers, at `telemetry.log_level`. Its outputs:

- stdout, in the `telemetry.log_format` format (`json` or `pretty`), unless `telemetry.log_stdout` is false;
- a file at `telemetry.log_file`, always JSON, rotated when it reaches `telemetry.log_file_max_mb` with `telemetry.log_file_backups` rotated files kept. `log_stdout = false` requires a file.

Only `run` writes the file; other commands log to stdout, so no command rotates a file under a running server. Processes must not share one file path. The HTTP access log is off; `Request finished` replaces it.

A boundary binds fields that every record logged within it carries, including records of the Harness and of tasks started inside it. A field the call passes itself wins over a bound field of the same name.

| Boundary        | Bound fields           |
| --------------- | ---------------------- |
| HTTP request    | `request_id`           |
| worker loop     | `worker_id`            |
| attempt         | `run_id`, `attempt_id` |
| sweep pass      | `sweep`                |
| outbox delivery | `outbox_id`, `kind`    |

`request_id` is the `X-Request-Id` the response carries ([10](10-api.md)). The Service logs these events besides failures:

| Event                                                                             | Level                  | Fields                                                                                       |
| --------------------------------------------------------------------------------- | ---------------------- | -------------------------------------------------------------------------------------------- |
| `Request finished`                                                                | INFO                   | `method`, `route` (the route template, or `unmatched`), `status`, `duration_ms`              |
| `Run accepted`                                                                    | INFO                   | `run_id`, `thread_id`, `trigger`                                                             |
| `Attempt claimed`                                                                 | INFO                   | `run_id`, `attempt_id`, `queue_wait_ms`                                                      |
| `Attempt ended`                                                                   | INFO                   | `run_id`, `attempt_id`, `status`, `reason` (the failure code or yield reason), `duration_ms` |
| `Run sealed`                                                                      | INFO                   | `run_id`, `status`, `reason` (the failure code)                                              |
| `Outbox delivered`, `Outbox delivery failed` (will retry), `Outbox delivery dead` | INFO, WARNING, WARNING | `outbox_id`, `kind`, `reason` (the delivery error)                                           |
| `Sweep failed`                                                                    | WARNING                | `sweep`, `error_type`, `exception_details`                                                   |

`/healthz` and `/readyz` are not logged. A run accepted while handling a request is logged within it, so its `Run accepted` record carries both the `request_id` and the `run_id`: logs lead from a request to the runs it started without a mapping table.

S3 operations retain bounded in-process diagnostic summaries by operation and outcome, with fixed latency buckets, maximum and cumulative durations, HTTP attempt counts, and byte counts. Benchmark hosts can snapshot these summaries; they are not new exported Prometheus instruments. The existing SDK HTTP transport uses aiohttp trace hooks to observe connection-pool queueing, connection creation, DNS and request duration. HTTP attempts count transport starts, including attempts that are still queued and have not reached S3. GET also records SDK response and body-read durations. The ordinary and reserved checkpoint-cleanup clients keep separate summaries; hosts collecting object diagnostics must snapshot both on control/all roles. These intervals overlap and cannot be added to infer total latency. Payload bytes mean declared GET size or submitted PUT size, not bytes actually transferred on a failed read. Delete does not fetch or measure the deleted object's body.

`Object store request timed out` identifies an operation deadline. Slow/error `Object store operation observed` records distinguish caller cancellation from an operation timeout, carry the current phase and HTTP attempts/status, and inherit request/outbox context. Neither event records object names or payloads. `Checkpoint cleanup observed` records the cleanup mode, total elapsed time, I/O budget expiration, listing duration/count, considered keys, started/completed deletes, delete total/maximum duration and cursor progress. Total elapsed time includes settlement; the object I/O budget does not include settlement. Delete durations include partial time in interrupted calls, distinguished by the started/completed counts. A scan with no progress reports `no_progress`; a partially processed scan remains `deferred`. Observations do not change retries, deletion order or time budgets.

## Metrics

When `telemetry.metrics_port` is set, every process serves its metrics at `/metrics` on `server.host` and that port, in the Prometheus text format; unset, metrics are off. The port must differ from `server.port`, so the API never serves metrics and an ingress routes only the API. Prometheus and VictoriaMetrics scrape it alike. The process's resource attributes, `service.name = a13n-service` and the package version, appear once as `target_info`.

One process-wide meter provider records the Service's instruments and, on executing roles, the Harness's and Pydantic AI's. Names follow OpenTelemetry and become Prometheus names on export: dots become underscores, a duration gains `_seconds` and a counter `_total`, so `a13n.runs.sealed` is scraped as `a13n_runs_sealed_total`. Durations are in seconds, the base unit of both. Every histogram declares its buckets, sized for what it measures.

| Instrument                            | Kind            | Labels                                                                                                      | Records                                                                                                              |
| ------------------------------------- | --------------- | ----------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `http.server.request.duration`        | histogram       | `http.request.method`, `http.route`, `http.response.status_code`, `a13n.request.kind`                       | request to response end; kinds `api`, `probe`, `stream`, `static`; unknown methods become `_OTHER`                   |
| `a13n.http.response_start.duration`   | histogram       | same HTTP labels                                                                                            | SSE request to response headers only; separate from first model token                                                |
| `a13n.stream.active`                  | up/down counter | —                                                                                                           | open SSE connections, process-local                                                                                  |
| `a13n.stream.duration`                | histogram       | `result`: `completed`, `disconnected`, `cancelled`, `failed`                                                | SSE lifetime; a failure after headers can retain HTTP 200                                                            |
| `a13n.stream.dropped`                 | counter         | `reason`: `oversized`, `write_buffer_full`, `redis_append_failed`                                           | live frames dropped by the writer, before durable checkpoint recovery                                                |
| `a13n.stream.gaps`                    | counter         | —                                                                                                           | gap notifications per reader on both session and thread streams; not unique missing frames                           |
| `a13n.stream.slow_readers`            | counter         | —                                                                                                           | session stream connections closed on bounded reader buffer overflow                                                  |
| `a13n.runs.accepted`                  | counter         | `trigger`                                                                                                   | each accepted run                                                                                                    |
| `a13n.runs.sealed`                    | counter         | `status`, and `reason` for failures, cancellations, or realtime duration or idle expiry                     | each sealed run                                                                                                      |
| `a13n.attempt.queue_wait`             | histogram       | —                                                                                                           | how long a due run waited before its claim, 0.1 s to 10 min                                                          |
| `a13n.attempt.duration`               | histogram       | `status`                                                                                                    | each attempt from its claim to its end, 1 s to 1 h                                                                   |
| `a13n.attempt.started`                | counter         | `reason`: `initial`, `recovery`, `handoff`                                                                  | committed claims, distinguishing failure recovery from planned handoff                                               |
| `a13n.attempt.ended`                  | counter         | `status`, `reason`: `none`, `failure`, `lease_expired`, `handoff`                                           | committed endings, including attempts recovered before a later Run success                                           |
| `a13n.run.duration`                   | histogram       | `status`                                                                                                    | Run creation to seal, including queueing and recovery, excluding human wait after seal                               |
| `a13n.inbox.wait`                     | histogram       | —                                                                                                           | entry creation to each committed assignment; business blocking and reassignments included                            |
| `a13n.worker.claim.duration`          | histogram       | `result`: `claimed`, `empty`, `failed`                                                                      | worker claim scans; empty scans are ordinary polling                                                                 |
| `a13n.checkpoint.duration`            | histogram       | —                                                                                                           | successful checkpoint persistence from first object write to commit, 10 ms to 10 s                                   |
| `a13n.run_object.bytes`               | histogram       | `kind` ([run objects](07-facts-and-delivery.md#objects))                                                    | the compressed size of each run object a worker writes, 1 KiB to 16 MiB                                              |
| `a13n.worker.slots`                   | gauge           | `state`: `free`, `busy`                                                                                     | this Worker's ordinary attempt slots                                                                                 |
| `a13n.backlog.size`                   | gauge           | `queue`: `runs`, `inbox`, `schedule_due`, `schedule_dispatch`, `execution_lease_expired`, or an outbox kind | bounded due inventory; outbox limit is max(10,000, configured backlog count), other queues 10,000                    |
| `a13n.backlog.limit`                  | gauge           | `queue`                                                                                                     | count ceiling; size at the ceiling is a lower bound                                                                  |
| `a13n.backlog.updated`                | gauge           | `queue`                                                                                                     | Unix time of the last successful complete backlog snapshot                                                           |
| `a13n.backlog.oldest_age`             | gauge           | `queue`                                                                                                     | how long the oldest due item has waited; 0 when none waits                                                           |
| `a13n.outbox.deliveries`              | counter         | `kind`, `result`: `delivered`, `retry`, `deferred`, `dead`                                                  | each committed delivery outcome, including deliveries inserted already dead                                          |
| `a13n.sweep.passes`                   | counter         | `sweep`, `result`: `succeeded`, `failed`                                                                    | outer scan results; deadline expiry is failure; caught item failures remain independent                              |
| `a13n.sweep.items`                    | counter         | `sweep`, `result`: `succeeded`, `failed`                                                                    | isolated advancement, expiry, environment/browser/desktop maintenance calls; success may be a lock-race no-op        |
| `a13n.sweep.duration`                 | histogram       | `sweep`                                                                                                     | elapsed pass time, including interrupted passes                                                                      |
| `a13n.sweep.last_success`             | gauge           | `sweep`                                                                                                     | Unix time of last normally completed scan, initialized at process startup                                            |
| `a13n.sweep.stale_after`              | gauge           | `sweep`                                                                                                     | freshness allowance: three times interval plus deadline; independent of item success                                 |
| `a13n.outbox.settlement_failures`     | counter         | `kind`                                                                                                      | failed attempt to settle a handler error; original claim retries after lease expiry                                  |
| `a13n.outbox.updated`                 | gauge           | —                                                                                                           | Unix time of last complete policy/dead-state snapshot                                                                |
| `a13n.schedule.dispositions`          | counter         | `trigger`, `status`, `reason`                                                                               | committed occurrence dispositions, including skips and cancellations; submitted means input committed, not execution |
| `a13n.schedule.dispatch_delay`        | histogram       | `status`                                                                                                    | scheduled instant to automatic disposition, including retry delay; manual dispatch excluded                          |
| `a13n.schedule.retries`               | counter         | —                                                                                                           | committed automatic dispatch retry intents                                                                           |
| `a13n.environment.operation.duration` | histogram       | `phase`, `result`, `certainty`                                                                              | current-claim publication age since operation start, including pending polls; not provider-call latency              |
| `a13n.environment.renewals`           | counter         | `result`                                                                                                    | committed current-claim renewal publications; expected limits/stops separate from faults                             |
| `a13n.execution.duration`             | histogram       | `status`                                                                                                    | retained tool creation to first committed terminal result, including lost-owner reconciliation                       |

Every Service label value comes from a set fixed in code: a failure `reason` is one of the codes the Service and the Harness define ([05](05-runs.md#execute)), and `http.route` is a route template, never a path. The Service's provider strips tenant-configured request/response model names from all metrics in the `pydantic-ai` meter (including `gen_ai.*` and `operation.cost`), retaining operation, provider and token type. Per-model analysis uses durable usage and traces.

Due queues follow their consumer's eligibility: accepted Runs past `available_at`; pending inbox entries in idle, unarchived Threads whose last Run is not paused in waiting/failed/cancelled; enabled Schedules past `next_fire_at` (including overlap planning); pending occurrences past the earlier of retry time and deadline; unfinished non-shell tool executions past their lease; and pending outbox rows past availability without a live lease. Waiting Runs and future retry work are excluded. Inbox assignment latency includes deliberate blocking separately.

For isolated item observations, `sweep` names the owning workflow: `advance_threads` includes post-seal and post-delivery fast paths as well as periodic retries. Detached Browser and Desktop control calls keep their own item outcomes; an outer scan completing does not establish those outcomes. Cancellation preserves existing shutdown/deadline semantics rather than counting every cancelled item as a fault.

The `report_backlog` sweep ([09](09-runtime.md#sweeps)) refreshes gauges every 15 seconds with bounded queries, so scrapes never query a database. A failed scan publishes none of its partial result. Every `all` and `control` replica reports shared database inventory. Queries first exclude reporters whose snapshot is 60 seconds old, matching job, deployment, instance and queue, then take the maximum by deployment/queue. This bundle cutoff requires a scrape interval of 30 seconds or less, including the data source minimum interval; operators using a longer interval adjust the cutoff consistently in dashboards and alerts. Local slots and SSE connection counts instead sum across processes. A gauge retains its last value between refreshes; freshness distinguishes an observed zero from unavailable inventory.

Outbox policies also set `backlog_count` (10,000), `backlog_age_seconds` (300) and `backlog_alert_seconds` (300). A count at the threshold or an oldest due age at the threshold starts a per-kind timer. Remaining above either threshold for the configured duration sets `a13n.outbox.backlog_alert` to 1 and logs `Outbox backlog sustained`; recovery clears it and logs `Outbox backlog recovered`. Timers reset on control process restart. `a13n.outbox.dead` is 1 while a kind has any retained dead rows; the transition logs `Outbox has dead deliveries`. Both gauges are labeled by `kind`; filter by `a13n.outbox.updated` freshness before taking the maximum across replicas. Logs contain identifiers and counts, never delivery payloads. Operators route these signals through their monitoring system; the Service does not send external notifications.

### Realtime metrics

| Instrument                          | Kind            | Labels                                                                                                                    | Records                                                                                                                    |
| ----------------------------------- | --------------- | ------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `a13n.worker.realtime_slots`        | gauge           | `state`: `free`, `busy`                                                                                                   | this Worker's realtime attempt slots, or zero in both states if the bridge is disabled                                     |
| `a13n.realtime.connections.active`  | up/down counter | `transport`: `websocket`, `webrtc`                                                                                        | accepted signaling WebSockets open on this Control process                                                                 |
| `a13n.realtime.handshakes.duration` | histogram       | same `transport`; `result`: `ready`, `timeout`, `failed`, `abandoned`                                                     | elapsed time from WebSocket accept to sending `ready` or ending the handshake; pre-accept denials are excluded             |
| `a13n.realtime.calls.ended`         | counter         | same `transport`; `reason`: `completed`, `client_disconnected`, `draining`, `transport_error`, `failed`, `limit_exceeded` | each accepted signaling WebSocket ending on Control; this is a connection outcome, separate from the committed Run outcome |
| `a13n.realtime.pcm.discontinuities` | counter         | `direction`: `ingress`, `egress`                                                                                          | detected input gaps on the Worker or playback byte-offset discontinuities on Control                                       |
| `a13n.realtime.control.overflows`   | counter         | `side`: `control`, `worker`                                                                                               | fatal control sequence gaps and realtime queue overflows at the detecting process                                          |
| `a13n.realtime.orphan_hangups`      | counter         | `result`: `succeeded`, `failed`                                                                                           | attempts to clean up an orphaned WebRTC provider call; success follows committed cleanup                                   |

Handshake results reflect the Control boundary: `timeout` records a Control deadline before `ready`, `abandoned` records a disconnect or drain before `ready`, and `failed` records an error or failed seal before `ready`. A client-side timeout that closes its WebSocket appears as `abandoned`. A delivered `draining` frame classifies the ending as a drain. An `ending` or `sealed` frame with `duration_limit`, `idle_timeout` or `usage_limit_exceeded` records `limit_exceeded`. A delivered `sealed` frame determines the committed end reason even when the WebSocket closes before the bridge's finish marker.

### App plugin metrics

Installed [App plugins](15-app-plugins.md) record custom process metrics through the standard OpenTelemetry metrics API and the same process-wide provider. Service's executable exclusively initializes that provider and the metrics listener; Apps neither replace it nor start another exporter. Embedded hosts own initialization when they build the application directly. With metrics disabled, no metrics are exported. Instruments created before initialization connect to the provider afterward; observations made before initialization are not buffered.

Each App uses its own fixed instrument-name prefix as well as a meter scope. The Prometheus exporter omits scope labels, so a distinct scope alone does not isolate instrument names. Custom attributes retain their authored values: the Service's Pydantic AI view is not a sanitizer for App metrics. The same bounded-label, privacy, duration-unit, explicit-bucket and commit-publication rules apply to Apps. Tenant enablement admits business callbacks; it does not erase previously recorded process observations. Startup observations describe installed process resources independently of organization enablement.

App HTTP routes and organization sweeps already participate in the host's boundary metrics. Additional instruments measure the App's business operations, with attempt observations distinguished from committed facts. Observable callbacks read cached memory only; external inventory refresh runs outside collection and publishes freshness so unavailable or disabled work cannot appear as fresh zeroes. Custom metric dashboards and alert rules remain operator/App-owned rather than automatically entering the bundled Service panels.

Environment hook failures count by callback phase and result (`timeout`, `error` or `aborted`). Environment event publisher and consumer drops count separately. Structured callback warnings identify the App, phase and target without recording callback input or exception messages.

## Traces

Executing roles export Harness spans to the configured trace backend in background batches over OTLP/HTTP, with the resource attributes `service.name = a13n-service` and `service.version` set to the package version. Optional `telemetry.trace_environment` and `telemetry.trace_release` set `deployment.environment.name` and `langfuse.release` on the trace resource. Each accepts a nonblank string of at most 256 characters. `telemetry.trace_content` controls whether prompts, outputs and tool payloads leave the deployment.

The Service uses the [Harness Host exporter](../a13n-harness/19-observation-model.md#host-environment-convention): it splits batches to at most 16 MiB of uncompressed protobuf per request, tunable through `A13N_OTLP_TRACES_MAX_REQUEST_BYTES`, and uses gzip by default. The standard trace-specific and common OTLP compression and timeout variables apply. The SDK defaults to a 10-second timeout per exported chunk. Separately, the Service waits up to 10 seconds for SDK shutdown to drain the queue.

The attempt's Harness observation is named `a13n_service.attempt`. Its labels are `a13n-service` and either `revision` for a published Agent revision or `snapshot` for a frozen snapshot. Run and Agent IDs stay in correlation metadata; business labels use separate root attributes.

Every exported span of an attempt, its inline child runs included, carries the attempt's correlation as Harness observation metadata:

| Attribute                                     | Value                                         |
| --------------------------------------------- | --------------------------------------------- |
| `a13n.observation.metadata.organization_id`   | the run's organization                        |
| `a13n.observation.metadata.workspace_id`      | the run's workspace                           |
| `a13n.observation.metadata.session_id`        | the run's session                             |
| `a13n.observation.metadata.service_run_id`    | the Service run                               |
| `a13n.observation.metadata.run_attempt_id`    | the attempt                                   |
| `a13n.observation.metadata.agent_id`          | the owning Run's source Agent                 |
| `a13n.observation.metadata.agent_revision_id` | its accepted published revision, when present |
| `a13n.observation.session.id`                 | the thread                                    |

The thread is the observation session, by which a backend such as Langfuse groups a conversation; the Harness keeps its own `run_id` and `thread_id` metadata keys, hence `service_run_id`. One function owns these names, and trace queries select by the same attributes ([07](07-facts-and-delivery.md#trace-query)). The backend is both the export target and the query source ([08](08-providers.md#trace-backends)).

Agent correlation comes from the accepted execution source, including on retry or Worker recovery, so changing an Agent's default revision does not change a Run's recorded revision. Inline child spans retain their owning Service Run's Agent correlation; separately accepted child Runs carry their own source Agent. Snapshot Runs identify their source Agent and omit `agent_revision_id` because their frozen definition is not a published revision.

These fields are additive on newly exported spans. Previously retained traces may lack them and remain readable through the existing query paths. Agent identities remain trace attributes, outside metric labels. Arbitrary `attribute` selectors retain the reserved `a13n.` namespace restriction; these correlation fields do not grant query or execution authority.

The Service adds no spans of its own. HTTP, database and delivery failures are located by request logs and metrics, since the Service is one process over one database, and a Service root span around an attempt would take the trace name, session and tags the Harness root span owns. The `run_id` and `attempt_id` of the attempt's log records are the `service_run_id` and `run_attempt_id` of its trace.

### Run business labels

Each attempt projects eligible labels from the accepted `RunOptions.labels` snapshot as `run.label.<key>` attributes on its root Harness logical-run span. Inline child runs and model and tool spans do not inherit these attributes. Session and thread labels are separate from the projection.

The projection retains up to 32 eligible entries with their exact values; omitted entries do not count toward the limit. Label keys must be non-empty; the full attribute key must be UTF-8 encodable, contain at most 128 characters, and exclude colons and ASCII controls. Values may be empty and must contain at most 256 UTF-8 bytes with no ASCII controls. Invalid and oversized entries, and entries that trace redaction would change, are omitted without truncation.

Exact root-attribute selectors can query these attributes before provider pagination, including on traces exported with `telemetry.trace_content=none`. The `run.label.` namespace is separate from reserved correlation; business labels confer no authority and are not metric labels. Retained historical traces are not backfilled.

## Invariants

- Logs and metrics never carry credentials, bodies, URLs or query strings.
- A fact is logged and counted only after its transaction commits.
- Every metric label has a value set fixed in code; no metric names a tenant or an object.
- A scrape reads only the process's memory, never PostgreSQL or Redis.
- A request's records lead to the runs it accepted, and a run's records to its attempts' traces, through IDs the records carry.

## Connector event signals

`connector_events.accepted` counts durable receipts by initial `state`; `connector_events.duplicates` counts identical redeliveries; `connector_events.rejected` counts signature/payload or source-ID conflict failures by `reason`. `connector_events.deliveries` counts handoff outcomes by `state`, and `connector_events.delivery_seconds` measures receipt-to-Inbox latency. Provider, Trigger, Event and Thread IDs belong in structured logs, not metric labels. [Connector events](16-connector-events.md) owns the delivery semantics.
