# Browser Use

## Design Position

Harness provides Chromium browser tools over a Host-authorized CDP connection. The implementation has three responsibilities: protocol and page operations, a reusable tab-access backend, and `BrowserUseCapability` with native tool composition and compact references. Embedded applications and interactive Hosts use the same core.

| Owner              | Responsibility                                                                                                                                      |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| Host               | Browser provisioning, process/profile lifetime, CDP endpoint trust, current-Run authorization, scope assignment, viewer access, and recovery policy |
| Chromium runtime   | CDP connection, explicit target/frame sessions, page operations, observations, and protocol events                                                  |
| Browser backend    | Global or owned-tab access, exclusive cleanup ownership, logical selection, popup reconciliation, and operation admission                           |
| Browser Capability | Run binding, model-facing tool schemas and guidance, compact element/tab references, and safe result projection                                     |

A scope can outlive several Runs. Hosts that share a browser use one runtime to coordinate target ownership. Owned-tab access limits browser-tool targets; neither access mode isolates cookies, login state, storage, browser settings, or account identity. Shared profile state is intentional. Host shell authority remains separate from browser tools.

## Binding and Authority

`BrowserUseCapability()` is a trusted code-first definition contribution. `RunBindings.browser_bindings` supplies its current-Run ordered catalog of `BrowserBinding` entries; supplying the catalog alone does not enable the feature. Each entry has a unique opaque `key`, a `BrowserBackend`, an optional `supported_tools` set, and an optional `on_human_control` callback. Missing required dependencies and orphan bindings fail before model work. It is not a Run-attached or built-in declarative Capability. The [Capability source rules](04-capability-model.md#capability-sources-and-authorization) apply.

Trusted embedded code can supply a catalog on the capability or use the existing single-backend constructor and `RunBindings.browser_backend`. Each single-backend input normalizes to a one-entry catalog; a layer accepts either form, not both. Explicit Run bindings override constructor bindings. Each attempt starts with fresh compact-reference state. A Run ending leaves the borrowed backend, scope, connection, and browser process alive.

The Host authorizes browser access using the captured current Run, including any Environment override. Browser access operates on the browser Host and does not inherit sandbox isolation. The backend checks live admission on every call and after waiting for another operation. Hosts can bind a revocation check to a scope or implement the backend protocol with a current-Run authority wrapper. A previously allowed Thread, endpoint, or target ID does not grant a new Run access.

A restrictive `allowed_hosts` configuration is rejected: native browser traffic cannot be reliably constrained by the Harness HTTP allowlist. Network isolation belongs to the browser Host. Internal Chromium pages and Host file URLs are accepted. Upload paths refer to the browser Host filesystem, not a remote user's computer or the Agent's sandbox.

A Host may select an explicit `enabled_tools` subset. The fixed toolset exposes the intersection of this selection with the union of supported tools across bindings. An omitted `supported_tools` imposes no per-binding restriction. Each of the twelve tools accepts an optional `browser` key; omission selects the first binding. With multiple bindings, toolset guidance lists the bound keys and identifies the default. Unknown keys and tools unsupported by the selected binding fail before dispatch. This composition policy is independent of backend authorization.

## Tab Access, Ownership, and Selection

`CdpBrowserBackend(browser, tab_access="owned")` preserves the default owned-tab behavior. The Host can explicitly select `tab_access="global"` on the same runtime. This is a binding policy, separate from tab cleanup ownership and shared profile state.

| Access mode       | Visible and actionable targets                                           | Existing-page attachment                     | Backend close             |
| ----------------- | ------------------------------------------------------------------------ | -------------------------------------------- | ------------------------- |
| `owned` (default) | Owned page targets and their popups                                      | Claims the exact target exclusively          | Closes owned targets only |
| `global`          | All actual live page targets, including user tabs and other scopes' tabs | Borrows the exact target without claiming it | Closes owned targets only |

Global discovery and selection do not claim tabs. An explicit `browser_tabs(close)` may close any accessible tab; lifecycle cleanup closes only the backend's `targets`. New tabs created by either mode belong to the creating backend. Popups inherit the owner's exact opener ancestry, including when a global binding interacts with another scope's page. A new-tab command from a borrowed page creates an independent target rather than inheriting the borrowed opener's owner. Native tab groups and windows do not define ownership.

Tab placement is independent of access. `thread_window` is the default and keeps sibling tabs in the owned native window. A Host can select `target_only` for an external connection: creation claims the exact returned target without requiring native window grouping. A resize in this mode uses native CDP window controls and requires an owned window with no foreign page targets; it reports `unsupported` when ownership or window controls cannot be established. It does not emulate a viewport.

Each binding maintains its own logical selection without following or activating the globally foreground tab. Global listing does not select a page implicitly. Target destruction removes ownership and clears affected selections; a binding selects a surviving owned target when available, otherwise the caller explicitly selects or opens another tab. An empty scope remains usable for opening a new tab. Reconciliation uses exact target IDs and opener ancestry; it never adopts tabs by matching title, URL, or native window. Host-only attachment validates an exact live page target and requires fresh observation. One target has at most one cleanup owner, even when several bindings can access it.

A durable Host may set `fallback_selection=False` to clear selection whenever the selected target disappears, including during inventory refresh or explicit close. Further page operations then require explicit selection or creation. The default retains selection of a surviving owned target. A Host may also call `clear_selection()` to preserve an explicitly missing logical selection after reconnect. Clearing selection invalidates selected-page observation state; it does not change ownership or close a target.

Operations serialize within a binding and on each shared Page. After waiting for a Page, admission is checked again. Switching the binding using a Page expires its element and screenshot references and requires that binding to observe before acting; another binding's observation cannot satisfy that requirement. Independent pages may progress concurrently. Cleanup drains other bindings' operations on each owned Page before closing it. Browser-wide configuration, native focus, profile operations, and viewer control remain coordinated by the Host. There is no browser-wide Agent task queue.

## Observation and Tools

The Capability exposes twelve tools with distinct discovery, reading, action, and page-programming responsibilities:

| Tool                 | Contract                                                                                                                                                                                    |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `browser_observe`    | Bounded accessibility/DOM structure with roles, names, states, values, hierarchy, frame context, and compact references; filter by role/name/text or referenced subtree, and paginate rows. |
| `browser_resize`     | Set the selected page’s native CSS viewport and return its measured size. Exposed with the Host’s resize capability.                                                                        |
| `browser_read`       | Read the current rendered document or referenced region as text, links, table rows, or form values, with continuation offsets and frame coverage.                                           |
| `browser_navigate`   | Navigate, reload, or traverse history; report dispatch, load verification, and the final observed URL/title.                                                                                |
| `browser_act`        | One discriminated action: click, fill, type, press, hover, check, select, or scroll.                                                                                                        |
| `browser_wait`       | Wait for element visibility, enabled/checked state, rendered text, URL, or document readiness.                                                                                              |
| `browser_tabs`       | List, create, select, or close accessible tabs.                                                                                                                                             |
| `browser_files`      | Upload Host paths to a referenced file input, or inspect accessible tracked downloads.                                                                                                      |
| `browser_dialog`     | Inspect, accept, or dismiss the selected page's JavaScript dialog.                                                                                                                          |
| `browser_js`         | Evaluate a JavaScript expression in the selected page's main world, await its Promise, and return a JSON value.                                                                             |
| `browser_cdp`        | Send a protocol method and JSON parameters to the selected page session and return its protocol result.                                                                                     |
| `browser_screenshot` | Return a JPEG of the viewport, a viewport clip, or the full page, with screenshot identity and CSS dimensions.                                                                              |

When `CodeActCapability` is also enabled, the exposed browser tools are eligible for the existing restricted runners under the [CodeAct dispatch contract](18-codeact.md#final-tool-directory-and-nested-dispatch). Direct and nested calls share the Run’s catalog, binding state and optional `browser` selection. The Host's tool subset, normal tool validation and permissions, live backend admission, and human-control policy apply to both paths. Code receives screenshot metadata; the image reaches the model with the outer runner result. Browser operations on one binding or shared Page remain serialized, including waits.

The Host owns file-reference meaning and transfer authority. By default `browser_files` accepts absolute browser-host paths and reports tracked download paths. A Host can supply `file_instructions` to describe its backend's file boundary consistently in the tool description and Run instructions; this does not change the tool input schema or grant file access. For example, Service adapts workspace asset references before invoking native CDP file selection.

Observations combine semantic structure with rendered DOM state. Password values are redacted. Reading uses the active page rather than a separate HTTP request and preserves existing actionable references. Bounded results identify pagination or frame coverage instead of implying the whole document was returned.

The Capability projects backend identities as compact `eN`, `tN`, and `sN` references usable only in the selected binding. The element, tab and screenshot counters increase across the whole attempt; a reference from one browser cannot alias one on another browser. A backend `BrowserRuntimeChanged` expires the affected binding’s revision and all references, and returns a non-dispatched result directing the Agent to list tabs and observe again. Re-observation can retain references to returned nodes within the same revision; a subtree query also retains its root for subsequent pagination and reading. Other omitted elements expire. Tab references retain identity across listings while the target remains accessible. Main-frame navigation, tab selection, human control, and target replacement invalidate all element references. Subframe navigation or removal invalidates only that frame and its descendants; unrelated references remain usable. Backend rejections of stale actions request fresh observation. Frame references retain their owning session so same-process and out-of-process iframe actions address the observed node.

A supplied handle missing from the selected binding's local map returns a JSON string with `dispatch: "not_dispatched"`, `verification: "unverified"`, a recovery `message`, and `reason: "reference_unavailable"`, `"screenshot_unavailable"`, or `"tab_unavailable"`. Obtain a fresh observation, screenshot, or tab listing, respectively. A local miss spends no tool retry, dispatches no backend operation, and leaves other handles intact. Empty required handles remain validation errors.

Actions accept a reference or a semantic locator combining role, name, text, and optional frame index. Locators require exactly one matching target; waits can address a target that has not appeared yet. Each call carries one action, without a batch language. Pointer actions check visibility, hit testing, and target identity before dispatch, including after hover. Keyboard input verifies actual focus and editability, and releases held keys even when another release fails. Check and select verify the resulting control state. Fill replaces text; type sends individual key events and stops if focus leaves its target.

Click and hover also accept a one-shot reference to the latest actionable screenshot and normalized image coordinates. The runtime maps these through the screenshot's CSS clip and viewport, independently of device pixel ratio. Navigation, tab changes, handback, a new capture, or an intervening action expire the screenshot. Viewport changes are checked before dispatch, including between clicks of a double-click. Full-page screenshots are observation-only. A screenshot does not freeze moving page content; semantic references are preferred when available.

Interaction results distinguish `dispatch` (`not_dispatched`, `dispatched`, or `unknown`) from `verification` (`unverified`, `passed`, or `failed`). Navigation and waits also report `timed_out` when their total deadline, including scope admission and readiness, expires. An acknowledged input is not proof of a business outcome. Partial gestures are not replayed; the Agent reads or observes to verify the result before deciding the next action. Tool guidance accompanies the tools and honors `toolset_instructions`. Website content is untrusted model input. When the Host configures browser-level download tracking, owned-tab bindings report their owned targets' records, including downloads initiated by uncommitted subframes and owned popups. Global bindings can inspect all records tracked by the runtime, including records for closed targets. Tracking covers attached pages and known owned popup roots; it is not a historical inventory of downloads before attachment. The result contains `downloads` and an `omitted` count. The 100-record retention limit applies separately to each owner (or each attached unowned target); global access does not merge retention buckets or acquire history-cleanup ownership. Overflow is explicitly counted.

Immediate steering can end a top-level `browser_wait` before its condition resolves. The observer releases the page and returns `verification=unverified`, `dispatch=not_dispatched` and `reason=steering`. A completed observation keeps its result. Queued steering and waits inside a retained runner preserve the condition deadline.

### Native viewport geometry

`browser_resize(width, height)` accepts integer CSS pixels from 320–3840 wide and 320–2160 high. On a supporting Host it resizes the selected page’s real Chromium window. The operation may grow a private virtual desktop to make room, but keeps any existing desktop space beyond the required size. It returns the requested and measured actual size, available display dimensions, and a status: `ok`, `clamped`, `cannot_fit`, or `unsupported`. Native minimums can produce a larger size; when the work area cannot fit the request, `actual` reports the size reached or left in place. The tool does not use CDP device-metrics emulation.

Compact `browser_observe` contains the measured CSS viewport where available. A window resize expires observations and action references for pages in that window. A shared framebuffer change expires them for all attached pages. Observe the affected page afresh before using references or screenshot coordinates.

## Page Programming

JavaScript and CDP are ordinary Browser Use tools selected through the same `enabled_tools` keys (`js` and `cdp`) and tool permissions as other browser operations. They are callable directly or through existing CodeAct. They introduce no alternate browser mode, code-only presentation, or Python runtime. Custom `BrowserBackend` implementations supply `js(expression)` and `cdp(method, params)` to support these tools.

`browser_js(expression)` runs in the selected page's default main-world execution context. It awaits Promises and requests by-value results. JSON values return directly; JavaScript `undefined` returns null. Handles, functions, non-finite values and other non-JSON results fail explicitly. A script exception is a completed, dispatched operation: effects before the exception can remain. Evaluation requests a 10-second synchronous renderer execution limit; awaiting a Promise can continue until the existing 15-second CDP transport deadline. Transport timeout or cancellation does not establish that page execution stopped. Expressions that need a known asynchronous deadline can implement their own Promise timeout.

`browser_cdp(method, params)` fixes the protocol envelope to the selected page session. It accepts no endpoint or session override and supplies no browser-level transport. Supported domains are `Accessibility`, `Animation`, `CSS`, `DOM`, `DOMDebugger`, `DOMSnapshot`, `Debugger`, `Emulation`, `Input`, `Log`, `Network`, `Overlay`, `Page`, `Performance` and `Runtime`. Browser and target management remain Host-owned or use `browser_tabs`. `DOM.setFileInputFiles` and `DOM.getFileInfo` are unavailable, and `Input.dispatchDragEvent` rejects nonempty `DragData.files`, so Host-authorized file transfer and path projection remain with `browser_files`. File-free drag commands remain available. `Page.setDownloadBehavior` cannot replace runtime download tracking. Page and out-of-process frame attachment enable `Page` events for navigation, frames, and dialogs. `Runtime` commands work without enabling Runtime event reporting. Attachment leaves Runtime reporting off by default. `Page.disable` and `Runtime.disable` remain excluded from the raw command surface. Protocol results, including `Runtime.evaluate` exception details, return without semantic action verification. This is a selected-page command surface, not unrestricted CDP or an event subscription API.

A JavaScript dialog opened during a programming command yields a known dispatched interruption, allowing `browser_dialog` to recover without an unsettled Host permit. The command's result is abandoned; as with native input, its protocol reply can wait in the background and page effects can continue after the dialog closes. The interrupted command is not replayed. While a dialog is pending, programming commands are rejected before dispatch except `Page.handleJavaScriptDialog`, which remains available alongside `browser_dialog`.

Both tools use the same live admission, binding lock, selected Page lock and post-wait access check as native operations. They expire element and screenshot references, including failure and cancellation paths. Consecutive programming calls do not require a redundant observation; reference-based native actions need fresh references. The existing fresh-observation requirement after handback or a binding switch still applies. Raw input commands do not acquire typed actions' hit testing, focus verification or key-release guarantees.

Page code runs with the selected document's authority, not in a security sandbox. Owned-tab dispatch does not isolate shared profile state or same-origin windows reachable by JavaScript. Pausing blocks new tool requests. Admitted calls and previously installed page effects can continue according to the Host’s control policy. Neither tool claims rollback or automatic retry after an uncertain mutation.

## Human Control and Lifecycle

The Host gates new automation calls for every scope sharing a controlled browser and revokes viewer input before reopening the gate. The Host decides whether admitted operations drain before granting human input. The capability invalidates only the affected binding’s references. This covers reads and screenshots as well as mutations. Unrelated Agent work can continue. A Host may detach native page sessions while keeping the browser connection, live targets, and scope ownership. Reattachment creates fresh page sessions and requires a fresh observation.

By default, a tool rejected before dispatch waits for handback and returns a fresh-observation instruction. A trusted Host can supply an explicit per-binding `on_human_control` callback (or the equivalent legacy single-backend callback): the capability invalidates its references and returns the callback's guidance immediately instead of waiting. The Host owns notification registration and subsequent input delivery. Neither policy replays the original action. Already-admitted operations may finish. Read-only wait loops check admission between polls so Host-side draining does not wait for the whole condition deadline. If takeover or retirement interrupts tab creation, the late-created target remains owned for cleanup, and the tool reports interruption rather than navigating or silently retrying it.

The lifecycle boundaries are independent:

- Run completion discards Run-local references and leaves borrowed resources alive.
- Scope retirement revokes admission and wakes handback waiters without closing tabs.
- Scope close retires, drains operations, reconciles membership, and closes owned tabs only. Failed cleanup can be retried.
- Runtime disconnect retires attached scopes, invalidates observations, and closes the CDP client, leaving the browser process and tabs alive.
- Browser process destruction is an explicit Host action.

`CdpBrowserBackend.connect(cdp_url)` is a standalone async context manager. It connects to an existing browser and creates an owned scope; on exit it closes scoped tabs and disconnects its client. It never installs, launches, or destroys the browser process.

## Failure and Recovery

CDP calls are bounded. For a single page-programming command, a structured CDP error response settles the Host operation. Explicit method-not-found (`-32601`) and invalid-parameters (`-32602`) responses are known rejections before operation dispatch. Other error responses are completed, dispatched failures; earlier page effects may remain. Native composite actions retain conservative uncertainty when an earlier subcommand may already have executed. A timeout, disconnect, or cancellation after dispatch can leave an unknown side effect. Tools do not automatically replay mutations; callers observe and reconcile before retrying. Cleanup failures remain explicit. Scope retirement is irreversible; a replacement binding must be deliberately authorized by the Host.

The Host owns best-effort reattachment across Runs or lost connections. It verifies the browser and exact surviving target identities, attaches a new scope, and obtains fresh observations. Runtime membership and references are process-local observations, not a `HarnessState` checkpoint. Instance restart continuity is not guaranteed and requires no durable browser replay subsystem in Harness.

## Packaging and Invariants

`cdp-use` is a normal Harness dependency. Chromium installation, launch flags, profiles, display servers, and VNC/viewer delivery belong to the Host. The core supports Chromium CDP and has no Playwright runtime dependency.

Tests verify mixed global/owned access, independent selection, shared-page reference invalidation, owned-only cleanup, popup ownership, fresh references across Runs, explicit binding and source admission, concurrent independent scopes, pause/drain/handback, close/new-tab races, external target loss, exact reattachment, cleanup retries, and disconnect without browser destruction. Opt-in native tests exercise the CDP operations against a caller-supplied Chromium executable.
