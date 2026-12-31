# Collaborative Conversations

## Design Position

Collaboration combines awareness of participants' current pages with shared work on those pages. Page presence describes where people are looking; shared prompt editing merges changes to one root Thread's input. Neither changes another participant's navigation or turns the conversation transcript into a jointly editable document. The App owns mutations and acceptance; browser replicas and synchronization delivery are not execution authority.

Pair prompting means multiple participants editing the same prompt, not submitting independent personal drafts to a shared transcript. One root Thread provides shared conversation context, editable input, and current execution presentation.

Collaboration is scoped to one running server instance. Opening the same data root in several independent App processes does not create a distributed collaboration server or share their current operation receipts.

## Shared Values and Authority

| Value                | Meaning                                                                       | Authority and lifetime                                                 |
| -------------------- | ----------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| Shared draft         | Editable text, attachment references, and composer Run choices for one Thread | Current saved CRDT state, separate from continuation                   |
| Submitted input      | Definite immutable content selected for one submission                        | Existing root admission and captured input boundary                    |
| Page presence        | Display profile, current page/focus, and foreground/background participation  | Transient App state, not an account, permission, or navigation command |
| Editor presence      | Cursor and selection relative to a specific shared draft                      | Transient state associated with that editor, not CRDT document content |
| Operation receipt    | Exact current-process execution/control correlation                           | Existing root-operation authority                                      |
| Conversation history | Inspection of selected continuation and current live output                   | Existing transcript/checkpoint and live presentation contracts         |

Instance-key participants and [prompt guests](05-scoped-sharing.md) see one shared draft and can edit it concurrently. View guests observe saved messages and live output without joining the draft. Guest page presence exposes only their authorized current conversation, not the instance directory. Edits merge rather than replacing the entire document with the most recently received browser text. The UI shows collaborator names, cursors, and selections without forcing participants to share navigation or scroll.

Names and colors identify collaborators for interaction and attribution; they are not verified identities. Input submission, approval, cancellation, steering, and other shared controls identify their originating participant where available, without fabricating Agent tool messages for human actions.

## Create-Only Conversation Identity and New Draft Promotion

The existing Thread creation API accepts an optional `thread_id` in the canonical `thread_` plus 32 lowercase hexadecimal format. The legacy `thread-` plus 32 lowercase hexadecimal shape remains accepted permanently under the [shared identity convention](../../data-conventions.md#object-identity). Omitting it retains server-generated identity.

Creation is create-only, not an upsert or a permanent request cache. The storage transaction rejects an existing identity without replacing its configuration, title, or initial state. Concurrent requests for one identity can create at most one Thread. A client receiving a conflict or uncertain result reads that exact identity; it never silently allocates another one. Current mutable Thread fields are not interpreted as an immutable creation-request receipt. Thread creation remains separate from prompt admission and starts no Run.

Owner WebUI new-chat composition starts as a blank, per-intent entry at `/new`. Edits and settings for substantive input are saved synchronously to listener-scoped, per-tab storage until acknowledged. An online text draft materializes after 1.5 seconds of remaining nonempty; deleting all input cancels the timer. Adding a file starts materialization immediately so it can be uploaded. Hiding the tab, losing window focus, or leaving the editor flushes nonempty local input while connected. A flush after navigation stays in the background. Local file bytes remain in the tab until uploaded.

Materialization creates an independent draft (`draft_` plus 32 lowercase hexadecimal) and replaces the editor URL with `/drafts/<draft_id>` without remounting it. It shares text, options, presence, and uploaded attachments through the existing Yjs protocol. Configuration (`defaults`, Coordinator intent or owner, ACP options) stays local until creation and then uses versioned `PATCH` with explicit conflict detection. When all editors detach from an unconverted, empty draft, the App cleans it up after a brief grace window.

Send on a text-only local draft can bypass materialization if no draft creation has begun. The browser creates a Thread with the same hexadecimal suffix and the selected configuration, then submits the local capture's ordered parts and mode without a shared-draft capture. Only an acknowledged creation starts submission. On conflict or uncertain creation the browser reads that Thread identity and offers its existing conversation without replaying Send. An acknowledged submission consumes only the local capture. If creation succeeded but submission did not, the composer carries retained input and submission feedback into the saved chat. An uncertain acceptance keeps the local capture and source ID in per-tab storage until matching history confirms acceptance or the user explicitly allows a new Send.

Promoting a new draft (`POST /api/new-drafts/{draft_id}/promote`) atomically creates at most one Thread, hands off the draft's exact CRDT state and incarnation identity into `webui_draft` along with its bounded ready attachments, marks the draft converted (`converted_thread_id`), and notifies connected peer editors with a terminal redirect frame. Promotion is idempotent and returns whether the caller won creation (`created_now`). Only the single winner proceeds to ordinary prompt submission on the created Thread. The App accepts the handed-off draft capture before any editor connects to the Thread; persisted drafts retain this behavior when their live room is unloaded. Concurrent callers, reconnecting clients, and peer devices observe the converted Thread and navigate to it without replaying submission, preserving any unacknowledged local edits via the handed-off CRDT incarnation. Explicit discard deletes only an unconverted draft and its staged files, never a converted Thread.

## Page Presence and Personal Focus

Page presence runs across the authenticated workbench independently of drafts and native computer sharing. The App owns the participant directory; clients report their current view and consume detached directory and same-page projections.

- **Identity:** A live participation ID identifies one browser tab in the current App lifetime. Display names and colors are user-supplied attribution; separate tabs stay distinct even with identical names. Reconnect registers a fresh participation ID and reports the current page.
- **Page targets:** A target identifies a workbench area and semantic resource (root Thread, Project settings, configured resource, or native file/diff/terminal view) using App projections. Unsupported or missing targets show as unavailable.
- **Same-page and activity:** Participants share a page when their area and resource match (layout, scroll, and display preferences are personal). Visible focused tabs report foreground participation; hiding or losing focus reports inactive. A hidden installed WebUI disconnects immediately; an ordinary hidden tab disconnects after 15 seconds. Page suspension or navigation away bypasses that grace period. Disconnect clears membership; the WebUI rejoins when it returns to the foreground with network access. Transport loss clears membership within the bounded loss-detection interval. Opening a collaborator's location is an explicit personal navigation action.

## Shared Mouse Pointers

On the same conversation page, participants opting into pointer capability over their per-tab presence connection see named, color-coded mouse pointers over the shared composer and loaded saved transcript entries (relative to matching visible surfaces only; clipped/covered surfaces show no pointer). Positions are coalesced in memory, broadcast only to other foreground participants on the same conversation, and cleared on navigation, focus loss, disconnect, or short idle expiry. Legacy clients continue receiving directory frames only.

## Editor Presence and CRDT Scope

One logical shared composer holds prompt text, attachment references, and transient Run choices (including `Goal` and `Worktree`). Content and options use separate CRDT documents stored atomically in one row: prompt guests edit and receive content only (any options update from a guest is rejected); instance-key participants edit and receive both. Model, model controls, and Environment selections use Thread configuration; Agent, Project, and Coordinator changes use Thread operations; unsaved popup edits, local upload bytes, annotations, and presence stay local or transient.

Editor presence reports relative cursor/selection positions rendered via the CRDT library. Blurring the editor or 30 seconds without local interaction clears the selection report; the server expires unrefreshed reports after 30 seconds, and browsers clear peer cursors when draft delivery stalls. Page presence, editor presence, and draft documents remain independent state owners.

## Unsent Input Discovery

The App exposes a content-free index of nonempty existing-Thread shared drafts independently of editor membership. Authenticated `GET /api/drafts` returns `thread_id`, `draft_id`, and `unsent_since` for each existing nonempty room. Reading this index never creates a room, joins an editor, changes Thread navigation recency, or starts execution. Thread metadata and archive state remain on the ordinary Thread lookup APIs.

Separately, owner-only `GET /api/new-drafts` lists active unconverted nonempty pre-Thread drafts with their scope (`project_id`, `coordinator`, `coordinator_thread_id`), `config_version`, sanitized single-line `preview_text`, `attachment_count`, `unsent_since`, and timestamps so the sidebar and Drafts view can present them without loading full CRDT documents.

A draft is nonempty when it contains non-whitespace prompt text or selected attachments, including pending or failed uploads. Dormant inline attachment registry entries retained for undo do not count. `unsent_since` records the latest empty-to-nonempty transition and does not change on subsequent typing or presence updates. Validated transitions between empty and nonempty, as well as new-draft creation, scope changes, promotion, and discard, publish a `draft` summary invalidation (carrying `thread_id` for existing Threads or `draft_id` for pre-Thread drafts). Rejected edits leave the index unchanged.

The browser discovers rooms on initial load and summary reconciliation without opening every editor. Current editor content and unacknowledged local edits provide immediate reminders; a clean detached replica does not override newer room discovery. Reminders describe shared input, not private participant ownership or accepted execution queues. The index reads saved metadata without loading CRDT documents and survives browser reload and App restart under the draft retention contract. A replaced or expired draft still requires explicit rejoin/recovery before merging a retained browser replica.

## Goal Submission Mode

The shared composer exposes a per-submission Goal toggle for new and existing root conversations. Its `normal`/`goal` selection belongs to shared composer options, independently of Thread configuration. The browser-local pre-Thread draft also restores this selection and defaults older drafts to `normal`.

After preparation and synchronization, Send captures content and choices together without an intervening await, then passes the immutable mode to ordinary root admission. Confirmed acceptance consumes only the captured Goal assignment; a concurrent new mode selection survives. Rejected and unknown submissions never resend automatically. Steering has no Goal-mode field. The toggle is unavailable while submission is preparing, pending/unknown, or the conversation cannot admit a new Run.

The `/` picker distinguishes local **Mode** and **Action** entries from **Agent** commands and **Skill** references. The local modes are `/goal`, `/worktree`, and `/coordinate`; selection or locally typing the separator stages the mode without sending. Explicit Send can normalize a locally authored mode prefix before the draft is captured. During an active, waiting, or suspended Goal, `/goal` is an **Action** that opens Goal inspection and preserves trailing draft text. `/clear` opens the clear-context confirmation on explicit activation, and `/btw` opens a side question only in an existing chat. Local command handling preserves literal unknown commands and paths, and collaborators cannot change owner options by editing shared text. Goal Send requires nonblank authored text before promotion or Thread creation.

During a live Coordinator wait, normal Send preserves the Goal. If a shared draft stages Goal or Worktree, an inline notice names the staged mode and blocks Send and its shortcut. **Clear draft mode** explicitly clears that shared option. Ending the current Goal leaves the staged option and unsent text intact for the next send. The composer prevents Send or mode changes while the cancellation request is pending.

A lightweight Goal entry sits on the work-inspection row above the composer (following any Coordinator or Worker identity) and consumes the App's optional live/saved [Goal projection](../05-runtime-subagents-and-surfaces.md#goal-execution). It replaces the duplicate generic working indicator while visible. The entry shows the current phase, with the additional-check number during checking; terminal states show the outcome without a count or completion percentage. It remains while the current or most recent execution is a Goal and disappears when an ordinary execution clears that projection. Selecting the unsent composer Goal toggle alone does not create an inspection entry.

The Goal popover shares the strip's single-open inspection behavior. Its compact header pairs the title with the current phase badge; a concise status callout appears only for substantive or actionable states (input required, waiting for workers, blocked, restore-audit required, verified completion, or incomplete terminal outcomes), omitting repetitive copy during normal execution. Below it sit the objective preview (**Read full objective** opens the Goal document in Preview when clamped text overflows), the revision and delivery status, the captured check budget, and observed token totals (showing a pending or unreported state instead of zero totals before usage is recorded). Long content stays within the viewport, and phase changes preserve the open popover and focus. Terminal failures and exhaustion remain unverified; verified completion identifies the same Agent as the verifier. Work artifacts and prose conclusions remain in the conversation rather than being copied into this execution summary. For an incomplete outcome where a new Run is permitted, **Use objective in composer** appends the objective without overwriting the draft and selects Goal mode; it does not submit or resume the old budget.

The owner can open **Edit objective** in a right-side document drawer for working, checking, auditing, waiting, and suspended Goals. The drawer retains the authored draft and its captured Goal identity, base revision, and selected continuation across live updates and reconnects. **Preview** renders the current Markdown draft; read-only entry opens in Preview. Closing a dirty drawer requires an explicit discard. The saved objective revision and the Agent's received revision remain separate from local unsaved changes.

**Save** applies on the next eligible request. For a waiting Goal, the primary **Save & notify** action wakes the Coordinator; **Save only** keeps it waiting. The platform save shortcut invokes the primary action. A newer revision or a save conflict pauses saving and preserves the draft. **Review latest** compares the saved objective and the draft; **Edit latest** adopts the latest revision and keeps the previous draft available to copy. A terminated or replaced Goal remains copyable without admitting edits. In the transcript, completion and blocker markers are neutral Agent reports; the Goal phase is the authoritative outcome.

The waiting popover explains how the Goal continues and identifies paused automatic follow-up. Owners can choose **End Goal**, independent of the close control. This uses the same operation as the composer; it captures the selected continuation at activation. A conflict or unknown outcome refreshes Thread detail without repeating the command.

Only a matching live receipt can override the saved Goal projection; an old terminal receipt cannot restore a cleared Goal. Motion requires current preparing/running activity and respects reduced-motion preference. The entry stays intact when the inspection strip wraps on narrow screens.

## Editing, Synchronization, and Submission

Browsers share one logical composer per root Thread, persisted under the [storage boundary](../03-local-storage-and-recovery.md#shared-browser-drafts). The CRDT library owns document merging; the App owns validated publication, membership, and delivery. Acknowledged sync persists editing state across server restarts. Saved options carry transient mode and prediction. Legacy Model and Environment keys remain valid in stored or mixed-version CRDT updates; they are not projected or promoted into Thread settings.

- **Inline attachments:** Authored text and attachments share one ordered editor surface. Attachments are atomic identities (un-cropped thumbnails for raster images with full-size preview; labeled chips for other files; upload errors visible; pending/failed uploads block submission until resolved or removed). Removing a token leaves Thread bytes intact, and a bounded dormant registry supports undo while only live occurrences count as selected. Live and saved transcripts render attachments in authored order. Clicking a non-image draft or transcript attachment opens a right-side preview drawer that renders bounded text/code, Markdown, isolated SVG, local documents (PDF, spreadsheets, slides), and audio/video with one-click download, copy, and collapsible source and model-visible disclosures; oversized or unsupported files skip eager byte fetches and offer direct download.
- **Composer clipboard:** Copy and cut preserve selected text and complete attachment occurrences in authored order. Pasting into the same draft reuses its attachment identities. Another draft in the same Thread can reuse uploaded handles; pasting into a different Thread imports the bytes under the destination’s current access and stages a new attachment. New chat keeps imported bytes in the tab and uploads only on Send. Browser-local clipboard files are available only in the originating tab for a bounded time; uploaded files can be pasted across tabs while the browser retains the internal format and the destination has access to the source. Paste resolves all source attachments before making one undoable edit. If source resolution or attachment limits prevent the paste, the selection stays intact and the composer explains how to recover. Uploads to an established Thread use the usual pending and retry states after insertion. Cut preserves the selection when the clipboard cannot describe all selected attachments.
- **Chat configuration:** Composer Environments and Chat Details edit the same versioned Thread settings. Agent and Native Model control choices save immediately in the Composer; Environments stages edits until Save. Active Runs retain their captures. A conflict preserves staged edits for explicit review; immediate selections refresh and require a new choice. Unknown configuration outcomes require a fresh read before retry.
- **Send, Steer, and draft capture:** HTTP submission requires ordered text/attachment `parts` and accepts an optional correlation `source_id` (`input_` + 32 lowercase hex, plus legacy `input-`). Send and Steer accept an optional `draft` capture (`draft_id`, `update_base64`, plus owner `options_update_base64`); the App validates the room incarnation and verifies all captured edits have synchronized before admission. After acceptance, the App consumes only the captured text, attachment occurrences, and (on Send) Goal assignment—preserving concurrent uncaptured edits and rejected drafts.
- **Optimistic preview and reconciliation:** Native submissions echo in the initiating tab as preparation starts. ACP Send stays muted until authoritative prompt history arrives. ACP Steer keeps input in the composer while admission is pending. Positive admission reveals a private preview tied to the operation receipt. Only an exact `source_id` in live or saved input confirms it. After the operation ends or changes, an unmatched preview remains privately copyable as unconfirmed without changing the shared draft. Rejections retain input. Unknown outcomes require explicit recovery without automatic retry. Selected file/diff context captures reviewed bytes/baseline immediately so later disk edits leave submitted context unchanged.

The owner and prompt-guest WebUI request native unload confirmation when leaving would lose meaningful composer input or an unresolved submission state. This covers unacknowledged shared input, retained input from a replaced or expired draft room, pending or unknown submissions in existing chats, and New chat input or submission state that could not be saved in browser storage. Selected files whose bytes are still local and tab-scoped reply quotations also trigger confirmation, even if the rest of the draft is saved. Empty or whitespace-only input, recoverable saved drafts, and active Runs alone do not trigger the composer guard. The browser controls whether the dialog appears and may require prior interaction.

## Independent Delivery and Reconnect

| Concern                          | Browser delivery                                                   | Authoritative state                              |
| -------------------------------- | ------------------------------------------------------------------ | ------------------------------------------------ |
| Current page and editor presence | Authenticated interactive updates and current membership snapshots | Current App participation only                   |
| Shared composer                  | Authenticated bidirectional CRDT synchronization                   | Current bounded persisted composer               |
| Thread execution and history     | Focused realtime channels plus detached history queries            | Existing Run observations and saved continuation |

A Thread observation update or reset does not reset the composer, or change the participant's page. A draft update does not append an assistant message or alter saved history. The frontend keeps these state owners independent of component rerendering. There is no global ordering or transaction across realtime observation, interactive delivery, and HTTP acknowledgements; submission has its own explicit completion boundary.

After a page reload, the browser reestablishes presence, reloads saved history, and rejoins an available draft independently. A presence snapshot is not proof that all Thread events have been received.

## Shared Execution and Decisions

All participants observe the same root operation, child activity, pending requests, and resulting decisions through App projections. Multiple subscribers do not start additional Runs.

Approval or question responses target the exact pending request/continuation. Competing responses cannot both resolve that same request; a stale response receives a conflict or already-resolved result and refreshes current state. Cancel and steer target the exact current receipt and cannot accidentally affect a later Run.

### Decision Forms

The browser renders all three App decision kinds: structured questions, tool approvals, and external results. Approvals show available target, reason, risk, and arguments, with generic presentation for tools without a dedicated view. Shell approvals use the stable tool identity in advisory approval presentation metadata (with a read fallback for saved older metadata) to show the command, working directory, selected mount, and review assessment. Environment argument previews show variable names rather than values. Review text is inert text, not executable markup; internal approval bindings are not user-facing evidence.

A single approval exposes direct **Approve once** and **Deny** actions with an optional denial reason. Replacement arguments require the explicit App capability and a complete JSON object. Mixed or multiple requests retain local selections until the entire batch is answered and explicitly submitted together. No action is preselected. External results require explicit valid JSON, including explicit `null` when intended; an empty editor is not a result and does not execute an external tool. Existing omission and override restrictions follow the [App decision projection](../05-runtime-subagents-and-surfaces.md#root-deferred-response).

Submitted decisions are disabled while pending or accepted. Unknown acknowledgements are disclosed without replay; conflicts refetch the authoritative request. An accepted response receipt is not evidence that the tool executed or its result was saved. Browser deadlines remain advisory under the App-owned timeout contract.

Execution continues independently of browser presence. A browser may close its subscription without cancelling the Run. Reopening the Thread obtains current App state and resumes supported live delivery; retained checkpoints, not browser transcripts, authorize continuation.

## Failure and Reconnect Behavior

| Event                                              | Observable outcome                                                                                                                                           |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Browser transport disconnect                       | Presence becomes unavailable; no automatic prompt submission, cancellation, or tool-input replay                                                             |
| Reconnect to the same instance                     | Synchronize the current persisted draft and query current operation evidence                                                                                 |
| Live cursor no longer usable                       | Follow the owning stream reset/snapshot contract, not fabricated replay                                                                                      |
| Another participant submits while edits arrive     | Preserve edits not captured in the submitted version; never blindly clear newer content                                                                      |
| Admission fails or Thread is busy                  | Report rejection and preserve the draft; do not silently queue a root operation                                                                              |
| App restarts with the same data root               | Reload selected continuation and the saved shared draft with its identity and content; presence, operation receipts, and execution control do not carry over |
| Post-restart submission outcome is not established | Show uncertainty and require deliberate action; do not submit text automatically                                                                             |

While the listener is checking or unreachable, editors retain local text, composition, and newlines. Send, Steer, Stop, and Run retry enforce the same reachability guard for buttons and keyboard dispatch. A preparation interrupted before admission preserves its draft.

On [verified listener recovery](04-workbench-interaction.md#listener-connectivity-and-recovery), observe pending outcomes by their existing identities. A positive matching receipt or live/saved input source establishes an uncertain submission; matching text does not. Stop observes the exact receipt and enables explicit retry only after a fresh running or preparing status for that attempt. Bot delivery, Coordinator promotion, and reserved New Chat identity reconcile through reads without replaying the mutation.

Uncertainty is not proof of rollback. A provider or tool operation might have taken effect even when no terminal result was saved.

An accepted Send that is not yet part of the selected history appears as the original prompt in the conversation, including after a reload. It is separate from the shared draft and remains available until its input commits, it is replaced by another human Send, or the context is cleared or rewound. Copy and Restore work on the original authored text and retained attachments. Restore fills an empty composer; Append adds to the current content without replacing concurrent edits or sending a turn. When available, Retry admits the original prompt without reading or clearing the draft.

## Invariants

01. Collaborators edit one draft per root Thread, not independent per-browser prompts.
02. A shared draft, a submitted input snapshot, and a continuation checkpoint are distinct values.
03. Editing synchronization alone cannot start execution.
04. Send uses existing root admission; CRDT synchronization adds no execution authority.
05. Submission does not erase uncaptured edits or silently replace selected context with newer file content.
06. Saved shared draft identity and content survive process restart within the same data root. Presence and operation receipts are process-local. Draft recovery never authorizes automatic execution.
07. Presence does not grant different permissions or establish verified identity.
08. Shared control decisions use existing exact-receipt and exact-continuation authority.
09. Page presence works without a draft and never changes another participant's navigation.
10. Background tabs are not presented as confirmed foreground attention; duplicate names are not merged into verified users.
11. Thread observation resets and draft synchronization cannot overwrite one another's state.
