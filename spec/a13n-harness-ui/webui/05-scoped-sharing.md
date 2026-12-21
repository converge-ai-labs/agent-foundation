# Scoped Sharing

## Design Position

A sharing link grants browser access to a Project or a root Thread scope. Guests participate in the same Thread and execution as the instance owner. The App owns grants, scope checks and existing execution; the browser presents a focused guest experience. Instance API keys retain administrative authority.

Prompt guests are trusted collaborators. Their input uses the Thread's existing Agent, Environment and approvals. Prompt guests can steer Runs that do not carry [owner Schedule tools](../16-schedules.md#tool-authority). A sharing scope limits browser navigation and API access; it does not sandbox Agent execution or constrain cross-Thread tools. The share panel explains this authority before creating a prompt link. [Projects and Environments](../04-projects-threads-and-environments.md) retains execution ownership.

## Grant and Lifecycle

Each grant has a generated `share_id`, immutable `scope` (`project` or `thread`) and `target_id`, mutable `permission` (`view` or `prompt`), a creation timestamp, an optional expiry timestamp, and an optional revocation timestamp. At creation, omitting `lifetime_hours` selects 24 hours. The supported values are `1`, `24`, `168`, and explicit `null` for no expiry. Grant responses always include `expires_at`, with `null` for no expiry. The lifetime is fixed at creation. SQLite retains the grant and a digest of an unpredictable 256-bit bearer key, never its plaintext. Grants survive server restarts. A grant without an expiry remains active while its target is available and the grant is not revoked.

The owner can inspect active grants, change permission without changing the link, and revoke a link. Expiry and revocation are terminal. The key is returned only on creation; losing a creation acknowledgement does not trigger an automatic retry. The owner can inspect and revoke an unusable grant before creating a replacement. The open share panel revalidates on window focus and around finite grant expiry. The server’s active-grant list controls which links can be managed; the client clock only schedules revalidation. A confirmed active-grant read that omits the new grant retires its one-time copyable link.

Links use a fragment credential, removed before mounting network consumers. Guest credentials are retained separately from the instance key and never replace it. Ordinary request URLs, page metadata and logs contain no key. Host/Origin admission remains governed by [listener access](../05-runtime-subagents-and-surfaces.md#http-startup-and-access).

## Scope and Permission

Generated [Schedule roots and their children](../16-schedules.md#targets) are excluded from scoped Project and direct Thread sharing.

Thread access includes the selected root and its child execution lineage. A Coordinator target also includes its directly owned workers and their child execution lineages. The grant follows the current role and ownership, including workers created later and workers of a target promoted after creation. Directly sharing a worker exposes that worker and its lineage only; its `coordinator_thread_id` is null in guest views, and the Coordinator and sibling workers are out of scope.

Project access includes roots currently assigned to the Project and their child execution lineage, including roots created after the link. Moving a root out of the Project removes Project-granted access. A missing target makes the grant unavailable. Memory-maintenance, Live, and Bot Threads are not share targets.

Guest access reports `target_role` for a Thread target and null for a Project target. Its `title` is the Project name or the Thread’s authored title, falling back to its saved first input and then null. The Thread-scoped listing returns the target by default. Filtering by `coordinator_thread_id` pages through a Coordinator's unarchived workers in touch order. Thread grants require the filter to equal the target; Project grants require the filter to be in the Project and constrain the result to that Project. Project listings can use `independent_only` to omit workers; the two filters are mutually exclusive on a worker listing.

| Capability                                                                                        | View | Prompt |
| ------------------------------------------------------------------------------------------------- | ---- | ------ |
| Saved transcript and live output within scope                                                     | Yes  | Yes    |
| Thread attachments                                                                                | Yes  | Yes    |
| Thread context occupancy, usage totals and read-only effective Agent/Model display                | Yes  | Yes    |
| Same-Thread presence                                                                              | Yes  | Yes    |
| Unsent shared draft and editor presence                                                           | No   | Yes    |
| Upload, coedit, send and steer                                                                    | No   | Yes    |
| Create a Thread in a shared Project using its defaults                                            | No   | Yes    |
| Change Agent, Model, Environment or Project configuration                                         | No   | No     |
| Approvals, external results, cancellation and lifecycle management                                | No   | No     |
| Native Host Files, Git, Terminal, Browser desktop, Live, instance settings and sharing management | No   | No     |

Permissions apply on the server to finite requests and interactive connections. Guests enter an explicitly admitted API surface; existing administrative routes do not accept share keys. Child, operation and attachment identifiers are checked against their owning Thread rather than being treated as capabilities. Project creation ignores no supplied overrides: its narrow schema accepts only a create-only Thread identity and optional title.

Guest Thread metadata omits local roots, remote Device bindings and their working directories, default mount aliases, browser binding keys and any derived default browser, retained Git branches and Device display values, and Thread URL links and their observations (`url_links`). This redaction applies to list, detail, creation, and realtime Thread snapshots. Prompt execution continues to use the owner's existing selection, including Device browser bindings. Device browser status and lifecycle commands are owner-only.

Both interaction deadline extension routes are owner-only. Guests cannot extend a native decision or an in-Thread MCP/ACP input, even when their share allows prompts.

Realtime subscriptions authorize the requested root and never expose the instance-wide summary stream or participant directory. A guest sees presence only on authorized Thread pages. Incoming draft edits recheck prompt permission. Expiry, revocation and membership changes end ongoing guest delivery within a bounded connection revalidation interval; they do not cancel already admitted Runs. Permission downgrade disconnects write-capable draft participation and the browser refreshes its permission state.

## Browser Experience

Project scope appears in the header and in the accessible Project sidebar label. Thread-only links do not identify the parent Project. Sidebar rows show Updated time (touch time, falling back to creation time). Owner preferences for Branch, Link, and Host do not apply in a shared view.

The Thread header exposes **Share**, selecting the current Thread or its Project, permission, and lifetime, then presenting a copyable link with visible scope, permission, and expiry. Existing links can be edited (with a separate save action) or revoked without generating new keys. The Include and Send messages options explain when a Coordinator link covers its workers. Language switching follows the [workbench localization contract](04-workbench-interaction.md#localization).

Thread links open at their target. A Coordinator link adds a compact list with the Coordinator pinned above its workers when workers exist or a worker is selected. Project links open a welcome page and add a Project-local list, search, and (for prompt guests) **New thread**. The unfiltered Project list nests workers under expandable Coordinator rows; search includes matching workers directly.

The header and browser tab use the focused Thread's title or first saved input, with a localized fallback for an unnamed Thread. The Project welcome page uses the Project name. The subtitle identifies the grant scope and permission independently of the focused Thread; access details show the full scope name, permission, and a localized expiry time with time zone or a **Never expires** label. A missing Thread under a valid grant keeps its own recovery state and navigation. Unsupported shared paths provide a link back to the grant entry page.

Transcript Markdown links to known in-scope Threads open inside the same shared view. Only direct Thread paths or paths already under the current share qualify; links with a query or fragment, links under a different share, and owner links appear as text. Markdown heading anchors scroll to matching headings within the same message without changing the browser URL. Host file links and line anchors remain inactive.

Guests share the [listener recovery interaction](04-workbench-interaction.md#listener-connectivity-and-recovery) with a separate reachability lifetime verified through the current grant’s access route. A denied focused Thread rechecks its scope without replacing a still-valid grant. During an outage, Project guests can keep reading cached content but cannot create a Thread. An uncertain creation is checked by its reserved Thread ID without issuing a second create. A single creation notice appears beside the initiating control or in the active view. Navigation and permission downgrade clear settled definite failures; uncertain creation retains its reserved identity for reconciliation.

A link without a local credential asks the guest to reopen the original full link and sends no access request. A rejected key, expired or revoked grant, or missing target shows the sharing-unavailable state. Connectivity loss and a missing focused Thread under a valid grant have their own recovery states.

View mode shows a non-editable read-only composer shell with disabled input controls and no shared draft connection, keeping the Thread's Coordinator or worker identity, Tasks/Notes, context and usage status, and read-only effective Agent/Model summary visible. Prompt mode reuses the shared composer and submission/reconnect rules with the same read-only identity, status, and Model display, noting that the instance owner must answer approval waits. Guest auth, query state, and navigation stay isolated from any existing owner session so owners can preview guest links without signing out.
