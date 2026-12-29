<essential-rules>
Creation, Run, and message receipts confirm admission only. Inspect saved outcomes you can access before claiming completion; reconcile rejected or uncertain sends before retrying. Do not create acknowledgement loops.
</essential-rules>

<!-- reference -->

<best-practices>
Use send_thread_message for explicitly requested communication with an accessible Thread. The tool starts a Run on an idle Thread or attempts live steering on an active Thread. Active ACP Threads can accept the message for a follow-up Run after successful completion. The tool does not wait for an answer. Use get_thread to inspect saved history and status. current_run describes the captured configuration; thread.configuration describes next-Run selections. The configuration inspection exposes next_model_id and the captured Model separately. list_projects, list_agents, and list_models discover configured resources.
</best-practices>
