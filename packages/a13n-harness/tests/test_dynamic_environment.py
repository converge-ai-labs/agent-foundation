from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import a13n_harness.environment.dynamic as dynamic_environment_module
import pytest
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness import (
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessModelCharacteristics,
    ModelCapability,
    RunBindings,
)
from a13n_harness.environment import (
    FILE_ACTIONS,
    FILE_READ_ACTIONS,
    DynamicEnvironmentCapability,
    DynamicEnvironmentConfiguration,
    EnvironmentAction,
    EnvironmentError,
    EnvironmentMount,
    EnvironmentPath,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import (
    create_empty_environment_runtime,
    create_environment_runtime,
)
from a13n_harness.environment.files import (
    FileWriteResult,
)
from a13n_harness.environment.models import EnvironmentOperationReceipt
from a13n_harness.environment.providers import FileScopeSelection
from a13n_harness.model_context import user_prompt_content
from a13n_harness.plugins import (
    AbstractHarnessPlugin,
    PluginRunExchange,
    PluginRunNext,
)
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
    DirectLocalShellProfile,
)
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.result import HarnessRunResult
from a13n_harness.tools import (
    HARNESS_TOOL_METADATA_KEY,
    HarnessTool,
    HarnessToolMetadata,
    InvocationPolicyCapability,
    InvocationPolicyDecision,
    ToolOutputPolicy,
)
from a13n_harness.toolsets.files import FileToolset
from a13n_harness.toolsets.process_manager import _fit_stream_prefixes
from a13n_harness.toolsets.shell import ShellToolset
from pydantic_ai import BinaryContent, TextContent
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

from .environment_helpers import (
    DirectLocalFilePolicy,
    DirectLocalSource,
)

pytestmark = pytest.mark.anyio
requires_posix_process_groups = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Direct Local process groups require POSIX",
)
_PROCESS_EXECUTABLE = Path(sys.executable).resolve()


def test_stream_prefixes_do_not_split_valid_utf8_characters() -> None:
    output = ("界" * 10).encode()

    stdout, stderr = _fit_stream_prefixes(output, b"", 10)

    assert stderr == b""
    assert stdout.decode() == "界" * 3
    assert stdout + output[len(stdout) :] == output


def _configuration(**updates: Any) -> DynamicEnvironmentConfiguration:
    return DynamicEnvironmentConfiguration(
        **updates,
    )


async def test_dynamic_environment_creates_run_owned_replacements_and_registers_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replacements: list[Any] = []

    class Replacement:
        async def _close_processes(self) -> None:
            return None

    def capture_run_capability(
        configuration: DynamicEnvironmentConfiguration,
        *,
        run_id: str,
        environment: Any,
    ) -> Replacement:
        del configuration, run_id, environment
        replacement = Replacement()
        replacements.append(replacement)
        return replacement

    monkeypatch.setattr(dynamic_environment_module, "_DynamicEnvironmentRunCapability", capture_run_capability)

    class Deps:
        def __init__(self) -> None:
            self.run_id = "run-1"
            self.environment = object()
            self.recorded: object | None = None
            self.cleanup: tuple[str, Any] | None = None

        def _run_capability(self, capability_id: str) -> None:
            del capability_id
            return None

        def _record_run_capability(self, capability_id: str, value: object) -> None:
            del capability_id
            self.recorded = value

        def _register_run_cleanup(self, owner_id: str, cleanup: Any) -> None:
            self.cleanup = (owner_id, cleanup)

    capability = DynamicEnvironmentCapability(_configuration())
    first = Deps()
    second = Deps()

    await capability.for_run(cast(Any, SimpleNamespace(deps=first)))
    await capability.for_run(cast(Any, SimpleNamespace(deps=second)))

    assert [first.recorded, second.recorded] == replacements
    assert first.cleanup == (
        "a13n.dynamic-environment.shell-processes",
        replacements[0]._close_processes,
    )
    assert second.cleanup == (
        "a13n.dynamic-environment.shell-processes",
        replacements[1]._close_processes,
    )


class _Allow:
    async def __call__(self, invocation, metadata, *, context):
        del invocation, metadata, context
        return InvocationPolicyDecision.allow()


def _policy() -> InvocationPolicyCapability:
    return InvocationPolicyCapability(evaluator=_Allow(), max_dispatch_retries=0)


def _local_mount(
    root: Path,
    *,
    environment_id: str = "dynamic-environment-test",
    operations: frozenset[EnvironmentAction] = frozenset(EnvironmentAction),
    process_output: bool = False,
    mount_path: str | None = None,
) -> EnvironmentMount:
    return EnvironmentMount(
        source=DirectLocalSource(
            DirectLocalEnvironmentConfiguration(
                root=DirectLocalRootConfiguration(path=root),
                shell_profiles=(
                    (DirectLocalShellProfile(profile_id="default", executable=Path("/bin/sh")),)
                    if process_output and sys.platform != "win32"
                    else ()
                ),
                allowed_executables=(frozenset({_PROCESS_EXECUTABLE}) if process_output else frozenset()),
            ),
            environment_id=environment_id,
        ),
        permission_ceiling=EnvironmentPermissionSet(operations=operations),
        working_directory="/",
        mount_path=mount_path,
    )


def _local_binding(
    root: Path,
    *,
    operations: frozenset[EnvironmentAction] = frozenset(EnvironmentAction),
    process_output: bool = False,
    mount_path: str | None = None,
):
    return create_environment_runtime(
        mounts={
            "local": _local_mount(
                root,
                operations=operations,
                process_output=process_output,
                mount_path=mount_path,
            )
        },
        default_mount="local",
    )


def _two_local_bindings(
    first_root: Path,
    second_root: Path,
    *,
    first_operations: frozenset[EnvironmentAction] = frozenset(EnvironmentAction),
    second_operations: frozenset[EnvironmentAction] = frozenset(EnvironmentAction),
    second_process_output: bool = False,
):
    return create_environment_runtime(
        mounts={
            "local": _local_mount(
                first_root,
                environment_id="dynamic-environment-1",
                operations=first_operations,
            ),
            "shared": _local_mount(
                second_root,
                environment_id="dynamic-environment-2",
                operations=second_operations,
                process_output=second_process_output,
            ),
        },
        default_mount="local",
    )


async def test_dynamic_mount_change_emits_an_independent_harness_context_event(tmp_path: Path) -> None:
    started = asyncio.Event()
    finish = asyncio.Event()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        started.set()
        await finish.wait()
        yield "done"

    aggregate = create_empty_environment_runtime()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
    )

    async with executable.stream("wait", bindings=RunBindings.embedded(environment=aggregate)) as run:
        pending = asyncio.create_task(run.__anext__())
        await started.wait()
        await aggregate.mount("local", _local_mount(tmp_path), make_default=True)
        item = await asyncio.wait_for(pending, timeout=2)
        while not (
            isinstance(item, HarnessEvent)
            and isinstance(item.event, HarnessExtensionEvent)
            and item.event.kind == "context"
            and item.event.payload.get("type") == "environment_changed"
        ):
            item = await asyncio.wait_for(run.__anext__(), timeout=2)
        assert item.event.payload == {
            "type": "environment_changed",
            "sequence": 1,
            "kind": "mounted",
            "name": "local",
            "previous_default": None,
            "current_default": "local",
        }
        finish.set()
        terminal = [event async for event in run][-1]
        assert terminal.result.output_or_raise() == "done"


@requires_posix_process_groups
async def test_mount_changes_refresh_the_environment_tool_surface_between_model_steps(tmp_path: Path) -> None:
    aggregate = create_empty_environment_runtime()
    observed_environment_tools: list[set[str]] = []

    def advance() -> str:
        return "advanced"

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        completed_advances = sum(
            1
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "advance"
        )
        observed_environment_tools.append({tool.name for tool in info.function_tools if tool.name != "advance"})
        if completed_advances == 0:
            await aggregate.mount(
                "local",
                _local_mount(tmp_path, process_output=True),
                make_default=True,
            )
        elif completed_advances == 1:
            await aggregate.unmount("local")
        else:
            yield "done"
            return
        yield {
            0: DeltaToolCall(
                name="advance",
                json_args="{}",
                tool_call_id=f"advance-{completed_advances + 1}",
            )
        }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            DynamicEnvironmentCapability(_configuration()),
            Capability(tools=[advance], id="test-advance"),
        ),
    )
    result = await executable.run(
        "inspect changing mounts",
        bindings=RunBindings.embedded(environment=aggregate),
    )

    assert result.output_or_raise() == "done"
    assert observed_environment_tools[0] == set()
    assert {"view", "write", "shell_exec"} <= observed_environment_tools[1]
    assert observed_environment_tools[2] == set()
    notices = [
        item
        for message in result.state.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
        if isinstance(item, TextContent) and (item.metadata or {}).get("source_id") == "a13n.environment"
    ]
    assert notices == []
    assert "The Environment mounts changed" not in str(result.state.message_history)
    # The next request's tool surface is refreshed directly; no queued user
    # prompt is needed to announce the lifecycle change.


@pytest.mark.parametrize(
    ("operations", "expected_tools"),
    (
        (FILE_READ_ACTIONS, {"view", "ls", "glob", "grep"}),
        (
            frozenset(EnvironmentAction),
            {
                "view",
                "write",
                "edit",
                "multi_edit",
                "mkdir",
                "ls",
                "glob",
                "grep",
                "shell_exec",
                "shell_info",
                "shell_wait",
                "shell_input",
                "shell_signal",
            },
        ),
    ),
)
async def test_permission_ceiling_projects_the_corresponding_tool_surface(
    tmp_path: Path,
    operations: frozenset[EnvironmentAction],
    expected_tools: set[str],
) -> None:
    observed_tools: set[str] = set()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        observed_tools.update(tool.name for tool in info.function_tools)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    result = await executable.run(
        "inspect",
        bindings=RunBindings.embedded(
            environment=_local_binding(
                tmp_path,
                operations=operations,
                process_output=True,
            ),
        ),
    )

    assert result.output_or_raise() == "done"
    assert observed_tools == expected_tools


@requires_posix_process_groups
async def test_environment_tool_filters_remove_disabled_tools_before_surface_assembly(tmp_path: Path) -> None:
    observed_tools: set[str] = set()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        observed_tools.update(tool.name for tool in info.function_tools)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            DynamicEnvironmentCapability(
                _configuration(
                    file_tools=frozenset({"view"}),
                    shell_tools=frozenset({"shell_exec"}),
                )
            ),
        ),
    )
    result = await executable.run(
        "inspect",
        bindings=RunBindings.embedded(environment=_local_binding(tmp_path, process_output=True)),
    )

    assert result.output_or_raise() == "done"
    assert observed_tools == {"view", "shell_exec"}


async def test_file_mutation_tools_execute_without_shell(tmp_path: Path) -> None:
    (tmp_path / "source.txt").write_text("value", encoding="utf-8")
    observed_results: list[dict[str, Any]] = []
    calls = (
        ("mkdir", {"paths": ["folder"], "parents": False}),
        (
            "move",
            {"pairs": [{"src": "source.txt", "dst": "folder/moved.txt"}], "overwrite": False},
        ),
        (
            "copy",
            {"pairs": [{"src": "folder/moved.txt", "dst": "copied.txt"}], "overwrite": False},
        ),
        ("delete", {"paths": ["folder"], "recursive": True, "force": False}),
    )

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and isinstance(part.content, dict)
        ]
        observed_results[:] = [cast(dict[str, Any], part.content) for part in returns]
        assert {"mkdir", "move", "copy", "delete"} <= {tool.name for tool in info.function_tools}
        assert info.instructions is not None
        assert "<move>" in info.instructions
        assert "<copy>" in info.instructions
        assert "<delete>" in info.instructions
        assert "<tool-name>environment-shell</tool-name>" not in info.instructions
        if len(returns) < len(calls):
            name, arguments = calls[len(returns)]
            yield {
                0: DeltaToolCall(
                    name=name,
                    json_args=json.dumps(arguments),
                    tool_call_id=f"{name}-1",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    tool_events: list[HarnessExtensionEvent] = []
    result: HarnessRunResult[Any] | None = None
    async with executable.stream(
        "mutate files",
        bindings=RunBindings.embedded(
            environment=_local_binding(
                tmp_path,
                operations=FILE_ACTIONS,
            ),
            capabilities=(_policy(),),
        ),
    ) as run:
        async for item in run:
            if isinstance(item, HarnessEvent):
                if isinstance(item.event, HarnessExtensionEvent) and item.event.kind == "tool":
                    tool_events.append(item.event)
            else:
                result = item.result

    assert result is not None
    assert result.output_or_raise() == "done"
    assert [event.payload["tool_id"] for event in tool_events] == [
        "filesystem.mkdir",
        "filesystem.move",
        "filesystem.copy",
        "filesystem.remove",
    ]
    assert [event.payload["tool_call_id"] for event in tool_events] == [
        "mkdir-1",
        "move-1",
        "copy-1",
        "delete-1",
    ]
    assert [event.payload["value"]["changes"] for event in tool_events] == [
        [{"path": "folder", "action": "created", "destination": None}],
        [{"path": "source.txt", "action": "moved", "destination": "folder/moved.txt"}],
        [{"path": "folder/moved.txt", "action": "copied", "destination": "copied.txt"}],
        [{"path": "folder", "action": "deleted", "destination": None}],
    ]
    assert len(observed_results) == len(calls)
    assert all(item["ok"] is True for item in observed_results)
    assert not (tmp_path / "source.txt").exists()
    assert not (tmp_path / "folder").exists()
    assert (tmp_path / "copied.txt").read_text(encoding="utf-8") == "value"


@pytest.mark.parametrize("invalid_path", ["/workspace/../rejected"])
async def test_mixed_invalid_file_batch_fails_before_any_mutation(tmp_path: Path, invalid_path: str) -> None:
    model_calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal model_calls
        del messages, info
        model_calls += 1
        if model_calls == 1:
            yield {
                0: DeltaToolCall(
                    name="mkdir",
                    json_args=json.dumps(
                        {
                            "paths": [
                                "/workspace/must-not-exist",
                                invalid_path,
                            ],
                            "parents": False,
                        }
                    ),
                    tool_call_id="mkdir-1",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(retries={"tools": 1}),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    result = await executable.run(
        "mutate files",
        bindings=RunBindings.embedded(
            environment=_local_binding(
                tmp_path,
                operations=FILE_ACTIONS,
            ),
            capabilities=(_policy(),),
        ),
    )

    assert result.output_or_raise() == "done"
    assert model_calls == 2
    assert not (tmp_path / "must-not-exist").exists()


async def test_view_attaches_common_environment_media_natively(tmp_path: Path, png_image_bytes: bytes) -> None:
    (tmp_path / "image.png").write_bytes(png_image_bytes)
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        seen.append(messages)
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="view",
                    json_args=json.dumps(
                        {
                            "file_path": "/workspace/image.png",
                            "instructions": "Read visible text.",
                        }
                    ),
                    tool_call_id="view-image-1",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        HarnessAgentSpec(
            model_characteristics=HarnessModelCharacteristics(
                capabilities=frozenset({ModelCapability.IMAGE_UNDERSTANDING})
            ),
        ),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    result = await executable.run(
        "view",
        bindings=RunBindings.embedded(environment=_local_binding(tmp_path), capabilities=(_policy(),)),
    )

    assert result.output_or_raise() == "done"
    binaries = [
        item
        for call in seen
        for message in call
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and isinstance(part.content, list)
        for item in part.content
        if isinstance(item, BinaryContent)
    ]
    assert len(binaries) == 1
    assert binaries[0].data == png_image_bytes
    assert (tmp_path / "image.png").read_bytes() == png_image_bytes
    assert binaries[0].media_type == "image/png"
    assert binaries[0].vendor_metadata is None


@pytest.mark.parametrize(
    ("change", "tool"),
    [
        ("same_root", "view"),
    ],
)
async def test_managed_dispatch_selects_current_route_after_policy_wait(tmp_path: Path, change: str, tool: str) -> None:
    (tmp_path / "value.txt").write_text("value")
    aggregate = _local_binding(tmp_path, process_output=True)
    other = tmp_path / "other"
    other.mkdir()
    (other / "value.txt").write_text("new value")
    replacement = _local_mount(
        tmp_path if change == "same_root" else other,
        environment_id="dynamic-environment-test-replacement",
        process_output=True,
        operations=frozenset() if change == "denied" else frozenset(EnvironmentAction),
    )

    class RefreshOnAuthorize:
        applied = False

        async def __call__(self, invocation, metadata, *, context):
            del invocation, metadata, context
            if not self.applied:
                self.applied = True
                if change == "default":
                    await aggregate.mount("other", replacement)
                    await aggregate.set_default("other")
                else:
                    await aggregate.replace("local", replacement)
            return InvocationPolicyDecision.allow()

    observed: dict[str, Any] = {}

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = [
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name=tool,
                    json_args=json.dumps(
                        {"file_path": "/workspace/value.txt"} if tool == "view" else {"command": "cat value.txt"}
                    ),
                    tool_call_id="stat-refresh-1",
                )
            }
        else:
            assert isinstance(returns[-1], dict)
            observed.update(returns[-1])
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    result = await executable.run(
        "inspect",
        bindings=RunBindings.embedded(
            environment=aggregate,
            capabilities=(InvocationPolicyCapability(evaluator=RefreshOnAuthorize()),),
        ),
    )

    assert result.output_or_raise() == "done"
    if change == "denied":
        assert observed["ok"] is False
        assert observed["error"]["code"] == "environment_denied"
    else:
        content = observed["content"] if tool == "view" else observed["stdout"]["text"]
        assert content == ("value" if change == "same_root" else "new value")


# test_operation_paths_normalize_before_routing_and_scoped_io owns the spelling matrix.


# Each root flavor creates at its mount root with write permission only, and below it with mkdir.


@pytest.mark.parametrize("custom_directory", [True])
async def test_managed_large_json_result_spills_for_the_run_and_is_cleaned(
    tmp_path: Path, custom_directory: bool
) -> None:
    directory = f"{tmp_path.as_posix()}/tmp/tool-results" if custom_directory else None
    expected_directory = directory or f"{tmp_path.as_posix()}/.a13n/tmp/tool-results"

    def produce() -> dict[str, str]:
        return {"content": "x" * 4_000, "hint": "keep-this-field"}

    tool = HarnessTool(
        produce,
        harness_metadata=HarnessToolMetadata(
            tool_id="test.large-result",
            effects=frozenset({"read"}),
            credential_audiences=(),
            idempotency="read_only",
            output_policy=ToolOutputPolicy(
                max_inline_bytes=512,
                max_output_bytes=8 * 1024,
                overflow="spill",
                redact=True,
            ),
        ),
    )
    observed_path: str | None = None

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal observed_path
        del info
        returns = [
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {0: DeltaToolCall(name="produce", json_args="{}", tool_call_id="large-result-1")}
            return
        content = returns[-1]
        assert isinstance(content, dict)
        assert content["truncated"] is True
        assert content["output_bytes"] > 4_000
        result = content["result"]
        assert isinstance(result, dict)
        assert result["hint"] == "keep-this-field"
        observed_path = cast(str, content["output_file_path"])
        assert observed_path.startswith(f"{expected_directory}/run-")
        assert json.loads(Path(observed_path).read_text(encoding="utf-8")) == produce()
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            Capability(tools=[tool], id="large-result-tools"),
            DynamicEnvironmentCapability(_configuration()),
        ),
    )
    result = await executable.run(
        "produce",
        bindings=RunBindings.embedded(
            environment=_local_binding(tmp_path, mount_path=tmp_path.as_posix()),
            tool_result_directory=directory,
            capabilities=(_policy(),),
        ),
    )

    assert result.output_or_raise() == "done"
    if custom_directory:
        assert not (tmp_path / ".a13n").exists()
    assert observed_path is not None
    assert not Path(observed_path).exists()


@requires_posix_process_groups
async def test_shell_text_spill_is_readable_through_native_view_and_cleaned(tmp_path: Path) -> None:
    text = "".join(f"section {i}: a readable line of command output\n" for i in range(900))
    (tmp_path / "source.txt").write_text(text)
    paths: list[Path] = []
    recovered = ""
    text_path = ""

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal recovered, text_path
        del info
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="shell_exec",
                    json_args=json.dumps(
                        {
                            "command": "cat source.txt",
                        }
                    ),
                    tool_call_id="shell-1",
                )
            }
            return
        content = returns[-1].content
        assert isinstance(content, dict) and content["ok"] is True
        if returns[-1].tool_name == "shell_exec":
            disclosure = content["disclosure"]
            assert disclosure["content_complete"] is True
            text_path = disclosure["text_file_paths"]["/stdout/text"]
            paths.extend((Path(disclosure["output_file_path"]), Path(text_path)))
            assert json.loads(paths[0].read_text())["stdout"]["text"] == text
            offset = 0
        else:
            assert not content["truncated_lines"]
            recovered += content["content"]
            if not content["has_more"]:
                assert recovered == text
                yield "done"
                return
            offset = content["next_line_offset"]
        yield {
            0: DeltaToolCall(
                name="view",
                json_args=json.dumps(
                    {
                        "file_path": text_path,
                        "line_offset": offset,
                        "line_limit": 500,
                    }
                ),
                tool_call_id=f"view-{len(returns)}",
            )
        }

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    result = await executable.run(
        "Read the command output",
        bindings=RunBindings.embedded(
            environment=_local_binding(tmp_path, mount_path=tmp_path.as_posix(), process_output=True),
            capabilities=(_policy(),),
        ),
    )
    assert result.output_or_raise() == "done"
    assert len(paths) == 2 and all(not path.exists() for path in paths)
    assert (tmp_path / "source.txt").read_text() == text


async def test_model_error_projection_omits_internal_environment_details() -> None:
    async def fail() -> None:
        raise EnvironmentError(
            "internal provider detail",
            code="environment_unavailable",
            details={
                "mount_id": "mount-secret",
                "generation": "generation-secret",
                "reason_code": "provider-secret",
                "timeout_seconds": 3,
                "missing": ["files"],
            },
        )

    result = await FileToolset(cast(Any, SimpleNamespace()))._execute(
        "/failure",
        lambda files: fail(),
        lambda value: {},
    )
    assert result["ok"] is False
    assert result["error"]["details"] == {
        "timeout_seconds": 3,
        "missing": ["files"],
        "hint": "Check Environment readiness with the Host. Reconcile any previously dispatched work before retrying.",
    }
    assert result["error"]["message"] == "The selected Environment is unavailable."


async def test_empty_environment_omits_environment_tools() -> None:
    observed_names: set[str] = set()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        observed_names.update(tool.name for tool in info.function_tools)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(DynamicEnvironmentCapability(_configuration()),),
    )
    result = await executable.run("inspect", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    assert observed_names == set()


class _MountAfterResultPlugin(AbstractHarnessPlugin):
    def __init__(self, runtime: Any, mount: EnvironmentMount) -> None:
        self._runtime = runtime
        self._mount = mount
        self.error_code: str | None = None

    @property
    def plugin_id(self) -> str:
        return "mount-after-result"

    async def wrap_run(
        self,
        exchange: PluginRunExchange,
        call_next: PluginRunNext,
    ) -> HarnessRunResult:
        result = await call_next(exchange)
        try:
            await self._runtime.mount("local", self._mount, make_default=True)
        except EnvironmentError as exc:
            self.error_code = exc.code
        return result


def _environment_change_events(items: list[Any]) -> list[HarnessEvent]:
    return [
        item
        for item in items
        if isinstance(item, HarnessEvent)
        and isinstance(item.event, HarnessExtensionEvent)
        and item.event.payload.get("type") == "environment_changed"
    ]


async def test_direct_local_move_preserves_nonempty_directory_without_replace(tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (source / "new.txt").write_text("new")
    (destination / "old.txt").write_text("old")
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="mount-1",
        generation="generation-1",
    )

    with pytest.raises(EnvironmentError) as failed:
        await files.move("/source", "/destination", replace=False)

    assert failed.value.code == "environment_conflict"
    assert (source / "new.txt").read_text() == "new"
    assert (destination / "old.txt").read_text() == "old"
    assert not (destination / "new.txt").exists()
    assert not tuple(tmp_path.glob(".destination.a13n-replaced-*"))


async def test_shell_toolset_is_foreground_only_without_process_actions(tmp_path: Path) -> None:
    runtime = _local_binding(
        tmp_path,
        operations=frozenset({EnvironmentAction.SHELL_EXEC}),
        process_output=True,
    )
    bindings = RunBindings.embedded(environment=runtime)
    async with runtime.bind(
        thread_id="thread-1",
        run_id="run-1",
        instance=bindings.instance,
        host_refs={},
    ) as environment:
        await runtime._activate()
        toolset = ShellToolset(environment)
        tools = toolset.get_toolset().tools

        assert set(tools) == {"shell_exec"}
        properties = tools["shell_exec"].function_schema.json_schema["properties"]
        assert "background" not in properties
        assert "yield_time_seconds" not in properties
        assert "not a command or process label" in properties["alias"]["description"]


async def test_file_toolset_rechecks_authorization_between_compound_operations(tmp_path: Path) -> None:
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="mount-1",
        generation="generation-1",
    )
    mount_current = True
    writes = 0

    class RefreshingFiles:
        async def mkdir(self, path: str, *, parents: bool, exist_ok: bool):
            nonlocal mount_current
            result = await files.mkdir(path, parents=parents, exist_ok=exist_ok)
            mount_current = False
            return result

        async def write_text(self, path: str, text: str, *, mode: str):
            nonlocal writes
            writes += 1
            return await files.write_text(path, text, mode=cast(Any, mode))

    def guard() -> None:
        if not mount_current:
            raise EnvironmentError("Mount changed.", code="environment_stale_mount")

    toolset = FileToolset(cast(Any, RefreshingFiles()), execution_guard=guard)
    ctx = cast(Any, SimpleNamespace())

    result = await toolset.write(ctx, "/nested/value.txt", "must-not-write")

    assert result["ok"] is False
    assert result["error"]["code"] == "environment_stale_mount"
    assert writes == 0
    assert not (tmp_path / "nested" / "value.txt").exists()


async def test_file_toolset_pins_one_mount_incarnation_across_compound_write() -> None:
    writes: list[tuple[str, str]] = []
    current_mount_id = "mount-1"

    class MountFiles:
        def __init__(self, mount_id: str) -> None:
            self.mount_id = mount_id

        async def mkdir(self, path: str, *, parents: bool, exist_ok: bool):
            nonlocal current_mount_id
            del path, parents, exist_ok
            if self.mount_id == "mount-1":
                current_mount_id = "mount-2"
            return SimpleNamespace()

        async def write_text(self, path: str, text: str, *, mode: str):
            del mode
            writes.append((self.mount_id, path))
            return FileWriteResult(
                path=path,
                bytes_written=len(text.encode()),
                receipt=EnvironmentOperationReceipt(
                    execution_id=self.mount_id,
                    observed_generation=f"generation-{self.mount_id}",
                    operation_id=f"operation-{len(writes)}",
                    stage="completed",
                    outcome="succeeded",
                ),
            )

    mounts = {"mount-1": MountFiles("mount-1"), "mount-2": MountFiles("mount-2")}

    class Scopes:
        async def resolve_files(self, path: str) -> FileScopeSelection:
            return self.select_files(path)

        def select_files(self, path: str) -> FileScopeSelection:
            return FileScopeSelection(
                logical_path=path,
                resolved_path=EnvironmentPath(
                    execution_id=current_mount_id,
                    mount_id=current_mount_id,
                    path=path,
                ),
                observed_generation=f"generation-{current_mount_id}",
            )

        @asynccontextmanager
        async def open_files(self, selection: FileScopeSelection) -> AsyncGenerator[Any]:
            yield mounts[selection.resolved_path.mount_id]

    toolset = FileToolset(cast(Any, mounts["mount-1"]), file_scopes=Scopes())
    ctx = cast(Any, SimpleNamespace())

    first = await toolset.write(ctx, "/nested/first.txt", "first")
    second = await toolset.write(ctx, "/nested/second.txt", "second")

    assert first["ok"] is True
    assert second["ok"] is True
    assert writes == [("mount-1", "/nested/first.txt"), ("mount-2", "/nested/second.txt")]


async def test_file_toolset_serializes_concurrent_exact_edits(tmp_path: Path) -> None:
    target = tmp_path / "value.txt"
    target.write_text("first\nsecond\n")
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="mount-1",
        generation="generation-1",
    )
    toolset = FileToolset(files)
    ctx = cast(Any, SimpleNamespace(deps=SimpleNamespace(environment=SimpleNamespace(files=files)), capabilities={}))

    first, second = await asyncio.gather(
        toolset.edit(ctx, "/value.txt", "first", "FIRST"),
        toolset.edit(ctx, "/value.txt", "second", "SECOND"),
    )

    assert first["ok"] is True
    assert second["ok"] is True
    assert target.read_text() == "FIRST\nSECOND\n"


async def test_direct_local_create_is_exclusive_under_concurrency(tmp_path: Path) -> None:
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="mount-1",
        generation="generation-1",
    )

    async def create(content: str) -> FileWriteResult | EnvironmentError:
        try:
            return await files.write_text("/value.txt", content, mode="create")
        except EnvironmentError as exc:
            return exc

    results = await asyncio.gather(create("first"), create("second"))

    assert sum(isinstance(result, FileWriteResult) for result in results) == 1
    errors = [result for result in results if isinstance(result, EnvironmentError)]
    assert len(errors) == 1
    assert errors[0].code == "environment_conflict"
    assert (tmp_path / "value.txt").read_text() in {"first", "second"}


@requires_posix_process_groups
async def test_mixed_shell_mounts_dispatch_foreground_and_process_paths_per_alias(tmp_path: Path) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "shared").mkdir()
    runtime = create_environment_runtime(
        mounts={
            "local": _local_mount(
                tmp_path / "local",
                environment_id="mixed-shell-local",
                operations=frozenset(
                    {
                        EnvironmentAction.SHELL_EXEC,
                        EnvironmentAction.OUTPUT_READ,
                        EnvironmentAction.OUTPUT_RELEASE,
                    }
                ),
                process_output=True,
            ),
            "shared": _local_mount(
                tmp_path / "shared",
                environment_id="mixed-shell-shared",
                process_output=True,
            ),
        },
        default_mount="local",
    )
    bindings = RunBindings.embedded(environment=runtime)
    async with runtime.bind(
        thread_id="thread-1",
        run_id="run-1",
        instance=bindings.instance,
        host_refs={},
    ) as environment:
        await runtime._activate()
        toolset = ShellToolset(environment)
        ctx = cast(Any, SimpleNamespace(deps=SimpleNamespace(), emit=AsyncMock()))

        from a13n_harness._tool_execution import RunToolExecutions
        from a13n_harness.tool_execution import ToolExecutionConfig

        ctx.deps._tool_executions = RunToolExecutions()
        ctx.deps._tool_executions.config = ToolExecutionConfig(mode="auto", foreground_wait_seconds=0)
        ctx.tool_call_id = None
        from a13n_harness._tool_execution import TOOL_EXECUTION_METADATA_KEY

        execution_mode = toolset.get_toolset().tools["shell_exec"].metadata[TOOL_EXECUTION_METADATA_KEY]
        assert execution_mode({"command": "printf foreground", "cwd": "/workspace"}) == "owned"
        assert execution_mode({"command": "printf process", "cwd": "/environment/shared"}) == "owned_auto"
        foreground = await toolset.shell_exec(
            ctx,
            "printf foreground",
            cwd="/workspace",
        )
        live = await toolset.shell_exec(
            ctx,
            "printf process; sleep 30",
            cwd="/environment/shared",
        )

        assert foreground["ok"] is True
        assert foreground["stdout"]["text"] == "foreground"
        ctx.emit.assert_awaited_once()
        assert ctx.emit.call_args.args[0].exit_code == 0
        assert "process_id" not in foreground
        assert live["ok"] is True
        assert "process_id" in live
        await toolset.close()


async def test_spill_cleanup_does_not_follow_replaced_mount(tmp_path: Path) -> None:
    from a13n_harness.tools._output import _ToolResultSpillStore

    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    runtime = _local_binding(first)
    bindings = RunBindings.embedded(environment=runtime)
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=bindings.instance, host_refs={}) as env:
        await runtime._activate()
        store = _ToolResultSpillStore(
            cast(Any, SimpleNamespace(run_id="run-1", environment=env, tool_result_directory=None))
        )
        path = await store.write(b"original", suffix=".txt")
        assert path
        relative = path.removeprefix("/environment/local/")
        sentinel = second / relative
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b"replacement")
        await runtime.replace("local", _local_mount(second))
        await store.close()
        assert (first / relative).read_bytes() == b"original"
        assert sentinel.read_bytes() == b"replacement"


# edit and multi_edit share one creation path.


async def test_file_batch_resources_are_observations_without_execution_authority(tmp_path: Path) -> None:
    roots = {name: tmp_path / name for name in ("source", "target")}
    for root in roots.values():
        root.mkdir()
    runtime = create_environment_runtime(
        mounts={name: _local_mount(root, environment_id=name) for name, root in roots.items()}, default_mount="source"
    )
    bindings = RunBindings.embedded(environment=runtime)
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=bindings.instance, host_refs={}) as env:
        await runtime._activate()
        toolset = FileToolset(env.files, file_scopes=env)
        tools = toolset.get_toolset().tools
        copy_resolver = tools["copy"].metadata[HARNESS_TOOL_METADATA_KEY].resource_resolver
        view_resolver = tools["view"].metadata[HARNESS_TOOL_METADATA_KEY].resource_resolver
        authorized = asyncio.Event()
        replaced = asyncio.Event()

        async def authorize_copy() -> None:
            resources = await copy_resolver(
                {"pairs": [{"src": "/environment/source/one", "dst": "/environment/target/two"}]},
                context=cast(Any, None),
            )
            assert len(resources) == 2
            authorized.set()
            await replaced.wait()
            toolset._guard_execution()
            current = await copy_resolver(
                {"pairs": [{"src": "/environment/source/one", "dst": "/environment/target/two"}]},
                context=cast(Any, None),
            )
            assert resources[0] == current[0]
            assert resources[1].identifier != current[1].identifier
            assert resources[1].identifier.rsplit(":", 1)[-1] == current[1].identifier.rsplit(":", 1)[-1]

        async def authorize_unaffected_read() -> None:
            await authorized.wait()
            await view_resolver({"file_path": "/environment/source/one"}, context=cast(Any, None))
            await runtime.replace("target", _local_mount(roots["target"], environment_id="new-target"))
            toolset._guard_execution()
            replaced.set()

        await asyncio.gather(authorize_copy(), authorize_unaffected_read())
