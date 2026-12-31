"""Enqueue tool completion hints without acknowledging Agent consumption."""

from pydantic import JsonValue

from a13n_service.infra.db import lock, now, transaction
from a13n_service.infra.outbox import Claim, Handler, settle
from a13n_service.runs import inbox
from a13n_service.runs.accept import advance
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import RunRow, ThreadRow, ToolExecutionRow
from a13n_service.runs.tool_executions.store import managed_inline, observation


def tool_results(runtime: Runtime) -> Handler:
    async def deliver(claimed: Claim) -> None:
        async with transaction(runtime.storage) as session:
            thread = await lock(session, ThreadRow, claimed.target["thread_id"])
            # The inbox FK also locks the origin. Match retained cleanup's Run → execution order.
            origin = await lock(session, RunRow, claimed.target["origin_run_id"])
            row = await lock(session, ToolExecutionRow, claimed.payload["execution_id"])
            current = await now(session)
            if row is None or row.expires_at is None or row.expires_at <= current:
                await settle(session, claimed, "delivered", error="result_expired")
                return
            if thread is None or origin is None or row.thread_id != thread.id or row.run_id != origin.id:
                await settle(session, claimed, "dead", error="invalid_target")
                return
            if await managed_inline(session, origin):
                # Even an already-claimed old notification cannot fork a managed inline Analysis.
                await settle(session, claimed, "delivered", error="inline_result")
                return
            if row.first_delivered_at is not None:
                await settle(session, claimed, "delivered")
                return
            external_notice = claimed.payload.get("external_notice")
            if thread.archived_at is not None or (external_notice is None and origin.cancel_requested_at is not None):
                # Late worker results from a stopped origin stay readable without waking the thread.
                await settle(session, claimed, "delivered", error="continuation_suppressed")
                return
            record = observation(row)
            payload: dict[str, JsonValue] = {
                "execution_id": row.id,
                "tool_name": record.tool_name,
                "status": row.status,
            }
            if isinstance(external_notice, str):
                payload["external_notice"] = external_notice
            size = inbox.payload_size(payload)
            if not await inbox.has_room(session, thread.id, runtime.settings.control, adding=1, growth=size):
                await settle(session, claimed, "deferred", error="inbox_full", retry_after=30)
                return
            if not await settle(session, claimed, "delivered"):
                return
            entry = await inbox.append_tool_result(session, thread, origin, payload)
            runtime.mailbox.notify(session, entry)
            thread_id = thread.id
        await advance(runtime, thread_id)

    return deliver
