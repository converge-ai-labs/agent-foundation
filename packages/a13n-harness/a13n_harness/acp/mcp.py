"""Expose a host-selected capability set through the current ACP turn."""

from __future__ import annotations

import asyncio
import json
import secrets
import sys
from base64 import b64encode
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Coroutine, Sequence
from contextlib import asynccontextmanager
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass, replace
from inspect import isawaitable, signature
from pathlib import Path
from typing import Any, cast

from acp import RequestError, schema
from aiohttp import web
from pydantic import ValidationError
from pydantic_ai import BinaryContent, ModelRetry, RunContext, TextContent, ToolDenied, ToolFailed, ToolReturn
from pydantic_ai.agent import _build_run_capabilities
from pydantic_ai.capabilities import AbstractCapability, CombinedCapability
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred, UnexpectedModelBehavior
from pydantic_ai.messages import InstructionPart, ToolCallPart
from pydantic_ai.tool_manager import ToolManager
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, DynamicToolset, WrapperToolset
from pydantic_ai.toolsets._capability_owned import CapabilityOwnedToolset
from pydantic_ai.toolsets.prepared import PreparedToolset
from pydantic_core import to_jsonable_python

from a13n_harness._mcp_types import is_mcp_toolset
from a13n_harness._tool_execution import (
    _ACP_EXTERNAL_CALL,
    _ACP_HOST_TOOL,
    _ACP_TOOL_DELIVERY,
    TOOL_EXECUTION_METADATA_KEY,
    _AcpToolDelivery,
)
from a13n_harness.capabilities.memory import FILE_MEMORY_CAPABILITY_ID, FileMemoryCapability
from a13n_harness.context import AgentContext
from a13n_harness.mcp import _UnavailableMCP
from a13n_harness.model_context import (
    ModelContextBlock,
    ModelContextHistory,
    ModelContextInputOrigin,
    ModelContextProjectionRequest,
    ModelContextRequestKind,
    _NoticeBoundary,
    _project_model_context,
)
from a13n_harness.tools.prefix import MAX_ACP_EXPORT_TOOL_NAME_LENGTH, compact_tool_name
from a13n_harness.tools.tool_search import proxy_membership

from .tool_identity import SERVER_NAME, SERVER_PREFIXES, UNANCHORED_CALL_PREFIX, acp_wrapped_host_tool
from .tool_identity import acp_host_tool_name as acp_host_tool_name
from .tool_identity import acp_host_tool_turn_id as acp_host_tool_turn_id
from .transport import AcpError

_MCP_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
_STDIO_URL = "A13N_ACP_MCP_URL"
_STDIO_TOKEN = "A13N_ACP_MCP_TOKEN"
_STDIO_SCRIPT = Path(__file__).with_name("_stdio.py")

# The pinned SDK creates the request and response tasks in the receive loop's
# context. This slot follows that outer request, independent of its toolCallId.
_ACP_MCP_REQUEST: ContextVar[tuple[str | int | None, _AcpToolDelivery] | None] = ContextVar(
    "a13n_acp_mcp_request", default=None
)

_ACP_PROMPT_REVOKED: ContextVar[asyncio.Event | None] = ContextVar("a13n_acp_prompt_revoked", default=None)


@dataclass(frozen=True)
class AcpHostToolScope:
    """Capability instances and context owned by one Run."""

    _bridge: AcpHostToolBridge
    context: RunContext[AgentContext]
    capability: AbstractCapability[AgentContext]
    toolset: AbstractToolset[AgentContext]

    async def wrap_run[T](self, handler: Callable[[], Awaitable[T]]) -> T:
        """Keep run-scoped tool resources active while the peer drives the turn."""
        return cast(T, await self.capability.wrap_run(self.context, handler=cast(Any, handler)))

    async def instructions(self) -> tuple[str, ...]:
        manager = await self._manager()
        ctx = manager.ctx
        assert ctx is not None
        sources = self.capability.get_instructions()
        if isinstance(sources, str | InstructionPart) or callable(sources):
            sources = [sources]
        texts: list[str] = []
        for source in sources or ():
            if callable(source):
                value = (
                    cast(Callable[..., Any], source)(ctx)
                    if signature(source).parameters
                    else cast(Callable[[], Any], source)()
                )
            else:
                value = source
            value = await value if isawaitable(value) else value
            if value is not None:
                texts.append(value.content if isinstance(value, InstructionPart) else str(value))
        if isinstance(ctx.deps, AgentContext) and ctx.deps.toolset_instructions:
            await _collect_host_toolset_instructions(manager.toolset, ctx, texts, seen=set())
        # ACP has no lowered-instruction history. Forward only the Host's startup
        # notice from lowered MCP projections, never the server's instructions.
        texts.extend(
            capability.startup_notice
            for capability in self.context.capabilities.values()
            if isinstance(capability, _UnavailableMCP) and capability._effective_authority != "operator"
        )
        return tuple(filter(None, texts))

    async def prompt_context_blocks(
        self,
        *,
        history: ModelContextHistory | None = None,
        exclude_sources: Collection[str] = (),
        completion_ids: Collection[str] = (),
        defer_confirmation: Callable[[Callable[[], None]], None] | None = None,
    ) -> tuple[ModelContextBlock, ...]:
        request = ModelContextProjectionRequest(
            kind=ModelContextRequestKind.INPUT,
            input_origin=ModelContextInputOrigin.ACP_PROMPT,
            history=history or ModelContextHistory(),
            _notices=_NoticeBoundary(
                completion_ids=frozenset(completion_ids),
                receipt_statuses=tuple(self._bridge._confirmed_receipts.items()),
            ),
        )
        manager = await self._manager()
        assert manager.ctx is not None
        projection = await _project_model_context(manager.ctx, request)
        excluded = frozenset(exclude_sources)
        blocks = (
            tuple(block for block in projection.blocks if block.source_id not in excluded)
            if excluded
            else projection.blocks
        )
        if defer_confirmation is None:
            projection._confirm(blocks)
        else:
            defer_confirmation(lambda: projection._confirm(blocks))
        if (memory := FileMemoryCapability.acp_prompt(self.context)) is not None:
            memory.arm(request, None if FILE_MEMORY_CAPABILITY_ID in excluded else blocks)
        return blocks

    async def reset_prompt_memory(self) -> None:
        """Reset the prompt evidence scoped to the peer's retained conversation."""
        self._bridge._confirmed_receipts = {}
        if (memory := FileMemoryCapability.acp_prompt(self.context)) is not None:
            await memory.reset()

    async def _settle_prompt_memory(self, *, delivered: bool) -> None:
        if (memory := FileMemoryCapability.acp_prompt(self.context)) is not None:
            await memory.settle(delivered=delivered)

    async def prompt_context(
        self,
        *,
        history: ModelContextHistory | None = None,
        exclude_sources: Collection[str] = (),
    ) -> tuple[str, ...]:
        blocks = await self.prompt_context_blocks(history=history, exclude_sources=exclude_sources)
        return tuple(block.content for block in blocks)

    async def tool_names(self) -> frozenset[str]:
        return frozenset(tool["name"] for tool in await self._describe_tools())

    async def _manager(self) -> ToolManager[AgentContext]:
        # Preparing a ToolManager mutates its RunContext. MCP requests can overlap.
        context = replace(self.context, tool_manager=None)
        token = _ACP_HOST_TOOL.set(True)
        try:
            return await ToolManager(self.toolset, root_capability=self.capability).for_run_step(context)
        finally:
            _ACP_HOST_TOOL.reset(token)

    @staticmethod
    def _wire_tools(manager: ToolManager[AgentContext]) -> dict[str, ToolDefinition]:
        tools: dict[str, ToolDefinition] = {}
        for tool in manager.tool_defs:
            if tool.kind != "function" or proxy_membership(tool) is not None:
                continue
            name = compact_tool_name(tool.name, max_length=MAX_ACP_EXPORT_TOOL_NAME_LENGTH)
            if name in tools:
                raise AcpError("acp_tool_name_conflict", f"Conflicting ACP host tool name {name!r}.")
            tools[name] = tool
        return tools

    async def _describe_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "inputSchema": tool.parameters_json_schema,
                **({"description": tool.description} if tool.description else {}),
            }
            for name, tool in self._wire_tools(await self._manager()).items()
        ]

    async def _call(
        self,
        params: dict[str, Any],
        anchor: str | None,
        *,
        anchor_verified: bool = False,
        delivery: _AcpToolDelivery | None = None,
    ) -> dict[str, Any]:
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise RequestError(-32602, "tools/call requires a string 'name' and object 'arguments'.")
        manager = await self._manager()
        tool = self._wire_tools(manager).get(name)
        if tool is None:
            if name in self._bridge._advertised_tool_names:
                return _tool_result(
                    f"Host tool '{name}' is unavailable under the current Run's authority or mode. "
                    "Do not retry it with different arguments.",
                    error=True,
                )
            raise RequestError(-32602, f"Unknown host tool '{name}'.", {"code": "acp_tool_unavailable"})
        self._bridge._tool_call_started = True
        # A peer tool call is evidence of prompt delivery. Protect the first write
        # using the projected versions before executing any host tool.
        await self._settle_prompt_memory(delivered=True)
        display_id = anchor or self.context.deps.run_id
        external = (tool.metadata or {}).get(TOOL_EXECUTION_METADATA_KEY) == "external"
        verified = bool(anchor) and anchor_verified
        # Each unanchored invocation (or unverified external anchor) gets a unique turn-linked key.
        call_id = (
            anchor
            if anchor and (not external or verified)
            else f"{UNANCHORED_CALL_PREFIX}{self.context.deps.run_id}:{secrets.token_hex(8)}"
        )
        token = _ACP_EXTERNAL_CALL.set((display_id, verified) if external else None)
        host_tool_token = _ACP_HOST_TOOL.set(True)
        if delivery is not None:
            receipts = self._bridge._confirmed_receipts

            def confirm_receipt(receipt: tuple[str, str]) -> None:
                key, status = receipt
                receipts[key] = status
                if len(receipts) > 128:
                    del receipts[next(iter(receipts))]

            delivery.on_receipt = confirm_receipt
        delivery_token = _ACP_TOOL_DELIVERY.set(delivery)
        try:
            result = await manager.handle_call(
                ToolCallPart(tool.name, arguments, tool_call_id=call_id),
                wrap_validation_errors=False,
            )
        except (ModelRetry, ToolFailed, ValidationError) as exc:
            return _tool_result(str(exc), error=True)
        except (ApprovalRequired, CallDeferred):
            return _tool_result("This tool requires an inline interaction handler.", error=True)
        except UnexpectedModelBehavior:
            return _tool_result("The host could not complete the tool call.", error=True)
        finally:
            _ACP_TOOL_DELIVERY.reset(delivery_token)
            _ACP_HOST_TOOL.reset(host_tool_token)
            _ACP_EXTERNAL_CALL.reset(token)
        if isinstance(result, ToolDenied):
            return _tool_result(result.message, error=True)
        return _tool_result(result)


async def _collect_host_toolset_instructions(
    toolset: AbstractToolset[AgentContext], ctx: RunContext[AgentContext], texts: list[str], *, seen: set[int]
) -> None:
    from a13n_harness.tools.invocation import _SilentInstructionsToolset
    from a13n_harness.toolsets._instructions import InstructionFunctionToolset
    from a13n_harness.toolsets.tool_search import ToolSearchSurfaceToolset, _GroupedToolset

    # Walk the prepared tree without invoking its aggregate instruction hooks:
    # those would also read external MCP instructions and arbitrary Toolset text.
    if is_mcp_toolset(toolset) or isinstance(toolset, _SilentInstructionsToolset):
        return
    # Mark instruction authors only after reaching them through a live branch.
    toolset_id = id(toolset)
    if isinstance(toolset, CapabilityOwnedToolset):
        owner = toolset.capability
        if not owner.defer_loading and owner._effective_authority == "operator":
            await _collect_host_toolset_instructions(toolset.live, ctx._attributed_to(owner), texts, seen=seen)
    elif isinstance(toolset, CombinedToolset):
        for child in toolset.toolsets:
            await _collect_host_toolset_instructions(child, ctx, texts, seen=seen)
    elif isinstance(toolset, DynamicToolset):
        if toolset._toolset is not None:
            await _collect_host_toolset_instructions(toolset._toolset, ctx, texts, seen=seen)
    elif isinstance(toolset, WrapperToolset):
        if isinstance(toolset, _GroupedToolset) and not toolset._has_direct_tools(ctx):
            return
        await _collect_host_toolset_instructions(toolset.wrapped, ctx, texts, seen=seen)
        if isinstance(toolset, ToolSearchSurfaceToolset) and toolset_id not in seen:
            seen.add(toolset_id)
            if (part := toolset._control_instructions(ctx)) is not None:
                texts.append(part.content)
    elif isinstance(toolset, InstructionFunctionToolset) and toolset_id not in seen:
        seen.add(toolset_id)
        texts.extend(part.content for part in await toolset.get_instructions(ctx) or ())


def _serialize_tool_value(value: Any) -> str:
    data = to_jsonable_python(value)
    return data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)


def _inactive_host_tool_run() -> RequestError:
    return RequestError(-32600, "Host tool calls require an active Run.", {"code": "acp_run_inactive"})


def _tool_result(value: Any, *, error: bool = False) -> dict[str, Any]:
    if isinstance(value, ToolReturn):
        content: list[dict[str, Any]] = [{"type": "text", "text": _serialize_tool_value(value.return_value)}]
        extra = value.content
        if extra is not None:
            items: Sequence[Any] = (
                (extra,)
                if isinstance(extra, str | bytes | TextContent | BinaryContent) or not isinstance(extra, Sequence)
                else extra
            )
            for item in items:
                if isinstance(item, BinaryContent) and item.is_image:
                    content.append(
                        {"type": "image", "data": b64encode(item.data).decode("ascii"), "mimeType": item.media_type}
                    )
                elif isinstance(item, BinaryContent) and item.is_audio:
                    content.append(
                        {"type": "audio", "data": b64encode(item.data).decode("ascii"), "mimeType": item.media_type}
                    )
                elif isinstance(item, TextContent):
                    content.append({"type": "text", "text": item.content})
                elif isinstance(item, str):
                    content.append({"type": "text", "text": item})
                else:
                    content.append({"type": "text", "text": _serialize_tool_value(item)})
        return {"content": content, "isError": error}
    return {"content": [{"type": "text", "text": _serialize_tool_value(value)}], "isError": error}


class AcpHostToolBridge:
    """One dispatcher for HTTP, local stdio forwarding, and the pinned ACP profile."""

    def __init__(
        self,
        capabilities: Sequence[AbstractCapability[AgentContext]],
        *,
        toolsets: Sequence[AbstractToolset[AgentContext]] = (),
    ) -> None:
        self._capabilities = tuple(capabilities)
        self._toolsets = tuple(toolsets)
        self._scope: AcpHostToolScope | None = None
        self._bound_context: Context | None = None
        self._turn_id: str | None = None
        self._tool_call_started = False
        self._calls: set[asyncio.Task[Any]] = set()
        self._active_names: dict[str, str | None] = {}
        self._confirmed_receipts: dict[str, str] = {}
        self._tool_catalog: list[dict[str, Any]] = []
        self._advertised_tool_names: set[str] = set()
        self._token: str | None = None
        self._server_id: str | None = None

    @asynccontextmanager
    async def prepare(
        self,
        context: RunContext[AgentContext],
        *,
        capabilities: Sequence[AbstractCapability[AgentContext]] = (),
        toolsets: Sequence[AbstractToolset[AgentContext]] = (),
    ) -> AsyncIterator[AcpHostToolScope]:
        sources = (*self._capabilities, *capabilities)
        toolsets = (*self._toolsets, *toolsets)
        composition = CombinedCapability(sources)
        if isinstance(context.deps, AgentContext):
            from a13n_harness.capabilities.codeact import CodeActCapability
            from a13n_harness.capabilities.interaction import AsyncUserInteractionCapability
            from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
            from a13n_harness.environment.dynamic import DynamicEnvironmentCapability
            from a13n_harness.tools.client import ClientToolsCapability
            from a13n_harness.tools.invocation import ToolExecutionBoundaryCapability
            from a13n_harness.tools.surface import ToolSurfaceCapability
            from a13n_harness.toolsets.async_deferred import AsyncDeferredToolset

            selected = tuple(_build_run_capabilities(composition).values())
            if any(
                isinstance(item, DynamicEnvironmentCapability | CodeActCapability | ToolExecutionCapability)
                for item in selected
            ) or (
                context.deps.tool_execution is not None
                and (
                    any(isinstance(item, AsyncUserInteractionCapability | ClientToolsCapability) for item in selected)
                    or any(isinstance(item, AsyncDeferredToolset) for item in toolsets)
                )
            ):
                # ACP uses the same preparation and permission boundary as the native managed tools.
                mandatory = (ToolExecutionBoundaryCapability, ToolSurfaceCapability)
                composition = CombinedCapability(
                    (
                        *sources,
                        *(wrapper() for wrapper in mandatory if not any(isinstance(c, wrapper) for c in selected)),
                    )
                )
        capability = await composition.for_run(context)
        # Capability-owned toolsets resolve ownership through the same registry
        # as a native agent step, including generated IDs for anonymous capabilities.
        context = replace(context, root_capability=capability, capabilities=_build_run_capabilities(capability))
        capability_tools = capability.get_toolset()
        assert capability_tools is None or isinstance(capability_tools, AbstractToolset)
        toolset: AbstractToolset[AgentContext] = CombinedToolset(
            [
                *toolsets,
                *([capability_tools] if capability_tools is not None else []),
            ]
        )
        toolset = PreparedToolset(toolset, capability.prepare_tools)
        toolset = capability.get_wrapper_toolset(toolset) or toolset
        toolset = await toolset.for_run(context)
        async with toolset:
            yield AcpHostToolScope(self, context, capability, toolset)

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[None]:
        if self._token is not None:
            raise AcpError("acp_mcp_busy", "The host tool bridge already belongs to an ACP connection.")
        self._token = secrets.token_urlsafe(32)
        try:
            yield
        finally:
            self._token = None
            self._server_id = None
            self._tool_catalog = []
            self._advertised_tool_names.clear()
            self._confirmed_receipts = {}

    @property
    def advertised_tool_names(self) -> frozenset[str]:
        """Wire names advertised during setup or discovery on this connection."""
        return frozenset(self._advertised_tool_names)

    def _require_scope(self, scope: AcpHostToolScope) -> None:
        if scope._bridge is not self:
            raise AcpError("acp_mcp_scope_mismatch", "Prepare the Run scope with this connection's bridge.")

    async def _discover(self, scope: AcpHostToolScope) -> None:
        self._require_scope(scope)
        self._tool_catalog = await scope._describe_tools()
        self._advertised_tool_names.update(tool["name"] for tool in self._tool_catalog)

    def _bind(self, scope: AcpHostToolScope, turn_id: str, *, revoked: asyncio.Event | None = None) -> None:
        self._require_scope(scope)
        if self._turn_id is not None:
            raise AcpError("acp_mcp_busy", "The host tool bridge already has an active turn.")
        self._tool_call_started = False
        self._scope, self._turn_id = scope, turn_id
        self._bound_context = copy_context()
        self._bound_context.run(_ACP_PROMPT_REVOKED.set, revoked if revoked is not None else asyncio.Event())

    def _revoke(self) -> None:
        self._scope = None
        if self._bound_context is not None:
            if (revoked := self._bound_context.get(_ACP_PROMPT_REVOKED)) is not None:
                revoked.set()
            self._bound_context = None
        for task in self._calls:
            if not task.cancelling():
                task.cancel()

    async def _unbind(self) -> None:
        self._revoke()
        await asyncio.gather(*self._calls, return_exceptions=True)
        self._active_names.clear()
        self._turn_id = None

    def _observe(self, update: schema.ToolCallStart | schema.ToolCallProgress) -> None:
        if update.status in {"completed", "failed"}:
            self._active_names.pop(update.tool_call_id, None)
            return
        name = update.name
        active = self._active_names.get(update.tool_call_id)
        if wrapped := acp_wrapped_host_tool(name or active, update.raw_input):
            name = wrapped[0]
        elif name == "call_mcp_tool" and update.raw_input is None and active:
            name = active
        if name is None and isinstance(legacy := (update.field_meta or {}).get("claudeCode"), dict):
            if isinstance(hint := legacy.get("toolName"), str):
                name = hint
        if isinstance(update, schema.ToolCallStart) or (name is not None and update.tool_call_id in self._active_names):
            self._active_names[update.tool_call_id] = name

    async def _dispatch(
        self,
        method: str,
        params: dict[str, Any],
        call_id: str | None = None,
        *,
        delivery: _AcpToolDelivery | None = None,
    ) -> dict[str, Any]:
        if method == "initialize":
            version = params.get("protocolVersion")
            return {
                "protocolVersion": version if isinstance(version, str) and version in _MCP_VERSIONS else "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": "1"},
            }
        if method in {"ping", "notifications/initialized"}:
            return {}
        if method == "tools/list":
            # Session initialization and active prompt discovery share the
            # same endpoint; a live Run's scope owns its current catalogue.
            scope = self._scope
            context = self._bound_context
            tools = (
                await self._run_bound_call(context, scope._describe_tools())
                if scope is not None and context is not None
                else self._tool_catalog
            )
            self._advertised_tool_names.update(tool["name"] for tool in tools)
            return {"tools": tools}
        if method != "tools/call":
            raise RequestError.method_not_found(method)
        scope = self._scope
        if scope is None:
            raise _inactive_host_tool_run()
        name = params.get("name")
        # MCP-over-ACP may supply an explicit per-call anchor. Name matching below is for display only.
        anchor_verified = bool(call_id)
        if call_id is None and isinstance(name, str):
            matches = [key for key, active_name in self._active_names.items() if active_name == name]
            if not matches:
                names = {prefix + name for prefix in SERVER_PREFIXES}
                matches = [key for key, active_name in self._active_names.items() if active_name in names]
            if len(matches) == 1:
                call_id = matches[0]
        context = self._bound_context
        assert context is not None
        return await self._run_bound_call(
            context, scope._call(params, call_id, anchor_verified=anchor_verified, delivery=delivery)
        )

    async def _run_bound_call[T](self, context: Context, call: Coroutine[Any, Any, T]) -> T:
        task = asyncio.create_task(call, context=context.copy())
        self._calls.add(task)
        try:
            result = await task
            if self._bound_context is not context:
                raise _inactive_host_tool_run()
            return result
        except asyncio.CancelledError:
            if self._bound_context is not context:
                raise _inactive_host_tool_run() from None
            raise
        finally:
            self._calls.discard(task)

    def _acp_server(self) -> schema.AcpMcpServer:
        self._server_id = secrets.token_urlsafe(24)
        return schema.AcpMcpServer(name=SERVER_NAME, server_id=self._server_id)

    async def _message(
        self,
        server_id: str,
        method: str,
        params: dict[str, Any],
        tool_call_id: str | None,
        delivery: _AcpToolDelivery | None = None,
    ) -> schema.MessageMcpResponse:
        if self._server_id is None or server_id != self._server_id:
            raise RequestError.resource_not_found()
        try:
            return schema.McpResultResponse(
                result=await self._dispatch(method, params, tool_call_id or None, delivery=delivery)
            )
        except RequestError as error:
            return schema.McpErrorResponse(error=schema.McpError.model_validate(error.to_error_obj()))

    @asynccontextmanager
    async def _loopback(self, *, http: bool) -> AsyncIterator[schema.HttpMcpServer | schema.McpServerStdio]:
        token = self._token
        assert token is not None
        app = web.Application(client_max_size=16 * 1024 * 1024)
        app.router.add_post("/mcp", self._http_request)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            url = f"http://127.0.0.1:{runner.addresses[0][1]}/mcp"
            if http:
                yield schema.HttpMcpServer(
                    name=SERVER_NAME,
                    url=url,
                    headers=[schema.HttpHeader(name="Authorization", value=f"Bearer {token}")],
                )
            else:
                yield schema.McpServerStdio(
                    name=SERVER_NAME,
                    command=sys.executable,
                    args=["-I", str(_STDIO_SCRIPT)],
                    env=[
                        schema.EnvVariable(name=_STDIO_URL, value=url),
                        schema.EnvVariable(name=_STDIO_TOKEN, value=token),
                    ],
                )
        finally:
            await runner.cleanup()

    async def _http_request(self, request: web.Request) -> web.Response:
        if "Origin" in request.headers:
            raise web.HTTPForbidden()
        provided = request.headers.get("Authorization", "").encode()
        if self._token is None or not secrets.compare_digest(provided, f"Bearer {self._token}".encode()):
            raise web.HTTPUnauthorized()
        turn_id = self._turn_id
        try:
            message = await request.json()
        except ValueError:
            return _rpc_error(None, -32700, "Parse error")
        if (
            not isinstance(message, dict)
            or message.get("jsonrpc") != "2.0"
            or not isinstance(message.get("method"), str)
        ):
            return _rpc_error(None, -32600, "Expected a JSON-RPC 2.0 request object with a string method.")
        request_id = message.get("id")
        if "id" not in message:
            return web.Response(status=202)
        params = message.get("params", {})
        if not isinstance(params, dict):
            return _rpc_error(request_id, -32602, "MCP request 'params' must be an object.")
        try:
            if message["method"] == "tools/call" and self._turn_id != turn_id:
                raise _inactive_host_tool_run()
            delivery = _AcpToolDelivery()
            result = await self._dispatch(message["method"], params, delivery=delivery)
        except RequestError as exc:
            return _rpc_error(request_id, exc.code, str(exc), exc.data)
        response = web.json_response({"jsonrpc": "2.0", "id": request_id, "result": result})
        await response.prepare(request)
        await response.write_eof()
        if result.get("isError") is False:
            await delivery.commit()
        return response


def _rpc_error(request_id: Any, code: int, message: str, data: Any = None) -> web.Response:
    return web.json_response(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message, "data": data}}
    )
