"""Managed foreground tools that commit ownerless external requests."""

from __future__ import annotations

from typing import Any

from pydantic import JsonValue, ValidationError
from pydantic_ai import RunContext, ToolFailed
from pydantic_ai.messages import ModelResponse
from pydantic_ai.tools import Tool
from pydantic_ai.toolsets import ToolsetTool

from a13n_harness._tool_execution import _ACP_EXTERNAL_CALL, TOOL_EXECUTION_METADATA_KEY
from a13n_harness.context import AgentContext
from a13n_harness.tool_execution import ExternalExecutionKind, ExternalExecutionState
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
from a13n_harness.tools.invocation import TOOL_EXECUTION_BOUNDARY_CAPABILITY_ID, ToolExecutionBoundaryCapability
from a13n_harness.tools.metadata import HARNESS_TOOL_METADATA_KEY, HarnessToolMetadata, ToolOutputPolicy

from ._instructions import InstructionFunctionToolset


class AsyncDeferredToolset(InstructionFunctionToolset):
    """Expose managed external-admission tools only when the Host binds a runtime."""

    async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
        if ctx.deps.tool_execution is None or not isinstance(
            ctx.capabilities.get(TOOL_EXECUTION_BOUNDARY_CAPABILITY_ID), ToolExecutionBoundaryCapability
        ):
            return {}
        return await super().get_tools(ctx)


def _native_call_scope(ctx: RunContext[AgentContext]) -> str | None:
    # Native dispatch (including approval resume) uses the last retained model response. A raw call
    # ID only identifies an invocation when it occurs exactly once in that response.
    responses = (message for message in reversed(ctx.messages) if isinstance(message, ModelResponse))
    response = next(responses, None)
    if response is None or not response.run_id or not ctx.tool_call_id:
        return None
    if sum(call.tool_call_id == ctx.tool_call_id for call in response.tool_calls) != 1:
        return None
    # The originating attempt and response timestamp survive retained-history replay. Count equal
    # timestamps within that attempt so even providers producing identical timestamps stay distinct.
    occurrence = sum(prior.run_id == response.run_id and prior.timestamp == response.timestamp for prior in responses)
    return f"native:{response.run_id}:{response.timestamp.isoformat()}:{occurrence}"


def external_admission_tool(
    *,
    kind: ExternalExecutionKind,
    identity: ToolIdentity,
    managed_id: str,
    name: str,
    description: str,
    parameters_json_schema: dict[str, JsonValue],
) -> Tool[AgentContext]:
    # from_schema preserves the declaration; the external state owns argument validation.
    async def admit(ctx: RunContext[AgentContext], /, **arguments: Any) -> dict[str, str]:
        runtime = ctx.deps.tool_execution
        assert runtime is not None  # AsyncDeferredToolset omits its tools without this binding.
        try:
            external = ExternalExecutionState(kind=kind, tool_identity=identity.tool_id, arguments=arguments)
        except ValidationError as exc:
            errors = "; ".join(error["msg"][:512] for error in exc.errors(include_input=False, include_url=False)[:4])
            raise ToolFailed(f"Invalid external tool arguments: {errors}") from exc
        acp_call = _ACP_EXTERNAL_CALL.get()
        if acp_call is None:
            display_call_id, scope = ctx.tool_call_id, _native_call_scope(ctx)
            verified = scope is not None
        else:
            display_call_id, verified = acp_call
            scope = "acp"
        record = await runtime.admit_external(
            external,
            thread_id=ctx.deps.thread_id,
            run_id=ctx.deps.run_id,
            tool_call_id=display_call_id,
            tool_name=name,
            tool_call_id_verified=verified,
            tool_call_scope=scope,
        )
        return record.receipt()

    tool = Tool[AgentContext].from_schema(admit, name, description, parameters_json_schema, takes_ctx=True)
    tool.strict = False
    tool.metadata = {
        TOOL_IDENTITY_KEY: identity,
        HARNESS_TOOL_METADATA_KEY: HarnessToolMetadata(
            tool_id=managed_id,
            effects=frozenset({"external_communication"}),
            credential_audiences=(),
            idempotency="none",
            output_policy=ToolOutputPolicy(max_inline_bytes=4096, max_output_bytes=4096, overflow="fail"),
        ),
        TOOL_EXECUTION_METADATA_KEY: "external",
    }
    return tool
