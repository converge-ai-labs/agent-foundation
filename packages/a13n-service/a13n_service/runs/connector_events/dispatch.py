"""Event-to-Inbox handoff: current authority, Event lock, native admission, one commit."""

from a13n_logging import exception_details, get_logger
from sqlalchemy import select, update

from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import conflict
from a13n_service.resources.connections.access import ConnectorConnection, resolve_connection
from a13n_service.runs import submission_errors, submit
from a13n_service.runs.connector_events import metrics
from a13n_service.runs.connector_events.tables import EventRow
from a13n_service.runs.connector_events.triggers.schemas import StoreOnly
from a13n_service.runs.connector_events.triggers.service import TARGET, account
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import Message, NewThread
from a13n_service.runs.search import retry_after_search_warmup, warm_for_text
from a13n_service.tenancy.authorize import WorkspaceScope

logger = get_logger(__name__)


async def dispatch(runtime: Runtime) -> None:
    async with short_session(runtime.storage) as session:
        ids = list(
            await session.scalars(
                select(EventRow.id)
                .where(EventRow.state == "pending", EventRow.due_at <= await now(session))
                .order_by(EventRow.due_at, EventRow.id)
                .limit(runtime.settings.connector_events.batch)
            )
        )
    for event_id in ids:
        await deliver(runtime, event_id)


async def deliver(runtime: Runtime, event_id: str) -> None:
    async with short_session(runtime.storage) as session:
        event = await session.get(EventRow, event_id)
        if event is None or event.state != "pending" or event.snapshot is None:
            return
        snapshot, workspace_id, version = dict(event.snapshot), event.workspace_id, event.version
        attempts = event.attempts

    async def deliver_once() -> None:
        target = TARGET.validate_python(snapshot["target"])
        if isinstance(target, StoreOnly):
            raise conflict("connector_event", event_id, "execution_target_required")
        await warm_for_text(target.instruction, runtime.settings.run_search)

        async with transaction(runtime.storage) as session:
            admission = await submit.prepare_submission(session, runtime, workspace_id, target.principal_id)
            event = await session.scalar(select(EventRow).where(EventRow.id == event_id).with_for_update())
            if event is None or event.state != "pending" or event.due_at > await now(session):
                return
            actor = submit.submission_actor(session, runtime, admission, workspace_id)
            if actor.kind != "service_account":
                raise conflict("connector_event", event.id, "service_account_required")
            scope = WorkspaceScope(event.organization_id, event.workspace_id)
            connection = await resolve_connection(
                session, actor, scope, snapshot["connection_id"], verb="run", registry=runtime.registry
            )
            if not isinstance(connection, ConnectorConnection):
                raise conflict("connector_event", event.id, "connection_changed")
            bound = account(runtime, connection)
            if (connection.provider.id, bound.account_ref, bound.correlation) != (
                event.provider_id,
                event.account_id,
                event.user_id,
            ):
                raise conflict("connector_event", event.id, "connection_changed")
            body = Message.model_validate(
                {
                    "delivery": "next_run",
                    "agent_id": target.agent_id,
                    "agent_revision_id": target.agent_revision_id,
                    "input": {
                        "content": [
                            {"type": "text", "text": target.instruction},
                            {
                                "type": "json",
                                "value": {
                                    "event_id": event.id,
                                    "event_type": event.event_type,
                                    "occurred_at": event.occurred_at.isoformat(),
                                    "data": event.payload,
                                },
                            },
                        ]
                    },
                }
            )
            request_key = f"connector-event:{event.id}"
            if target.mode == "new_thread":
                receipt = await submit.create_thread_in_transaction(
                    session,
                    runtime,
                    admission,
                    workspace_id,
                    NewThread(session_id=target.session_id, **body.model_dump()),
                    request_key=request_key,
                    retry_cold_search=True,
                )
            else:
                receipt, _ = await submit.submit_message_in_transaction(
                    session,
                    runtime,
                    admission,
                    workspace_id,
                    target.thread_id,
                    body,
                    request_key=request_key,
                    retry_cold_search=True,
                )
            event.state, event.failure = "submitted", None
            event.thread_id, event.inbox_id = receipt.thread.id, receipt.entry.id
            await session.flush()
            elapsed = (await now(session) - event.created_at).total_seconds()
        metrics.deliveries.add(1, {"state": "submitted"})
        metrics.latency.record(elapsed)
        logger.info("Connector event submitted to Inbox", extra={"event_id": event_id, "thread_id": receipt.thread.id})

    try:
        await retry_after_search_warmup(deliver_once)
    except Exception as error:
        transient = submission_errors.is_transient(error)
        reason = submission_errors.label(error)
        attempts += 1
        state = "pending" if transient and attempts < runtime.settings.connector_events.max_attempts else "failed"
        async with transaction(runtime.storage) as session:
            current = await now(session)
            changed = await session.scalar(
                update(EventRow)
                .where(EventRow.id == event_id, EventRow.state == "pending", EventRow.version == version)
                .values(
                    state=state,
                    failure=reason,
                    attempts=attempts,
                    due_at=submission_errors.retry_at(error, attempts, current) if state == "pending" else current,
                )
                .returning(EventRow.id)
            )
        if changed is None:
            return
        metrics.deliveries.add(1, {"state": state})
        logger.warning(
            "Connector event delivery failed",
            extra={
                "event_id": event_id,
                "reason": reason,
                "state": state,
                "exception_details": exception_details(error),
            },
        )
