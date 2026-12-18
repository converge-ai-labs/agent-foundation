# Schedules

## Design Position

Harness UI WebUI owns scheduled prompt execution. A **Schedule** (`sch_…`) is a versioned definition for future firing. An **Occurrence** (`occ_…`) is one logical dispatch, including any exact continuation after suspension. **ScheduleOrigin** holds the Schedule ID, Occurrence ID, and name snapshot selected at Run admission. A subsequent rename or deletion does not change Run history or transfer authority to another Run.

## Targets

| Mode                                | Target                                                                                                                                                                                                                                                                                 |
| ----------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thread` (`self` in Agent tools)    | An ordinary root, the Coordinator itself, or Bot. The chat retains its existing lifecycle and receives scheduled turns through its ordinary root admission.                                                                                                                            |
| `new_thread` (`new` in Agent tools) | A fresh, independent root per admitted Occurrence. The Schedule resolves Project, Agent and Model at save and rechecks the resolved IDs and any Agent-creation policy before dispatch. Missing or disallowed resources pause the Schedule and fail the Occurrence as `target_invalid`. |

A Schedule retains its original target mode for its lifetime. An update proposing a different mode fails with `schedule_target_mode_immutable`. New targets may cross Projects. Agent tools default to the caller's Project or no Project for a projectless caller; an ACP Agent selects its Model. Workers, Live, Memory, Child and App-owned Threads cannot own Schedule tools or be existing targets. A Coordinator's new target is not a worker and cannot affect worker accounting or follow-up.

A generated root records both ownership IDs and stays out of chat lists, Pinned, Search, main Unread, Drafts, scoped sharing and Bot Notes. Its conversation, approvals, supporting views and follow-up remain available in the Schedule surface. Usage and Host activity still count it. Its owner is the Schedule: the ordinary fork, edit-to-branch, pin, archive, promote and delete operations do not manage it. Cross-Thread tools cannot address it.

## Timing and Bounds

`cron` accepts a numeric five-field expression of at most 256 characters. It uses the configured IANA time zone or the Host local zone; nonexistent civil times do not fire and repeated times can fire in both folds. `interval` uses an original UTC anchor with a minimum interval of 60 seconds. `once` selects one UTC instant. Preview and execution use the same rule calculator. An automatic one-time slot is exhausted even when skipped.

Recurring rules may stop at `expires_at` or after `max_runs` accepted timer deliveries. Whichever comes first completes the Schedule, including expiration while paused. Skips, manual dispatch and resumption do not consume the run limit. Agent-created or Agent-updated intervals require at least one of these bounds; owner forms allow an unbounded recurrence. Manual dispatch preserves the automatic cursor and cannot complete a one-time Schedule. A completed Schedule or unfinished work rejects manual dispatch with `schedule_busy` (`409`).

The active limits are 50 Schedules per instance and 10 per attached Thread. Missed slots coalesce to the latest due slot; an Occurrence beyond `max_lateness_seconds` (default 300, valid range 60–86400) is skipped as `missed_deadline`. Five consecutive genuine submission or execution failures pause the Schedule as `consecutive_failures`. Success and quiet completion reset the streak; skips leave it unchanged.

## Dispatch, Settlement and Recovery

Only the local automation owner sweeps and reconciles. A short transaction claims the timer against Schedule version, enabled status and its exact next time, inserts the Occurrence, and advances the cursor. Agent admission takes place outside the transaction. Each timer slot has a unique Occurrence and each Schedule allows one unfinished Occurrence. Ordinary existing roots reject overlap with running work, deferred decisions, persisted waiting Goals, unanswered external questions and queued follow-ups. An idle Bot admits a separate scheduled Run. A busy Bot without a pending human decision may accept that prompt by ordinary steering. Accepted steering records `succeeded` with reason `steered` and links to Bot; it neither attaches ScheduleOrigin to the other Run nor changes its tool authority. Rejected steering follows the overlap path. Ordinary Bot batches follow the same admission rules during a scheduled Bot Run.

A claimed Occurrence transitions from `dispatching` to `running` after admission. A suspended Occurrence retains its continuation digest and has no finish time. Admitting its exact response or recovery replaces the receipt without consuming another run slot. Terminal outcomes are `succeeded`, `quiet`, `failed`, `cancelled` and `skipped`. The Host persists the Run outcome independently of Occurrence settlement. Settlement compares the exact occurrence and receipt. Startup and periodic sweeps of the owning Host reconcile inactive receipts from durable Run and continuation evidence, including a decision checkpoint selected before the receipt status was saved. A verified restart handoff claims its original occurrence before the startup sweep. Work whose outcome cannot be established fails as `interrupted` without replay.

Quiet completion does not touch navigation recency, mark the Occurrence unread, or issue a completion notice. Scheduled execution omits the new-task summary reminder. Occurrence unread is an independent revision axis: acknowledgement marks a revision the owner has observed, not future changes. Generated Threads do not use ordinary unread state.

## Tool Authority

Native and outbound ACP share root-scoped Schedule tools. An eligible human-initiated root can list, create, update and delete locally owned definitions. Workers never receive Schedule tools. Automated Connector or heartbeat turns and guests lack interactive authority. A guest cannot steer a Run with Schedule tools.

Deferred and restart continuations retain the original admission's interactive eligibility. A Coordinator woken by an owned worker's report or lifecycle notice, and an eligible root woken by an asynchronous question reply, pending background tool completion or browser handback, inherit the root's recorded interactive eligibility. Only a batch consisting of owned worker messages and lifecycle notices can inherit eligibility through buffered Thread follow-up. Continuations with no recorded eligibility remain ineligible, and unrelated turns resolve their own authority.

A scheduled Run records no interactive eligibility. It can list only its originating definition, pause only that definition without editing other values, or delete that definition. It cannot create a Schedule (`schedule_mutation_disallowed_in_scheduled_run`). Those occurrence-scoped permissions transfer only to a verified continuation of the same Run. Structured questions in scheduled Runs use the blocking question flow; the reply belongs to that request rather than starting a detached turn.

## Deletion and Retention

Deleting a Schedule with dispatching, running or suspended work returns `schedule_active` (`409`) unless the owner supplies `stop_active=true`. Explicit stop directs the App that owns the exact running receipt to cancel it or closes the exact suspended decision without running the model or the tool. A busy Bot offer and its immediate settlement complete before a concurrent deletion, or deletion wins and the offer is suppressed. Deletion stops future triggers immediately. A Run can tombstone its own Schedule without stopping; the tombstone stays out of the list and cleanup waits for settlement. Deleting an attached Schedule preserves the ordinary chat. Archiving the chat atomically pauses its schedules as `target_archived`; deleting the chat discloses the attached count before deleting those definitions.

`webui.schedules.retention_limit` is 20 by default (range 1–500) and limits the newest terminal generated chats per Schedule. Retention uses the complete Thread deletion lifecycle and rechecks active work, suspension and unanswered external questions. It runs after settlement, on startup and after the setting is lowered. Skips do not consume chat retention. Terminal Occurrences without retained chats are bounded to the latest `max(200, retention_limit)` per Schedule.

## Owner API and WebUI

The owner-only API at `/api/schedules` exposes cursor-based list and history, creation, detail, versioned edits, deletion, previews, manual dispatch and revision-based read acknowledgement. The summary reports attention, running, unread and attached counts. A `schedule` summary hint invalidates current browser projections; persisted records remain authoritative.

The Workbench entry lists Schedules, and details link to their Run histories. The sidebar shows a dot for attention or active work. Common cron rules have localized cadence descriptions in the list, detail, and editor preview; complex rules display the expression. Generated runs open at `/schedules/:id/runs/:occId`; an Occurrence in an existing chat opens its existing Thread or Bot. Existing chat headers show attached Schedules and the next fire. The transcript identifies scheduled turns using their name snapshots; quiet scheduled turns begin collapsed. Settings → Chats exposes the retention bound. The owner surface follows the [WebUI display language](webui/04-workbench-interaction.md#localization).
