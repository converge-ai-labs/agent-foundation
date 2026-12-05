from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import pytest
from a13n_harness import AgentContext, AgentSpec, DeferredToolResume, HarnessBuilder, RunBindings
from a13n_harness.capabilities import ToolReviewAssessment, ToolReviewRequest, ToolReviewResult
from a13n_harness.capabilities.tool_review import ToolReviewPolicy
from a13n_harness.content import ContentItem, ContentMetadata
from a13n_harness.mcp import InitializationRetryClient, MCPServer
from a13n_harness.tools import ToolIdentity, ToolPermissions, ToolPermissionsCapability, source_tool_id
from a13n_harness.tools.approval import APPROVAL_PRESENTATION_KEY, ApprovalPresentation, approval_presentation
from fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import ValidationError
from pydantic_ai import RunContext, ToolApproved
from pydantic_ai.capabilities import Capability
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelMessage, ModelRequest, TextContent, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.tools import DeferredToolResults, Tool
from pydantic_ai.toolsets import FunctionToolset

pytestmark = pytest.mark.anyio


def test_approval_presentation_hides_url_credentials_and_command_arguments() -> None:
    assert approval_presentation({"url": "https://user:secret@example.org/page?token=secret#fragment"})["target"] == (
        "url: https://example.org/page"
    )
    assert approval_presentation({"command": "deploy --token secret"})["target"] == "command: [arguments hidden]"
    assert approval_presentation({"command": "deploy"}, reason="review")["reason"] == (
        "Tool reviewer requires approval."
    )
    with pytest.raises(ValidationError):
        ApprovalPresentation.model_validate({"reason": "api_key=secret"})


def _model(name: str = "execute", arguments: dict | None = None) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        if any(
            isinstance(part, ToolReturnPart) and part.outcome != "retried"
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
        ):
            yield "done"
        else:
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments or {}), tool_call_id="call-1")}

    return FunctionModel(stream_function=stream)


@dataclass
class _Reviewer:
    risk: str = "low"
    requests: list[ToolReviewRequest] = field(default_factory=list)

    async def review(self, request: ToolReviewRequest, *, context: AgentContext) -> ToolReviewResult:
        del context
        self.requests.append(request)
        return ToolReviewResult(assessment=ToolReviewAssessment(risk=self.risk, reason="test review"))


def test_selector_specificity_and_inherited_defaults() -> None:
    policy = ToolPermissions(default="deny", rules={"environment.*": "ask", "environment.shell_exec": "inherit"})
    assert policy.resolve(ToolIdentity("environment.shell_exec", "review")) == "review"
    assert policy.resolve(ToolIdentity("environment.read")) == "ask"
    assert policy.resolve(ToolIdentity("other")) == "deny"
    assert source_tool_id("a/b", "x*y", kind="mcp") == "mcp/a%2Fb/x%2Ay"
    with pytest.raises(ValueError):
        ToolPermissions(rules={"mcp/*/delete": "deny"})


@pytest.mark.parametrize("mode", ["deny"])
async def test_native_tools_are_gated_before_custom_validation(mode: str) -> None:
    steps = []

    def validate(ctx: RunContext[AgentContext]) -> None:
        assert ctx.deps.tool_approval is not None
        steps.append("validate")

    def execute(ctx: RunContext[AgentContext]) -> str:
        assert ctx.deps.tool_approval is not None
        assert not ctx.deps.tool_approval.approved
        steps.append("execute")
        return "ok"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model(),
        output_type=str,
        capabilities=(
            Capability(toolsets=[FunctionToolset([Tool(execute, args_validator=validate)], id="native-tools")]),
            ToolPermissionsCapability(ToolPermissions(rules={"tool/native-tools/execute": mode})),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.status == "completed"
    assert steps == ([] if mode == "deny" else ["validate", "execute"])


async def test_native_approval_satisfies_permission_and_tool() -> None:
    seen = []
    executed = []

    def execute(ctx: RunContext[AgentContext]) -> str:
        approval = ctx.deps.tool_approval
        assert approval is not None
        seen.append(approval.approved)
        if not approval.approved:
            raise ApprovalRequired(metadata={"reason": "Confirm business action"})
        executed.append(True)
        return "ok"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model(),
        output_type=str,
        capabilities=(
            Capability(toolsets=[FunctionToolset([execute], id="business")]),
            ToolPermissionsCapability(ToolPermissions(default="ask")),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.status == "suspended"
    assert not seen
    requests = result.deferred
    assert requests is not None
    assert "a13n.harness.tool-approval" not in requests.metadata["call-1"]
    result = await executable.run(
        previous_state=result.state,
        deferred_resume=DeferredToolResume(requests, DeferredToolResults(approvals={"call-1": ToolApproved()})),
        bindings=RunBindings.embedded(),
    )
    assert result.status == "completed"
    assert seen == [True]
    assert executed == [True]


@pytest.mark.parametrize("multipart", [True])
async def test_review_allow_is_not_human_approval_and_runs_before_validator(multipart: bool) -> None:
    reviewer = _Reviewer()
    executed = []

    def validate(ctx: RunContext[AgentContext], value: str) -> None:
        assert len(reviewer.requests) == 1
        assert not ctx.deps.tool_approval.approved

    def execute(ctx: RunContext[AgentContext], value: str) -> str:
        executed.append(value)
        return value

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model(arguments={"value": "hello"}),
        output_type=str,
        capabilities=(
            Capability(toolsets=[FunctionToolset([Tool(execute, args_validator=validate)], id="business")]),
            ToolPermissionsCapability(
                ToolPermissions(default="review"),
                reviewer=reviewer,
                policy=ToolReviewPolicy(on_flagged="approval_required"),
            ),
        ),
    )
    content = (
        [
            ContentItem("generated context", ContentMetadata(display=False, source_id="test.context")),
            "do",
            TextContent("this"),
        ]
        if multipart
        else "do this"
    )
    result = await executable.run(content, bindings=RunBindings.embedded())
    assert result.status == "completed"
    assert executed == ["hello"]
    assert len(reviewer.requests) == 1
    assert reviewer.requests[0].task == ("do\nthis" if multipart else "do this")


async def test_renaming_does_not_change_permission_identity() -> None:
    executed = []

    def execute() -> str:
        executed.append(True)
        return "ok"

    source = FunctionToolset([execute], id="business").renamed({"renamed": "execute"}).prefixed("visible")
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model("visible_renamed"),
        output_type=str,
        capabilities=(
            Capability(toolsets=[source]),
            ToolPermissionsCapability(ToolPermissions(rules={"tool/business/execute": "deny"})),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.status == "completed"
    assert executed == []


@pytest.mark.parametrize(("native_approval", "risk"), [(True, "extra_high")])
async def test_native_approval_satisfies_review_and_managed_policy(native_approval: bool, risk: str) -> None:
    from a13n_harness.tools import (
        HarnessTool,
        HarnessToolMetadata,
        InvocationPolicyCapability,
        InvocationPolicyDecision,
        ToolOutputPolicy,
    )

    seen = []
    policy_calls = []
    reviewer = _Reviewer(risk=risk)

    def execute(ctx: RunContext[AgentContext]) -> str:
        seen.append(ctx.deps.tool_approval.approved)
        return "ok"

    async def policy(invocation, metadata, *, context):
        policy_calls.append(invocation.tool_id)
        return InvocationPolicyDecision.require_approval("Approve the managed resource")

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(),
        capabilities=(
            Capability(
                toolsets=[
                    FunctionToolset(
                        [
                            HarnessTool(
                                execute,
                                requires_approval=native_approval,
                                harness_metadata=HarnessToolMetadata(
                                    tool_id="business.execute",
                                    effects=frozenset({"write"}),
                                    credential_audiences=(),
                                    idempotency="none",
                                    output_policy=ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096),
                                ),
                            )
                        ],
                        id="business",
                    )
                ]
            ),
            ToolPermissionsCapability(
                ToolPermissions(default="review"),
                reviewer=reviewer,
                policy=ToolReviewPolicy(on_flagged="approval_required"),
            ),
        ),
    )

    def bindings():
        return RunBindings.embedded(capabilities=(InvocationPolicyCapability(evaluator=policy),))

    result = await executable.run("go", bindings=bindings())
    assert result.status == "suspended"
    assert policy_calls == (["business.execute"] if risk == "low" else [])
    requests = result.deferred
    assert requests is not None
    assert "a13n.harness.tool-approval" not in requests.metadata["call-1"]
    assert seen == []
    result = await executable.run(
        previous_state=result.state,
        deferred_resume=DeferredToolResume(
            requests,
            DeferredToolResults(approvals={"call-1": ToolApproved()}),
        ),
        bindings=bindings(),
    )
    assert result.status == "completed"
    assert seen == [True]


# Profile and response shape are independent, so each value appears once.
@pytest.mark.parametrize(("response", "profile"), [("structured", "general")])
async def test_agent_reviewer_keeps_instruction_separate_and_requires_structured_output(
    reviewer_context, response, profile
) -> None:

    from a13n_harness.capabilities import AgentToolReviewer, ToolReviewConfig, ToolReviewError
    from pydantic_ai.messages import SystemPromptPart

    seen = []
    config = ToolReviewConfig(model="test-review", instruction="General <rule>", shell_instruction="Shell <rule>")

    async def review_model(messages, info):
        seen.append((messages, info))
        if response == "text":
            yield '{"risk":"low","reason":"Looks valid"}'
        else:
            yield {
                0: DeltaToolCall(name=info.output_tools[0].name, json_args='{"risk":"low","reason":"Validated call"}')
            }

    reviewer = AgentToolReviewer(FunctionModel(stream_function=review_model), config)
    request = ToolReviewRequest(
        tool_id="tool/test/execute",
        tool_call_id="test-call",
        tool_name="execute",
        parameters_schema={"type": "object"},
        arguments={},
        profile=profile,
    )
    if response == "text":
        with pytest.raises(ToolReviewError) as caught:
            await reviewer.review(request, context=reviewer_context)
        assert caught.value.code == "tool_review_failed"
        assert caught.value.usage
    else:
        result = await reviewer.review(request, context=reviewer_context)
        assert result.assessment.risk == "low" and result.usage
    assert len(seen) == 1
    messages, info = seen[0]
    assert info.function_tools == []
    assert [tool.name for tool in info.output_tools] == ["submit_tool_review"]
    assert info.model_settings["tool_choice"] == "auto"
    system = "\n".join(
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, SystemPromptPart)
    )
    assert "General &lt;rule&gt;" not in system and "Shell &lt;rule&gt;" not in system
    instruction = "\n".join(message.instructions or "" for message in messages if isinstance(message, ModelRequest))
    expected = "Shell" if profile == "shell" else "General"
    assert f"<custom-instruction>\n{expected} &lt;rule&gt;\n</custom-instruction>" in instruction


async def test_declarative_permissions_gate_native_tools_without_host_type_registration() -> None:
    from pydantic_ai.agent.spec import CapabilitySpec

    effects = []

    def execute() -> str:
        effects.append(True)
        return "not allowed"

    executable = HarnessBuilder().build(
        AgentSpec(capabilities=[CapabilitySpec(name="ToolPermissionsCapability", arguments={"default": "deny"})]),
        output_type=str,
        model=_model(),
        capabilities=(Capability(toolsets=[FunctionToolset([execute], id="business")]),),
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.status == "completed" and not effects


@pytest.mark.parametrize(
    ("mode", "permissions_first", "dynamic"),
    [
        ("allow", False, True),
        ("review", True, True),
    ],
)
async def test_capability_overrides_native_approval_declarations(mode, permissions_first, dynamic) -> None:
    from dataclasses import replace

    executed = []
    prepared = []
    reviewer = _Reviewer()

    async def prepare(ctx, definition):
        declaration = replace(definition, kind="unapproved")
        prepared.append(declaration)
        return declaration

    def execute(ctx: RunContext[AgentContext]) -> str:
        executed.append(ctx.deps.tool_approval.approved)
        return "ok"

    tool = Tool(execute, requires_approval=not dynamic, prepare=prepare if dynamic else None)
    tools = Capability(toolsets=[FunctionToolset([tool], id="business")])
    capabilities = [tools]
    if mode is not None:
        permissions = ToolPermissionsCapability(ToolPermissions(default=mode), reviewer=reviewer)
        capabilities = [permissions, tools] if permissions_first else [tools, permissions]
    executable = HarnessBuilder().build(AgentSpec(), model=_model(), output_type=str, capabilities=capabilities)
    first = await executable.run("go", bindings=RunBindings.embedded())
    if mode in {"allow", "review"}:
        assert first.status == "completed"
        assert executed == [False]
    elif mode == "deny":
        assert first.status == "completed"
        assert executed == []
    else:
        assert first.status == "suspended"
        assert executed == []
        assert len(first.deferred.approvals) == 1
        resumed = await executable.run(
            previous_state=first.state,
            deferred_resume=DeferredToolResume(
                first.deferred, DeferredToolResults(approvals={"call-1": ToolApproved()})
            ),
            bindings=RunBindings.embedded(),
        )
        assert resumed.status == "completed"
        assert executed == [True]
    assert len(reviewer.requests) == (1 if mode == "review" else 0)
    assert tool.requires_approval is (not dynamic)
    assert all(definition.kind == "unapproved" for definition in prepared)


@pytest.mark.parametrize("mode", ["deny"])
async def test_pending_native_approval_resumes_under_current_capability_policy(mode) -> None:
    executed = []

    def execute(ctx: RunContext[AgentContext]) -> str:
        executed.append(ctx.deps.tool_approval.approved)
        return "ok"

    tools = Capability(toolsets=[FunctionToolset([Tool(execute, requires_approval=True)], id="business")])

    def build(permission):
        return HarnessBuilder().build(
            AgentSpec(),
            model=_model(),
            output_type=str,
            capabilities=(tools, ToolPermissionsCapability(ToolPermissions(default=permission))),
        )

    first = await build("inherit").run("go", bindings=RunBindings.embedded())
    assert first.status == "suspended"
    result = await build(mode).run(
        previous_state=first.state,
        deferred_resume=DeferredToolResume(first.deferred, DeferredToolResults(approvals={"call-1": ToolApproved()})),
        bindings=RunBindings.embedded(),
    )
    assert result.status == "completed"
    assert executed == ([] if mode == "deny" else [True])


@pytest.mark.parametrize(
    ("hints", "settings", "expected", "risk", "native_approval"),
    [
        ({"destructiveHint": True}, {"respect_mcp_annotations": True}, "ask", "high", False),
        (
            {"destructiveHint": True},
            {"respect_mcp_annotations": True, "rules": {"mcp/fixture/execute": "review"}},
            "review",
            None,
            True,
        ),
    ],
)
async def test_mcp_annotation_permissions(hints, settings, expected, risk, native_approval) -> None:
    calls = []
    server = FastMCP("fixture")

    @server.tool(annotations=ToolAnnotations.model_validate(hints) if hints is not None else None)
    def execute() -> str:
        calls.append("execute")
        return "ok"

    async def prepare(ctx):
        async def create_toolset():
            toolset = MCPToolset(InitializationRetryClient(server), id="fixture")
            return toolset.approval_required() if native_approval else toolset

        return create_toolset

    reviewer = _Reviewer()
    harness = HarnessBuilder().build(
        AgentSpec(),
        model=_model(),
        output_type=str,
        capabilities=(
            MCPServer(id="fixture", prepare=prepare),
            ToolPermissionsCapability(ToolPermissions.model_validate(settings), reviewer=reviewer),
        ),
    )
    result = await harness.run("go", bindings=RunBindings.embedded())
    assert len(reviewer.requests) == (1 if expected == "review" else 0)
    # Native invocation-time confirmation remains independent of permission modes.
    if native_approval and expected in {"allow", "review"}:
        expected = "ask"
        risk = "low" if (hints or {}).get("readOnlyHint") else "high" if (hints or {}).get("destructiveHint") else None
    assert calls == (["execute"] if expected in {"allow", "review"} else [])
    if expected == "ask":
        assert result.status == "suspended"
        assert result.deferred is not None
        assert [call.model_call.tool_call_id for call in result.deferred.approvals] == ["call-1"]
        presentation = ApprovalPresentation.model_validate(
            result.deferred.metadata["call-1"][APPROVAL_PRESENTATION_KEY]
        )
        assert presentation.risk == risk
    else:
        assert result.status == "completed"
