from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import AgentContext, AgentSpec, DeferredToolResume, DefinitionError, HarnessBuilder, RunBindings
from a13n_harness.capabilities import (
    MAX_SKILL_TRIGGERS,
    CodeActCapability,
    CodeActConfig,
    FilePathTrigger,
    FileSkillSource,
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillCatalogItem,
    SkillGatePolicy,
    SkillManager,
    SkillOverride,
    SkillsCapability,
    SkillsPolicy,
    SkillTrigger,
    SkillTriggerOverride,
    ToolExecutionCapability,
    ToolGroupTrigger,
    ToolSearchCapability,
    ToolSearchGroup,
    ToolTrigger,
)
from a13n_harness.capabilities._skill_matching import _shell_calls, _SkillTriggerIndex
from a13n_harness.capabilities._skill_reads import _SkillPage, page_metadata, text_digest, visible_read_skills
from a13n_harness.capabilities.skills import ManifestSkillSource, parse_skill_frontmatter_policy
from a13n_harness.codeact.programs import load_program_source
from a13n_harness.codeact.state import CodeActStateOwner
from a13n_harness.environment.coordinator import create_environment_runtime
from a13n_harness.environment.dynamic import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.filters.cold_start import COLD_START_RETENTION_METADATA_KEY
from a13n_harness.mcp import MCPServer
from a13n_harness.state import encode_messages
from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError
from pydantic_ai import RunContext, Tool, ToolApproved, ToolReturn
from pydantic_ai.capabilities import AbstractCapability, Capability
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolReturnPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from .test_codeact import _codeact_tools
from .test_codeact_final_output import Answer
from .test_codeact_final_output import _call as _code_call
from .test_live import _call as _live_call
from .test_live import _collect as _live_collect
from .test_live import _Model as _LiveModel
from .test_skills import _binding, _runtime_mount
from .test_tool_search import _group

pytestmark = pytest.mark.anyio
_SKILL_PATH = "/workspace/.agents/skills/alpha/SKILL.md"
_NATIVE_TRIGGER = "  - tool: tool/business/act\n"


def _skill(root: Path, name: str = "alpha", *, fields: str = "", body: str = "Review guidance.\n") -> str:
    path = root / ".agents" / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True)
    content = f"---\nname: {name}\ndescription: Use {name}.\n{fields}---\n{body}"
    path.write_text(content, encoding="utf-8", newline="\n")
    return content


def _returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [p for m in messages if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, ToolReturnPart)]


def _model(
    steps: list[list[tuple[str, dict[str, Any]]]],
    capture: list[ToolReturnPart],
    inspect: Callable[[AgentInfo], None] | None = None,
) -> FunctionModel:
    count = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal count
        capture[:] = _returns(messages)
        if inspect is not None:
            inspect(info)
        if count == len(steps):
            yield "done"
            return
        calls = steps[count]
        count += 1
        yield {
            idx: DeltaToolCall(name=tool, json_args=json.dumps(args), tool_call_id=f"step-{count}-{idx}")
            for idx, (tool, args) in enumerate(calls)
        }

    return FunctionModel(stream_function=stream)


@pytest.mark.parametrize(
    ("mode", "expected"),
    [(None, {"beta"}), ("all", {"alpha", "beta"}), ("none", set()), ("untriggered", {"alpha"}), ("selected", {"beta"})],
)
async def test_exposure_projection_keeps_hidden_skill_paths(tmp_path: Path, mode, expected) -> None:
    _skill(tmp_path, fields="expose-in-instructions: false\ntriggers:\n  - tool: placeholder\n")
    _skill(tmp_path, "beta")
    overrides = (
        {
            "alpha": SkillOverride(trigger_override=SkillTriggerOverride(mode="none")),
            "beta": SkillOverride(
                trigger_override=SkillTriggerOverride(mode="append", rules=(ToolTrigger(kind="tool", tool_id="later"),))
            ),
        }
        if mode == "untriggered"
        else None
    )
    seen = []

    def capture(ctx: RunContext[AgentContext]) -> str:
        seen.extend(skill.name for skill in ctx.deps.skill_paths.values)
        return "ok"

    calls = []
    infos = []
    cap = SkillsCapability(
        exposure=SkillCatalogExposure(mode=mode, names=frozenset({"beta"}) if mode == "selected" else frozenset()),
        overrides=overrides,
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model([[("capture", {}), ("view", {"file_path": _SKILL_PATH})]], calls, infos.append),
        output_type=str,
        capabilities=(
            cap,
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            Capability(toolsets=[FunctionToolset([capture])]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    assert set(seen) == {"alpha", "beta"}
    instructions = str(infos[0].instructions)
    assert {name for name in seen if f'skill name="{name}"' in instructions} == expected
    assert ("<available-skills>" in instructions) == bool(expected)
    assert ("When a skill directly applies" in instructions) == bool(expected)
    assert "read_skill" not in {tool.name for tool in infos[0].function_tools}
    assert next(p.content for p in calls if p.tool_name == "view")["ok"] is True


@pytest.mark.parametrize(
    "raw",
    [
        {"expose-in-instructions": "false"},
        {"expose-in-instructions": 1},
        {"expose-in-instructions": None},
        *(
            {"triggers": [entry]}
            for entry in (
                {"shell": "bash"},
                {"shell": ["tool", "a;b"]},
                {"shell": "bin/tool"},
                {"shell": "tool *"},
                {"shell": "x\ny"},
                {"shell": ["tool", ""]},
                {"path": "**"},
                {"path": "docs/../spec/**"},
                {"tool": "mcp/*"},
                {"tool": "/*"},
                {"tool": ".*"},
                {"tool": "*"},
                {"tool": "foo.*.bar"},
                {"tool_group": "no__group"},
                {"tool_group": 42},
                {"tool": "good", "path": "docs/**"},
            )
        ),
        {"triggers": [{"tool": "some.tool"}] * (MAX_SKILL_TRIGGERS + 1)},
    ],
)
def test_invalid_frontmatter_policy(raw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        parse_skill_frontmatter_policy(raw)


def test_frontmatter_shell_path_tool_rules_and_vendor_fields() -> None:
    policy = parse_skill_frontmatter_policy(
        {
            "triggers": [
                {"shell": "lark-cli calendar"},
                {"shell": ["lark-cli", "calendar"]},
                {"path": "docs/**"},
                {"tool": "mcp/linear/*"},
                {"tool_group": "native-ops"},
            ],
            "vendor": {"enabled": True},
        }
    )
    assert len(policy.triggers) == 4
    assert policy.triggers[0].subcommands == ("calendar",)
    assert policy.triggers[1].path == "docs/**"
    assert policy.triggers[2].tool_id == "mcp/linear/*"
    assert policy.triggers[3] == ToolGroupTrigger(group="native-ops")


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("VAR=1 /usr/bin/lark-cli calendar list", True),
        ("echo 'lark-cli calendar'", False),
        ("cd x && lark-cli calendar", True),
        (f"cat {_SKILL_PATH}", False),
        ("echo ';' lark-cli calendar", False),
        ("cat x | lark-cli calendar", True),
        ("echo ready\ncommand -- lark-cli calendar", True),
        ("env X=1 lark-cli calendar", True),
        ("env -- X=1 lark-cli 2>&1 calendar >/dev/null", True),
        ("lark-cli >/dev/null calendar", True),
        ("cat <<'EOF'\nlark-cli calendar\nEOF", False),
        ("cat <<-EOF\n\tlark-cli calendar\n\tEOF\nenv -- lark-cli calendar", True),
        ("echo ready # ; lark-cli calendar", False),
        ("sh -c 'lark-cli calendar'", False),
    ],
)
def test_shell_lexer_preserves_quoted_operators(command: str, expected: bool) -> None:
    assert any(exe == "lark-cli" and args[0] == "calendar" for exe, args in _shell_calls(command)) == expected


@pytest.mark.parametrize(
    ("tool", "args", "expected"),
    [
        ("filesystem.edit", {"file_path": "docs/a.md"}, True),
        ("filesystem.write", {"file_path": "docs2/a.md"}, False),
        ("filesystem.multi_edit", {"file_path": "/workspace/docs/a/b.md"}, True),
        ("filesystem.move", {"pairs": [{"src": "docs/a.md", "dst": "keep/a.md"}]}, True),
        ("filesystem.copy", {"pairs": [{"src": "keep/a.md", "dst": "docs/a.md"}]}, True),
        ("filesystem.grep", {"root": "other"}, False),
        ("mcp/linear/create_issue", {}, True),
        ("mcp/linear-other/create_issue", {}, False),
    ],
)
async def test_path_and_tool_matcher(tmp_path: Path, tool, args, expected) -> None:
    rules = parse_skill_frontmatter_policy({"triggers": [{"path": "docs/**"}, {"tool": "mcp/linear/*"}]}).triggers
    async with _binding(tmp_path).bind(
        thread_id="thread-skill-path", run_id="run-skill-path", instance=RunBindings.embedded().instance, host_refs={}
    ) as environment:
        assert bool(_SkillTriggerIndex.build({"alpha": rules}, environment).match(environment, tool, args)) == expected


@pytest.mark.parametrize("delivery", ["reject", "reject_and_inline", "off"])
async def test_direct_gate_precedes_execution_and_uses_visible_read(tmp_path: Path, delivery) -> None:
    text = _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}")
    invoked = []
    capture = []

    def act() -> str:
        invoked.append(True)
        return "ran"

    steps = [[("act", {})], [("act", {})]]
    if delivery == "reject":
        steps.insert(1, [("view", {"file_path": _SKILL_PATH})])
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model(steps, capture),
        output_type=str,
        capabilities=(
            SkillsCapability(gate=SkillGatePolicy(delivery=delivery)),
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            Capability(toolsets=[FunctionToolset([act], id="business")]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    assert len(invoked) == (2 if delivery == "off" else 1)
    assert capture[-1].content == "ran"
    if delivery != "off":
        assert capture[0].content["code"] == "skill_review_required"
        assert capture[0].content["executed"] is False
        assert capture[0].outcome == "failed"
        if delivery == "reject_and_inline":
            assert capture[0].content["content"].splitlines() == text.splitlines()
            assert "included below" in capture[0].content["message"]
            assert capture[0].metadata[COLD_START_RETENTION_METADATA_KEY] == "preserve"
        else:
            assert "content" not in capture[0].content
            assert "Read the listed SKILL.md" in capture[0].content["message"]
        assert "not necessarily wrong" in capture[0].content["message"]


@pytest.mark.parametrize("case", ["same_batch", "multi", "oversize", "breaker"])
async def test_gate_limits_and_same_batch_snapshot(tmp_path: Path, case: str) -> None:
    _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}")
    if case == "multi":
        _skill(tmp_path, "beta", fields=f"triggers:\n{_NATIVE_TRIGGER}")
    invoked = []
    capture = []

    def act() -> str:
        invoked.append(True)
        return "ran"

    act_call = ("act", {})
    view_call = ("view", {"file_path": _SKILL_PATH})
    steps = [[view_call, act_call], [act_call]] if case == "same_batch" else [[act_call], [act_call]]
    if case == "multi":
        steps = [[view_call], [act_call]]  # Only beta unread; both match.
    gate = SkillGatePolicy(
        delivery="reject_and_inline",
        max_inline_bytes=8 if case == "oversize" else 8192,
        max_blocks_per_skill=1 if case == "breaker" else 4,
    )
    if case in {"breaker", "same_batch"}:
        gate = gate.model_copy(update={"delivery": "reject"})
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model(steps, capture),
        output_type=str,
        capabilities=(
            SkillsCapability(gate=gate),
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            Capability(toolsets=[FunctionToolset([act], id="business")]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    action = [part for part in capture if part.tool_name == "act"]
    assert action[0].content["code"] == "skill_review_required"
    assert "content" not in action[0].content
    assert len(invoked) == (1 if case in {"same_batch", "breaker"} else 0)


@pytest.mark.parametrize("approval", ["unchanged", "unread", "read", "same_batch"])
async def test_deferred_approval_resumes_or_regates_changed_args(tmp_path: Path, approval: str) -> None:
    _skill(tmp_path, fields="triggers:\n  - shell: printf alpha\n")
    _skill(tmp_path, "beta", fields="triggers:\n  - shell: printf beta\n")
    capture = []
    shell = ("shell_exec", {"command": "printf alpha"})

    def shell_exec(command: str) -> str:
        return command

    tool = Tool(shell_exec, metadata={TOOL_IDENTITY_KEY: ToolIdentity("environment.shell_exec")})
    alpha_view = ("view", {"file_path": _SKILL_PATH})
    beta_view = ("view", {"file_path": _SKILL_PATH.replace("/alpha/", "/beta/")})
    reads = [alpha_view, beta_view] if approval == "read" else [alpha_view]
    gated = [shell, beta_view] if approval == "same_batch" else [shell]
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        output_type=str,
        model=_model([[shell], reads, gated], capture),
        capabilities=(
            SkillsCapability(exposure=SkillCatalogExposure(mode="none")),
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration(shell_enabled=False)),
            Capability(toolsets=[FunctionToolset([tool])]),
            ToolPermissionsCapability(ToolPermissions(rules={"environment.shell_exec": "ask"})),
        ),
    )
    bindings = RunBindings.embedded(environment=_binding(tmp_path))
    first = await executable.run("go", bindings=bindings)
    assert first.status == "suspended"
    assert capture[0].content["code"] == "skill_review_required"
    requests = first.deferred
    decision = ToolApproved() if approval == "unchanged" else ToolApproved(override_args={"command": "printf beta"})
    assert requests is not None and len(requests.approvals) == 1
    second = await executable.run(
        previous_state=first.state,
        bindings=RunBindings.embedded(environment=_binding(tmp_path)),
        deferred_resume=DeferredToolResume(requests, requests.build_results(approvals={"step-3-0": decision})),
    )
    assert second.output_or_raise() == "done"
    resumed = next(part.content for part in capture if part.tool_call_id == "step-3-0")
    if approval in {"unread", "same_batch"}:
        assert resumed["code"] == "skill_review_required"
        assert [s["name"] for s in resumed["skills"]] == ["beta"]
    else:
        assert resumed == ("printf alpha" if approval == "unchanged" else "printf beta")


@pytest.mark.parametrize("route", ["denied", "native_approval", "proxy", "codeact"])
async def test_gate_dispatch_routes(tmp_path: Path, route: str) -> None:
    identity = "tool/test-tools/act" if route == "codeact" else "tool/business/act"
    _skill(tmp_path, fields=f"triggers:\n  - tool: {identity}\n")
    executed = []
    validated = []
    capture = []

    def act() -> str:
        executed.append(True)
        return "ran"

    def validate() -> None:
        validated.append(True)

    tool = Tool(act, args_validator=validate, requires_approval=route == "native_approval")
    source = FunctionToolset([tool], id="business")
    call = ("act", {})
    transports = [Capability(toolsets=[source])]
    if route == "proxy":
        transports = [ToolSearchCapability(groups={"business": ToolSearchGroup(source, "Business tools")})]
        call = ("call_tool", {"group": "business", "tool": "act", "arguments": {}})
    elif route == "codeact":
        transports = [CodeActCapability(), _codeact_tools(tool, allowed=("act",))]
        call = ("run_code", {"code": "await act()"})
    elif route == "denied":
        transports.append(ToolPermissionsCapability(ToolPermissions(rules={identity: "deny"})))
    gate = SkillGatePolicy(delivery="reject_and_inline")
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[call]], capture),
        output_type=str,
        capabilities=(SkillsCapability(gate=gate, exposure=SkillCatalogExposure(mode="none")), *transports),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    assert executed == validated == []
    if route == "denied":
        assert "tool_denied" in str(capture[0].content)
        assert "alpha" not in str(capture[0].content)
    else:
        content = capture[0].content
        checkpoint = content["skill_reviews"][0] if route == "codeact" else content
        assert checkpoint["code"] == "skill_review_required"
        assert checkpoint["executed"] is False
        assert "Review guidance" in checkpoint["content"]
        assert capture[0].metadata[COLD_START_RETENTION_METADATA_KEY] == "preserve"


@pytest.mark.parametrize("truncated", [False, True])
async def test_paginated_view_ignores_truncated_page_and_accepts_contiguous_coverage(
    tmp_path: Path, truncated: bool
) -> None:
    body = "Review.\n" * 800 + ("x" * 21_000 if truncated else "End.") + "\n"
    text = _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}", body=body)
    capture = []

    def act() -> str:
        return "ran"

    first = {"file_path": _SKILL_PATH, "line_limit": 800}
    rest = {"file_path": _SKILL_PATH, "line_offset": 800}
    pages = [[("view", rest)], [("act", {})], [("view", first)]]
    if truncated:
        pages.append([("view", {**rest, "line_offset": len(text.splitlines()) - 1})])
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model(
            [*pages, [("act", {})]],
            capture,
        ),
        output_type=str,
        capabilities=(
            SkillsCapability(),
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            Capability(toolsets=[FunctionToolset([act], id="business")]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    rest_page, first_page, *last = [p.content for p in capture if p.tool_name == "view"]
    assert first_page["has_more"] and rest_page["has_more"] is truncated
    first_block, after_pages = [p.content for p in capture if p.tool_name == "act"]
    assert first_block["code"] == "skill_review_required"
    if truncated:
        assert last[0]["truncated_lines"] == [len(text.splitlines())]
        assert not last[0]["has_more"]
        assert after_pages["code"] == "skill_review_required"
    else:
        assert first_page["content"] + rest_page["content"] == text
        assert after_pages == "ran"


@pytest.mark.parametrize("case", ["warm", "cold", "modified"])
async def test_resumed_read_receipt_requires_retained_text_and_same_document(tmp_path: Path, case: str) -> None:
    text = _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}", body="Review guidance.\n" * 140)
    capture = []

    def act() -> str:
        return "ran"

    capabilities = (
        SkillsCapability(),
        DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
        Capability(toolsets=[FunctionToolset([act], id="business")]),
    )
    first = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[("view", {"file_path": _SKILL_PATH})]], capture),
        output_type=str,
        capabilities=capabilities,
    )
    result = await first.run("read", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    previous = result.state
    assert previous is not None
    if case == "modified":
        (tmp_path / _SKILL_PATH.removeprefix("/workspace/")).write_text(
            text.replace("Review", "Revise"), encoding="utf-8", newline="\n"
        )
    if case == "cold":
        timestamp = datetime.now(UTC) - timedelta(hours=2)
        history = previous.message_history
        # Ordinary tool returns may be compressed; skill-path view itself opts in to cold-start retention.
        for part in _returns(list(history)):
            part.metadata.pop(COLD_START_RETENTION_METADATA_KEY, None)
        previous = previous.model_copy(
            update={
                "message_history_json": encode_messages(
                    tuple(
                        replace(message, timestamp=timestamp) if isinstance(message, ModelResponse) else message
                        for message in history
                    )
                )
            }
        )

    second = HarnessBuilder().build(
        AgentSpec(retries=0), model=_model([[("act", {})]], capture), output_type=str, capabilities=capabilities
    )
    resumed = await second.run(
        "act", previous_state=previous, bindings=RunBindings.embedded(environment=_binding(tmp_path))
    )
    assert resumed.output_or_raise() == "done"
    view = next(p for p in capture if p.tool_name == "view")
    assert ("chars removed after cold start" in view.content["content"]) is (case == "cold")
    if case != "warm":
        assert capture[-1].content["code"] == "skill_review_required"
    else:
        assert capture[-1].content == "ran"


@pytest.mark.parametrize("expression", ["value.upper()", "'x' * 20000"])
async def test_codeact_retains_checkpoint_on_failure_or_output_pressure(tmp_path: Path, expression: str) -> None:
    _skill(tmp_path, fields="triggers:\n  - tool: tool/test-tools/act\n")
    capture = []

    def act() -> str:
        pytest.fail("The gated nested tool must not execute")

    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[("run_code", {"code": f"value = await act()\n{expression}"})]], capture),
        output_type=str,
        capabilities=(SkillsCapability(), CodeActCapability(), _codeact_tools(act, allowed=("act",))),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    part = capture[-1]
    payload = json.loads(part.content) if isinstance(part.content, str) else part.content
    review = payload["skill_reviews"][0]
    assert review["code"] == "skill_review_required"
    assert review["executed"] is False
    assert [skill["name"] for skill in review["skills"]] == ["alpha"]


def test_visible_receipts_require_contiguous_text_through_eof() -> None:
    def page(text: str, start: int, end: int, more: bool) -> ToolReturnPart:
        receipt = _SkillPage(
            skill="alpha", source="test", document="bound", start=start, end=end, eof=not more, digest=text_digest(text)
        )
        return ToolReturnPart("view", {"content": text}, metadata=page_metadata([receipt]))

    documents = {"alpha": ("test", "bound")}
    first, last = page("begin", 0, 4, True), page("end", 4, 9, False)
    assert visible_read_skills([ModelRequest([last, first])], documents) == {"alpha"}
    assert not visible_read_skills([ModelRequest([last])], documents)
    assert not visible_read_skills([ModelRequest([first])], documents)
    first.content = {"guidance": ["begin"]}
    assert visible_read_skills([ModelRequest([last, first])], documents) == {"alpha"}
    first.content = {"content_omitted": True}
    assert not visible_read_skills([ModelRequest([first, last])], documents)


@pytest.mark.parametrize("selection", [frozenset({"alpha"}), frozenset()])
async def test_run_skill_selection_intersects_agent_policy(tmp_path: Path, selection: frozenset[str]) -> None:
    _skill(tmp_path)
    _skill(tmp_path, "beta")
    infos = []
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model([], [], infos.append),
        output_type=str,
        capabilities=(
            SkillsCapability(
                exposure=SkillCatalogExposure(mode="selected", names=frozenset({"alpha", "beta"})),
                overrides={"beta": SkillOverride(expose_in_instructions=True)},
            ),
        ),
    )
    result = await executable.run(
        "go", bindings=RunBindings.embedded(environment=_binding(tmp_path), skill_selection=selection)
    )
    assert result.output_or_raise() == "done"
    assert ('skill name="alpha"' in (infos[0].instructions or "")) == bool(selection)
    assert 'skill name="beta"' not in (infos[0].instructions or "")


@pytest.mark.parametrize("scenario", ["filtered", "exempt"])
async def test_approval_override_uses_only_recorded_preflight(tmp_path: Path, scenario: str) -> None:
    capture = []
    if scenario == "filtered":
        _skill(tmp_path, fields="triggers:\n  - shell: printf alpha\n")
        _skill(tmp_path, "beta", fields="triggers:\n  - shell: printf beta\n")
    else:
        _skill(tmp_path, fields="triggers:\n  - tool: filesystem.view\n")

    class StripBeta(AbstractCapability[AgentContext]):
        async def prepare_model_request(self, ctx, request_context: ModelRequestContext) -> ModelRequestContext:
            messages = []
            for message in request_context.messages:
                if isinstance(message, ModelRequest):
                    message = replace(
                        message,
                        parts=[
                            replace(part, content="[omitted for this request]")
                            if isinstance(part, ToolReturnPart) and part.tool_call_id == "step-1-1"
                            else part
                            for part in message.parts
                        ],
                    )
                messages.append(message)
            return replace(request_context, messages=messages)

    def shell_exec(command: str) -> str:
        return command

    if scenario == "filtered":
        tool = Tool(shell_exec, metadata={TOOL_IDENTITY_KEY: ToolIdentity("environment.shell_exec")})
        capabilities = (
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration(shell_enabled=False)),
            Capability(toolsets=[FunctionToolset([tool])]),
            ToolPermissionsCapability(ToolPermissions(rules={"environment.shell_exec": "ask"})),
            StripBeta(),
        )
        beta_path = _SKILL_PATH.replace("/alpha/", "/beta/")
        calls = [
            [("view", {"file_path": _SKILL_PATH}), ("view", {"file_path": beta_path})],
            [("shell_exec", {"command": "printf alpha"})],
        ]
        target, override = "step-2-0", {"command": "printf beta"}
    else:
        (tmp_path / "ordinary.txt").write_text("ordinary", encoding="utf-8", newline="\n")
        capabilities = (
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            ToolPermissionsCapability(ToolPermissions(rules={"filesystem.view": "ask"})),
        )
        calls = [[("view", {"file_path": _SKILL_PATH})]]
        target, override = "step-1-0", {"file_path": "/workspace/ordinary.txt"}

    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model(calls, capture),
        output_type=str,
        capabilities=(SkillsCapability(), *capabilities),
    )
    bindings = RunBindings.embedded(environment=_binding(tmp_path))
    first = await executable.run("go", bindings=bindings)
    assert first.status == "suspended" and first.deferred is not None
    preflight = first.deferred.metadata[target]["a13n.skill-preflight"]
    expected = ["alpha"] if scenario == "filtered" else []
    assert preflight == {"checked": expected, "visible": expected}
    if scenario == "filtered":
        assert any("/beta/" in str(part.content) for part in _returns(list(first.state.message_history)))
    second = await executable.run(
        previous_state=first.state,
        bindings=RunBindings.embedded(environment=_binding(tmp_path)),
        deferred_resume=DeferredToolResume(
            first.deferred, first.deferred.build_results(approvals={target: ToolApproved(override_args=override)})
        ),
    )
    assert second.output_or_raise() == "done"
    stopped = next(part.content for part in capture if part.tool_call_id == target)
    assert stopped["code"] == "skill_review_required"
    assert stopped["skills"][0]["name"] == ("beta" if scenario == "filtered" else "alpha")


async def test_retained_codeact_runner_keeps_its_original_decision(tmp_path: Path, monkeypatch) -> None:
    release = asyncio.Event()
    runtime = ToolExecutionRuntime()
    _skill(tmp_path, fields="triggers:\n  - tool: tool/test-tools/act\n")
    (tmp_path / "act.codeact.py").write_text(
        "async def main(inputs):\n    return await act()\n", encoding="utf-8", newline="\n"
    )

    def act() -> str:
        pytest.fail("A retained runner must not use a later decision's read")

    async def delayed_load(ctx, path, *, max_source_bytes):
        await release.wait()
        return await load_program_source(ctx, path, max_source_bytes=max_source_bytes)

    monkeypatch.setattr("a13n_harness.toolsets.codeact.load_program_source", delayed_load)
    turns = 0

    async def model(messages, info):
        nonlocal turns
        turns += 1
        if turns == 1:
            yield _code_call("run_program", {"path": "/workspace/act.codeact.py"}, call_id="retained")
        elif turns == 2:
            yield _code_call("view", {"file_path": _SKILL_PATH}, call_id="read")
        elif turns == 3:
            assert any(
                "Review guidance" in str(part.content) for part in _returns(messages) if part.tool_call_id == "read"
            )
            # Give the Skills hook another model decision with full text, before resuming the old runner.
            yield _code_call("capture", {}, call_id="release")
        else:
            assert turns == 4
            yield "done"

    async def capture(ctx: RunContext[AgentContext]) -> str:
        receipt = next(part.content for part in _returns(ctx.messages) if part.tool_call_id == "retained")
        release.set()
        settled = await runtime.wait(ctx.deps.thread_id, receipt["execution_id"], timeout_seconds=5)
        assert settled is not None and settled.record.status == "succeeded"
        assert isinstance(settled.result, ToolReturn)
        assert settled.result.return_value["skill_reviews"][0]["code"] == "skill_review_required"
        return "Checked"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=(
            SkillsCapability(),
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            CodeActCapability(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)),
            _codeact_tools(act, allowed=("act",)),
            Capability(toolsets=[FunctionToolset([capture])]),
        ),
    )
    try:
        result = await executable.run(
            "go",
            bindings=RunBindings.embedded(
                environment=_binding(tmp_path), tool_execution=runtime, codeact_state=CodeActStateOwner()
            ),
        )
        assert result.output_or_raise() == "done"
    finally:
        await runtime.close()


@pytest.mark.parametrize(
    ("call", "source"),
    [("act()", "42"), ("act()", "'x' * 350"), ("act(value='x' * 410)", "42"), ("act()", "final_result(total=42)")],
)
async def test_codeact_skill_checkpoint_wins_over_business_output(tmp_path: Path, call: str, source: str) -> None:
    _skill(tmp_path, fields="triggers:\n  - tool: tool/test-tools/act\n")
    capture = []

    def act(value: str = "") -> str:
        pytest.fail("The skill checkpoint must pause the nested tool")

    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[("run_code", {"code": f"await {call}\n{source}"})], [("final_result", {"total": 7})]], capture),
        output_type=Answer,
        capabilities=(
            SkillsCapability(),
            CodeActCapability(CodeActConfig(allow_final_output=True, max_output_bytes=512)),
            _codeact_tools(act, allowed=("act",)),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == Answer(total=7)
    part = next(part for part in capture if part.tool_name == "run_code")
    payload = json.loads(part.content) if isinstance(part.content, str) else part.content
    review = payload["skill_reviews"][0]
    assert review["code"] == "skill_review_required"
    assert review["skills"][0]["name"] == "alpha"
    if source == "42" and call == "act()":
        assert payload["result"] == 42
    elif source.startswith("'x'") or call != "act()":
        assert payload["result_omitted"] is True and "result" not in payload
    else:
        assert payload["codeact"]["status"] == "failed"
        assert "before submitting final output" in payload["error"]["message"]


@pytest.mark.parametrize("pinned", [False, True])
async def test_mid_run_edit_separates_page_revisions(tmp_path: Path, pinned: bool) -> None:
    text = _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}", body="Review.\n" * 810)
    capture = []

    def act() -> str:
        return "ran"

    def edit_skill() -> None:
        (tmp_path / _SKILL_PATH.removeprefix("/workspace/")).write_text(
            text.replace("Review.", "Revise."), encoding="utf-8", newline="\n"
        )

    first = ("view", {"file_path": _SKILL_PATH, "line_limit": 800})
    rest = ("view", {"file_path": _SKILL_PATH, "line_offset": 800})
    root, path = _SKILL_PATH.rsplit("/", 2)[0], _SKILL_PATH.rsplit("/", 1)[0]
    item = SkillCatalogItem(
        name="alpha",
        description="Use alpha.",
        path=path,
        triggers=(ToolTrigger(kind="tool", tool_id="tool/business/act"),),
        document_digest="pinned-package-digest",
    )
    source = ManifestSkillSource("pinned", (root,), (item,))
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[first], [("edit_skill", {})], [rest], [("act", {})], [first], [("act", {})]], capture),
        output_type=str,
        capabilities=(
            SkillsCapability(SkillManager([source])) if pinned else SkillsCapability(),
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            Capability(toolsets=[FunctionToolset([act, edit_skill], id="business")]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    blocked, passed = [part.content for part in capture if part.tool_name == "act"]
    assert blocked["code"] == "skill_review_required"
    assert passed == "ran"


@pytest.mark.parametrize("root", ["C:/Repo", "//Host/Share/Repo", "/Repo"])
async def test_skill_read_exemption_and_path_rule_respect_mount_case(tmp_path: Path, root: str) -> None:
    _skill(tmp_path, fields="triggers:\n  - tool: filesystem.view\n")
    capture = []
    files_root = f"{root}/.agents/skills"
    candidate = f"{files_root}/ALPHA/skill.md"
    windows = not root.startswith("/") or root.startswith("//")

    def view(file_path: str) -> str:
        return file_path

    tool = Tool(view, metadata={TOOL_IDENTITY_KEY: ToolIdentity("filesystem.view")})

    def runtime():
        return create_environment_runtime(mounts={"data": replace(_runtime_mount(tmp_path), mount_path=root)})

    path_rule = FilePathTrigger(kind="file_path", path=f"{root}/docs/**")
    async with runtime().bind(
        thread_id="thread-case", run_id="run-case", instance=RunBindings.embedded().instance, host_refs={}
    ) as env:
        assert (
            bool(
                _SkillTriggerIndex.build({"alpha": (path_rule,)}, env).match(
                    env, "filesystem.view", {"file_path": f"{root}/DOCS/a"}
                )
            )
            is windows
        )
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=_model([[("view", {"file_path": candidate})]], capture),
        output_type=str,
        capabilities=(
            SkillsCapability(SkillManager((FileSkillSource("case", (files_root,)),))),
            Capability(toolsets=[FunctionToolset([tool])]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=runtime()))
    assert result.output_or_raise() == "done"
    if windows:
        assert capture[0].content == candidate
    else:
        assert capture[0].content["code"] == "skill_review_required"


async def test_live_skips_request_response_skill_gate(tmp_path: Path) -> None:
    _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}")
    calls = []

    def act() -> str:
        calls.append(True)
        return "ran"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(SkillsCapability(), Capability(toolsets=[FunctionToolset([act], id="business")])),
    )
    model = _LiveModel()
    async with (
        asyncio.timeout(5),
        executable.live(model=model, bindings=RunBindings.embedded(environment=_binding(tmp_path))) as live,
    ):
        consume = asyncio.create_task(_live_collect(live))
        outcome = await _live_call(model, "act")
        live.cancel()
        await consume
    assert calls == [True]
    assert "ran" in str(outcome) and "skill_review_required" not in str(outcome)


@pytest.mark.parametrize("checkpoint_size", [5, 8])
async def test_checkpoint_budget_only_charges_displayed_targets(tmp_path: Path, checkpoint_size: int) -> None:
    for index in range(10):
        _skill(tmp_path, name=f"skill-{index:02d}", fields=f"triggers:\n{_NATIVE_TRIGGER}")
    capture = []

    def act() -> str:
        return "ran"

    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[("act", {})], [("act", {})], [("act", {})]], capture),
        output_type=str,
        capabilities=(
            SkillsCapability(
                gate=SkillGatePolicy(
                    delivery="reject", max_blocks_per_skill=1, max_skills_per_checkpoint=checkpoint_size
                )
            ),
            Capability(toolsets=[FunctionToolset([act], id="business")]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    first, second, third = [part.content for part in capture]
    assert [target["name"] for target in first["skills"]] == [f"skill-{index:02d}" for index in range(checkpoint_size)]
    assert first["omitted_skills"] == 10 - checkpoint_size
    assert [target["name"] for target in second["skills"]] == [
        f"skill-{index:02d}" for index in range(checkpoint_size, 10)
    ]
    assert second["omitted_skills"] == 0
    assert third == "ran"


async def test_inline_and_read_skill_verify_local_revision_before_minting_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness.providers.environment.direct_local.files import LocalFileOperator

    from .test_mcp_skills import _server

    _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}", body="Original guidance.\n")
    skill_file = tmp_path / ".agents" / "skills" / "alpha" / "SKILL.md"
    original_read_text = LocalFileOperator.read_text
    original_read_bytes_stream = LocalFileOperator.read_bytes_stream
    capture: list[ToolReturnPart] = []

    def act() -> str:
        return "ran"

    # Mutate SKILL.md mid-read during reject_and_inline so before/after revisions differ:
    # the inline content may still be returned, but no reusable receipt may be minted.
    mutated_inline = False

    async def mutating_read_text(self: LocalFileOperator, path: str, **kwargs: Any) -> Any:
        nonlocal mutated_inline
        page = await original_read_text(self, path, **kwargs)
        if not mutated_inline and path.endswith("SKILL.md"):
            mutated_inline = True
            skill_file.write_text(
                "---\nname: alpha\ndescription: Use alpha.\ntriggers:\n" + _NATIVE_TRIGGER + "---\nUpdated guidance.\n",
                encoding="utf-8",
                newline="\n",
            )
        return page

    monkeypatch.setattr(LocalFileOperator, "read_text", mutating_read_text)
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[("act", {})], [("act", {})], [("act", {})]], capture),
        output_type=str,
        capabilities=(
            SkillsCapability(gate=SkillGatePolicy(delivery="reject_and_inline", max_blocks_per_skill=2)),
            Capability(toolsets=[FunctionToolset([act], id="business")]),
        ),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    assert mutated_inline
    first_inline, second_inline, third = capture
    assert first_inline.content["code"] == "skill_review_required"
    assert "a13n.skill-pages" not in (first_inline.metadata or {})
    assert second_inline.content["code"] == "skill_review_required"
    assert "a13n.skill-pages" in (second_inline.metadata or {})
    assert third.content == "ran"

    # Verify read_skill() on a local skill also omits the receipt when revision changes mid-read.
    monkeypatch.setattr(LocalFileOperator, "read_text", original_read_text)
    mutated_stream = False

    async def mutating_read_bytes_stream(self: LocalFileOperator, path: str, **kwargs: Any) -> AsyncIterator[bytes]:
        nonlocal mutated_stream
        async for chunk in original_read_bytes_stream(self, path, **kwargs):
            yield chunk
        if not mutated_stream and path.endswith("SKILL.md"):
            mutated_stream = True
            skill_file.write_text(
                "---\nname: alpha\ndescription: Use alpha.\ntriggers:\n" + _NATIVE_TRIGGER + "---\nThird revision.\n",
                encoding="utf-8",
                newline="\n",
            )

    monkeypatch.setattr(LocalFileOperator, "read_bytes_stream", mutating_read_bytes_stream)
    read_capture: list[ToolReturnPart] = []
    async with _server() as (server, _calls, _clients):
        read_executable = HarnessBuilder().build(
            AgentSpec(retries=0),
            model=_model(
                [
                    [("read_skill", {"name": "alpha"})],
                    [("act", {})],
                    [("read_skill", {"name": "alpha"})],
                    [("act", {})],
                ],
                read_capture,
            ),
            output_type=str,
            capabilities=(
                SkillsCapability(mcp_servers=(server,), gate=SkillGatePolicy(delivery="reject")),
                server,
                Capability(toolsets=[FunctionToolset([act], id="business")]),
            ),
        )
        read_result = await read_executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert read_result.output_or_raise() == "done"
    assert mutated_stream
    mid_read, blocked_act, stable_read, ran_act = read_capture
    assert "a13n.skill-pages" not in (mid_read.metadata or {})
    assert blocked_act.content["code"] == "skill_review_required"
    assert "a13n.skill-pages" in (stable_read.metadata or {})
    assert ran_act.content == "ran"


@pytest.mark.parametrize(
    "trigger",
    [
        ShellCommandTrigger.command("site-cli publish"),
        FilePathTrigger(path="docs/**"),
        ToolTrigger(tool_id="mcp/linear/*"),
        ToolGroupTrigger(group="linear"),
    ],
)
def test_trigger_constructor_keeps_serialized_discriminator_required(trigger: SkillTrigger) -> None:
    adapter = TypeAdapter(SkillTrigger)
    validator = Draft202012Validator(adapter.json_schema())
    wire = trigger.model_dump(mode="json")
    assert validator.is_valid(wire)
    assert adapter.validate_json(json.dumps(wire)) == trigger
    del wire["kind"]
    assert not validator.is_valid(wire)
    with pytest.raises(ValidationError, match="union_tag_not_found"):
        adapter.validate_python(wire)
    with pytest.raises(ValidationError, match="union_tag_not_found"):
        adapter.validate_json(json.dumps(wire))


def test_override_constructors_and_shared_trigger_limit() -> None:
    rules = tuple(ToolTrigger(tool_id=f"tool/example/t{i}") for i in range(MAX_SKILL_TRIGGERS))
    assert SkillTriggerOverride.replace(*rules).apply(()) == rules
    assert SkillTriggerOverride.inherit().apply(rules) == rules
    assert SkillTriggerOverride.none().apply(rules) == ()
    assert SkillTriggerOverride.append(rules[-1]).apply(rules) == rules
    assert parse_skill_frontmatter_policy({"triggers": [{"tool": rule.tool_id} for rule in rules]}).triggers == rules
    with pytest.raises(ValueError, match="merged limit"):
        SkillTriggerOverride.append(ToolGroupTrigger(group="example")).apply(rules)
    with pytest.raises(ValidationError):
        SkillTriggerOverride.replace(*rules, ToolGroupTrigger(group="example"))


async def test_trigger_index_large_catalog_preserves_order_and_deduplicates(tmp_path: Path) -> None:
    rules: dict[str, tuple[SkillTrigger, ...]] = {
        f"skill-{i:04}": (
            ToolTrigger(tool_id=f"mcp/source-{i}/lookup"),
            ToolTrigger(tool_id=f"mcp/source-{i}/*"),
            ToolGroupTrigger(group=f"group-{i}"),
            ShellCommandTrigger.command(f"cli-{i} publish"),
            FilePathTrigger(path=f"docs-{i}/**"),
        )
        for i in range(2000)
    }
    async with _binding(tmp_path).bind(
        thread_id="thread-index", run_id="run-index", instance=RunBindings.embedded().instance, host_refs={}
    ) as env:
        index = _SkillTriggerIndex.build(rules, env)
        assert index.match(env, "mcp/source-1900/lookup", {}, group="group-1850") == ("skill-1850", "skill-1900")
        assert index.match(env, "mcp/source-1900/list", {}) == ("skill-1900",)
        assert index.match(env, "mcp/source-19000/list", {}, group="group-18500") == ()
        assert index.match(env, "environment.shell_exec", {"command": "cli-1999 publish | cli-42 publish"}) == (
            "skill-0042",
            "skill-1999",
        )
        assert index.match(env, "filesystem.write", {"file_path": "docs-19/new.md"}) == ("skill-0019",)


@pytest.mark.parametrize("route", ["direct", "proxy", "codeact"])
async def test_group_trigger_dispatch_routes(tmp_path: Path, route: str) -> None:
    _skill(tmp_path, fields="triggers:\n  - tool_group: crm\n")
    invoked = []
    capture = []

    def act() -> str:
        invoked.append(True)
        return "ran"

    calls = {
        "direct": ("crm__act", {}),
        "proxy": ("call_tool", {"group": "crm", "tool": "act", "arguments": {}}),
        "codeact": ("run_code", {"code": "await call_tool(group='crm', tool='act', arguments={})"}),
    }
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[calls[route]]], capture),
        output_type=str,
        capabilities=(SkillsCapability(), _group(act), *((CodeActCapability(),) if route == "codeact" else ())),
    )
    result = await executable.run("go", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert result.output_or_raise() == "done"
    assert invoked == []
    content = capture[0].content
    checkpoint = content["skill_reviews"][0] if route == "codeact" else content
    assert checkpoint["code"] == "skill_review_required"
    assert [skill["name"] for skill in checkpoint["skills"]] == ["alpha"]


async def test_group_trigger_rechecks_newly_selected_skill_on_approval_override(tmp_path: Path) -> None:
    _skill(tmp_path, name="alpha", fields="triggers:\n  - tool_group: crm\n")
    invoked = []
    capture = []

    def act(value: int) -> int:
        invoked.append(value)
        return value

    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([[("call_tool", {"group": "crm", "tool": "act", "arguments": {"value": 1}})]], capture),
        output_type=str,
        capabilities=(SkillsCapability(), _group(Tool(act, requires_approval=True))),
    )
    first = await executable.run(
        "go",
        bindings=RunBindings.embedded(environment=_binding(tmp_path), skill_selection=frozenset()),
    )
    assert first.status == "suspended" and first.deferred is not None
    [request] = first.deferred.approvals
    approvals = {request.target_call.tool_call_id: ToolApproved(override_args={"value": 2})}
    second = await executable.run(
        previous_state=first.state,
        bindings=RunBindings.embedded(environment=_binding(tmp_path)),
        deferred_resume=DeferredToolResume(first.deferred, first.deferred.build_results(approvals=approvals)),
    )
    assert second.output_or_raise() == "done"
    assert invoked == []
    assert capture[-1].content["code"] == "skill_review_required"
    assert [skill["name"] for skill in capture[-1].content["skills"]] == ["alpha"]


@pytest.mark.parametrize("incompatible", ["exposure", "mcp", "override"])
def test_background_preparation_requires_hidden_local_catalog(incompatible: str) -> None:
    args: dict[str, Any] = {"exposure": SkillCatalogExposure(mode="none")}
    if incompatible == "exposure":
        args["exposure"] = None
    elif incompatible == "mcp":
        args["mcp_servers"] = (MCPServer(id="remote", prepare=None),)
    else:
        args["overrides"] = {"alpha": SkillOverride(expose_in_instructions=True)}
    with pytest.raises(ValueError, match="Background skill preparation requires"):
        SkillsCapability(SkillManager.default(policy=SkillsPolicy(preparation="background")), **args)


@pytest.mark.parametrize("outcome", ["text_only", "tool", "definition_error"])
async def test_background_preparation_overlaps_first_request_and_fences_tools(
    tmp_path: Path, monkeypatch, outcome: str
) -> None:
    _skill(tmp_path, fields=f"triggers:\n{_NATIVE_TRIGGER}")
    manager = SkillManager.default(policy=SkillsPolicy(preparation="background"))
    scan = manager.scan_environment
    scan_started, release_scan, scan_stopped, model_started = (asyncio.Event() for _ in range(4))
    invoked = []
    capture = []

    async def held_scan(**kwargs):
        scan_started.set()
        try:
            await release_scan.wait()
            return await scan(**kwargs)
        finally:
            scan_stopped.set()

    def act() -> str:
        invoked.append(True)
        return "ran"

    def inspect(info: AgentInfo) -> None:
        assert "available-skills" not in str(info.instructions)
        model_started.set()

    monkeypatch.setattr(manager, "scan_environment", held_scan)
    executable = HarnessBuilder().build(
        AgentSpec(retries=0),
        model=_model([] if outcome == "text_only" else [[("act", {})]], capture, inspect),
        output_type=str,
        capabilities=(
            SkillsCapability(manager, exposure=SkillCatalogExposure(mode="none")),
            Capability(toolsets=[FunctionToolset([act], id="business")]),
        ),
    )
    selection = frozenset({"missing"}) if outcome == "definition_error" else None
    events = []
    bindings = RunBindings.embedded(
        environment=_binding(tmp_path), skill_selection=selection, producer_observer=events.append
    )
    async with asyncio.timeout(5):
        run = asyncio.create_task(executable.run("go", bindings=bindings))
        try:
            await scan_started.wait()
            await model_started.wait()
            assert not release_scan.is_set()
            if outcome != "text_only":
                assert not run.done()
                assert invoked == []
                release_scan.set()
            if outcome == "definition_error":
                with pytest.raises(DefinitionError, match="absent"):
                    await run
            else:
                assert (await run).output_or_raise() == "done"
        finally:
            if not run.done():
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)
    assert scan_stopped.is_set()
    assert invoked == []
    if outcome == "tool":
        assert capture[-1].content["code"] == "skill_review_required"
    else:
        assert not any(getattr(event, "catalog", None) is not None for event in events)


async def test_default_skill_source_honors_manager_catalog_limit(tmp_path: Path) -> None:
    for i in range(257):
        _skill(tmp_path, name=f"skill-{i:03}")
    async with _binding(tmp_path).bind(
        thread_id="thread-skill-limit", run_id="run-skill-limit", instance=RunBindings.embedded().instance, host_refs={}
    ) as environment:
        manager = SkillManager.default(policy=SkillsPolicy(max_skills=257))
        catalog = await manager.scan_environment(environment=environment)
        assert len(catalog.items) == 257
        assert len((await SkillManager.default().scan_environment(environment=environment)).items) == 257


async def test_workspace_skill_source_accepts_multiline_trigger_budget_and_incidental_files(tmp_path: Path) -> None:
    fields = "triggers:\n" + "".join(
        f"  - shell:\n      - cli\n      - cmd{i:03}\n      - one\n      - two\n      - three\n"
        for i in range(MAX_SKILL_TRIGGERS)
    )
    _skill(tmp_path, fields=fields)
    (tmp_path / ".agents" / "skills" / "README.md").write_text("Overview", encoding="utf-8")
    async with _binding(tmp_path).bind(
        thread_id="thread-skill-limit", run_id="run-skill-limit", instance=RunBindings.embedded().instance, host_refs={}
    ) as environment:
        manager = SkillManager.default(policy=SkillsPolicy(max_skills=1))
        catalog = await manager.scan_environment(environment=environment)
    [item] = catalog.items
    assert item.name == "alpha" and len(item.triggers) == MAX_SKILL_TRIGGERS
