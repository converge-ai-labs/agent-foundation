# Service contract exports

`make service-contract-generate` exports the current Service without opening process resources:

- `openapi.json`: the HTTP API, including binary responses and idempotent replay results.
- `session-stream.schema.json`: the data schema for each session stream SSE frame (`thread`, `items`, `delta`, `interactions`, `app_ready`, `gap`, `schedule`, `occurrence`).
- `thread-stream.schema.json`: the data schema for each thread stream SSE frame (`delta`, `boundary`, `changed`, `reset`, `gap`).
- `realtime-stream.schema.json`: Realtime WebSocket JSON frames by direction and `type`, the versioned subprotocol, and PCM binary framing. [Realtime conversations](../../spec/a13n-service/09-runtime.md#realtime-conversations) owns the connection lifecycle.
- `sdk-overlay.json`: the Service-owned naming and grouping of native SDK operations and the operations intentionally excluded for protocol ingress. `schema_merges` is an explicit input/output pairing policy, not an instruction to discard direction-specific validation.

Console HTTP types are regenerated from OpenAPI. The same command exports the private Composer request schemas to `frontend/apps/a13n-console/src/service-client/composer-tools.json`; Console validates native configuration cards against those generated schemas, keeping secret fields excluded. The [HTTP API contract](../../spec/a13n-service/10-api.md) owns the exports; [Runs](../../spec/a13n-service/05-runs.md) and [Facts and delivery](../../spec/a13n-service/07-facts-and-delivery.md) own submission and stream semantics.

The documentation site also consumes OpenAPI. When adding or changing an API `summary` or `description`, update its Simplified Chinese translation in [`frontend/apps/a13n-docs/lib/locales/openapi.zh-CN.json`](../../frontend/apps/a13n-docs/lib/locales/openapi.zh-CN.json), including summaries generated from route function names. Run `make docs-build` to check translation coverage and the generated reference. Translate human-facing prose only; keep identifiers, examples and machine-readable exports unchanged. See [Documentation Changes](../../CONTRIBUTING.md#documentation-changes).

`make service-contract-check` checks generated drift and validates the authored overlay against the OSS OpenAPI without writes. Each `operationId` is represented once in `operations` or `excluded`. Updating an operation includes updating its SDK mapping or exclusion. The gate checks resource bindings, SDK method names, and the workspace, pagination, and retry facts used to construct requests. A merge names matching `-Input` and `-Output` components of one public type; no merge is inferred from their names. Independent SDK and remote CLI repositories consume these exports separately; this repository does not build or release their clients. Each SDK pins committed inputs to a complete Service SHA rather than importing a mutable working tree.

The `notify-service-contract.yml` workflow notifies the four SDK repositories when any of these exports, `spec/api-conventions.md`, or the owning Service chapters above changes on `main`. It sends the immutable source SHA; each SDK owns synchronization, generation, validation and release. No SDK checkout is required by this repository's gates.
