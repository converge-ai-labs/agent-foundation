# Browsers

## Design position

A Browser is a workspace resource whose live session can serve several Threads and outlive their Runs. Service owns registration or allocation intent, authorization, durable target ownership, logical selection, human control and reconciliation. A Browser has source `managed` or `external_cdp`. A Browser Provider owns a managed source's supplier lifecycle and viewer access. An external source attaches an existing instance whose process and session lifecycle remain with its owner. [Harness Browser Use](../a13n-harness/23-browser-use.md) owns CDP execution, native tools and compact references. Browser resources are independent of Environment instances and Computer Use.

A provider account, reserved Browser identity, live supplier allocation, borrowed CDP connection and viewer grant have separate lifetimes. The API reports readiness explicitly. Metadata reads and desired bindings allocate nothing.

## Resource and binding

A Browser stores its workspace, source, nullable provider, creation recipe, backend identity, lifecycle status, generation, control episode and retention policy. Managed sources require a provider; external sources have no provider account. Supplier handles, external connection material and viewer data are encrypted and excluded from ordinary resource representations. Public reads expose source, nullable provider ID, status, control, generation, episode, control expiry, supplier expiry and a classified failure code.

A Thread has up to 16 desired Browser bindings in position order, with one binding per Browser ID. Position zero selects the default browser:

| Field         | Meaning                              |
| ------------- | ------------------------------------ |
| `browser_id`  | Same-workspace Browser resource      |
| `tab_access`  | `thread` (default) or `global`       |
| `preparation` | `first_use` (default) or `run_start` |

`POST /threads` accepts an ordered `browser_bindings` list or the compatible singular `browser_binding` alongside initial Environment mounts. [Fresh-Thread Schedules](13-schedules.md#configuration-and-time) carry the same selections. A string input abbreviates a binding with default options; responses return full binding objects. Direct creation and Schedule dispatch validate and install the desired bindings before submitting the first Entry, in the same transaction as initial Run acceptance. Initial selection checks the exact same-workspace resource, its usability and known expiry, and current authorization under the execution authority ceiling. It neither connects to the Browser nor starts it.

[Run acceptance](05-runs.md) freezes the ordered catalog alongside the execution authority ceiling. Desired edits affect future Runs. Reads expose `browser_bindings` as a list and `browser_binding` as its first entry or null. [Handback continuations](#handback-input-and-durable-observation) apply the origin’s narrower ceiling. Child and forked Threads have no implicit Browser binding; callers bind them explicitly. This avoids silently widening a child's target visibility or transferring a parent's tab ownership.

Page JavaScript (`js`) and selected-page CDP (`cdp`) are ordinary entries in the existing browser toolset. Service forwards them through the same per-tool grants, frozen Run binding, selected-target permit and durable operation accounting as native browser operations. A completed call releases its permit, including errors and unknown outcomes. `browser_dialog` can recover known dialog interruptions. Host file transfer and path projection remain with `browser_files`. No programmable-mode field or separate browser runtime is introduced.

The Browser's lifetime is independent of its borrowers. Run exit and binding detachment disconnect borrowed clients without closing tabs or terminating the supplier allocation. Providers advertising retained-profile stop/start keep a private profile owned directly by the Browser. Stopping ends its runtime and viewer input while retaining the identity, binding and profile; the next authorized preparation or use starts a new runtime generation. Profiles are not independent resources and are not migrated between hosts. Release terminally removes the owned runtime and profile. Releasing an external attachment only unregisters Service access.

## External CDP attachment

`POST /browsers/attach` registers one existing instance under workspace `run` authority. It accepts `name`, secret `cdp_url`, optional secret `headers`, `prepare` (default false) and `idle_seconds` (default null). Registration, metadata reads and lazy binding open no connection. The protected handle contains the complete URL and headers, including secret query parameters, until release.

The caller supplies a direct browser-level WS(S) endpoint or an HTTP(S) base or `/json/version` endpoint. Both modes accept browser debugger paths with or without an incarnation GUID and verify browser-level CDP authority. Discovery requests the normalized `/json/version` path with the configured headers and `Accept-Encoding: identity`, using the Service’s outbound proxy and TLS policy. It accepts only successful uncompressed 2xx responses, bounded by five seconds and a 64 KiB body. The `webSocketDebuggerUrl` supplies the browser debugger path and query; the registered discovery host, port and scheme (translated to WS or WSS) determine the connection origin. The WebSocket route keeps the registered prefix before `/json/version` unless the advertised debugger path already contains it. Page debugger paths are refused.

Preparation validates browser-level connectivity using the same fenced lifecycle claims as managed preparation; it allocates nothing. Deployment destination policy applies at registration and every connection, including both discovery and the derived WebSocket endpoint. WS maps to HTTP and WSS to HTTPS for policy checks, with the existing explicit insecure-origin exception. The full secret URL stays separate from the policy destination; this does not relax sensitive-query rejection for other endpoints. Handshakes are bounded and redirects are refused before forwarding secrets. Worker connections additionally apply frozen Run configuration, accepted authority and current grants. Direct discovery and handshakes enforce the [outbound endpoint policy](08-providers.md#outbound-endpoint-policy), including the current operator ceiling. When allowed, loopback addresses refer to the connecting Service process's network environment.

Transport failure records `browser_connection_failed` without declaring the external instance lost. A changed discovery GUID advances the runtime generation and clears that generation’s target ownership, selections, and references. Losing a connection also expires its references in every Agent toolset borrowing it, including for static or direct URLs. The call that detects the loss reports whether reconnection succeeded before dispatch; the Agent lists tabs and observes again. No action is replayed and no replacement is allocated. External users and independently authorized clients remain outside Service's control.

External sources support the same global and Thread tab access. Existing pages start unowned; Thread ownership comes only from newly created tabs and their owned popups. Run exit, detachment, release and idle expiry never terminate the external process or automatically close its tabs. Explicit authorized tab-close tools keep their ordinary meaning. Release uses the explicit retirement checks below and clears encrypted connection material, including release before preparation. External viewer, takeover and handback requests fail with `browser_viewer_unsupported` before changing control state.

## Preparation and retention

Creation reserves an identity by default. `prepare: true`, explicit `prepare`, `run_start`, first authorized native browser use and takeover converge on one lifecycle. Native tool admission and paid-call checks precede first-use allocation. Enabling the browser toolset or constructing a Run backend does not allocate.

```mermaid
stateDiagram-v2
    [*] --> reserved
    reserved --> creating: prepare
    creating --> ready: allocation or external connection verified
    reserved --> deleted: release
    creating --> deleting: managed release
    ready --> stopping: explicit stop or stop policy
    stopping --> stopped: runtime termination confirmed
    stopped --> starting: authorized prepare or use
    starting --> ready: new runtime verified
    stopped --> deleting: release or delete policy
    ready --> deleting: managed release or delete policy
    creating --> deleted: external release
    ready --> deleted: external release or idle expiry
    ready --> lost: managed absence or supplier expiry
    lost --> deleting: explicit cleanup
    deleting --> deleted: supplier confirms termination
```

- **Claims and generations:** `deleting` and confirmed-loss paths apply to managed sources; external release forgets the attachment after safety checks. Claims record durable intent before supplier I/O and fence publication afterward (no DB transaction spans supplier calls). Uncertain creates reconcile by original allocation identity; confirmed absence enters `lost` (or `stopped` for retained profiles); a changed runtime identity advances `generation`, invalidating references, selections, and viewer/control provenance.
- **Retention:** Retained-profile providers default to `stop_after_seconds: 1800` and `delete_after_seconds: null` (60–604,800s or `null`, measured from last authorized use; due delete overrides stop; legacy `idle_seconds` cannot combine with independent policies; non-stop providers default to 1,800s terminal idle; external attachments default to `null`). Explicit stop, idle stop, and idle deletion require no active borrowers, human-control transitions, or unexpired handback obligations (`write` + `If-Match` for explicit stop).
- **Release:** Requires `write` + `If-Match` and no active borrowers, lifecycle claims, human control, or unexpired handback obligations (explicit release may also retire a managed Browser stuck in `returning` after borrowers/claims end, suppressing handback notices). Managed release confirms supplier termination via `deleting`; external release clears encrypted connection material and fences future Service use. Deleted and lost resources never auto-restart.

## Built-in self-hosted providers

Docker is the recommended small-scale self-hosted provider. The default image is `ghcr.io/converge-ai-labs/a13n-browser:latest`, with pull policy `always` for new containers. A failed pull fails creation. Restarting a retained container neither pulls nor replaces it, preserving its profile. Operators may select `if_missing` or `never`. It owns one exact container and its private profile filesystem; stopping retains that container. Closing a provider adapter or stopping Service leaves a running container alive. Service recovery reconnects the recorded container and runtime identity. Container or host restart is a new runtime generation, even with the same container ID. Deletion removes the owned container and profile and fences delayed create/start work. CDP is reachable by peers on the same Docker network; deployment network membership is a trust boundary.

Native is an explicitly enabled Linux debugging provider requiring operator-installed Chromium and desktop dependencies. It owns a private profile and runtime on the Service host. A Service exit may end that runtime while retaining the profile. Start requires proof that the previous writer has ended and exclusive ownership of the same profile. The provider does not recover an arbitrary process by PID, name, URL or title.

Both built-ins use the same finite input-grant boundary. Expiry and revocation terminate already connected viewer input without requiring Service to remain online. Provider `close` only releases borrowed adapter resources. Durable allocation records contain exact host/runtime identity and terminal fencing, while Service remains the owner of Browser policy and lifecycle intent. Operators retain the configured provider storage directory across Service restarts; moving that directory to another host does not transfer runtime ownership.

### Kubernetes Browser

The Kubernetes Browser is independent of Kubernetes Environments. A Provider account selects an operator-configured cluster profile and allowed namespace. The operator controls runtime image, compute resources, storage and the private network; Browser recipes cannot supply Kubernetes manifests, credentials or upstream endpoints. The Browser image supplies Chromium and desktop access. Service connects directly to the private authenticated Browser runtime; human input uses the existing Service viewer relay and finite, revocable grants. Kubernetes Browsers do not expose Service file transfer.

One allocation owns one StatefulSet and one profile claim. The first native create submits an inert StatefulSet with zero replicas. The Service records its immutable identity before activating it. Recovery of an uncertain create observes the original key and, if absent, can retry only the same zero-replica StatefulSet by its deterministic name. Release without a recorded identity retires the allocation if the set is absent. A late create can leave an inert StatefulSet, but cannot create a Pod, profile, or credential without an identity checkpoint. Once identity is confirmed, activation and restart reconcile that identity without reallocating it. A fresh Pod or runtime changes the runtime identity, not the Browser or its profile.

Stop waits for the controller to observe scale-down and for the Pod to disappear before reporting `stopped`. A start reuses the exact retained claim. Release fences activation or restart on the native allocation before removing it and confirms disappearance of the Pod, claim and credential before reporting `deleted`. An object with a different native identity is never adopted or deleted in place of a recorded allocation. Kubernetes API credentials belong to Service runtime roles, not Browser Pods.

### Standalone attached runtime

`a13n-browser --access-mode attached --credential-file <path>` runs a standalone browser for an attaching Host. The omitted/default `service` mode preserves Docker and Kubernetes provider behavior, including the private viewer listener (port 6081 by default in the image) and existing control protocol. Attached mode binds its internal WebSocket-to-VNC listener to loopback and exposes one gateway origin. A reverse proxy hosting it under a path prefix strips that prefix before forwarding.

| Route                  | Contract                                                                                                                  |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `GET /ready`           | Runtime health; returns 503 during unconfirmed owner cleanup.                                                             |
| `WS /control`          | Bearer authentication; one JSON request and response without a WebSocket subprotocol.                                     |
| `WS /cdp/{runtime_id}` | Bearer authentication plus `X-A13n-Owner-Id` and `X-A13n-Owner-Epoch`; no WebSocket subprotocol.                          |
| `WS /viewer`           | Same authenticated owner fence plus `X-A13n-Viewer-Grant`; requires the `binary` WebSocket subprotocol and binary frames. |

`describe` is read-only and returns protocol version `1`, `runtime_id`, `owner_epoch`, `phase` (`detached`, `settling`, `ready`), `viewer_generation`, measured `display_size` when available, and `capabilities` (`observer`, `clipboard: none`, `desktop_resize`, `viewer_path: /viewer`). `attach` takes `runtime_id`, `expected_owner_epoch`, and `owner_id`. The current owner can retry its attach idempotently; a different owner must compare-and-swap the current epoch or receive `owner_conflict`. `detach` takes `runtime_id`, `owner_epoch`, and `owner_id`; it releases only the exact attachment and supports retry of the same completed or settling detach until replaced.

A transition fences old upgrades and relay registration, cancels and drains both sets of relays, and revokes guest tokens and input before confirming desktop settle. The gateway publishes the new owner as `ready` only after settle succeeds. Otherwise it stays `settling` and reports `input_cleanup_unconfirmed`. Mutations and relays using a superseded attachment receive `owner_fenced`. Detaching ends authority, not the Chromium process or profile.

`ensure_viewer` and `revoke_viewer` take the owner fence and a slot (`mode: view` or `control`) with monotonically increasing `seq`; ensure also takes `expires_at`. View is shared and server-enforced view-only; control is exclusive. The slots have independent credentials, deadlines and fencing; retiring grants removes their records without consuming legacy revocation history. `geometry` takes a target `size`. Supply the live control sequence while the control slot is active; omit it for owner automation when the control slot is empty. The runtime returns the measured desktop size if resizing is supported. If a guest operation cannot be reached, the gateway returns `guest_unavailable`; an unconfirmed owner transition returns `input_cleanup_unconfirmed` and stays `settling`. The viewer gateway sends the verified grant to its fixed loopback upstream and forwards neither the Bearer header nor arbitrary upstream addresses. Grant material and internal viewer URLs are excluded from logs.

## Tab access and ownership

Both access modes share one browser profile, cookies and login state. Thread mode restricts native browser-tool targets, not account identity or the human viewer's visibility.

- Global access sees the actual live inventory, including unowned and other Threads' pages. Visibility does not acquire cleanup ownership.
- Thread access sees exact targets owned by that Thread and popups following their opener ancestry. Reads, actions, screenshots, dialogs and file operations use the same target boundary.
- Every newly created tab records its originating Thread. Control transfer confers no tab ownership. A human-opened tab remains unowned unless normal exact opener ancestry gives it an owner.
- Ownership and selection are scoped to the Browser generation. Reconnection never matches a URL, title or window to infer identity.
- Each Thread keeps a logical selected target independently of native focus. If that exact target disappears, its selection clears; the next operation requires explicit selection or creation, without falling back to another tab.
- Native groups describe browser metadata, not Service ownership groups. Explicit authorized close is distinct from automatic lifecycle cleanup.

Worker attempts reconstruct scoped Harness backends from durable ownership and selection. Calls on the same page exclude each other, while unrelated pages may progress concurrently. An in-flight operation holds admission for its generation under the live lease of its attempt or retained tool execution. A live retained tool execution also keeps its Run’s captured Browsers in use after the Run seals. An expired lease releases these holds and cannot publish a late selection. Unknown outcomes are never replayed.

Each admission advances an observation epoch; another client or handback invalidates actionable references. Mutations require fresh observation after invalidation. CDP clients, Page objects and compact references remain process-local and are not checkpoint authority.

## Human control

Control is Browser-wide and gates every browser tool, including reads and waits. Model work, non-browser tools and other Browsers continue. Independently authorized shell/CDP clients and external operators retain their own authority boundaries.

```mermaid
stateDiagram-v2
    automation --> draining: authorized takeover
    draining --> human: viewer authorized
    draining --> returning: expiry/failure after possible viewer grant
    human --> returning: handback, lease expiry or unavailable authority/viewer
    returning --> automation: viewer revoked
    draining --> automation: cancel before possible viewer grant
```

Takeover durably closes admission to new browser calls and starts a finite control lease. `draining` means viewer authorization is pending. A call already dispatched may finish; a call still awaiting dispatch rechecks control and the episode accepted at admission. If an intervening episode has already ended, the call fails before dispatch and expires its references. A worker resize publishes new geometry only while the admitted generation, automation episode, and geometry revision still match. The optional legacy `thread_id` can select the viewport context. Browser-wide control requires Browser authority and no Thread binding. Applications decide whether a person is active and renew while control is needed; Service infers no activity from viewer traffic. Takeover and renewal accept a positive integer `lease_seconds`, within deployment `control.browser_control_min_seconds` and `control.browser_control_max_seconds` (defaults 60 and 3600). Omission on either operation uses `control.browser_control_seconds` (default 300). All three settings are positive integers and must satisfy `min <= default <= max`; invalid configuration fails startup. Each request uses its supplied duration, rejects values outside the configured bounds without changing control, and never silently clamps them. The API returns the actual `control_expires_at`.

Renewal requires the current controller, current `run` and provider authorization, and the exact generation and episode. It is valid only in unexpired `draining` or `human` control. Under the Browser row lock, database `clock_timestamp()` is read after lock acquisition and the deadline becomes `max(old_deadline, database_now + accepted_duration)`. Renewal neither adds duration to the old deadline, shortens it, revives an expired episode, nor reopens returning control. Generation and episode identify the control cycle; renewal requires no `If-Match`, because concurrent valid keepalives combine monotonically. Takeover and explicit handback retain their existing `If-Match` preconditions. Each accepted renew request is a new keepalive, not an `Idempotency-Key` replay; a transport retry may move the deadline from its later acceptance time. Clients read the current Browser after a lost response and use bounded retries within the same still-valid episode.

All API and control replicas arbitrate through PostgreSQL, without sticky sessions or an authoritative process-local timer. Expiry, explicit handback and loss of controller/provider authority enter the same safe return path. Renewal losing that race is refused. Maintenance selects work when due and uses bounded capacity so unrelated work can progress despite slow supplier calls. Durable claims permit another replica to recover after failure; expiry of a claim does not prove prior supplier I/O stopped. Publication is fenced by current authority, identity, state and deadlines. Supplier idempotence, monotonic grant expiry and permanent revocation fencing remain necessary even when overlapping calls cannot publish stale results.

A blocked call returns immediately, identifies that no browser action executed and registers its Thread for handback. Repeated blocks coalesce per Browser generation, episode and Thread while the registration remains active, retaining the originating execution provenance. A new explicit registration or actual blocked call after suppression creates a fresh registration identity and provenance; earlier queued hints cannot refer to that new obligation. Requesting takeover alone does not register a recipient. The Agent is directed to continue unrelated work or finish without polling.

Only the controlling principal obtains the sensitive viewer URL, while both the control lease and supplier input grant are valid. Its exposed expiry is the earlier deadline. Supplier grant expiry covers actual input connections, not just a URL signature, and is independent of the Service control lease. Application renewal changes only PostgreSQL intent; maintenance calls `ensure_viewer` ahead of supplier expiry under the same grant identity. Refreshing the supplier grant and updating its internal bookkeeping leave the Browser ETag unchanged when resource metadata is unchanged. An adapter may return a shorter actual grant lifetime. If that lifetime cannot cover a bounded maintenance window, or expiry, renewal failure, provider disablement or lost controller authority makes input unavailable, Service safely returns control. Revocation failure remains visible in `returning` and keeps automation blocked. Expired sensitive viewer reads fail even before maintenance scans the row. An authorized caller can hand back even when the controlling Thread is idle or has no tabs. Before viewer grant can have been dispatched, handback can cancel pending intent and suppress registrations without staging an availability notice. Once grant dispatch is possible, handback follows the revocation path, including after an uncertain grant.

The sensitive viewer response identifies its protocol. An `iframe` grant retains its supplier URL. Self-hosted `vnc` grants return a same-origin Service WebSocket URL, VNC password and the existing input-grant token. Clients offer `binary` and `a13n.browser.<token>` as WebSocket subprotocols; the relay selects `binary`. Credentials remain outside URLs, resource reads and caches. Relay admission checks the currently published Browser generation, episode, human-control state, both deadlines and controller/provider authority before connecting to the encrypted supplier destination. A client cannot choose the upstream destination. Closing the relay disconnects the borrowed connection without stopping the Browser. The input-serving guest enforces expiry and revocation independently; a relay handshake does not freeze the deadline or prevent legitimate renewal.

Handback revokes every input connection for the grant before advancing the observation epoch and reopening automation. Grant and revocation require no CDP inventory; ordinary automation reconciles exact targets and selections when it resumes. Unsuppressed blocked registrations follow their current generation and episode throughout draining, human control and returning, without a pre-handback 24-hour timeout. Their null expiry denotes an active control-lifecycle obligation, not an independently immortal notification. Successful handback sets `control.browser_notice_seconds` (default 86400) of delivery/consumption TTL and stages outbox intents atomically. Renewal does not rewrite registrations. Cancel-before-grant suppresses them and resource loss invalidates them without an availability notice. A later takeover advances the episode and suppresses unincorporated notices from earlier episodes.

## Availability context and explicit registration

Each model request for an Agent with Browser tools and captured bindings receives a trusted `<browser-context>` block. It lists each binding’s `browser_id`, escaped `name`, `default`, `tab_access`, `availability`, and `features` for files, resize and takeover. It rechecks execution authority, binding and Browser state without provisioning, page access, operation admission or notification registration. Reserved/starting runtimes, lost bindings and authorization failures are distinguished from verified availability. Context remains advisory; page tools recheck the live gate.

`browser_notify_on_handback(browser=None)` is a Host-provided companion to enabled Browser tools. It defaults to the first binding and refuses unknown bindings or bindings without managed viewer support. It returns immediately without a page operation, including during `draining`, `human` and `returning`. The short transaction uses the same execution and Browser locks as page admission, checks the current Run's binding and authority, then coalesces with blocked-call registration for the current generation, episode and Thread. Handback winning first yields `already_available` only for a ready automation runtime, with fresh-observation guidance and no new registration or asynchronous notice. A non-ready automation runtime registers nothing. Registration winning first participates in the existing handback transaction and delivery lifecycle.

Inline children with Browser tools use the owning Run’s captured catalog and Thread recipient. Independent child Threads acquire no binding or notice eligibility implicitly. Stop, suppression, origin authority, expiry and durable observation remain governed by the existing handback lifecycle.

## Handback input and durable observation

`browser_handback` is a typed internal inbox entry and outbox kind. Its payload names the registration, Browser, generation and episode. It is neither a user message, tool result nor approval answer. [Inbox and acceptance](05-runs.md) own capacity, ordering, assignment and continuation; the [outbox](07-facts-and-delivery.md#outbox) owns claims, retry and settlement. Mailbox remains an availability hint; handback adds no poller and no immediate-preemption category.

Delivery locks the recipient Thread and Browser, checks current generation, episode, binding, expiry, suppression and originating authority, and appends at most one entry in the same transaction as successful outbox settlement. A full inbox defers delivery. Post-commit advance is a hint; the existing advance sweep repairs lost wakeups. Each recipient uses its own originating authority ceiling plus current grants, never the controller's credentials or a wider active Run ceiling.

Active Runs incorporate compatible handback input at existing execution boundaries when they share the originating principal and execution authority and contain the exact handed-back binding. An idle continuation requires that exact binding to remain desired and authorized under the origin’s authority ceiling. It freezes the desired bindings in position order that still exactly match the origin, without adding new or detached entries. Approval/deferred waits remain waiting; failed and cancelled Runs retain explicit-continuation rules. Explicit stop and archive suppress all registrations for the Thread. Binding replacement suppresses registrations only for removed or changed bindings; later unrelated input cannot revive them. Browser loss and expiry invalidate them without a successful-handback projection. Blocked or uncertain actions are never replayed automatically.

Acceptance and input reading revalidate notice eligibility. Durable incorporation additionally serializes with retake in the checkpoint transaction. Before a notice can enter any model request, including a compaction summary, the Service commits that observation through its existing checkpoint writer. A retake that wins first rejects the notice; a retake after incorporation leaves a historical observation, while every browser operation still checks the live gate.

Rejecting a notice preserves the same checkpoint cut's completed tools, inline child state and other valid inputs. Only the rejected input and its replay identity are removed, then the live attempt ends and ordinary recovery restores the corrected cut. A notification-only continuation with an obsolete source completes without a model request and without pausing its Thread. The ordinary post-projection/model boundary remains responsible for compaction and context-recovery checkpoints.

## Provider contract

A deployment registers trusted Browser Provider definitions under kind `browser`. Each supplies account/credential schemas, a creation recipe schema, backend identity and a factory. `supports_stop`, `supports_files`, `supports_resize` and `supports_viewer` default to false. Configuring an operator-owned Browser root registers built-in `docker`; explicitly enabling Native also registers `native`. The built-in `browserbase`, `kernel`, `browser_use` and `cloudflare` types use workspace-owned provider accounts; Browserbase and Browser Use Cloud accounts identify a project, Kernel accounts identify an organization and optionally a project, and Cloudflare accounts identify a Cloudflare account. Registered types remain the deployment's inventory. The workspace Provider type catalog exposes the creation recipe schemas available to that organization; Service validates the submitted recipe when reserving a Browser. Browser reads include physical `supports_stop` and `supports_viewer`, and current `provider_availability`, so App disablement removes new preparation and viewer admission without hiding Stop or Release.

| Operation                                                     | Required meaning                                                         |
| ------------------------------------------------------------- | ------------------------------------------------------------------------ |
| `create(allocation_id, recipe)`                               | Create under the stable Service allocation identity                      |
| `inspect(allocation_id, state)`                               | Find that allocation without creating, restarting or replacing it        |
| `stop(allocation_id, state)`                                  | Confirm runtime termination while preserving the allocation and profile  |
| `start(allocation_id, state)`                                 | Start a new runtime in the original retained allocation                  |
| `delete(allocation_id, state)`                                | Idempotently confirm termination, including uncertain creation           |
| `connect(state)`                                              | Borrow a browser-level Chromium CDP connection; closing disconnects only |
| `ensure_viewer(state, grant_id, episode=..., expires_at=...)` | Create or extend the same input grant toward an absolute UTC deadline    |
| `revoke_viewer(state, grant_id, episode=...)`                 | Revoke existing and pending input connections under that identity        |

Service supplies the durable, strictly increasing control episode to both viewer operations; each episode has one stable grant identity. An older episode cannot restore input or revoke a newer episode. Successful deletion fences late creation and pending viewer ensures under the allocation identity; an ensure cannot create or revive a terminated allocation. `ensure_viewer` is the single initial-grant and renewal operation: retries and out-of-order requests never duplicate or shorten a grant, and may read back an expiry already extended by a newer request. It never grants beyond the greatest requested absolute deadline or reopens an expired or revoked identity. Service compares returned expiry with its current durable control deadline, not a stale request's deadline, and never replaces a newer viewer observation with an older one. Successful revocation fences late and pending ensures under the grant identity and revokes all existing input connections. An adapter must establish those guarantees before advertising support; hiding a viewer button or merely rejecting new connections is insufficient. Errors distinguish not-dispatched, rejected, known and unknown outcomes and expose only classified codes. Rejected means a dispatched create was definitively refused without allocating a browser; Service may retry it or release the unallocated reservation. Unknown creates are never blindly retried or treated as absent. Protected state contains supplier connection details, never public metadata or model input.

Cloudflare Browser Run provides managed CDP sessions without retained-profile stop/start, file transfer or viewer grants. Its keep-alive is a supplier idle timeout, not an absolute expiry. The adapter can inspect or delete only a known supplier session ID; a lost create response leaves that allocation unresolved. A `closing` response does not confirm termination.

Credential rotation retains backend identity. Backend/account identity changes fail closed for existing Browsers, including cleanup; restoring the original account configuration is required to manage the original allocation. Disabled accounts refuse new use while retaining authorized cleanup.

Managed providers advertise file transfer only when they can stage authorized bytes in a private upload area and read completed tracked download identities without accepting arbitrary host/profile paths. Service `browser_files` uploads accept `asset:<asset_id>` references in `paths`: each asset must be unretired, readable in the Run's workspace and within its frozen authority and object size limit. Service stages the bytes, then applies the observed file-input reference under ordinary target/generation admission. Download inspection follows the same tab scope and publishes completed tracked downloads as workspace assets under Run `write` authority. Repeated inspection of the same Browser generation/download identity reuses one canonical publication across principals and concurrent calls, independently of the originating Run's lifetime; results expose asset IDs and metadata, never supplier paths. External CDP and unsupported providers refuse file transfer. Browser and Environment filesystems are independent; Harness UI's host-path semantics are unchanged.

## Managed display geometry

The Browser resource reports a measured `display_size`, `desktop_resize_available`, and a `geometry_revision` independent of general observation invalidation and resource version. Measurements belong to the current runtime generation; unmeasured dimensions are null. Retained runtimes and suppliers without the capability continue to work with display resizing disabled. Self-hosted Browser runtimes use private TigerVNC with RandR when available. The Browser image disables TigerVNC’s TCP listener, leaves its Unix listener private and unused, and enables RandR notices on its separate, per-grant x11vnc viewer; Environment desktop guests do not opt in. Kubernetes recipes can set `width` and `height` at creation.

`POST /browsers/{id}/geometry` accepts the current `generation`, `episode`, `mode` (`desktop` or `viewport`), and `size`. The authenticated controller needs an active viewer grant and control lease. Desktop mode changes the framebuffer exactly and maximizes the selected window when there is one. Viewport mode requires a selected page and uses its actual native CSS viewport, fitting a dynamic desktop to the settled window. Other windows do not constrain a human shrink. The response reports measured dimensions and fit status. A short transaction admits the operation and publication is fenced to its claim and generation. Guest resize verifies native grant identity and deadline and serializes against revocation. An unconfirmed human geometry operation releases its claim, clears unverified measurements, and advances the observation epoch. An active viewer retains control; an expired or revoked grant follows ordinary handback.

A worker `browser_resize` borrows the frozen selected page and an exclusive Browser permit through ordinary call admission. It may only grow the desktop. An unknown outcome releases its live permit and requires fresh observation before acting on the affected page. Handback includes the latest verified desktop dimensions when available. The Console viewer keeps local zoom separate from remote geometry. The control endpoint has no MCP admission.

## API and runtime

All paths below are relative to `/api/v1` and use [API scope and preconditions](10-api.md).

| Operation                             | Authority and result                                                                                                         |
| ------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `POST /browsers`                      | Workspace `run`; reserve managed identity, optionally prepare                                                                |
| `POST /browsers/attach`               | Workspace `run`; register external CDP identity, optionally verify                                                           |
| `GET /browsers`, `GET /browsers/{id}` | Workspace `read`; metadata only, no allocation; list omits deleted rows                                                      |
| `POST /browsers/{id}/prepare`         | Workspace `run`; converge on readiness                                                                                       |
| `POST /browsers/{id}/stop`            | Workspace `write`, Browser `If-Match`; borrower-safe retained-profile stop                                                   |
| `POST /browsers/{id}/release`         | Workspace `write`, Browser `If-Match`; borrower-safe release                                                                 |
| `GET /threads/{id}/browsers`          | Workspace `read`; ordered `items` and Thread `ETag`                                                                          |
| `PUT /threads/{id}/browsers`          | Workspace `run`, Thread `If-Match`; atomically replace all `items`, returning the ordered bindings and updated Thread `ETag` |
| `POST /browsers/{id}/takeover`        | Authorized browser control, Browser `If-Match`; optional body identifies viewport Thread                                     |
| `POST /browsers/{id}/renew`           | Current controller with `run`; generation, episode and optional lease duration; DB-only keepalive, no `If-Match`             |
| `POST /browsers/{id}/handback`        | Authorized browser control, Browser `If-Match`; explicit transition                                                          |
| `POST /browsers/{id}/viewer`          | Authorized controller; sensitive protocol, connection credentials, expiry and episode with `no-store`                        |
| `POST /browsers/{id}/geometry`        | Change measured geometry during the current controller’s episode                                                             |
| `WS /browsers/{id}/viewer/ws`         | Current self-hosted input grant and controller authority; same-origin binary relay                                           |

An empty plural replacement unbinds all Browsers. Binding, metadata and lifecycle management routes have explicit external MCP admission. Takeover, renewal, handback and viewer access remain direct HTTP control operations. Browser resources have no internal platform-operation admission. Provider accounts use the existing resource CRUD and credential rules under `/browser-providers`.

The control role performs bounded reconciliation for lifecycle, idle expiry, viewer revocation and control completion. Worker attempts borrow native clients; retained tool ownership keeps resources alive through late invocation completion. Existing outbox delivery and Thread advancement own notifications. No additional browser execution queue or Agent loop exists.

## Compatibility

The schema adds Browser provider/resource, binding, target ownership, selection, operation and blocked-registration tables, an ordered frozen Run selection, and the internal handback trigger/inbox/outbox kind. Browser source defaults to `managed`; provider IDs are nullable only for external sources. Control deadlines and active blocked-registration expiry may be null. Legacy Thread bindings keep position zero. Historical Run rows and Schedule occurrences keep their singular snapshots; reads normalize an existing singular Run selection to one binding and a missing one to an empty list.

Deployments coordinate control, worker and viewer-adapter upgrades before enabling browser workloads or external attachments; older readers cannot interpret the new closed-enum values. The provider interface uses `ensure_viewer` rather than a compatibility grant/renew pair. Application rollback or forward repair is preferred once Browser or handback facts exist; schema downgrade refuses to erase those facts.
