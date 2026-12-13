"""Synchronous service-to-service calls using the connection credentials."""

import json
from collections.abc import Awaitable, Callable
from typing import Literal

import anyio
from a13n_harness.providers.connector.contracts import ConnectorProviderError
from a13n_logging import get_logger
from jsonschema import Draft202012Validator
from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, JsonValue
from referencing import Registry

from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError, conflict, invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.tools import ToolDispatch
from a13n_service.providers.tools.connectors import execute_connector_tool
from a13n_service.providers.tools.mcp import mcp_client, task_dispatch
from a13n_service.resources.connections import grants
from a13n_service.resources.connections.access import ConnectorConnection, ResolvedConnection, resolve_connection
from a13n_service.resources.connections.account import open_account
from a13n_service.resources.connections.discovery import list_tools
from a13n_service.resources.connections.oauth import open_mcp_client
from a13n_service.resources.connections.schemas import exposed_tools
from a13n_service.resources.runtime import Runtime
from a13n_service.tenancy.access import Authenticated, principal_for, workspace_scope
from a13n_service.tenancy.authorize import Principal

logger = get_logger(__name__)


class DirectArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    arguments: dict[str, JsonValue]


class DirectResult(BaseModel):
    call_id: str
    status: Literal["succeeded", "failed", "outcome_unknown"]
    result: dict[str, JsonValue] | None = None
    reason: str | None = None


async def _authorized(
    runtime: Runtime, actor: Principal, ws: str, cid: str, tool: str, *, expected_version: int | None = None
) -> ResolvedConnection:
    async with short_session(runtime.storage) as session:
        if not await grants.permits(session, runtime, actor.id, cid, tool):
            raise ServiceError("forbidden", "Direct execution is not granted for this connection tool")
        actor = await principal_for(session, runtime.access, actor.id, confinement=actor.confinement)
        scope = await workspace_scope(session, actor, ws, "run")
        connection = await resolve_connection(session, actor, scope, cid, verb="run", registry=runtime.registry)
    if connection.status != "ready":
        raise conflict("connection", cid, connection.status)
    if expected_version is not None and connection.version != expected_version:
        raise conflict("connection", cid, "connection_changed")
    exposed = exposed_tools(connection.config)
    if exposed is not None and tool not in exposed:
        raise ServiceError("forbidden", "This connection does not expose the tool")
    return connection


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
) -> DirectResult:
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
            return DirectResult(call_id=call_id, status="succeeded", result={"data": outcome.result})
        return DirectResult(call_id=call_id, status=outcome.kind, reason="provider_failure")

    async with open_mcp_client(
        connection, storage=runtime.storage, keys=runtime.keys, policy=runtime.endpoint_policy, settings=settings
    ) as http:
        async with mcp_client(connection.config.url, connection.id, http, timeout=settings.tool_call_seconds) as client:
            declaration = next((item for item in await client.list_tools() if item.name == tool), None)
            if declaration is None:
                raise invalid("tool_name", "Tool not found in connection catalogue")
            if declaration.execution and declaration.execution.task_support == "required":
                return DirectResult(call_id=call_id, status="failed", reason="unsupported_execution_mode")
            _validate(declaration.input_schema, args)
            with task_dispatch(dispatch, check):
                # One raw protocol call: do not continue elicitation or negotiate background tasks.
                result = await client.session.call_tool(name=tool, arguments=args, allow_input_required=True)
            if not isinstance(result, CallToolResult):
                return DirectResult(call_id=call_id, status="failed", reason="unsupported_execution_mode")
            if result.is_error:
                return DirectResult(call_id=call_id, status="failed", reason="tool_error")
            return DirectResult(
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
    runtime: Runtime, credential: Authenticated, ws: str, cid: str, tool: str, args: dict[str, JsonValue]
) -> DirectResult:
    actor = credential.principal
    call_id = new_object_id("call")
    result = DirectResult(call_id=call_id, status="failed")
    dispatched = False
    try:
        if actor.kind != "service_account" or credential.kind != "key" or credential.platform is not None:
            raise ServiceError("forbidden", "Direct calls require a service account API key")
        connection = await _authorized(runtime, actor, ws, cid, tool)

        async def check(_: ToolDispatch) -> None:
            nonlocal dispatched
            await _authorized(runtime, actor, ws, cid, tool, expected_version=connection.version)
            dispatched = True

        try:
            with anyio.fail_after(runtime.settings.providers.tool_call_seconds):
                result = await _invoke(runtime, actor, connection, tool, args, check, call_id)
        except ConnectorProviderError as exc:
            result.status = "outcome_unknown" if exc.outcome_unknown else "failed"
            result.reason = exc.code
        except ServiceError:
            raise
        except Exception:
            result.status = "outcome_unknown" if dispatched else "failed"
            result.reason = "provider_unavailable"
        if result.result is not None:
            await _authorized(runtime, actor, ws, cid, tool, expected_version=connection.version)
            if len(json.dumps(result.result, ensure_ascii=False).encode()) > 8 * 1024 * 1024:
                result.result = None
                result.reason = "result_too_large"
        return result
    except ServiceError as exc:
        result.status = "failed"
        result.reason = exc.code
        raise
    except anyio.get_cancelled_exc_class():
        result.status = "outcome_unknown" if dispatched else "failed"
        result.reason = "cancelled"
        raise
    finally:
        logger.info(
            "Direct connection call finished",
            extra={
                "call_id": call_id,
                "workspace_id": ws,
                "connection_id": cid,
                "principal_id": actor.id,
                "tool": tool,
                "status": result.status,
                "reason": result.reason,
            },
        )
