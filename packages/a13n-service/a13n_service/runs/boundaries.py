"""Serial Host checkpoint control, independent of public event delivery.

Each native boundary freezes state, delivered memory cursors and display together.
Model requests overlap checkpoint I/O; tools wait for commit and steering before effects.
Parallel tools share one completion. Only the primary native run stages checkpoints.
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal, Never

from a13n_harness import AgentContext, HarnessState
from a13n_harness.capabilities import CompactionCapability, HandoffCapability
from a13n_harness.capabilities.input import InputCapability
from a13n_harness.model_context import ModelContextCoordinatorCapability
from pydantic_ai import RunContext
from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
    CombinedCapability,
    Hooks,
    ValidatedToolArgs,
    WrapRunHandler,
)
from pydantic_ai.messages import ModelMessage, ToolCallPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import ToolDefinition

from a13n_service.runs.display import Snapshot, open_tool_calls


@dataclass(slots=True)
class Staged:
    """One immutable checkpoint cut and its pre-effect completion signal."""

    at: Literal["input", "model", "tool"]
    state: HarnessState
    cursors: dict[str, str | None]
    display: Snapshot
    completed: asyncio.Future[None]


async def close_realtime_tool(ctx: RunContext) -> Never:
    """Settle unfinished calls in native history and stop this tool before dispatch."""
    assert ctx.realtime_session is not None
    await ctx.realtime_session.close()
    raise asyncio.CancelledError


class Boundaries(AbstractCapability[AgentContext]):
    id = "a13n.service.boundaries"

    def __init__(self, cursors: Callable[[], dict[str, str | None]], *, handoff: asyncio.Event | None = None) -> None:
        self.cursors = cursors
        self.handoff = handoff
        self.freeze_display: Callable[[frozenset[str]], Snapshot] | None = None
        self.primary: str | None = None
        self.accepting_steers = False
        self._queue: asyncio.Queue[Staged | None] = asyncio.Queue(maxsize=1)
        self._writer: asyncio.Task[None] | None = None
        self._completed: asyncio.Future[None] | None = None
        self._closed = False
        self.staged_length = -1
        self.wait_for_model = False
        self.staging = asyncio.Lock()
        self.pending_live: Staged | None = None
        self.canonical_messages: Callable[[list[ModelMessage]], list[ModelMessage]] | None = None
        self.before_dispatch: Callable[[str], Awaitable[bool]] | None = None

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        if not ctx.realtime:
            return self
        # Bound methods share the checkpoint queue, writer and lease with stage_live.
        return Hooks(
            id=self.id, ordering=self.get_ordering(), run=self.wrap_run, before_tool_execute=self.before_tool_execute
        )

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(
            position="innermost", wrapped_by=(ModelContextCoordinatorCapability, CompactionCapability)
        )

    @asynccontextmanager
    async def process(self, commit: Callable[[Staged], Awaitable[None]]) -> AsyncGenerator[None]:
        """Own the serial writer; failure cancels execution and wakes tool waiters."""
        try:
            async with asyncio.TaskGroup() as tasks:
                self._writer = tasks.create_task(self._process(commit))
                yield
                await self._queue.put(None)
        except ExceptionGroup as error:
            # A single writer/execution failure keeps its Service error or lease semantics.
            if len(error.exceptions) == 1:
                failure = error.exceptions[0]
                raise failure from failure.__cause__
            raise
        finally:
            self._closed = True
            if self._completed is not None and not self._completed.done():
                self._completed.cancel()
            while not self._queue.empty():
                pending = self._queue.get_nowait()
                if pending is not None and not pending.completed.done():
                    pending.completed.cancel()
                self._queue.task_done()

    async def _process(self, commit: Callable[[Staged], Awaitable[None]]) -> None:
        while True:
            staged = await self._queue.get()
            try:
                if staged is self.pending_live:
                    self.pending_live = None
                if staged is None:
                    return
                try:
                    if self._closed:
                        continue
                    await commit(staged)
                    if not staged.completed.done():
                        staged.completed.set_result(None)
                finally:
                    if not staged.completed.done():
                        staged.completed.cancel()
            finally:
                self._queue.task_done()

    def stop(self) -> None:
        """Keep the committed handoff cut; discard subsequent staged checkpoints."""
        self._closed = True

    async def drain(self) -> None:
        """Finish checkpoint and steering work before native scope teardown."""
        await self._queue.join()

    async def wrap_run(self, ctx: RunContext[AgentContext], *, handler: WrapRunHandler) -> Any:
        owner = self.primary is None
        if owner:
            self.primary = ctx.run_id
            # A preempted request may restart with the same message count but new steering input.
            self.staged_length = -1
            self.accepting_steers = True
        try:
            try:
                result = await handler()
            except Exception:
                if owner:
                    self.accepting_steers = False
                    await self.drain()
                raise
            if owner:
                self.accepting_steers = False
                # Steering can read attachments through the still-entered Environment.
                await self.drain()
            return result
        finally:
            if owner:
                self.accepting_steers = False
                self.primary = None

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if ctx.run_id == self.primary:
            completed = await self._stage(ctx, ctx.messages, "model")
            if self.handoff is not None and self.handoff.is_set():
                # The writer commits the handoff cut and cancels the run before dispatching another request.
                await asyncio.shield(completed)
            elif self.wait_for_model or ctx.deps.context_recovery_pending:
                # Commit replacement history and its consumed allowance under the
                # existing lease fence before any recovery request can dispatch.
                await asyncio.shield(completed)
        return request_context

    async def before_tool_execute(
        self, ctx: RunContext[AgentContext], *, call: ToolCallPart, tool_def: ToolDefinition, args: ValidatedToolArgs
    ) -> ValidatedToolArgs:
        if ctx.run_id == self.primary:
            async with self.staging:
                self.pending_live = None
                messages = self.canonical_messages(ctx.messages) if self.canonical_messages else ctx.messages
                completed = await self._stage(ctx, messages, "tool")
            await asyncio.shield(completed)
            if self.before_dispatch is not None and not await self.before_dispatch(call.tool_call_id):
                await close_realtime_tool(ctx)
        return args

    async def stage_live(self, capture: Callable[[], Awaitable[HarnessState]]) -> None:
        async with self.staging:
            if self._closed:
                return
            state = await capture()
            assert self.freeze_display is not None
            display = self.freeze_display(open_tool_calls(state.message_history))
            cursors = self.cursors()
            self.staged_length = -1
            if self.pending_live is not None:
                self.pending_live.state, self.pending_live.display, self.pending_live.cursors = state, display, cursors
            else:
                self.pending_live = Staged("input", state, cursors, display, asyncio.get_running_loop().create_future())
                await self._queue.put(self.pending_live)

    async def _stage(
        self, ctx: RunContext[AgentContext], messages: list[ModelMessage], at: Literal["input", "model", "tool"]
    ) -> asyncio.Future[None]:
        if self._closed:
            raise asyncio.CancelledError
        # Only parallel tools share a cut. A model boundary can replace equal-length
        # history or write a compaction disposition without changing message count.
        if at == "tool" and len(messages) == self.staged_length:
            assert self._completed is not None
            return self._completed
        # Reserve before the first await: parallel tools wait for the same cut.
        self.staged_length = len(messages)
        completed = asyncio.get_running_loop().create_future()
        self._completed = completed
        try:
            cursors, open_calls = self.cursors(), open_tool_calls(messages)
            state = await ctx.deps.export_state(messages)
            assert self.freeze_display is not None
            display = self.freeze_display(open_calls)
            await self._queue.put(Staged(at, state, cursors, display, completed))
        except BaseException:
            completed.cancel()
            raise
        return completed


class InputBoundary(AbstractCapability[AgentContext]):
    """Commit revocable input before any context transform can derive a summary from it."""

    id = "a13n.service.input-boundary"

    def __init__(self, boundaries: Boundaries, pending: Callable[[list[ModelMessage]], bool]) -> None:
        self.boundaries = boundaries
        self.pending = pending

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        return CombinedCapability([]) if ctx.realtime else self

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(
            # Handoff is outermost; join its tier before applying relative ordering.
            position="outermost",
            wraps=(HandoffCapability, CompactionCapability, ModelContextCoordinatorCapability),
            wrapped_by=(InputCapability,),
        )

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if ctx.run_id == self.boundaries.primary and self.pending(ctx.messages):
            completed = await self.boundaries._stage(ctx, ctx.messages, "input")
            await asyncio.shield(completed)
        return request_context
