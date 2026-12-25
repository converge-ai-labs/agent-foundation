"""Context-management Toolsets with concrete handoff state transitions."""

from __future__ import annotations

import asyncio
from secrets import token_urlsafe
from typing import Annotated, Literal, TypedDict

from pydantic import Field
from pydantic_ai import ModelRetry, RunContext, Tool
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.toolsets import FunctionToolset

from a13n_harness._handoff import (
    _HANDOFF_STATE_VERSION,
    HANDOFF_CAPABILITY_ID,
    HANDOFF_TOOL_METADATA_KEY,
    _HandoffState,
    _render_summary,
    _safe_context_error_code,
)
from a13n_harness.context import AgentContext
from a13n_harness.environment.mounts import EnvironmentFileRef
from a13n_harness.errors import DefinitionError
from a13n_harness.events import (
    ContextOperationFailedPayload,
    ContextOperationPreparedPayload,
    ContextOperationStartedPayload,
    emit_harness_event,
)
from a13n_harness.observation import observe_operation, observe_output, record_span_metadata
from a13n_harness.tools._output import _NESTED_TOOL_EXECUTION

from ._instructions import InstructionFunctionToolset, tool_guidance
from .events import HandoffSummaryEvent

_HANDOFF_INSTRUCTION = tool_guidance("summarize")


class HandoffDeferredResult(TypedDict):
    status: Literal["busy", "already_prepared"]
    accepted: Literal[False]
    message: str


def _handoff_busy_result() -> HandoffDeferredResult:
    return {
        "status": "busy",
        "accepted": False,
        "message": "Wait for retained CodeAct executions and inspect their results before summarizing.",
    }


class HandoffToolset:
    """Own the model-facing summarize transition for one run-local handoff state."""

    def __init__(
        self,
        *,
        owner: AbstractCapability[AgentContext],
        context: AgentContext,
        state: _HandoffState,
    ) -> None:
        self._owner = owner
        self._context = context
        self._state = state.model_copy(deep=True)
        self._state_lock = asyncio.Lock()

    @property
    def state(self) -> _HandoffState:
        return self._state.model_copy(deep=True)

    def get_toolset(self) -> FunctionToolset[AgentContext]:
        return InstructionFunctionToolset(
            tools=[Tool(self.summarize, metadata={HANDOFF_TOOL_METADATA_KEY: True})],
            id="a13n-handoff-tools",
            guidance=_HANDOFF_INSTRUCTION,
        )

    async def replace_state(self, state: _HandoffState) -> None:
        state = state.model_copy(deep=True)
        await self._context.state.write(
            HANDOFF_CAPABILITY_ID,
            state,
            version=_HANDOFF_STATE_VERSION,
        )
        self._state = state

    async def summarize(
        self,
        ctx: RunContext[AgentContext],
        content: Annotated[
            str,
            Field(
                min_length=1,
                description=(
                    "Narrative continuation summary preserving intent, outcomes, decisions, relevant past "
                    "interactions, and next step without copying task lists or note bodies."
                ),
            ),
        ],
        files_to_inspect: Annotated[
            list[EnvironmentFileRef] | None,
            Field(
                default=None,
                description="Environment aliases and paths to remind the resumed agent to inspect; no contents are loaded.",
            ),
        ] = None,
    ) -> str | HandoffDeferredResult:
        self._require_context(ctx)
        if _NESTED_TOOL_EXECUTION.get():
            raise ToolFailed("Handoff must be called directly, outside CodeAct.")
        rendered = _render_summary(content)
        if not rendered.removeprefix("# Context Summary").strip():
            raise ModelRetry("Provide a non-blank continuation summary, not just its heading.")
        if ctx.deps._tool_executions.history_calls:
            return _handoff_busy_result()
        async with self._state_lock:
            if self._state.summary is not None:
                return {
                    "status": "already_prepared",
                    "accepted": False,
                    "message": "An earlier summary is already pending. This submission did not replace it.",
                }
            operation_id = self._state.operation_id or f"handoff-{token_urlsafe(9)}"
            state = _HandoffState(
                operation_id=operation_id,
                summary=rendered,
                files=tuple(files_to_inspect or ()),
            )
            if self._state.operation_id is None:
                started = state.model_copy(update={"summary": None, "files": ()})
                await self.replace_state(started)
                await emit_harness_event(
                    ctx.deps.events,
                    kind="context",
                    payload=ContextOperationStartedPayload(
                        type="handoff_started",
                        operation_id=operation_id,
                    ),
                )
            try:
                with observe_operation(
                    "handoff",
                    capability_id=self._owner.id,
                    operation_id=operation_id,
                ) as span:
                    record_span_metadata(
                        span,
                        {
                            "handoff.summary_bytes": len(rendered.encode("utf-8")),
                            "handoff.file_count": len(state.files),
                        },
                    )
                    await self.replace_state(state)
                    observe_output(span, {"state_replaced": True, "file_count": len(state.files)}, status="prepared")
            except BaseException as exc:
                error_code = _safe_context_error_code(exc)
                await emit_harness_event(
                    ctx.deps.events,
                    kind="context",
                    payload=ContextOperationFailedPayload(
                        type="handoff_failed",
                        operation_id=operation_id,
                        failed_phase="summary_persistence",
                        error_code=error_code,
                        retryable=True,
                    ),
                )
                raise
            await emit_harness_event(
                ctx.deps.events,
                kind="context",
                payload=ContextOperationPreparedPayload(
                    type="handoff_prepared",
                    operation_id=operation_id,
                    summary_size=len(rendered.encode("utf-8")),
                    files_count=len(state.files),
                ),
            )
            await ctx.emit(
                HandoffSummaryEvent(
                    operation_id=operation_id,
                    tool_call_id=ctx.tool_call_id,
                    summary=rendered,
                    files=state.files,
                )
            )
            return "Summary accepted. The next model boundary will continue from restored context."

    def _require_context(self, ctx: RunContext[AgentContext]) -> None:
        if ctx.deps is not self._context or ctx.capabilities.get(HANDOFF_CAPABILITY_ID) is not self._owner:
            raise DefinitionError(
                "Handoff Toolset cannot cross logical runs.",
                code="capability_scope_invalid",
            )


__all__ = ["HandoffToolset"]
