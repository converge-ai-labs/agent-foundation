# Independent conversations

Enable `execution_control` to offer `create_thread`, `send_thread_message` and `interrupt_run`. The group is off by default, including in Composer. Its writes default to review. Pair it with `execution` for status and result queries and with the `platform-operations` Skill for this guidance. Workspace `run` permission and the current Run's captured authority both apply; tool selection grants no additional authority.

## Create and follow work

Select an authorized Agent ID and call `create_thread(agent_id=..., message=..., idempotency_key=...)`. An optional `agent_revision_id` pins the revision. Omit `session_id` to create a new Service Session; `title` and `labels` describe that new Session. Supply an existing `session_id` to add an independent Thread to it. Do not combine existing Session selection with new Session metadata.

Optional `environments` uses the normal initial mount schema: each item selects an existing `environment_id`, mount `name` and supported binding settings. Otherwise the selected Agent's environment defaults apply. The caller's conversation history, MCP headers and bot identity are not copied. This creates an independent Thread with no subagent parent or automatic result notification; use configured subagents when parent-child execution is needed. Bot-specific Work IDs are not Service Session IDs.

The receipt contains `session_id`, `thread_id`, `entry_id`, `entry_status`, `run_id` and `run_status`. It confirms submission, not completion. `run_id=null` means the entry has not been assigned. Use `get_inbox_entry` to follow assignment, `get_thread` for current/latest Run IDs, and `get_run` for Run status. Read output with `list_run_items`, then `read_content` for selected content. Return the actual IDs and current state to the user.

## Continue or interrupt

`send_thread_message` requires `thread_id`, `agent_id`, `message` and `idempotency_key`. Optional `delivery="steer"` may join a compatible active Run; `delivery="next_run"` queues for a later Run. The existing inbox policy determines assignment. A waiting Run still needs its normal approval or client-call resolution; sending text is not a resume operation. Archived Threads refuse new input.

`interrupt_run(run_id=...)` immediately cancels an accepted Run or requests a running Run to stop at a safe boundary. Inspect `status` and `cancel_requested_at`, then query the Run to confirm cancellation. Repeating an interruption is harmless. Completed, failed and waiting outcomes conflict. Cancellation stops automatic queue advancement until an explicit action continues the Thread. Interruption does not archive the Thread or establish a bot-specific persistent pause.

## Retry and reconcile

Keep the original `idempotency_key` and every submitted argument when retrying creation or message submission after an unknown outcome. The existing principal/workspace idempotency scope returns the same entry; changing arguments with that key returns `idempotency_key_reused`. Do not generate a new key to retry the same intended submission. Replayed receipts reflect current assignment and state, so they can differ from the first receipt. Current permission is checked before replay.

Other unknown writes still require their own reconciliation rules. No tool creates a bare Session or Run, forks or resumes a Run, or manages persistent bot pause state.
