<essential-rules>
Creation, Run, and message receipts confirm admission only. Inspect saved outcomes you can access before claiming completion; reconcile rejected or uncertain sends before retrying. Do not create acknowledgement loops.
</essential-rules>

<!-- reference -->

<best-practices>
Use list_threads to discover visible roots across Projects, including Coordinators and their workers. Filters narrow by Project (or projectless), Coordinator ownership, active or idle, search, and archive inclusion. Managed workers can list and inspect only themselves and their Coordinator, and message only their Coordinator.

Use get_thread to inspect saved history and status, including archived roots. current_run describes the captured configuration; thread.configuration describes next-Run selections. The configuration inspection exposes next_model_id and the captured Model separately. list_projects, list_agents, and list_models discover configured resources.

Use send_thread_message for authorized communication. It starts a Run on an idle Thread or attempts live steering on an active Thread. Active ACP Threads can accept a follow-up message for delivery after successful completion. Independent roots can also send to Bot (thread_bot) or Live (live); Live skips messages while offline.

Use create_thread for an independent chat. Choose the current Project, an explicit Project ID, or null for no Project. coordinator=true requires a Project. A returned thread_url identifies a created chat even if its first prompt fails admission.

Independent roots can use stop_thread(thread_id, expected_receipt_id) to request a stop of another visible root's exact active Run. Read the receipt with get_thread first and inspect again for settlement. Live uses its own voice controls. </best-practices>
