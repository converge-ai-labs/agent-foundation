"""Run-local native capture before external stream consumption."""

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.messages import AgentStreamEvent, FunctionToolResultEvent, ToolReturnPart

from a13n_harness.capabilities.input import InputCapability
from a13n_harness.context import AgentContext
from a13n_harness.events import _RunEventEmitter


class ProducerCaptureCapability(AbstractCapability[AgentContext]):
    """Observe one native attempt, excluding reentrant helper-model execution."""

    id = "a13n.producer-capture"

    def __init__(self, emitter: _RunEventEmitter, attempt_id: str) -> None:
        self.emitter, self.attempt_id = emitter, attempt_id

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="outermost", wraps=(InputCapability,))

    async def on_event(self, ctx: RunContext[AgentContext], *, event: AgentStreamEvent) -> None:
        if ctx.run_id == self.attempt_id:
            if isinstance(event, FunctionToolResultEvent):
                if isinstance(event.part, ToolReturnPart) and ctx.deps._run_capability("a13n.skills") is not None:
                    from a13n_harness.capabilities.skills import _settle_skill_checkpoint

                    _settle_skill_checkpoint(ctx.deps, event.part)
                ctx.deps._tool_executions.observed_returns.add(event.part.tool_call_id)
            self.emitter.observe(event)
