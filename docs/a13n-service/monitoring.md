---
title: Monitor and troubleshoot
description: Export Prometheus metrics and OpenTelemetry traces from Service, correlate HTTP request IDs with worker runs, and query workspace usage and spend.
---

| Question                                 | Where to look                                                   |
| ---------------------------------------- | --------------------------------------------------------------- |
| Why did an HTTP request or run fail?     | [Troubleshoot a request or run](#troubleshoot-a-request-or-run) |
| Are workers or queues falling behind?    | [Prometheus metrics](#metrics)                                  |
| What happened inside an agent attempt?   | Attempt [traces](inspect-runs.md#traces)                        |
| How many tokens or dollars were spent?   | [Workspace usage](#usage)                                       |
| Is a sandbox short on CPU, RAM, or disk? | [Environment monitoring](environment-monitoring.md)             |

## Troubleshoot a request or run

1. Copy `X-Request-Id` (`error.request_id`) from the response and search `control` logs for `request_id` (`Request finished`, `Run accepted`).
2. Follow `run_id` across `control` and `worker` logs (`Run accepted` → `Attempt claimed` → `Attempt ended` → `Run sealed`) and inspect `GET /api/v1/runs/{run_id}`.
3. When tracing is configured ([trace settings](configuration.md#logs-metrics-and-traces)), inspect `GET /api/v1/runs/{run_id}/attempts/{attempt_id}/trace`.
4. For delayed webhooks or emails, search logs for `Outbox` (`outbox_id`, `kind`) and check [outbox capacity](operations.md#outbox-retention-and-capacity).

Configure JSON stdout logs (default) or rotating log files (`telemetry.log_file`, `log_file_max_mb`, `log_file_backups`) in `service.toml`.

In your trace backend, `a13n.observation.metadata.agent_id` identifies the Agent owning the Service Run, and `a13n.observation.metadata.agent_revision_id` identifies its accepted published revision. Inline child spans retain that Run's Agent correlation; separately accepted child Runs carry their own source Agent. Dynamic snapshot Runs retain the source Agent ID and omit the published revision field. Existing retained traces may lack these additive attributes; their current lookup paths remain available.

## Metrics

Enable a private Prometheus listener on a port separate from `server.port` and scrape **every `control` and `worker` replica** (see [`deploy/monitoring`](https://github.com/converge-ai-labs/agent-foundation/tree/main/deploy/monitoring) for Grafana dashboards and alerts):

```toml
[telemetry]
metrics_port = 9464
```

| Signal                     | Key Prometheus metrics                                                                                     |
| -------------------------- | ---------------------------------------------------------------------------------------------------------- |
| HTTP latency & errors      | `http_server_request_duration_seconds` (`a13n_request_kind="api"`)                                         |
| Run throughput             | `a13n_runs_accepted_total`, `a13n_runs_sealed_total`                                                       |
| Worker saturation          | `a13n_worker_slots` (`free`/`busy`), `a13n_attempt_queue_wait_seconds`, `a13n_attempt_duration_seconds`    |
| Queue backlog              | `a13n_backlog_size`, `a13n_backlog_oldest_age_seconds` (freshness in `a13n_backlog_updated_seconds`)       |
| Outbox & background sweeps | `a13n_outbox_deliveries_total`, `a13n_outbox_backlog_alert`, `a13n_outbox_dead`, `a13n_sweep_passes_total` |

Installed App plugins can also emit custom OpenTelemetry metrics on the same listener ([report custom metrics](app-plugins.md#report-custom-metrics)).

### Realtime capacity and health

Set `worker.realtime_slots` for each Worker replica (default 8). This pool is independent of batch slots. Keep enough free slots for expected call starts during rolling updates. The same `[worker]` configuration supplies admission limits for each workspace:

| Limit                     | Default | Counts                                                                    |
| ------------------------- | ------: | ------------------------------------------------------------------------- |
| `realtime_call_limit`     |      32 | Accepted and running realtime calls across WebSocket and WebRTC           |
| `realtime_pcm_limit`      |       8 | Accepted and running WebSocket calls, which can relay PCM through Service |
| `realtime_accepted_limit` |      16 | Accepted realtime runs waiting for a Worker                               |
| `realtime_ticket_limit`   |     128 | Outstanding, unexpired connection tickets                                 |

Budget Redis for a separate realtime client pool of up to 128 connections per Service process, including two shared Pub/Sub subscriptions once realtime starts. At capacity, operations wait up to `redis.timeout` for a connection. Add the ordinary Redis clients and all replicas to your connection budget. Each call uses up to two Redis control Streams with 512 entries each. Estimate memory using peak calls, typical and peak control-frame sizes, and calls closed within the last 40 seconds while their Streams expire. PCM crosses Pub/Sub and uses bounded process-local buffers; WebRTC audio goes directly to the provider. Load test both the Redis connection count and memory at your expected concurrency.

| Prometheus metric                           | Use                                                                                                                  |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `a13n_worker_realtime_slots`                | Free and busy realtime slots (`state`); sum across Workers                                                           |
| `a13n_realtime_connections_active`          | Open signaling WebSockets by `transport`, including WebRTC signaling                                                 |
| `a13n_realtime_handshakes_duration_seconds` | Accept-to-`ready` latency and handshake outcomes (`transport`, `result`); use `_count` for failure and timeout rates |
| `a13n_realtime_calls_ended_total`           | Signaling connection endings by `transport` and `reason`                                                             |
| `a13n_realtime_pcm_discontinuities_total`   | Detected PCM gaps by `direction` (`ingress` or `egress`)                                                             |
| `a13n_realtime_control_overflows_total`     | Ordered control gaps and queue overflows by `side` (`control` or `worker`)                                           |
| `a13n_realtime_orphan_hangups_total`        | WebRTC orphan cleanup attempts by `result`                                                                           |

Start with the Operations dashboard and the optional realtime alerts in the capacity and execution presets. When handshake failures rise, compare free slots, handshake timeouts, and control overflows before increasing capacity. Track `abandoned` separately: it includes clients that close the socket when their own startup deadline expires. Sustained orphan hangup failures point to provider connectivity or credentials used for cleanup.

## Usage

Inspect token totals, cache rates, and USD spend in Console under **Insights → Usage** (with per-member filtering for workspace admins), or query the API over a half-open `[start, end)` RFC 3339 window (up to 366 days):

```sh
curl --get "${A13N_SERVICE_URL%/}/api/v1/usage/overview" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  --data-urlencode "start=$START" \
  --data-urlencode "end=$END" \
  --data-urlencode "timezone=UTC"
```

Paginated breakdowns are available at `/api/v1/usage/agents`, `/api/v1/usage/models`, and `/api/v1/usage/members` (requires `admin`), plus per-run/thread/session summaries at `GET /api/v1/usage` ([inspect runs](inspect-runs.md#usage)).

### Set a recurring budget

In **Insights → Usage → Budgets**, a Workspace administrator can select **New budget**, choose a Workspace, Agent, or Service Account, and set a USD or token limit. Choose a daily or monthly schedule, time zone, and reset hour. A monthly reset can fall on the first through the twenty-eighth day of the month.

Choose **Notify only** to keep accepting work at the limit, or **Block and notify** to stop new execution when the recorded total reaches it. The early-warning threshold is optional. Use [budget Webhooks](webhooks.md#budget-alerts) to send notifications to an external endpoint. A USD budget counts known model costs; requests without a price remain eligible and appear separately in the budget view.

The budget shows the exact next automatic reset in your local time. To unblock immediately, raise the limit or select **Reset current period**. A manual reset starts the counter at zero and preserves the usage history and next reset time. Work admitted concurrently can take the counter over its limit; use the displayed progress to see the actual usage.

The HTTP API exposes budgets at `/api/v1/budgets`. Read a budget's `ETag` before sending a change, delete, or reset with `If-Match`. Workspace admins can read Service Account budgets and manage all budget types.

<span id="bind-and-verify-an-environment"></span> <span id="system-information-and-resource-monitoring"></span>
