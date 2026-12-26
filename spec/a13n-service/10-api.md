# The HTTP API

[Schedule management](13-schedules.md#management-api) adds HTTP configuration, preview, status and paginated trigger history. Schedule routes are available over HTTP and the explicitly admitted MCP management surface.

[Browsers](14-browsers.md#api-and-runtime) adds Browser lifecycle, ordered Thread binding and Browser-wide human-control APIs. Binding, metadata and lifecycle management have external MCP admission; takeover, renewal, handback and viewer access remain direct HTTP operations. Renewal requires explicit generation and episode as control-cycle identity preconditions, not `If-Match`; its row-locked monotonic extension does not overwrite a representation. Each accepted renewal is a new keepalive, not keyed replay. Takeover and handback retain their Browser `If-Match` requirements.

## Design position

The Service exposes one HTTP namespace, `/api/v1`. The exported OpenAPI document is the exact contract for paths, parameters and request and response shapes. This chapter owns what applies across routes: authentication at the HTTP boundary, path resolution, collections, preconditions, request-key replay, errors and statuses. It also indexes every route with the chapter that owns its behavior; it does not repeat that behavior.

Resource routes are served by the `all` and `control` roles; the `worker` role serves only `/healthz` and `/readyz` ([09](09-runtime.md#roles)). The Service follows the [platform API conventions](../api-conventions.md) except where this chapter states otherwise.

## MCP management surface

`/api/v1/mcp/` serves Streamable HTTP MCP on API-serving roles. It is an alternate transport for workspace resource management and read-only execution queries, not an execution engine or an arbitrary HTTP proxy. The original HTTP operations retain ownership of authentication, authorization, validation, audit, preconditions, pagination and trace redaction.

The assembled application's OpenAPI admits operations individually through `x-a13n-mcp: true`. Admission covers JSON workspace resource operations, including resources that reference existing upload IDs, environment management, read-only Session, Thread, inbox, Run, Attempt, display-content and trace lookup, the scoped usage summary and Run breakdown (`GET /usage` and `GET /usage/runs`), per-record model request metrics (`GET /usage/records/{record_id}/metrics`), and workspace file inventory and storage totals (`GET /assets` and `GET /storage`). Schedule configuration, enable/pause/archive, time preview, trigger history and manual dispatch are admitted under the [Schedule delegation contract](13-schedules.md#management-api). Direct Agent execution/submission/resume/cancellation/waiting, live output/SSE, file transfers and binary content, organization/member/permission administration, and browser login/OAuth authorization flows and MCP App bridge operations remain outside this surface. Findings, recurrence, analysis, automation configuration/status and Run summary reads are admitted JSON queries. Finding submission is also admitted. Internal invocation records its authenticated Run as the finding's source. Finding review, analysis start/preset preparation and automation mutations remain direct HTTP operations. Distribution routes follow the same explicit admission and JSON constraints. Unmarked operations stay absent; invalid admitted operations and tool-name collisions fail assembly. Each operation ID is its route name, such as `list_agent_revisions`, and duplicate route names fail assembly. Tool names are deterministic for their operation IDs, independent of route traversal order. Arguments cannot redirect dispatch to a different operation.

Discovery and invocation require an external workspace Bearer credential supplied by the selected Distribution authenticator. Run credentials are refused on this external endpoint. Internal Agents use the separate [platform-tool surface](#internal-platform-tools). Browser cookies are not used. An explicit `X-Workspace-ID` must agree with confinement. Credentials and workspace selection are connection context, not tool arguments. Each generated call forwards the caller's credential to the original HTTP application, which authorizes again; neither identities nor cookies are shared across invocations. The transport supplies no additional approval authority.

An admitted OSS route declares `x-a13n-mcp-effect: read | write`. The effect drives tool annotations, including read-only validation and preview POSTs and externally effective connection tests. For compatibility, a Distribution route admitted without an explicit effect uses `read` for GET and `write` otherwise. Internal tool admission and grouping come from their own catalog. `search_documents` remains available externally and is excluded from internal selection.

Path, query and declared operation-header parameters retain their schemas. Path and query arguments keep their HTTP names; header arguments use the lowercase snake_case form of the header name, such as `if_match`, `idempotency_key` and `last_event_id`, and the HTTP spelling is not accepted. A header parameter whose schema declares `x-a13n-mcp-entity-tag` takes the declared argument name instead: the shared `If-Match` parameter declares `expected_version`, which takes the entity tag with or without its quotes and is sent quoted. Names that collide after this conversion fail assembly. An unknown argument is rejected with the unexpected and accepted argument names, never their values. The original JSON body is nested under `request_body`, preserving unions, requiredness, explicit nulls, omitted fields and empty objects. A body that admits only `{}` is optional, and omission sends `{}`. API tool results expose `{status, headers, body}` in ordinary and structured tool content. `headers` contains ETag, request ID and retry-after metadata when present, under lowercase names, never response cookies. `body` is the unchanged JSON response, or null for an empty response. Non-success HTTP responses are tool errors with the original Service error body and request ID. Protocol argument failures are MCP errors, not fabricated HTTP responses. Output schemas describe this envelope rather than advertising the bare API body.

The `expected_version` argument (the `If-Match` precondition) remains caller-supplied; stale and missing preconditions are not repaired. Included operations retain their existing replay behavior. MCP performs no automatic write retry, invents no request key, and adds no durable request-key store. A lost transport response does not establish whether a mutation committed; callers inspect the underlying resource before retrying.

`search_documents(query, limit, language)` is read-only local lexical search over canonical Service Markdown bundled with the installed release. Its wheel and sdist carry the index; rebuilding a wheel from an sdist and installed search need neither a checkout, website, model nor external search service. Search accepts 1–256 characters, 1–10 results (default 5), and explicit `en` (default) or `zh-CN` selection. It ranks titles above headings above body matches with stable ties, returns bounded text (at most 3000 characters per result), source paths and lines, heading paths and installed package version, and identifies truncation and no matches. External links and website-generated API-reference operation pages are not implied to be bundled or version-matched. Guidance for excluded HTTP workflows supplies neither execution capability nor permission.

[09](09-runtime.md#startup-readiness-and-shutdown) owns MCP process lifetime and ingress.

## Internal platform tools

`/api/v1/platform-tools/` serves only [Run platform credentials](03-tenancy.md#run-platform-credentials). External workspace credentials and browser sessions cannot use it. Internal discovery and invocation use the same explicit platform catalog and group admission. The Host additionally selects the exact tools and retains their Harness review policies. The MCP source identity is `service-platform`; the external HTTP projection is never an internal fallback.

Feature-owned typed definitions own names, arguments, descriptions and effects. OpenAPI admission and new HTTP fields cannot expand this contract. Definitions invoke existing application use cases, retaining their authorization, audit, validation, transactions, idempotency and execution owners. A fixed Distribution contributes definitions explicitly and ships a matching generated catalog; missing, extra or mismatched contributions prevent readiness. HTTP and external management MCP remain independent supported interfaces.

The default-disabled `execution_control` group exposes `create_thread`, `send_thread_message` and `interrupt_run`; [Independent conversation tools](05-runs.md#independent-conversation-tools) owns their bounded inputs, receipts and authority. External management MCP and raw HTTP admission do not expand with this group.

The internal `environments` group discovers usable instances and appends named mounts to the executing Run; [Agent-initiated connections](06-environments.md#agent-initiated-connections) owns authorization, optional Thread persistence and next-model-request application. Its `expected_version` is required exactly when `persist_to_thread` is true; other versioned tools retain their unconditional requirement.

Inputs express business changes directly. Conditional mutations require `expected_version`, the observed `id:version` (or Model `key:version`), optionally quoted. A historical Agent `base_revision_id` is distinct from the head version and requires an explicit `make_default` choice; omission is `invalid_argument`, so a historical base cannot silently replace the active default. Omission preserves existing fields; nullable fields explicitly document clearing. Collection replacement is explicit. Agent changes preserve unmentioned configuration, validate linked changes atomically and publish through the same revision owner. Model and Template edits preserve unmentioned settings; changing a Template provider requires a valid replacement recipe. Skills retain package source validation and exact immutable pins. Schedule tools construct invocation from task inputs and maintain omitted invocation choices; [Schedules](13-schedules.md#management-api) owns snapshots and dispatch semantics.

Before requesting review for a platform write, the Worker validates the original arguments against the Distribution's typed inputs, including Web route rules for submitted Agent toolsets. Invalid inputs fail locally without a review request or an MCP call. Review and dispatch retain the original arguments, including omitted fields and the observed version. Control repeats input validation and owns authorization, resource lookups, version checks and execution.

Input validation failures return `invalid_argument` with up to eight entries in `error.fields`. Each entry gives a field `path`, error `type` and a safe `message`. Corrections exclude submitted values, internal union branch labels and private handler exceptions.

Connections expose nonsecret configuration and readiness. Confidential setup uses the existing trusted configuration/authorization flow; a Host without that interaction reports `setup_required`. No credential, client secret or confidential setup enters a model argument or continuation. Provider connectivity tests retain their externally effective write classification.

Results contain business identities, state, resource versions, pagination and request identity without an HTTP status/header/body envelope. Accepted dispatch remains distinct from execution completion. Errors retain their Service code and safe details. Missing or stale versions fail; approval binds the actual target, delta and original version. Neither approval nor retries may refresh that version. Unknown write outcomes require reconciliation. The explicit conversation submission tools support exact replay with the original idempotency key and unchanged arguments; other writes are never automatically replayed.

Large execution reads return bounded summaries and authenticated content references. References bind the Run, workspace and source representation, convey no authority, and repeat the source's current workspace authorization on every read or search. Analysis selections do not restrict these reads; successful trace reads are recorded independently of the initial selection. Item-list discovery references defer payload loading and version selection until the first content read or search. That response returns a version-bound reference and continuation; subsequent reads through either reject changed content. Reusing the original item discovery reference starts a new snapshot. Other source references bind their version at the parent read. Continuations remain snapshot-consistent and preserve original redaction and truncation evidence.

The selected model's actual adapter prepares tool schemas before use. Known incompatibility fails explicitly with the tool name and schema context; tools, constraints and models are never silently changed. Contract tests separately cover JSON Schema validity and real provider-adapter serialization.

The internal platform-tool replacement has a [coordinated runtime cutover](09-runtime.md#startup-readiness-and-shutdown). Reauthor affected complete Agent configurations through the supported management interface. Earlier normalization stored disabled entries too, so an Agent may need reauthoring even if it never enabled platform tools. Removed tool selections remain recorded for historical inspection; they are not translated to replacement names or interpreted as current configuration. Old approvals, waiting Runs and frozen configurations from before this cutover cannot be executed or recovered.

## Conventions

### Authentication

Every route requires a credential except the health routes, the OpenAPI document (`/api/v1/openapi.json`), the API docs (`/api/v1/docs` and `/api/v1/docs/oauth2-redirect`) and the public account flows: authentication configuration, login, bootstrap while the Service is uninitialized ([03](03-tenancy.md#bootstrap)), password-reset request and confirmation, email-change confirmation, invitation acceptance, invite link registration and the connection OAuth callback. [03](03-tenancy.md#authentication) owns the credentials:

- **Login session.** `POST /auth/login` sets the `__Host-a13n_session` cookie, or `a13n_session` when `server.public_url` is plain HTTP ([03](03-tenancy.md#authentication)). A cookie request with a method other than GET, HEAD or OPTIONS follows the [Origin and CSRF checks](03-tenancy.md#authentication). Login and the other public account `POST`s check `Origin` the same way.
- **API key.** `Authorization: Bearer a13n_…`. A key is confined to exactly one workspace and holds only its principal's current verbs there, and at most `read` on its organization; account operations and issuing API keys, invitations, invite links or browser authorizations require a login session (403 `forbidden`, [03](03-tenancy.md#authorization)). When an `Authorization` header is present the cookie is ignored.
- **Run platform credential.** The Host privately supplies a short-lived bearer credential to its platform MCP client. Its selected operations, workspace, current authority and accepted authority ceiling apply to the internal business endpoint; direct HTTP and external management MCP refuse it; [03](03-tenancy.md#run-platform-credentials) owns issuance and invalidation. Models cannot supply or retrieve this credential.

A missing or dead credential is 401 `unauthenticated`. Every authenticated response, a route's own response and an error after authentication included, carries `Cache-Control: no-store` (stored content keeps its own `private, no-store`, [representations](#representations)) and any renewed login cookie.

On API-serving roles, Service-authenticated paths validate an explicitly supplied `Authorization` header before HTTP route admission, including public paths. Those public paths remain accessible without a credential; supplying an invalid credential yields 401. A Run credential also requires explicit operation admission even on those public paths.

[Connector signature callbacks](16-connector-events.md#durable-receipt) and third-party App webhooks instead authenticate their sender through their own protocol. They ignore Service credentials, including Run credentials; those credentials cannot replace a valid sender signature.

With the local authenticator, OpenAPI declares `apiKey` (bearer), `loginSession` (cookie) and `csrf` (`X-CSRF-Token`). Operations that accept both credentials declare them as alternatives, including the two Realtime HTTP operations. Login-session-only operations declare only the cookie alternative. Each cookie alternative includes CSRF on methods other than GET, HEAD and OPTIONS. Connection authorization accepts an API key for the client-credentials branch and requires a login session for browser OAuth. A user may revoke their own key with a confined API key; issuing keys requires a login session.

Native device pairing claim and recognition declare the separate `deviceCredential` scheme: `X-A13n-Device-Credential: Bearer <token>` over HTTPS, with a configured loopback exception. Their credential remains independent of the distribution's authenticator. Public operations that require no credential declare no scheme.

### Paths and scope

- Only administration names its scope in the path: an organization path takes the organization ID, a workspace path the workspace ID. Account and public routes and the deployment-wide reads marked in the [route index](#route-index) act in no workspace. Every other route acts in one workspace, the API key's own or, for a login session, the one `X-Workspace-ID` names by ID; a login session without it is 400 `invalid_argument`, and an API key naming another workspace is 403 `forbidden` ([03](03-tenancy.md#authorization)). The OpenAPI document declares `X-Workspace-ID` on every route that acts in a workspace, as optional because an API key need not send it.
- A model path segment is its key ([04](04-resources.md#keys)); every other segment is an ID.
- Path resolution conceals other tenants, and every route authorizes its scope before it resolves a supplied ID, on replay and content routes too ([03](03-tenancy.md#authorization)).
- A command that is not create, read, update or delete is `POST …/{id}/{verb}` with an imperative verb (`archive`, `interrupt`, `resume`, `set-default`, `test`, `redeliver`). A check that stores nothing is `POST …/{collection}/validate`.

### Representations

Request and response bodies are JSON objects without an envelope, except these routes:

| Route                                                           | Body                                                                                                    |
| --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| `POST …/uploads`                                                | `multipart/form-data` request with one `file`                                                           |
| `PUT` avatar and icon routes                                    | raw `image/png`, `image/jpeg` or `image/webp` request ([03](03-tenancy.md#images))                      |
| `GET` avatar and icon routes and `GET …/assets/{asset}/content` | the stored bytes with their recorded type                                                               |
| `GET …/skills/{skill}/revisions/{revision}/content`             | the package as `application/zip`                                                                        |
| `GET …/skills/{skill}/revisions/{revision}/files/{path}`        | one file of the package as `application/octet-stream`                                                   |
| `GET …/sessions/{session}/stream`                               | `text/event-stream` ([07](07-facts-and-delivery.md#the-session-stream))                                 |
| `GET …/threads/{thread}/stream`                                 | `text/event-stream` ([07](07-facts-and-delivery.md#the-thread-stream))                                  |
| `GET /connections/callback`                                     | a 303 redirect to the authorization's return URL, or a JSON outcome ([04](04-resources.md#connections)) |

Failures on these routes still use the JSON [error envelope](#errors). Stored tenant bytes are served with `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox` and `Cache-Control: private, no-store`; asset and skill content adds `Content-Disposition: attachment` with the stored name, and images are served inline. Timestamps are RFC 3339 in UTC. IDs are kind-prefixed ([02](02-layout.md#object-ids)); clients never parse them.

### Collections

A collection answers `{"items": [...], "next_cursor": "…" | null}`; `null` means there is no next page. `limit` is 1 to 100 and defaults to 50. `cursor` is opaque and at most 2048 characters. A cursor is bound to its collection, to the scope that produced it and to every filter of the query that issued it, so it continues only that query; a malformed cursor, or one presented with another collection, scope or filter set, is 400 `invalid_cursor`. Each list's order and filters are in its owning chapter.

Bounded catalogs return `{"items": [...]}` with no `limit`, `cursor` or `next_cursor`: provider types, connection tools, connector app actions and event types, Thread environment and memory mounts, browser bindings, toolsets, built-in Skills and Run attempts. The model catalog also reports its `status`. Trace pages keep the backend's native order, can hold fewer items than the limit, and keep the first page's resolved time window on every later page; their cursor is also bound to the window parameters as given ([07](07-facts-and-delivery.md#trace-query)).

### Bounded read representations

Run details, Agent revisions, Run configuration, inbox, display items/content, model catalog and trace reads accept `view=detailed|compact`. Omission keeps the original detailed response and behavior. HTTP owns these representations; MCP forwards the same body and defaults. New read routes require explicit MCP/platform admission and reuse the original business authorization. ETags and write preconditions do not change.

Run collections use the single metadata representation defined in [Runs](05-runs.md#reads), without a `view` parameter. Workspace, Thread and lineage discovery pages use the same whole-record response budget below, and input previews retain at most 200 Unicode code points. Thread pages additionally report their total, chronological position and both directional cursors. The page membership and counts share one database snapshot. `limit` is a maximum record count; the character budget can return fewer records, and callers continue with the returned cursor rather than assuming a full page.

Compact collections default to ten records and stop at whole-record boundaries when the serialized body approaches 10,000 characters, reserving space toward a 12,000-character model-visible response target. This is a character budget, not a token count. Continuation resumes before every unreturned matching record. Individual summaries shorten only their text previews to fit; identity and state remain exact. Existing unfiltered detailed calls can still exceed that budget. Scoped detailed calls may refuse an oversized record with `payload_too_large`, directing callers to its section/fragment read.

A preview is `{text, truncated}`: text retains a source prefix, at most 300 Unicode code points (errors 500, catalog descriptions 200, content previews 2000), potentially fewer to fit the budget. Structured previews are JSON text, never partial objects. `omitted_sections` identifies deliberately excluded values. `source_truncated` and `source_truncated_fields` describe truncation already applied to retained content, independently of the current preview. Summaries use fixed code rules, never a model call; no page-local count is presented as a query-wide statistic.

Explicit `section` or content reads return `representation=fragment`, `source`, content `version`, `media_type`, `offset`, `text`, `total_chars`, `next_offset` and `has_more`. Offsets and limits count Unicode code points. JSON values use deterministic serialization and fragments are not independent JSON documents. `offset=0` starts a read; later offsets require the returned version, and any changed content returns `409 conflict` with reason `content_changed`. Literal `query` search returns the next match and context, its `match_offset`, and a next offset for the next match. A search result is evidence of a match, not an exhaustive extraction. Reassemble complete configuration/definitions before treating them as writable configuration or complete schemas.

Catalog indexes sort stable names and bind cursors to scope, query and a digest of the catalog snapshot. A catalog refresh invalidates an old cursor explicitly. Other collections retain their existing order and cursor semantics; filtered display windows use explicit ordinal continuations. Empty filtered windows can have a continuation. These reads never bypass ownership checks for referenced content.

### Partial updates

A PATCH field omitted from the request preserves its value. An explicit `null` clears a field only if its request schema allows null; otherwise the request fails with 400 `invalid_argument`. A cleared description is represented as empty text for resources whose description is a non-null string.

### Preconditions

A mutable resource's `version` advances on changes to its version owner; a no-op or an update to explicitly unversioned bookkeeping keeps it ([04](04-resources.md#rules-every-kind-follows)). The write tag is the quoted `"{id}:{version}"`, `"{key}:{version}"` for a model. A client may form `If-Match` from any view of that owner, including a list row, or copy it from `ETag` on an individual response. OpenAPI declares `ETag` on each success status that returns it, including documented replays and bodyless mount removal.

The tag is a strong representation validator when it covers the complete representation. For [Memory, Memory Space and standalone organization policy views](11-memory.md#configuration-tags), v1 retains the configuration write tag in `ETag` alongside independently changing fields. Those responses send `Cache-Control: no-store`; reads return the current view without validating it against `If-None-Match`.

Rows without a version are immutable or have their own precondition: revisions, audit events, grants, members, login sessions, webhook deliveries and spans. Inbox entries and thread mounts are edited under the thread's ETag, which the mount routes also return in `ETag`.

Every conditional route declares the `If-Match` header (at most 512 characters). The operation extension `x-a13n-if-match` names the version owner in `owner` and reports whether the condition applies unconditionally in `required`. For example, the owner for Inbox changes is `thread` and the owner for file restore is `memory_file`, with `required: false` because the file may not exist. The HTTP header parameter itself stays optional in OpenAPI so omission reaches the version check: a missing header is 428 `precondition_required` (details `{header: "If-Match"}`) and a stale one is 412 `precondition_failed` (details `{current_etag}`). These state changes take no `If-Match`:

- creations other than a revision (under its head's ETag, [04](04-resources.md#revisioned-heads)) and a thread mount (under the thread's ETag), and the idempotent submissions below;
- the public account flows, which a password, a one-use token or an uninitialized Service authorizes;
- a grant's role change and removal, where the grant ID is the precondition because a role change replaces the grant ([03](03-tenancy.md#grants));
- ending a login session, changing one's password and disabling one's own account, which name one session or check the current password;
- Run cancellation, whose outcome follows from the run's state ([05](05-runs.md#waiting-cancel-and-fork));
- webhook redelivery, which requires a dead delivery ([07](07-facts-and-delivery.md#lifecycle-webhooks));
- provider and connection tests, validation checks and preparing a managed Agent preset.

### Idempotency

These commands require `Idempotency-Key`: 1 to 512 visible ASCII characters (`^[!-~]+$`); a missing or malformed key is 400 `invalid_argument`. The evidence lives on what the command created:

| Command                                                                                                | Evidence and key namespace                                                                                                  | Replay compares                      | Reuse for another request                |
| ------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------ | ---------------------------------------- |
| `POST …/threads`, `POST …/threads/{thread}/inbox`, `POST …/runs/{run}/fork`, `POST …/finding-analyses` | The entry (and accepted scope for an analysis); unique `(workspace_id, principal_id, request_key)` shared by these commands | Request kind, target and body digest | 409 `conflict`, `idempotency_key_reused` |
| `POST …/runs/{run}/resume`                                                                             | The successor run; unique `(workspace_id, resumed_by_id, request_key)`                                                      | Digest of the run ID and request     | 409 `conflict`, `idempotency_key_reused` |
| `POST …/uploads`                                                                                       | The upload; unique `(workspace_id, created_by_id, request_key)`                                                             | The bytes, filename and content type | 409 `conflict`, `idempotency_key_reused` |

Authentication and current scope permission precede the lookup, and the lookup precedes validation of mutable state. A first call answers 201; a replay answers 200 with the created objects in their current state, not a byte-for-byte copy of the first response. Concurrent callers are arbitrated by the unique index: the loser rolls back everything it tentatively created and replays the winner. Pending edits never change the stored digest, and keys and withdrawn entries stay with history, so a key is never reusable. Submissions return `Submitted {thread, entry, run | null}`; resume returns the successor run.

Two internal commands replay the same way without a header: a child spawn is unique by its delegating tool call, and a child result by its sealed child run ([05](05-runs.md#child-runs)). Asset creation replays by its upload without a header ([04](04-resources.md#uploads-and-assets)). Finding submissions replay by workspace, producer and source key. Tool execution cancellation targets one durable stop intent; a repeated external tool response settles only once under the same response key. Other creations promise no replay; they rely on resource uniqueness (`already_exists`) and readback.

SDK retry metadata distinguishes ordinary bounded reads from operations that need protocol-specific recovery. The connection OAuth callback consumes one-use state and has no automatic retry. Session and Thread SSE streams reconnect under their stream cursor contracts, not under generic read retry.

### Errors

Every failure, including a request no route answers, answers in one envelope; `/readyz` reports unreadiness in its own 503 body ([09](09-runtime.md#startup-readiness-and-shutdown)):

```json
{
  "error": {
    "code": "not_found",
    "message": "agent agent_… not found",
    "details": { "kind": "agent", "id": "agent_…" },
    "request_id": "req_…"
  }
}
```

[02](02-layout.md#error-codes) lists the codes, their statuses and details. Clients branch on `code` and `details`, never on `message`.

- A field-level 400 `invalid_argument` carries `details.fields`, a list of `{field, reason}` issues. Reference errors retain structured details such as `kind` and `id`; the field reason uses a structured reason or the underlying error code. Request validation reports at most 20 issues without echoing input values. An unparseable body, such as malformed multipart input, uses the field `body` and reason `unparsable`.
- A path no route answers, or a method a path does not accept, is 404 `not_found` with details `{"kind": "route", "id": "<METHOD> <path>"}`; 405 is never sent. Status 422 includes `disabled` when the target, its principal, or its workspace is disabled or archived where it is used, and [`invalid_skill_policy`](04-resources.md#skill-catalog-policy) for invalid skill policy or a selection over the deployment limit. Changing an archived agent or skill is 409 `conflict` `archived`, and new input naming a retired asset is `invalid_argument`.
- The OpenAPI document declares the envelope once, as the `ErrorEnvelope` schema and a shared `Error` response carrying `X-Request-Id`, and every `/api/v1` operation lists that response as its default, and for 400 when it takes parameters or a body.
- `rate_limited` details carry `retry_after_seconds`, which the `Retry-After` header repeats; 408 `request_timeout` and 413 `payload_too_large` close the connection; error responses carry `Referrer-Policy: no-referrer` and `Cache-Control: no-store`.
- `request_id` repeats the response's `X-Request-Id` ([09](09-runtime.md#http-ingress-and-escaping-failures)).

### Statuses

201 answers a creation, 200 a replay or any other success with a body, and 204 a success without one. A revision publication equal to the current default answers 200 ([04](04-resources.md#revisioned-heads)). Preparing a managed Agent preset answers 200 whether it creates or updates the agent. 202 answers environment stop and delete, which only begin an operation ([06](06-environments.md#stop-start-and-delete)).

## Route index

Paths are relative to `/api/v1` unless they start at the root. `{org}` is an organization ID and `{ws}` a workspace ID. Account, public and deployment-wide (marked) routes act in no workspace; any other path with neither acts in the request's workspace ([paths and scope](#paths-and-scope)). `{model}` is a model key.

### Findings

| Method | Route                                | Result / authority                                                                                                     |
| ------ | ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------- |
| POST   | `/finding-agent`                     | Prepare the managed Finding Agent; `write`                                                                             |
| POST   | `/finding-analyses`                  | Start a scoped investigation; `run` + `write`, `Idempotency-Key`; 201 new, 200 replay                                  |
| GET    | `/finding-analyses`                  | Newest-first history and current Run status; `read`                                                                    |
| GET    | `/finding-analyses/{analysis_id}`    | Accepted scope, focus, current Run status and evidence counts; `read`                                                  |
| POST   | `/findings`                          | Submit a finding with stable body `source_key`; `write`; 201 including retry readback                                  |
| GET    | `/findings`                          | Newest-first collection, filtering by Agent, category, severity, assessment and closed state; `read`                   |
| GET    | `/findings/{finding_id}`             | Read a finding and its ETag; `read`                                                                                    |
| GET    | `/findings/{finding_id}/recurrences` | Newest-first recurrence evidence; `read`                                                                               |
| PATCH  | `/findings/{finding_id}`             | Review, close or reopen; `write`, `If-Match`                                                                           |
| GET    | `/finding-automation`                | Read policy and configuration ETag; `read`                                                                             |
| PUT    | `/finding-automation`                | Replace workspace policy; `run` + `write`, `If-Match`                                                                  |
| GET    | `/finding-automation/status`         | Check due time, watermark, latest analysis and dispatch outcome; `read`                                                |
| POST   | `/finding-automation/run`            | Apply saved policy immediately; `run` + `write`, `Idempotency-Key`; replay preserves the outcome and analysis identity |
| GET    | `/runs/summary`                      | Bounded PostgreSQL overview of started, ended non-Finding Runs by seal time; `read`                                    |

[Findings and analysis](07-facts-and-delivery.md#findings-and-analysis) owns admission, evidence, closure and automation semantics. Lists use bounded keyset pages. The Run now receipt reports `admitted`, `no_new_runs`, `trace_unavailable` or `admission_failed`; disabled automation or an active analysis returns 409 `conflict`. A scheduled check with an unauthorized policy editor reports `authority_invalid` in automation status. `GET /runs` accepts `agent_revision_id`, inclusive `sealed_after` and exclusive `sealed_before`. Supplying a seal-time filter switches the paging order from creation time to seal time.

### Health

| Path       | Methods | Owner                                              |
| ---------- | ------- | -------------------------------------------------- |
| `/healthz` | GET     | [09](09-runtime.md#startup-readiness-and-shutdown) |
| `/readyz`  | GET     | [09](09-runtime.md#startup-readiness-and-shutdown) |

`/api/v1/openapi.json`, `/api/v1/docs` and `/api/v1/docs/oauth2-redirect` are served by API roles and are not part of the exported document.

### Authentication and account

| Path                                          | Methods     | Owner                                                      |
| --------------------------------------------- | ----------- | ---------------------------------------------------------- |
| `/auth/configuration`                         | GET         | [03](03-tenancy.md#identity-mail) (public)                 |
| `/auth/oidc/{provider_id}/start`              | GET         | [03](03-tenancy.md#openid-connect-sign-in)                 |
| `/auth/oidc/{provider_id}/callback`           | GET         | [03](03-tenancy.md#openid-connect-sign-in)                 |
| `/auth/oidc/{provider_id}/backchannel-logout` | POST        | [03](03-tenancy.md#openid-connect-logout) (public)         |
| `/auth/login`                                 | POST        | [03](03-tenancy.md#authentication) (public)                |
| `/auth/bootstrap`                             | POST        | [03](03-tenancy.md#bootstrap) (public)                     |
| `/auth/logout`                                | POST        | [03](03-tenancy.md#openid-connect-logout)                  |
| `/auth/session`                               | GET         | [03](03-tenancy.md#authentication)                         |
| `/auth/password-reset`                        | POST        | [03](03-tenancy.md#account-management) (public)            |
| `/auth/password-reset/confirm`                | POST        | [03](03-tenancy.md#account-management) (public)            |
| `/auth/email-change/confirm`                  | POST        | [03](03-tenancy.md#account-management) (public)            |
| `/invitations/{invitation}/accept`            | POST        | [03](03-tenancy.md#invitations) (public)                   |
| `/invite-links/{link_id}/register`            | POST        | [03](03-tenancy.md#shareable-invite-links) (public)        |
| `/invite-links/{link_id}/redeem`              | POST        | [03](03-tenancy.md#shareable-invite-links) (login session) |
| `/users/me`                                   | GET, PATCH  | [03](03-tenancy.md#account-management)                     |
| `/users/me/password`                          | POST        | [03](03-tenancy.md#account-management)                     |
| `/users/me/disable`                           | POST        | [03](03-tenancy.md#disabling)                              |
| `/users/me/login-sessions`                    | GET         | [03](03-tenancy.md#account-management)                     |
| `/users/me/login-sessions/{session}`          | DELETE      | [03](03-tenancy.md#account-management)                     |
| `/users/me/keys`                              | GET, POST   | [03](03-tenancy.md#api-keys)                               |
| `/users/me/keys/{key}`                        | DELETE      | [03](03-tenancy.md#api-keys)                               |
| `/users/me/audit-events`                      | GET         | [03](03-tenancy.md#audit)                                  |
| `/users/me/avatar`                            | PUT, DELETE | [03](03-tenancy.md#images)                                 |
| `/users/{user}/avatar`                        | GET         | [03](03-tenancy.md#images)                                 |

### Organizations, workspaces and members

| Path                                                   | Methods            | Owner                                                      |
| ------------------------------------------------------ | ------------------ | ---------------------------------------------------------- |
| `/organizations`                                       | GET                | [03](03-tenancy.md#organizations-and-workspaces)           |
| `/organizations/{org}`                                 | GET, PATCH         | [03](03-tenancy.md#organizations-and-workspaces)           |
| `/organizations/{org}/update-notices`                  | GET                | [09](09-runtime.md#update-notices)                         |
| `/organizations/{org}/app-plugins`                     | GET                | [15](15-app-plugins.md#organization-policy-and-management) |
| `/organizations/{org}/app-plugins/{app_id}`            | PUT                | [15](15-app-plugins.md#organization-policy-and-management) |
| `/apps/{app_id}/...`                                   | App-declared       | [15](15-app-plugins.md#dispatch-boundary)                  |
| `/app-plugins/{app_id}/assets/{version}/{path}`        | GET                | [15](15-app-plugins.md#packaged-browser-assets)            |
| `/organizations/{org}/icon`                            | GET, PUT, DELETE   | [03](03-tenancy.md#images)                                 |
| `/organizations/{org}/workspaces`                      | GET, POST          | [03](03-tenancy.md#organizations-and-workspaces)           |
| `/organizations/{org}/members`                         | GET                | [03](03-tenancy.md#grants)                                 |
| `/organizations/{org}/members/{user}/password-reset`   | POST               | [03](03-tenancy.md#account-management)                     |
| `/organizations/{org}/grants`                          | GET, POST          | [03](03-tenancy.md#grants)                                 |
| `/organizations/{org}/grants/{grant}`                  | PATCH, DELETE      | [03](03-tenancy.md#grants)                                 |
| `/organizations/{org}/invitations`                     | GET, POST          | [03](03-tenancy.md#invitations)                            |
| `/organizations/{org}/invitations/{invitation}/resend` | POST               | [03](03-tenancy.md#invitations)                            |
| `/organizations/{org}/invitations/{invitation}/revoke` | POST               | [03](03-tenancy.md#invitations)                            |
| `/organizations/{org}/invite-links`                    | GET, POST          | [03](03-tenancy.md#shareable-invite-links)                 |
| `/organizations/{org}/invite-links/{link_id}/revoke`   | POST               | [03](03-tenancy.md#shareable-invite-links)                 |
| `/organizations/{org}/audit-events`                    | GET                | [03](03-tenancy.md#audit)                                  |
| `/workspaces`                                          | GET                | [03](03-tenancy.md#organizations-and-workspaces)           |
| `/workspaces/{ws}`                                     | GET, PATCH         | [03](03-tenancy.md#organizations-and-workspaces)           |
| `/workspaces/{ws}/archive`                             | POST               | [03](03-tenancy.md#organizations-and-workspaces)           |
| `/workspaces/{ws}/icon`                                | GET, PUT, DELETE   | [03](03-tenancy.md#images)                                 |
| `/workspaces/{ws}/grants`                              | GET, POST          | [03](03-tenancy.md#grants)                                 |
| `/workspaces/{ws}/grants/{grant}`                      | PATCH, DELETE      | [03](03-tenancy.md#grants)                                 |
| `/workspaces/{ws}/invitations`                         | GET, POST          | [03](03-tenancy.md#invitations)                            |
| `/workspaces/{ws}/invitations/{invitation}/resend`     | POST               | [03](03-tenancy.md#invitations)                            |
| `/workspaces/{ws}/invitations/{invitation}/revoke`     | POST               | [03](03-tenancy.md#invitations)                            |
| `/workspaces/{ws}/invite-links`                        | GET, POST          | [03](03-tenancy.md#shareable-invite-links)                 |
| `/workspaces/{ws}/invite-links/{link_id}/revoke`       | POST               | [03](03-tenancy.md#shareable-invite-links)                 |
| `/workspaces/{ws}/service-accounts`                    | GET, POST          | [03](03-tenancy.md#service-accounts)                       |
| `/workspaces/{ws}/service-accounts/{account}`          | GET, PATCH, DELETE | [03](03-tenancy.md#service-accounts)                       |
| `/workspaces/{ws}/service-accounts/{account}/keys`     | GET, POST          | [03](03-tenancy.md#api-keys)                               |
| `/workspaces/{ws}/keys`                                | GET                | [03](03-tenancy.md#api-keys)                               |
| `/workspaces/{ws}/keys/{key}`                          | DELETE             | [03](03-tenancy.md#api-keys)                               |
| `/workspaces/{ws}/audit-events`                        | GET                | [03](03-tenancy.md#audit)                                  |

### Providers and models

`{kind}-providers` stands for each of `model-providers`, `environment-providers`, `web-providers`, `connector-providers`, `memory-providers` and `browser-providers`.

| Path                                             | Methods    | Owner                                                        |
| ------------------------------------------------ | ---------- | ------------------------------------------------------------ |
| `/provider-types/{kind}`                         | GET        | [08](08-providers.md#provider-type-descriptions) (workspace) |
| `/{kind}-providers`                              | GET, POST  | [04](04-resources.md#provider-resources)                     |
| `/{kind}-providers/{provider}`                   | GET, PATCH | [04](04-resources.md#provider-resources)                     |
| `/{kind}-providers/{provider}/test`              | POST       | [04](04-resources.md#provider-resources)                     |
| `/model-catalog`                                 | GET        | [08](08-providers.md#model-catalog) (workspace)              |
| `/models`                                        | GET, POST  | [04](04-resources.md#models)                                 |
| `/models/{model}`                                | GET, PATCH | [04](04-resources.md#models)                                 |
| `/models/{model}/pricing`                        | GET        | [04](04-resources.md#model-pricing-policy)                   |
| `/model-providers/{provider_id}/catalog-pricing` | GET        | [08](08-providers.md#runtime-pricing-catalog)                |
| `/media-understanding-defaults`                  | GET, PUT   | [04](04-resources.md#models)                                 |

`GET /models/{model}/pricing` requires Model `read` and works on disabled models. `GET /model-providers/{provider_id}/catalog-pricing` requires workspace and Provider `read`; it accepts the exact `model_name` and an optional `model_api` (the provider type's default when omitted). Preview uses provider type and configuration and does not open credentials. Both return `{status, effective_pricing, source}` without an ETag: `priced` carries the entry and `catalog` or `custom`; `missing` (no matching catalog rate) and `off` (pricing disabled) carry null for both. Preview reports `off` for types that default to `none`.

`GET /models?include_pricing_status=true` adds `pricing_status_by_key` for the keys on the returned cursor page, preserving the Model items and pagination. Without opt-in the map is omitted. These queries are also available to the `models` MCP group under `read`.

### Browsers

[Browsers](14-browsers.md#api-and-runtime) owns the authority and transition requirements of these routes.

| Path                                                                                         | Methods   | Owner                                          |
| -------------------------------------------------------------------------------------------- | --------- | ---------------------------------------------- |
| `/browsers`                                                                                  | GET, POST | [14](14-browsers.md#resource-and-binding)      |
| `/browsers/attach`                                                                           | POST      | [14](14-browsers.md#external-cdp-attachment)   |
| `/browsers/{browser}`                                                                        | GET       | [14](14-browsers.md#resource-and-binding)      |
| `/browsers/{browser}/prepare`, `/browsers/{browser}/release`                                 | POST      | [14](14-browsers.md#preparation-and-retention) |
| `/threads/{thread}/browsers`                                                                 | GET, PUT  | [14](14-browsers.md#api-and-runtime)           |
| `/browsers/{browser}/takeover`, `/browsers/{browser}/handback`, `/browsers/{browser}/viewer` | POST      | [14](14-browsers.md#human-control)             |

### Agents, skills and toolsets

| Path                                                | Methods          | Owner                                            |
| --------------------------------------------------- | ---------------- | ------------------------------------------------ |
| `/agents`                                           | GET, POST        | [04](04-resources.md#agents)                     |
| `/agents/validate`                                  | POST             | [04](04-resources.md#operations)                 |
| `/agents/{agent}`                                   | GET, PATCH       | [04](04-resources.md#operations)                 |
| `/agents/{agent}/archive`                           | POST             | [04](04-resources.md#revisioned-heads)           |
| `/agents/{agent}/unarchive`                         | POST             | [04](04-resources.md#revisioned-heads)           |
| `/agents/{agent}/duplicate`                         | POST             | [04](04-resources.md#operations)                 |
| `/agents/{agent}/avatar`                            | GET, PUT, DELETE | [04](04-resources.md#operations)                 |
| `/agents/{agent}/revisions`                         | GET, POST        | [04](04-resources.md#revisioned-heads)           |
| `/agents/{agent}/revisions/{revision}`              | GET              | [04](04-resources.md#revisioned-heads)           |
| `/agents/{agent}/revisions/{revision}/compare`      | GET              | [04](04-resources.md#bounded-resource-discovery) |
| `/agents/{agent}/revisions/{revision}/set-default`  | POST             | [04](04-resources.md#revisioned-heads)           |
| `/agent-composer`                                   | POST             | [04](04-resources.md#agent-composer)             |
| `/toolsets`                                         | GET              | [04](04-resources.md#agents)                     |
| `/toolsets/index`, `/toolsets/definitions`          | GET              | [04](04-resources.md#bounded-resource-discovery) |
| `/builtin-skills`                                   | GET              | [04](04-resources.md#builtin-operating-skills)   |
| `/builtin-skills/{name}`                            | GET              | [04](04-resources.md#builtin-operating-skills)   |
| `/builtin-skills/{name}/content`                    | GET              | [04](04-resources.md#builtin-operating-skills)   |
| `/skills`                                           | GET, POST        | [04](04-resources.md#skills)                     |
| `/skills/validate`                                  | POST             | [04](04-resources.md#skills)                     |
| `/skills/{skill}`                                   | GET, PATCH       | [04](04-resources.md#skills)                     |
| `/skills/{skill}/archive`                           | POST             | [04](04-resources.md#revisioned-heads)           |
| `/skills/{skill}/unarchive`                         | POST             | [04](04-resources.md#revisioned-heads)           |
| `/skills/{skill}/revisions`                         | GET, POST        | [04](04-resources.md#skills)                     |
| `/skills/{skill}/revisions/{revision}`              | GET              | [04](04-resources.md#skills)                     |
| `/skills/{skill}/revisions/{revision}/content`      | GET              | [04](04-resources.md#skills)                     |
| `/skills/{skill}/revisions/{revision}/files/{path}` | GET              | [04](04-resources.md#skills)                     |
| `/skills/{skill}/revisions/{revision}/set-default`  | POST             | [04](04-resources.md#revisioned-heads)           |

### Connections

| Path                                                                                                                         | Methods    | Owner                                                   |
| ---------------------------------------------------------------------------------------------------------------------------- | ---------- | ------------------------------------------------------- |
| `/connections`                                                                                                               | GET, POST  | [04](04-resources.md#connections)                       |
| `/connections/{connection}`                                                                                                  | GET, PATCH | [04](04-resources.md#connections)                       |
| `/connections/{connection}/authorize`                                                                                        | POST       | [04](04-resources.md#connections)                       |
| `/connections/{connection}/revoke`                                                                                           | POST       | [04](04-resources.md#connections)                       |
| `/connections/{connection}/test`                                                                                             | POST       | [04](04-resources.md#connections)                       |
| `/connections/{connection}/tools`                                                                                            | GET        | [04](04-resources.md#connections)                       |
| `/connections/{connection}/tools/index`, `/connections/{connection}/tools/definitions`                                       | GET        | [04](04-resources.md#bounded-resource-discovery)        |
| `/connector-providers/{provider}/apps`                                                                                       | GET        | [04](04-resources.md#provider-resources)                |
| `/connector-providers/{provider}/apps/{app}`                                                                                 | GET        | [04](04-resources.md#provider-resources)                |
| `/connector-providers/{provider}/apps/{app}/actions`                                                                         | GET        | [04](04-resources.md#provider-resources)                |
| `/connector-providers/{provider}/apps/{app}/actions/index`, `/connector-providers/{provider}/apps/{app}/actions/definitions` | GET        | [04](04-resources.md#bounded-resource-discovery)        |
| `/connections/callback`                                                                                                      | GET        | [04](04-resources.md#connections) (public)              |
| `/connections/redirect-uri`                                                                                                  | GET        | [04](04-resources.md#connections) (deployment)          |
| `/mcp-servers`                                                                                                               | GET        | [08](08-providers.md#mcp-server-catalogue) (deployment) |

### Uploads and assets

| Path                      | Methods   | Owner                                    |
| ------------------------- | --------- | ---------------------------------------- |
| `/uploads`                | POST      | [04](04-resources.md#uploads-and-assets) |
| `/assets`                 | GET, POST | [04](04-resources.md#uploads-and-assets) |
| `/assets/{asset}`         | GET       | [04](04-resources.md#uploads-and-assets) |
| `/assets/{asset}/retire`  | POST      | [04](04-resources.md#uploads-and-assets) |
| `/assets/{asset}/content` | GET       | [04](04-resources.md#uploads-and-assets) |
| `/storage`                | GET       | [04](04-resources.md#uploads-and-assets) |

### Subscriptions

| Path                                                            | Methods            | Owner                                             |
| --------------------------------------------------------------- | ------------------ | ------------------------------------------------- |
| `/subscriptions`                                                | GET, POST          | [04](04-resources.md#subscriptions)               |
| `/subscriptions/{subscription}`                                 | GET, PATCH, DELETE | [04](04-resources.md#subscriptions)               |
| `/subscriptions/{subscription}/deliveries`                      | GET                | [07](07-facts-and-delivery.md#lifecycle-webhooks) |
| `/subscriptions/{subscription}/deliveries/{delivery}`           | GET                | [07](07-facts-and-delivery.md#lifecycle-webhooks) |
| `/subscriptions/{subscription}/deliveries/{delivery}/redeliver` | POST               | [07](07-facts-and-delivery.md#lifecycle-webhooks) |

### Sessions, threads and runs

Retained-execution list, detail and bounded-result queries are admitted to MCP under execution/read. Settlement and cancellation remain HTTP commands outside MCP.

| Path                                                    | Methods | Owner                                     |
| ------------------------------------------------------- | ------- | ----------------------------------------- |
| `/threads/{thread}/tool-executions`                     | GET     | [05](05-runs.md#retained-tool-executions) |
| `/threads/{thread}/tool-executions/{execution}`         | GET     | [05](05-runs.md#retained-tool-executions) |
| `/threads/{thread}/tool-executions/{execution}/result`  | GET     | [05](05-runs.md#retained-tool-executions) |
| `/threads/{thread}/tool-executions/{execution}/cancel`  | POST    | [05](05-runs.md#retained-tool-executions) |
| `/threads/{thread}/tool-executions/{execution}/respond` | POST    | [05](05-runs.md#external-requests)        |

| Path                                    | Methods            | Owner                                             |
| --------------------------------------- | ------------------ | ------------------------------------------------- |
| `/sessions`                             | GET, POST          | [05](05-runs.md#reads)                            |
| `/sessions/{session}`                   | GET, PATCH         | [05](05-runs.md#reads)                            |
| `/sessions/{session}/message-authors`   | GET                | [05](05-runs.md#reads)                            |
| `/sessions/{session}/threads`           | GET                | [05](05-runs.md#reads)                            |
| `/sessions/{session}/stream`            | GET                | [07](07-facts-and-delivery.md#the-session-stream) |
| `/threads`                              | GET, POST          | [05](05-runs.md#submit-and-accept)                |
| `/realtime`                             | GET                | [09](09-runtime.md#realtime-conversations)        |
| `/realtime/sessions`                    | POST               | [09](09-runtime.md#realtime-conversations)        |
| `/threads/{thread}`                     | GET, PATCH         | [05](05-runs.md#reads)                            |
| `/threads/{thread}/archive`             | POST               | [05](05-runs.md#waiting-cancel-and-fork)          |
| `/threads/{thread}/runs`                | GET                | [05](05-runs.md#reads)                            |
| `/threads/{thread}/stream`              | GET                | [07](07-facts-and-delivery.md#the-thread-stream)  |
| `/threads/{thread}/inbox`               | GET, POST          | [05](05-runs.md#submit-and-accept)                |
| `/threads/{thread}/inbox/order`         | PUT                | [05](05-runs.md#editing-queued-input)             |
| `/threads/{thread}/inbox/{entry}`       | GET, PATCH, DELETE | [05](05-runs.md#editing-queued-input)             |
| `/runs/{run}`                           | GET, PATCH         | [05](05-runs.md#reads)                            |
| `/runs`                                 | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/cancel`                    | POST               | [05](05-runs.md#waiting-cancel-and-fork)          |
| `/runs/{run}/fork`                      | POST               | [05](05-runs.md#waiting-cancel-and-fork)          |
| `/runs/{run}/resume`                    | POST               | [05](05-runs.md#waiting-cancel-and-fork)          |
| `/runs/{run}/items`                     | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/items/{item}/content`      | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/contents/{content}`        | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/apps/{app}/open`           | POST               | [08](08-providers.md#mcp-apps)                    |
| `/runs/{run}/apps/{app}/tools/call`     | POST               | [08](08-providers.md#mcp-apps)                    |
| `/runs/{run}/apps/{app}/resources/read` | POST               | [08](08-providers.md#mcp-apps)                    |
| `/runs/{run}/images/{image}`            | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/agent`                     | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/lineage`                   | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/attempts`                  | GET                | [05](05-runs.md#reads)                            |
| `/runs/{run}/attempts/{attempt}`        | GET                | [05](05-runs.md#reads)                            |

**Realtime sessions (Alpha).** `GET /api/v1/realtime` reports availability, transports, input capabilities, model audio rates, interruption support and the server maximum call duration. `POST /api/v1/realtime/sessions` returns a single-use ticket, both audio rates and the effective `max_duration_seconds`. Both responses carry `maturity: "alpha"`. If configured, `control.realtime_ice_servers` is returned only with WebRTC tickets; credentials are delivered to the caller and omitted from logs. `accepts_images` is `false` and `supported_image_types` is empty while image input is unavailable on this protocol.

Clients redeem the ticket at `/api/v1/workspaces/{workspace_id}/realtime`. WebSocket `error` frames carry a machine-readable `code`; `sealed` frames carry an optional `reason`. `realtime_transport_failed` and `worker_draining` can be retried with a fresh ticket once the Thread is eligible. `duration_limit`, `idle_timeout`, `usage_limit_exceeded` and `authority_revoked` identify terminal outcomes. [Realtime conversations](09-runtime.md#realtime-conversations) owns the call lifecycle, limits and media rules.

**Realtime session playback.** Realtime WebSocket output uses raw PCM binary frames. The initial offset is zero. Each frame starts at the preceding frame’s end unless a JSON `playback_position` event supplies the `offset` of the next binary frame after a discontinuity. A PCM client sends `interrupt.played_bytes` in this coordinate system at the actual device playhead, discards its outstanding playback, and resumes on `interrupted`. Playback-only clients may ignore position updates. WebRTC uses provider-side playback and truncation semantics. After interrupting WebRTC audio, mute the media element and unmute on `playback_start` for OpenAI Realtime or `playback_end` for GPT-Live. Service sends `playback_end` when the interrupted exchange finishes, or immediately if it already finished.

### Environments

| Path                                                                                                           | Methods                                             | Owner                                                                                                     |
| -------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| `/environment-templates`                                                                                       | GET, POST                                           | [04](04-resources.md#environment-templates)                                                               |
| `/environment-templates/{template}`                                                                            | GET, PATCH                                          | [04](04-resources.md#environment-templates)                                                               |
| `/client-environments`                                                                                         | POST                                                | [Client registration](06-environments.md#identity-and-credentials)                                        |
| `/client-environments/pairings`                                                                                | POST                                                | [06](06-environments.md#client-environments)                                                              |
| `/client-environments/pairings/{pairing}`                                                                      | GET                                                 | [06](06-environments.md#client-environments)                                                              |
| `/client-environments/pairings/{pairing}/approve`, `/client-environments/pairings/{pairing}/cancel`            | POST                                                | [06](06-environments.md#client-environments)                                                              |
| `/client-environments/pairings/{pairing}/claim`, `/client-environments/pairings/{pairing}/recognize`           | POST                                                | [06](06-environments.md#client-environments)                                                              |
| `/client-environments/{environment}`                                                                           | GET                                                 | [Client registration](06-environments.md#identity-and-credentials)                                        |
| `/client-environments/{environment}/status`                                                                    | PATCH                                               | [Client status](06-environments.md#identity-and-credentials)                                              |
| `/client-environments/{environment}/rotate-credential`, `/client-environments/{environment}/revoke-credential` | POST                                                | [Dedicated credentials](06-environments.md#identity-and-credentials)                                      |
| `/secret-store-types`                                                                                          | GET                                                 | [Secret Store types and visible profiles](04-resources.md#secret-stores)                                  |
| `/secret-stores`, `/secret-stores/{store}`                                                                     | GET, POST on collection; GET, PATCH, DELETE on item | [Secret Stores](04-resources.md#secret-stores)                                                            |
| `/secret-stores/{store}/test`                                                                                  | POST                                                | [Secret Store authentication probe](04-resources.md#secret-stores)                                        |
| `/egress-credentials/{credential}/refresh`                                                                     | POST                                                | [External value refresh](04-resources.md#egress-credentials)                                              |
| `/egress-credentials/{credential}/sync`                                                                        | POST                                                | [06](06-environments.md#session-credentials)                                                              |
| `/environments`                                                                                                | GET, POST                                           | [06](06-environments.md#templates-and-instances), [external targets](06-environments.md#external-targets) |
| `/environments/{environment}`                                                                                  | GET, PATCH, DELETE                                  | [06](06-environments.md#stop-start-and-delete), [external targets](06-environments.md#external-targets)   |
| `/environments/{environment}/stop`                                                                             | POST                                                | [06](06-environments.md#stop-start-and-delete)                                                            |
| `/environments/{environment}/start`                                                                            | POST                                                | [06](06-environments.md#stop-start-and-delete)                                                            |
| `/environments/{environment}/files`                                                                            | POST                                                | [Paired device files](06-environments.md#instance-file-access)                                            |
| `/threads/{thread}/environments`                                                                               | GET, POST                                           | [06](06-environments.md#mounts)                                                                           |
| `/threads/{thread}/environments/{mount_name}`                                                                  | PATCH, DELETE                                       | [06](06-environments.md#mounts)                                                                           |
| `/threads/{thread}/environments/{mount_name}/files`                                                            | POST                                                | [06](06-environments.md#client-environments)                                                              |

### Schedules

See [Schedule management](13-schedules.md#management-api) for preview, commands and trigger history. `POST /schedules/{schedule}/archive` returns the archived Schedule and its ETag.

### Cloudflare deployments

| Path                                                                                                                                                                                               | Methods   | Owner                                                   |
| -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------- | ------------------------------------------------------- |
| `/cloudflare-deployments`                                                                                                                                                                          | GET, POST | [08](08-providers.md#cloudflare-containers-deployments) |
| `/cloudflare-deployments/{deployment}`                                                                                                                                                             | GET       | [08](08-providers.md#cloudflare-containers-deployments) |
| `/cloudflare-deployments/{deployment}/retry`, `/cloudflare-deployments/{deployment}/upgrade`, `/cloudflare-deployments/{deployment}/cancel-upgrade`, `/cloudflare-deployments/{deployment}/retire` | POST      | [08](08-providers.md#cloudflare-containers-deployments) |

### Memories

| Path                                                             | Methods            | Owner                                               |
| ---------------------------------------------------------------- | ------------------ | --------------------------------------------------- |
| `/memories/{memory}/organization`                                | GET, PUT           | [11](11-memory.md#automatic-organization-policies)  |
| `/memory-organizations`                                          | GET, POST          | [11](11-memory.md#organization-requests)            |
| `/memory-organizations/{organization}`                           | GET                | [11](11-memory.md#organization-requests)            |
| `/memory-organizations/{organization}/candidate`                 | GET                | [11](11-memory.md#candidate-output-and-publication) |
| `/memory-organizations/{organization}/candidate/diff`            | GET                | [11](11-memory.md#candidate-output-and-publication) |
| `/memory-organizations/{organization}/candidate/{apply,discard}` | POST               | [11](11-memory.md#candidate-output-and-publication) |
| `/memory-spaces`                                                 | GET, POST          | [11](11-memory.md#memory-spaces)                    |
| `/memory-spaces/{space}`                                         | GET, PATCH, DELETE | [11](11-memory.md#memory-spaces)                    |
| `/memory-spaces/{space}/organization`                            | GET                | [11](11-memory.md#organization-lifecycle)           |
| `/memory-spaces/{space}/organizations`                           | GET, POST          | [11](11-memory.md#organization-lifecycle)           |
| `/memory-spaces/{space}/sessions`                                | GET                | [11](11-memory.md#organization-lifecycle)           |

| Path                                         | Methods            | Owner                                                |
| -------------------------------------------- | ------------------ | ---------------------------------------------------- |
| `/memories`                                  | GET, POST          | [11](11-memory.md#memories)                          |
| `/memories/{memory}`                         | GET, PATCH, DELETE | [11](11-memory.md#memories)                          |
| `/memories/{memory}/files`                   | GET, POST          | [11](11-memory.md#files-and-history-through-the-api) |
| `/memories/{memory}/files/move`              | POST               | [11](11-memory.md#files-and-history-through-the-api) |
| `/memories/{memory}/files/{path}`            | GET, PUT, DELETE   | [11](11-memory.md#files-and-history-through-the-api) |
| `/memories/{memory}/revisions`               | GET, DELETE        | [11](11-memory.md#files-and-history-through-the-api) |
| `/memories/{memory}/revisions/{seq}`         | GET                | [11](11-memory.md#files-and-history-through-the-api) |
| `/memories/{memory}/revisions/{seq}/restore` | POST               | [11](11-memory.md#files-and-history-through-the-api) |
| `/memories/{memory}/records`                 | GET, POST          | [11](11-memory.md#records-through-the-api)           |
| `/memories/{memory}/records/search`          | POST               | [11](11-memory.md#records-through-the-api)           |
| `/memories/{memory}/records/{record}`        | PUT, DELETE        | [11](11-memory.md#records-through-the-api)           |
| `/threads/{thread}/memories`                 | GET, POST          | [11](11-memory.md#mounts)                            |
| `/threads/{thread}/memories/{name}`          | PATCH, DELETE      | [11](11-memory.md#mounts)                            |

A file `{path}` is the file's path in the memory, with its `/` separators. A file's ETag names its current version; creating a file takes no `If-Match`, and a restore takes one only when a file exists at the revision's path. A `{record}` is the backend's record ID, at most 256 characters; records carry no ETag.

### Budgets

| Path                         | Methods       | Authority                                                                          |
| ---------------------------- | ------------- | ---------------------------------------------------------------------------------- |
| `/budgets`                   | GET           | Workspace `read`, with `admin` for Service Account scope or principal filters      |
| `/budgets`                   | POST          | Workspace `admin` (201 and a strong `ETag`)                                        |
| `/budgets/{budget_id}`       | GET           | Workspace `read`; Service Account budgets are `not_found` without `admin`          |
| `/budgets/{budget_id}`       | PATCH, DELETE | Workspace `admin`, strong `If-Match`; update returns an `ETag`, delete returns 204 |
| `/budgets/{budget_id}/reset` | POST          | Workspace `admin`, strong `If-Match`; returns the reset view and `ETag`            |

List filters are `scope`, `agent_id`, and `principal_id`. The keyset orders by scope (Workspace, Agent, Service Account), creation time, then ID. Service Account rows are excluded for non-admins before pagination, and a cursor is bound to its filters and authorization visibility. List and detail are admitted as read-only MCP operations.

A budget view includes target identity, name and activity; policy and version; `period_start`, `period_end`, `effective_start`, `last_reset_at`, and `as_of`; decimal-string amounts; `requests`, `unpriced_requests`, unclipped `progress_percent`, `state` (`normal`, `warning`, `exceeded`, `disabled`), and `blocking`. The last field is true only for enabled block-mode budgets at or above their limit.

### Usage and traces

| Path                                   | Methods | Owner                                                   |
| -------------------------------------- | ------- | ------------------------------------------------------- |
| `/usage/overview`                      | GET     | [07](07-facts-and-delivery.md#workspace-usage-analysis) |
| `/usage/agents`                        | GET     | [07](07-facts-and-delivery.md#workspace-usage-analysis) |
| `/usage/sessions`                      | GET     | [07](07-facts-and-delivery.md#workspace-usage-analysis) |
| `/usage/members`                       | GET     | [07](07-facts-and-delivery.md#workspace-usage-analysis) |
| `/usage/models`                        | GET     | [07](07-facts-and-delivery.md#workspace-usage-analysis) |
| `/usage`                               | GET     | [07](07-facts-and-delivery.md#usage-records)            |
| `/usage/runs`                          | GET     | [07](07-facts-and-delivery.md#usage-records)            |
| `/usage/records/{record_id}/metrics`   | GET     | [07](07-facts-and-delivery.md#usage-records)            |
| `/runs/{run}/attempts/{attempt}/trace` | GET     | [07](07-facts-and-delivery.md#trace-query)              |
| `/traces`                              | GET     | [07](07-facts-and-delivery.md#trace-query)              |
| `/traces/{trace}`                      | GET     | [07](07-facts-and-delivery.md#trace-query)              |
| `/traces/{trace}/spans`                | GET     | [07](07-facts-and-delivery.md#trace-query)              |
| `/traces/{trace}/spans/{span}`         | GET     | [07](07-facts-and-delivery.md#trace-query)              |
| `/traces/{trace}/spans/{span}/content` | GET     | [07](07-facts-and-delivery.md#trace-query)              |
| `/trace-backend`                       | GET     | [07](07-facts-and-delivery.md#trace-query)              |

## Exported contracts

Keyed POSTs document their replay responses, including 200 when the initial success is 201 or 202. `x-a13n-safe-repeat: true` permits repeating a POST with the same request, including its original key and precondition when present. Service marks keyed operations, read-only queries or validation, and operations with an explicit durable deduplication or stable stop intent. Repeat safety does not guarantee the same status or representation. Declared 429 responses use the Service error envelope and a `Retry-After` delay in whole seconds.

`proto/a13n-service/` holds the two wire contracts generated from the code:

- `openapi.json`, the OpenAPI document the application serves at `/api/v1/openapi.json`;

- `session-stream.schema.json`, the JSON Schema of each session-stream frame's `data`, keyed by SSE event name (`thread`, `items`, `delta`, `gap`, plus `schedule` and `occurrence` in Schedule view).

- `thread-stream.schema.json`, the JSON Schema of each thread-stream frame's `data`, keyed by SSE event name (`delta`, `boundary`, `changed`, `reset`, `gap`).

- `realtime-stream.schema.json`, Realtime WebSocket control frames by direction and JSON `type`, with the subprotocol and binary PCM format ([09](09-runtime.md#realtime-conversations)).

- `sdk-overlay.json`, the authored mapping of OpenAPI operations, intentional exclusions and SDK model pairings.

`make service-contract-generate` exports the generated contracts and regenerates the Console's typed HTTP client. `make service-contract-check` checks the generated artifacts and verifies that the SDK overlay covers the OSS OpenAPI operation graph.

## Connector event routes

[Connector events](16-connector-events.md#http-surface) owns the event directory, callback binding, triggers and history. Webhook management uses `GET`, `POST` and `DELETE /connector-providers/{provider}/event-webhook`. Trigger lifecycle commands are separate `POST` routes ending in `/enable`, `/pause`, `/retire` and `/reconcile`. Only the exact `POST /connector-webhooks/{provider_id}` uses provider signatures in place of Service credentials; other paths keep ordinary authentication.
