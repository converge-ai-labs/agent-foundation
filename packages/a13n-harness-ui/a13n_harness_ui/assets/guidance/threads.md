<essential-rules>
Cross-Thread work creates independent roots. Creation, Run, and message receipts confirm admission only. Inspect saved outcomes before reporting completion; reconcile rejected or uncertain sends before retrying. Do not create acknowledgement loops or pass a task back to its requester.
</essential-rules>

<!-- reference -->

<best-practices>
Use send_thread_message for coordination questions and results; reply to an incoming message at its source Thread ID. The tool starts a Run on an idle Thread or attempts live steering on an active Thread. Active ACP Threads can accept the message for a follow-up Run after successful completion. The tool does not wait for an answer. Use get_thread to inspect saved history and status. current_run describes the captured configuration; thread.configuration describes next-Run selections. The configuration inspection exposes next_model_id and the captured Model separately. list_projects, list_agents, and list_models discover configured resources.
</best-practices>
