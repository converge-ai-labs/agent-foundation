"""Logical-Run associations and retained resources for tool execution."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from inspect import iscoroutinefunction
from typing import Any, Literal, cast

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    RetryPromptPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.tools import ToolDefinition

from a13n_harness.tool_execution import (
    _OWNED_TOOL_EXECUTION,
    StoredToolExecution,
    ToolExecutionConfig,
    ToolExecutionRecord,
    ToolExecutionRuntime,
    settle_tool_result_parts,
)

TOOL_EXECUTION_METADATA_KEY = "a13n.tool-execution"
RESOLVE_TOOL_HANDOFF_KEY = "a13n.resolve-tool-handoff"
INSPECT_ON_HANDOFF_KEY = "a13n.inspect-on-handoff"
_ACP_HOST_TOOL: ContextVar[bool] = ContextVar("a13n_acp_host_tool", default=False)
_ACP_EXTERNAL_CALL: ContextVar[tuple[str, bool] | None] = ContextVar("a13n_acp_external_call", default=None)


@dataclass
class _AcpToolDelivery:
    """One request's result candidate, committed by the transport after writing it."""

    pending: tuple[ToolExecutionRuntime, ToolExecutionRecord] | None = None
    receipt: tuple[str, str] | None = None
    on_receipt: Callable[[tuple[str, str]], None] | None = None

    async def commit(self) -> None:
        if self.receipt is not None and self.on_receipt is not None:
            self.on_receipt(self.receipt)
            self.receipt = None
        pending, self.pending = self.pending, None
        if pending is not None:
            runtime, record = pending
            await runtime.acknowledge_delivery(record.thread_id, record.execution_id)


_ACP_TOOL_DELIVERY: ContextVar[_AcpToolDelivery | None] = ContextVar("a13n_acp_tool_delivery", default=None)


type ToolHandoffMode = (
    Literal["owned", "owned_auto", "control", "process", "external"] | Callable[[], Awaitable[Any]] | None
)


def declared_tool_handoff(tool: ToolDefinition) -> ToolHandoffMode:
    """Read static retention metadata without consulting runtime state."""
    metadata = tool.metadata or {}
    inspect = metadata.get(INSPECT_ON_HANDOFF_KEY)
    if iscoroutinefunction(inspect):
        return inspect
    mode = metadata.get(TOOL_EXECUTION_METADATA_KEY)
    if isinstance(mode, str) and mode in ("owned", "owned_auto", "control", "process", "external"):
        return cast(ToolHandoffMode, mode)
    return None


def resolve_tool_handoff(tool: ToolDefinition, arguments: dict[str, Any]) -> ToolHandoffMode:
    mode = declared_tool_handoff(tool)
    resolver = (tool.metadata or {}).get(RESOLVE_TOOL_HANDOFF_KEY)
    if mode == "owned" and callable(resolver):
        return resolver(arguments)
    return mode


class RunToolExecutions:
    """Retain original scopes and settle calls without replaying their effects."""

    def __init__(self) -> None:
        self.config = ToolExecutionConfig()
        self.enabled = False
        self.usage_pending = 0
        self.handoff_requested = asyncio.Event()
        self.unsupported_calls: set[str] = set()
        self.handoff_ready = asyncio.Event()
        self.handoff_ready.set()
        # Retained runners still dispatch against their original step's native discovery evidence.
        self.history_calls: set[str] = set()
        self.calls: dict[str, ToolExecutionRecord] = {}
        self.returns: dict[str, Any] = {}
        self.observed_returns: set[str] = set()
        self.streamed_returns: set[str] = set()
        self.deliveries: dict[str, str] = {}
        self.result_origins: dict[str, ToolExecutionRecord] = {}
        self._leases = 0
        self._drained = asyncio.Event()
        self._drained.set()
        self.closing = False
        self.owner: asyncio.Task[None] | None = None

    def block_handoff(self, call_id: str) -> None:
        self.unsupported_calls.add(call_id)
        self.handoff_ready.clear()

    def unblock_handoff(self, call_id: str) -> None:
        self.unsupported_calls.discard(call_id)
        if not self.unsupported_calls:
            self.handoff_ready.set()

    @property
    def retained(self) -> bool:
        return self._leases > 0

    def retain(self) -> Callable[[], Awaitable[None]]:
        if self.closing:
            raise RuntimeError("Run resource scope no longer admits invocations")
        self._leases += 1
        self._drained.clear()

        async def release() -> None:
            self._leases -= 1
            if not self._leases:
                self._drained.set()
                if self.closing and self.owner is not None:
                    await asyncio.shield(self.owner)

        return release

    async def drain(self) -> None:
        await self._drained.wait()

    async def wait_foreground(
        self, runtime: ToolExecutionRuntime, thread_id: str, execution_id: str, *, automatic: bool = False
    ) -> StoredToolExecution | None:
        """Release only the waiter on handoff; the runtime keeps the operation."""
        if self.handoff_requested.is_set():
            return await runtime.result(thread_id, execution_id)
        waiter = asyncio.create_task(
            runtime.wait(
                thread_id,
                execution_id,
                foreground=True,
                timeout_seconds=(
                    self.config.foreground_wait_seconds if automatic or self.config.mode == "auto" else None
                ),
            )
        )
        handoff = asyncio.create_task(self.handoff_requested.wait())
        try:
            await asyncio.wait((waiter, handoff), return_when=asyncio.FIRST_COMPLETED)
            if waiter.done():
                result = waiter.result()
                if result is not None and result.record.terminal:
                    return result
        finally:
            waiter.cancel()
            handoff.cancel()
            await asyncio.gather(waiter, handoff, return_exceptions=True)
        # Completion can win while waiter cleanup yields. Read pending state
        # only afterward, keeping receipt settlement synchronous with this view.
        return await runtime.result(thread_id, execution_id)

    async def wait_control[T](self, observe: Callable[[float], Awaitable[T]], *, timeout_seconds: float) -> T:
        if timeout_seconds == 0:
            return await observe(0)
        return await self.wait_or_inspect(lambda: observe(timeout_seconds), lambda: observe(0))

    async def wait_or_inspect[T](self, wait: Callable[[], Awaitable[T]], inspect: Callable[[], Awaitable[T]]) -> T:
        """On immediate steering, drain the observer and read its current state."""
        # Nested controls belong to the retained runner. Only its outer waiter
        # yields to steering; changing nested results would alter that program.
        if _OWNED_TOOL_EXECUTION.get():
            return await wait()
        if self.handoff_requested.is_set():
            return await inspect()

        waiter = asyncio.ensure_future(wait())
        handoff = asyncio.create_task(self.handoff_requested.wait())
        try:
            await asyncio.wait((waiter, handoff), return_when=asyncio.FIRST_COMPLETED)
            if waiter.done():
                return waiter.result()
        finally:
            waiter.cancel()
            handoff.cancel()
            await asyncio.gather(waiter, handoff, return_exceptions=True)
        # Poll after draining the cancelled observer so final output and a
        # completion racing with handoff are not replaced by a stale snapshot.
        if not waiter.cancelled() and waiter.exception() is None:
            return waiter.result()
        return await inspect()

    def receipt(self, record: ToolExecutionRecord) -> dict[str, str]:
        value = record.receipt()
        if _ACP_HOST_TOOL.get():
            from a13n_harness.tools._output import _NESTED_TOOL_EXECUTION

            delivery = _ACP_TOOL_DELIVERY.get()
            if delivery is not None and not (_OWNED_TOOL_EXECUTION.get() or _NESTED_TOOL_EXECUTION.get()):
                delivery.receipt = record.execution_id, record.status
        else:
            self.returns[record.tool_call_id] = value
        return value

    def delivered_result(
        self, runtime: ToolExecutionRuntime, call_id: str, record: ToolExecutionRecord, result: Any
    ) -> Any:
        if _ACP_HOST_TOOL.get():
            from a13n_harness.tools._output import _NESTED_TOOL_EXECUTION

            delivery = _ACP_TOOL_DELIVERY.get()
            # A nested result can be consumed privately by CodeAct and never reach the peer.
            if delivery is not None and not (_OWNED_TOOL_EXECUTION.get() or _NESTED_TOOL_EXECUTION.get()):
                delivery.pending = runtime, record
            return result
        self.returns[call_id] = result
        self.deliveries[call_id] = record.execution_id
        # Stream consumers may observe results after canonical acknowledgement or
        # store eviction. Keep provenance for the lifetime of this Run.
        self.result_origins[call_id] = record
        return result

    def settle(self, messages: Sequence[ModelMessage]) -> tuple[ModelMessage, ...]:
        """Insert owned returns before generic interruption fills missing calls."""
        settled = list(messages)
        present = {
            part.tool_call_id
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart | RetryPromptPart)
        }
        pending = [
            part
            for message in messages
            for part in message.parts
            if isinstance(part, ToolCallPart) and part.tool_call_id in self.returns and part.tool_call_id not in present
        ]
        parts: list[ToolReturnPart | UserPromptPart] = []
        for call in pending:
            parts.extend(settle_tool_result_parts(call, self.returns[call.tool_call_id]))
        if parts:
            if settled and isinstance(settled[-1], ModelRequest):
                settled[-1] = replace(settled[-1], parts=[*settled[-1].parts, *parts])
            else:
                settled.append(ModelRequest(parts=parts))
        return tuple(settled)

    async def reconcile(
        self, runtime: ToolExecutionRuntime | None, thread_id: str, messages: Sequence[ModelMessage]
    ) -> None:
        if runtime is None or not self.deliveries:
            return
        for message in messages:
            if not isinstance(message, ModelRequest):
                continue
            for part in message.parts:
                if isinstance(part, ToolReturnPart) and (execution_id := self.deliveries.get(part.tool_call_id)):
                    await runtime.acknowledge_delivery(thread_id, execution_id)
                    self.deliveries.pop(part.tool_call_id)
