"""Workspace-authorized settlement of ownerless requests and execution cancellation."""

import hashlib
import json
from typing import Annotated, Literal

from a13n_harness import format_external_completion_notice, validate_external_result
from a13n_harness.tool_execution import ExternalExecutionState, StoredToolExecution
from a13n_harness.tool_execution_payload import ToolExecutionPayload
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, invalid
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import ThreadRow, ToolExecutionRow
from a13n_service.runs.threads import get_thread
from a13n_service.runs.tool_executions import views
from a13n_service.runs.tool_executions.store import cancel_row, external_state, notify, observation, settle_external
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal


class SuccessfulResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["succeeded"]
    value: JsonValue


class FailedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["failed"]
    error: str = Field(min_length=1, max_length=2048)


type Response = Annotated[SuccessfulResponse | FailedResponse, Field(discriminator="status")]


def _require_responder(actor: Principal, external: ExternalExecutionState) -> None:
    if external.kind == "ask_user_question" and actor.kind != "user":
        raise ServiceError("forbidden", "Only a user can respond to or dismiss an asynchronous question")


async def _target(
    session: AsyncSession,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    execution_id: str,
    *,
    lock: bool = False,
) -> tuple[ThreadRow, ToolExecutionRow, ExternalExecutionState]:
    await workspace_scope(session, actor, workspace_id, "run")
    thread = await get_thread(session, workspace_id, thread_id, lock=lock, history=False)
    if thread.archived_at is not None:
        raise conflict("thread", thread_id, "archived")
    row = await views.execution_row(session, thread.id, execution_id, lock=lock)
    external = external_state(row)
    if external is None:
        raise conflict("tool_execution", execution_id, "not_external")
    _require_responder(actor, external)
    return thread, row, external


def _replay(row: ToolExecutionRow, response: Response, key: str) -> views.ExecutionView:
    if row.status == response.status and row.result_ref is not None and row.result_ref["key"] == key:
        return views.view(row)
    raise conflict("tool_execution", row.id, "already_settled")


async def respond(
    runtime: Runtime, actor: Principal, workspace_id: str, thread_id: str, execution_id: str, response: Response
) -> views.ExecutionView:
    async with short_session(runtime.storage) as session:
        _, row, external = await _target(session, actor, workspace_id, thread_id, execution_id)
        record = observation(row)
        if record.terminal and record.status != response.status:
            raise conflict("tool_execution", execution_id, "already_settled")
        previous_key = row.result_ref["key"] if row.result_ref is not None else None

    error = response.error if isinstance(response, FailedResponse) else None
    try:
        value = (
            validate_external_result(external, response.value)
            if isinstance(response, SuccessfulResponse)
            else {"error": response.error}
        )
        stored = StoredToolExecution(
            record.model_copy(update={"status": response.status, "error": error, "result_available": True}),
            result=value,
            external=external.model_copy(update={"awaiting_response": False}),
        )
        payload = ToolExecutionPayload.from_execution(stored)
        # JSON object order is immaterial for an exact normalized retry.
        data = json.dumps(payload.model_dump(mode="json"), sort_keys=True, allow_nan=False).encode()
    except ValueError as exc:
        if record.terminal:
            raise conflict("tool_execution", execution_id, "already_settled") from None
        raise invalid("value", str(exc)) from None
    key = f"tool-executions/{workspace_id}/{execution_id}/{hashlib.sha256(data).hexdigest()}"
    if record.terminal and previous_key != key:
        raise conflict("tool_execution", execution_id, "already_settled")
    ref = None if record.terminal else await runtime.objects.put(key, data, content_type="application/json")
    notice = format_external_completion_notice(stored)

    async with transaction(runtime.storage) as session:
        thread, row, current = await _target(session, actor, workspace_id, thread_id, execution_id, lock=True)
        if row.status != "running" or not current.awaiting_response:
            return _replay(row, response, key)
        assert ref is not None and stored.external is not None
        settle_external(
            session,
            row,
            stored.record,
            stored.external,
            at=await now(session),
            seconds=runtime.settings.tool_executions.max_retention_seconds,
            ref=ref,
        )
        await notify(session, row, notice=notice)
        thread.version += 1
        return views.view(row)


async def cancel(
    runtime: Runtime, actor: Principal, workspace_id: str, thread_id: str, execution_id: str
) -> views.ExecutionView:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "run")
        thread = await get_thread(session, workspace_id, thread_id, lock=True, history=False)
        row = await views.execution_row(session, thread_id, execution_id, lock=True)
        if (external := external_state(row)) is not None:
            _require_responder(actor, external)
        await cancel_row(session, thread, row, seconds=runtime.settings.tool_executions.max_retention_seconds)
        return views.view(row)
