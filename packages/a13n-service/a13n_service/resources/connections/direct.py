"""Synchronous service-to-service calls with caller-bound, durable replay receipts."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from datetime import timedelta

import anyio
from a13n_harness.providers.connector.contracts import ConnectorProviderError
from a13n_logging import get_logger
from jsonschema import Draft202012Validator
from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, JsonValue
from referencing import Registry
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from a13n_service.infra.db import Storage, now, short_session, transaction
from a13n_service.infra.errors import IDEMPOTENCY_KEY_REUSED, ServiceError, conflict, invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.tools import ToolDispatch
from a13n_service.providers.tools.connectors import execute_connector_tool
from a13n_service.providers.tools.mcp import mcp_client, task_dispatch
from a13n_service.resources.connections.access import ConnectorConnection, ResolvedConnection, resolve_connection
from a13n_service.resources.connections.account import open_account
from a13n_service.resources.connections.discovery import list_tools
from a13n_service.resources.connections.oauth import open_mcp_client
from a13n_service.resources.connections.schemas import exposed_tools
from a13n_service.resources.connections.tables import DirectCallRow, DirectStatus
from a13n_service.resources.runtime import Runtime
from a13n_service.tenancy.access import Authenticated, principal_for, workspace_scope
from a13n_service.tenancy.authorize import Principal

logger = get_logger(__name__)


class DirectArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    arguments: dict[str, JsonValue]


class DirectReceipt(BaseModel):
    call_id: str
    status: DirectStatus
    result: dict[str, JsonValue] | None = None
    reason: str | None = None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


async def _authorized(runtime: Runtime, actor: Principal, ws: str, cid: str, tool: str) -> ResolvedConnection:
    grants = runtime.settings.providers.direct_tool_grants
    if tool not in grants.get(actor.id, {}).get(cid, ()):
        raise ServiceError("forbidden", "Direct execution is not granted for this tool")
    async with short_session(runtime.storage) as session:
        actor = await principal_for(session, runtime.access, actor.id, confinement=actor.confinement)
        scope = await workspace_scope(session, actor, ws, "run")
        connection = await resolve_connection(session, actor, scope, cid, verb="run")
    if connection.status != "ready":
        raise conflict("connection", cid, connection.status)
    exposed = exposed_tools(connection.config)
    if exposed is not None and tool not in exposed:
        raise ServiceError("forbidden", "This connection does not expose the tool")
    return connection


async def _claim(
    runtime: Runtime, actor: Principal, connection: ResolvedConnection, tool: str, key: str, args: dict[str, JsonValue]
) -> tuple[str, DirectReceipt | None]:
    fingerprint = _digest(
        json.dumps([connection.id, tool, args], sort_keys=True, allow_nan=False, separators=(",", ":"))
    )
    call_id = new_object_id("call")
    identity = dict(workspace_id=connection.workspace_id, principal_id=actor.id, key_digest=_digest(key))
    async with transaction(runtime.storage) as session:
        timestamp = await now(session)
        stmt = insert(DirectCallRow).values(
            **identity,
            id=call_id,
            connection_id=connection.id,
            connection_version=connection.version,
            fingerprint=fingerprint,
            tool=tool,
            status="running",
            deadline=timestamp + timedelta(seconds=runtime.settings.providers.tool_call_seconds + 30),
            expires_at=timestamp + timedelta(days=1),
        )
        inserted = await session.scalar(stmt.on_conflict_do_nothing().returning(DirectCallRow.id))
        if inserted:
            return call_id, None
        row = (await session.scalars(select(DirectCallRow).filter_by(**identity))).one()
        if row.fingerprint != fingerprint:
            raise conflict("connection", connection.id, IDEMPOTENCY_KEY_REUSED)
        if row.connection_version != connection.version:
            raise conflict("connection", connection.id, "connection_changed")
        status = "outcome_unknown" if row.status == "running" and row.deadline <= timestamp else row.status
        return row.id, DirectReceipt(call_id=row.id, status=status, result=row.result, reason=row.reason)


def _validate(schema: dict, args: dict) -> None:
    # An empty registry disables network retrieval of external schema references.
    if not Draft202012Validator(schema, registry=Registry()).is_valid(args):
        raise invalid("arguments", "Arguments do not match the tool schema")


async def _invoke(
    runtime: Runtime,
    actor: Principal,
    connection: ResolvedConnection,
    tool: str,
    args: dict[str, JsonValue],
    check: Callable[[ToolDispatch], Awaitable[None]],
    call_id: str,
) -> DirectReceipt:
    settings = runtime.settings.providers
    dispatch = ToolDispatch(
        connection.id, connection.provider.id if isinstance(connection, ConnectorConnection) else None, tool, call_id
    )
    if isinstance(connection, ConnectorConnection):
        tools = await list_tools(
            runtime.storage,
            actor,
            connection.workspace_id,
            connection.id,
            redis=runtime.redis,
            registry=runtime.registry,
            keys=runtime.keys,
            policy=runtime.endpoint_policy,
            settings=settings,
        )
        info = next((item for item in tools.items if item.name == tool), None)
        if info is None:
            raise invalid("tool_name", "Tool not found in connection catalogue")
        _validate(info.input_schema, args)
        async with open_account(
            connection,
            registry=runtime.registry,
            timeout=settings.tool_call_seconds,
            keys=runtime.keys,
            policy=runtime.endpoint_policy,
            settings=settings,
        ) as account:
            await check(dispatch)
            outcome = await execute_connector_tool(account, info, args, call_id)
        if outcome.kind == "succeeded":
            return DirectReceipt(call_id=call_id, status="succeeded", result={"data": outcome.result})
        return DirectReceipt(call_id=call_id, status=outcome.kind, reason="provider_failure")

    async with open_mcp_client(
        connection, storage=runtime.storage, keys=runtime.keys, policy=runtime.endpoint_policy, settings=settings
    ) as http:
        async with mcp_client(connection.config.url, connection.id, http, timeout=settings.tool_call_seconds) as client:
            declaration = next((item for item in await client.list_tools() if item.name == tool), None)
            if declaration is None:
                raise invalid("tool_name", "Tool not found in connection catalogue")
            if declaration.execution and declaration.execution.task_support == "required":
                return DirectReceipt(call_id=call_id, status="failed", reason="unsupported_execution_mode")
            _validate(declaration.input_schema, args)
            with task_dispatch(dispatch, check):
                # One raw protocol call: do not continue elicitation or negotiate background tasks.
                result = await client.session.call_tool(name=tool, arguments=args, allow_input_required=True)
            if not isinstance(result, CallToolResult):
                return DirectReceipt(call_id=call_id, status="failed", reason="unsupported_execution_mode")
            if result.is_error:
                return DirectReceipt(call_id=call_id, status="failed", reason="tool_error")
            return DirectReceipt(
                call_id=call_id,
                status="succeeded",
                result={
                    "data": result.structured_content,
                    "content": [
                        part.model_dump(mode="json", by_alias=True, exclude_none=True) for part in result.content
                    ],
                },
            )


async def execute(
    runtime: Runtime, credential: Authenticated, ws: str, cid: str, tool: str, args: dict[str, JsonValue], key: str
) -> DirectReceipt:
    actor = credential.principal
    if actor.kind != "service_account" or credential.kind != "key" or credential.platform is not None:
        raise ServiceError("forbidden", "Direct calls require a service account API key")
    connection = await _authorized(runtime, actor, ws, cid, tool)
    call_id, replay = await _claim(runtime, actor, connection, tool, key, args)
    if replay is not None:
        return replay
    receipt = DirectReceipt(call_id=call_id, status="failed")
    settings = runtime.settings.providers
    dispatched = False

    async def check(_: ToolDispatch | None = None) -> None:
        nonlocal dispatched
        current = await _authorized(runtime, actor, ws, cid, tool)
        if current.version != connection.version:
            raise conflict("connection", cid, "connection_changed")
        dispatched = True

    try:
        with anyio.fail_after(settings.tool_call_seconds):
            receipt = await _invoke(runtime, actor, connection, tool, args, check, call_id)
            if receipt.result is not None:
                if len(json.dumps(receipt.result, ensure_ascii=False).encode()) > 8 * 1024 * 1024:
                    receipt.result = None
                    receipt.status = "succeeded"
                    receipt.reason = "result_too_large"

    except ConnectorProviderError as exc:
        receipt.status = "outcome_unknown" if exc.outcome_unknown else "failed"
        receipt.reason = exc.code
    except ServiceError as exc:
        receipt.reason = exc.code
    except Exception:
        receipt.status = "outcome_unknown" if dispatched else "failed"
        receipt.reason = "provider_unavailable"
    async with transaction(runtime.storage) as session:
        await session.execute(
            update(DirectCallRow)
            .where(DirectCallRow.id == call_id)
            .values(status=receipt.status, result=receipt.result, reason=receipt.reason)
        )
    logger.info(
        "Direct connection call finished",
        extra={
            "call_id": call_id,
            "connection_id": cid,
            "principal_id": actor.id,
            "tool": tool,
            "status": receipt.status,
        },
    )
    if receipt.result is not None:
        current = await _authorized(runtime, actor, ws, cid, tool)
        if current.version != connection.version:
            raise conflict("connection", cid, "connection_changed")
    return receipt


async def prune(storage: Storage, *, limit: int) -> None:
    async with transaction(storage) as session:
        expired = (
            select(DirectCallRow.id)
            .where(DirectCallRow.expires_at <= await now(session))
            .order_by(DirectCallRow.expires_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        await session.execute(delete(DirectCallRow).where(DirectCallRow.id.in_(expired)))
