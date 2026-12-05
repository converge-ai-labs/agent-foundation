from __future__ import annotations

import re
from collections.abc import AsyncIterator

import pytest
from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    RunBindings,
)
from a13n_harness.capabilities import (
    HandoffCapability,
    HandoffConfiguration,
)
from pydantic_ai.agent.spec import AgentSpec as PydanticAgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


async def test_read_only_memories_omit_write_guidance() -> None:
    from a13n_harness.capabilities import FileMemoryCapability, FileMount, RecordMemoryCapability, RecordMount

    from .memory_helpers import FakeFileStore, FakeRecordStore

    captured: list[AgentInfo] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        captured.append(info)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            FileMemoryCapability([FileMount("files", FakeFileStore(), "read")]),
            RecordMemoryCapability([RecordMount("records", FakeRecordStore(), "read")]),
        ),
    )
    result = await executable.run("inspect", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    info = captured[0]
    assert {tool.name for tool in info.function_tools if tool.name.startswith("memory_")} == {
        "memory_file_view",
        "memory_file_grep",
        "memory_record_search",
        "memory_record_list",
    }
    instructions = info.instructions or ""
    assert "<tool-name>memory-files</tool-name>" in instructions
    assert "<tool-name>memory-records</tool-name>" in instructions
    assert "`memory_file_grep` matches literal text" in instructions
    assert "<recall>" in instructions
    for write_details in ("<writes>", "<update>", "<write-recovery>", "read_conflict", "write_unconfirmed"):
        assert write_details not in instructions


async def _capture_instructions(
    spec: PydanticAgentSpec,
    *,
    run_override: bool | None,
    reference_root: str | None = None,
    reference_view: bool = True,
) -> str:
    captured: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        captured.append(info.instructions or "")
        yield "done"

    def view() -> str:
        return "handbook"

    executable = HarnessBuilder().build(
        spec,
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(
                instructions="Capability instruction.", tools=[view] if reference_root and reference_view else []
            ),
            HandoffCapability(HandoffConfiguration(include_summary_reminder=False)),
        ),
    )
    result = await executable.run(
        "inspect",
        bindings=RunBindings.embedded(toolset_instructions=run_override, instruction_reference_root=reference_root),
    )

    assert result.output_or_raise() == "done"
    assert len(captured) == 1
    return captured[0]


@pytest.mark.parametrize(
    ("spec_enabled", "run_override", "expected_toolset_guidance"),
    [
        (True, None, True),
        (False, None, False),
        (False, True, True),
        (True, False, False),
    ],
)
async def test_toolset_instruction_switch_uses_run_override_before_agent_default(
    spec_enabled: bool,
    run_override: bool | None,
    expected_toolset_guidance: bool,
) -> None:
    instructions = await _capture_instructions(
        AgentSpec(
            instructions="Authored Agent instruction.",
            toolset_instructions=spec_enabled,
        ),
        run_override=run_override,
    )

    assert "Authored Agent instruction." in instructions
    assert "Capability instruction." in instructions
    assert ("<tool-name>summarize</tool-name>" in instructions) is expected_toolset_guidance


@pytest.mark.parametrize("enabled", [False, True])
async def test_reference_delivery_preserves_essentials_and_the_instruction_switch(enabled: bool) -> None:
    root = "/guidance/release"
    instructions = await _capture_instructions(
        AgentSpec(instructions="Authored Agent instruction."),
        run_override=enabled,
        reference_root=root,
    )
    assert "Authored Agent instruction." in instructions
    assert "Capability instruction." in instructions
    assert (f"{root}/harness/summarize.md" in instructions) is enabled
    assert ("outside CodeAct" in instructions) is enabled
    assert "The user explicitly asks to summarize and continue" not in instructions
    assert "<!-- reference -->" not in instructions


@pytest.mark.parametrize("inline,programs", [(True, True), (True, False), (False, True)])
async def test_codeact_reference_delivery_changes_guidance_not_runner_schemas(inline, programs) -> None:
    from a13n_harness.capabilities import CodeActCapability, CodeActConfig

    observed = []

    async def model(messages, info):
        observed.append({tool.name: tool for tool in info.function_tools})
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(CodeActCapability(CodeActConfig(inline=inline, programs=programs)),),
    )
    for root in (None, "/release-guidance"):
        result = await executable.run("inspect", bindings=RunBindings.embedded(instruction_reference_root=root))
        assert result.output_or_raise() == "done"
    assert observed[0].keys() == observed[1].keys()
    first = "run_code" if inline else "run_program"
    for name in (name for name in ("run_code", "run_program") if name in observed[0]):
        full, reference = observed[0][name], observed[1][name]
        assert full.parameters_json_schema == reference.parameters_json_schema
        assert ("<run-code>" in full.description) is (name == "run_code")
        assert ("<run-program>" in full.description) is (name == "run_program")
        if name != first:
            assert full.description == reference.description
            assert f"The shared CodeAct rules are in the {first} description." in full.description
            assert "<tool-name>" not in full.description
            assert "not transactional" not in full.description
            continue
        assert "<tool-name>codeact</tool-name>" in full.description
        assert "bisect" in full.description and "bisect" not in reference.description
        assert "/release-guidance/harness/codeact.md" in reference.description
        assert "only tool call" in reference.description
        assert "not transactional" in reference.description
        assert "no ambient filesystem" in reference.description


def test_missing_guidance_page_raises_instead_of_disabling_hints() -> None:
    from a13n_harness.guidance import guidance_has_reference

    with pytest.raises(FileNotFoundError):
        guidance_has_reference("missing-guidance-page")


async def test_guidance_cache_projects_to_relevant_tools_and_gates_reference() -> None:
    from types import SimpleNamespace

    from a13n_harness.guidance import GuidanceFragment, ToolGuidance
    from pydantic_ai.toolsets import FunctionToolset

    guide = ToolGuidance(
        "test-guide",
        (
            GuidanceFragment(text="Read.", all_of=("read_item",)),
            GuidanceFragment(text="Read before writing.", all_of=("read_item", "write_item"), reference=True),
        ),
        reference_page="plugin/guide.md",
    )
    owner = FunctionToolset()
    fallback = ("read_item", "write_item")
    ctx = SimpleNamespace(
        deps=SimpleNamespace(toolset_instructions=True, instruction_reference_root="/release-guidance"),
        tool_manager=SimpleNamespace(tools={}),
    )

    def tool():
        return SimpleNamespace(toolset=owner, tool_def=SimpleNamespace(metadata=None))

    assert guide.render(ctx, toolset=owner, fallback=fallback) is None
    ctx.tool_manager.tools = {"read_item": tool()}
    first = guide.render(ctx, toolset=owner, fallback=fallback)
    assert first is not None
    assert first.content == "<tool-name>test-guide</tool-name>\nRead."
    cache_hits = guide._render.cache_info().hits
    other = ToolGuidance(guide.name, guide.fragments, reference_page=guide.reference_page)
    assert other.render(ctx, toolset=owner) == first
    assert guide._render.cache_info().hits == cache_hits
    ctx.tool_manager.tools["unrelated"] = tool()
    second = guide.render(ctx, toolset=owner)
    assert second is not None
    assert second.content == first.content
    assert guide._render.cache_info().hits == cache_hits + 1
    ctx.tool_manager.tools["write_item"] = tool()
    inline = guide.render(ctx, toolset=owner)
    assert inline is not None
    assert "Read before writing." in inline.content and "<reference>" not in inline.content
    ctx.tool_manager.tools["view"] = tool()
    referenced = guide.render(ctx, toolset=owner)
    assert referenced is not None
    assert "/release-guidance/plugin/guide.md" in referenced.content
    assert "Read before writing." not in referenced.content


def test_fragmented_handbooks_declare_every_static_section() -> None:
    from a13n_harness.capabilities.browser import _BROWSER_GUIDANCE
    from a13n_harness.guidance import REFERENCE_MARKER, load_guidance
    from a13n_harness.toolsets.computer import _COMPUTER_GUIDANCE
    from a13n_harness.toolsets.documents import _DOCUMENT_GUIDANCE
    from a13n_harness.toolsets.files import _FILES_GUIDANCE
    from a13n_harness.toolsets.memory_files import _MEMORY_FILES_GUIDANCE
    from a13n_harness.toolsets.memory_records import _MEMORY_RECORDS_GUIDANCE
    from a13n_harness.toolsets.shell import _SHELL_GUIDANCE
    from a13n_harness.toolsets.web import _WEB_GUIDANCE
    from a13n_harness.toolsets.working_state import _WORKING_STATE_GUIDANCE

    def normalize(text: str) -> str:
        return re.sub(r"(?m)^\s*$", "", text).replace("\n\n", "\n").strip()

    pages = {
        guide.name: guide.fragments
        for guide in (
            _BROWSER_GUIDANCE,
            _DOCUMENT_GUIDANCE,
            _FILES_GUIDANCE,
            _MEMORY_FILES_GUIDANCE,
            _MEMORY_RECORDS_GUIDANCE,
            _SHELL_GUIDANCE,
            _WEB_GUIDANCE,
            _WORKING_STATE_GUIDANCE,
        )
    }
    pages["environment-computer"] = _COMPUTER_GUIDANCE
    for name, fragments in pages.items():
        assert name is not None
        essentials, _, details = load_guidance(name).partition(REFERENCE_MARKER)
        for reference, source in ((False, essentials), (True, details)):
            sections = "\n\n".join(fragment.text for fragment in fragments if fragment.reference is reference)
            assert normalize(sections) == normalize(source), (name, reference)
