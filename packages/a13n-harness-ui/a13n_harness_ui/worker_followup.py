"""Explicit completion for a Host-admitted, lifecycle-only Coordinator follow-up."""

from a13n_harness.capabilities.steering import steering_input_ids
from a13n_harness.context import AgentContext
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import ToolDefinition

WORKER_FOLLOWUP_ID = "a13n.harness-ui.worker-followup"


class WorkerFollowup(AbstractCapability[AgentContext]):
    id = WORKER_FOLLOWUP_ID
    inspected = False

    def get_instructions(self) -> str:
        return (
            "After inspecting the worker, call finish_worker_followup if offered and there is nothing new to report. "
            "Otherwise handle new work, report a blocker, or answer the user normally."
        )

    def _can_finish(self, ctx: RunContext[AgentContext]) -> bool:
        return (
            self.inspected
            and not ctx.pending_messages
            and not steering_input_ids(
                [
                    message
                    for message in ctx.messages
                    if (message.metadata or {}).get("a13n.steering-run") == ctx.deps.run_id
                ]
            )
        )

    async def prepare_output_tools(
        self, ctx: RunContext[AgentContext], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        if self._can_finish(ctx):
            return tool_defs
        return [tool for tool in tool_defs if tool.name != "finish_worker_followup"]

    def finish_worker_followup(self, ctx: RunContext[AgentContext]) -> None:
        """End this lifecycle check without a reply only if the inspected outcome needs no further action or report."""
        if not self._can_finish(ctx):
            raise ModelRetry("Handle the pending input before finishing this turn.")
