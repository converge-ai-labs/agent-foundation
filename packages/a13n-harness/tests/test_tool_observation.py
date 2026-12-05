from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from a13n_harness import HarnessBuilder, HarnessInstrumentation, HarnessTraceContent, RunBindings
from a13n_harness._tool_observation import record_tool_operation_failure
from a13n_harness.capabilities import CodeActCapability
from a13n_harness.environment import (
    DynamicEnvironmentCapability,
    DynamicEnvironmentConfiguration,
    EnvironmentAction,
    EnvironmentError,
    EnvironmentMount,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.observation import record_tool_outcome_unknown, set_tool_span_attributes
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from a13n_harness.toolsets.files import _environment_error_result as file_error_result
from a13n_harness.toolsets.shell import _environment_error_result as shell_error_result
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ALWAYS_OFF
from opentelemetry.trace import StatusCode
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelMessage, ModelRequest, RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset

from .environment_helpers import DirectLocalSource

pytestmark = pytest.mark.anyio


def _provider() -> tuple[TracerProvider, InMemorySpanExporter]:
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


def _environment(root: Path):
    return create_environment_runtime(
        mounts={
            "workspace": EnvironmentMount(
                source=DirectLocalSource(
                    DirectLocalEnvironmentConfiguration(root=DirectLocalRootConfiguration(path=root)),
                    environment_id="tool-observation-test",
                ),
                permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction)),
                working_directory="/",
                mount_path="/workspace",
            )
        },
        default_mount="workspace",
    )


# Content level only gates the NONE redaction check, so NONE runs on both paths and FULL once.
@pytest.mark.parametrize(
    ("content", "nested"),
    [(HarnessTraceContent.NONE, False), (HarnessTraceContent.FULL, True)],
)
async def test_environment_failures_mark_only_owning_native_tool_span(
    tmp_path: Path, content: HarnessTraceContent, nested: bool
) -> None:
    (tmp_path / "existing.txt").write_text("existing content")
    provider, exporter = _provider()
    requests = 0
    returned: list[Any] = []

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal requests
        requests += 1
        if requests == 1:
            if nested:
                code = (
                    "import asyncio\n"
                    "await asyncio.gather(view(file_path='/workspace/missing.txt'), "
                    "view(file_path='/workspace/existing.txt'), view(file_path='/unmounted/file.txt'))"
                )
                yield {0: DeltaToolCall(name="run_code", json_args=json.dumps({"code": code}), tool_call_id="runner")}
            else:
                yield {
                    i: DeltaToolCall(name="view", json_args=json.dumps({"file_path": path}), tool_call_id=f"view-{i}")
                    for i, path in enumerate(
                        ("/workspace/missing.txt", "/workspace/existing.txt", "/unmounted/file.txt")
                    )
                }
        else:
            returned.extend(
                part.content
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart | RetryPromptPart)
            )
            yield "recovered"

    capabilities: list[Any] = [DynamicEnvironmentCapability(DynamicEnvironmentConfiguration())]
    if nested:
        from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
        from pydantic_ai.capabilities import AbstractCapability

        class FileCodeActPolicy(AbstractCapability[Any]):
            def get_wrapper_toolset(self, toolset):
                return CodeActPolicyToolset(wrapped=toolset, policy=CodeActToolPolicy(tools={"view": True}))

        capabilities.extend([FileCodeActPolicy(), CodeActCapability()])
    executable = HarnessBuilder(
        instrumentation=HarnessInstrumentation(tracer_provider=provider, trace_content=content)
    ).build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=capabilities)
    result = await executable.run("inspect", bindings=RunBindings.embedded(environment=_environment(tmp_path)))
    assert result.output_or_raise() == "recovered"
    assert requests == 2
    assert "environment_not_found" in json.dumps(returned)
    assert "environment_selection_invalid" in json.dumps(returned)
    assert "existing content" in json.dumps(returned)

    spans = exporter.get_finished_spans()
    tools = [span for span in spans if span.attributes.get("gen_ai.operation.name") == "execute_tool"]
    assert len(tools) == (4 if nested else 3)
    failed = [span for span in tools if span.attributes.get("a13n.tool.result.status") == "operation_failed"]
    assert len(failed) == 2
    assert {span.attributes["a13n.tool.failure.stage"] for span in failed} == {"execution"}
    assert {span.attributes["a13n.tool.failure.reason"] for span in failed} == {"path_not_found", "path_outside_mounts"}
    for span in failed:
        assert span.status.status_code is StatusCode.ERROR
        assert span.status.description is None
        assert not span.events
        assert span.attributes["langfuse.observation.metadata.tool_result_status"] == "operation_failed"
    for span in tools:
        if span not in failed:
            assert span.status.status_code is StatusCode.UNSET
            assert span.attributes["a13n.tool.result.status"] == "returned"
            assert "a13n.tool.failure.code" not in span.attributes
    if nested:
        runner = next(span for span in tools if span.attributes["gen_ai.tool.name"] == "run_code")
        assert all(span.parent.span_id == runner.context.span_id for span in tools if span is not runner)
    root = next(span for span in spans if span.name == "harness.run")
    assert root.attributes["a13n.run.outcome"] == "completed"
    assert root.status.status_code is StatusCode.UNSET
    assert "a13n.tool.result.status" not in root.attributes
    if content is HarnessTraceContent.NONE:
        encoded = json.dumps([dict(span.attributes) for span in spans])
        assert "existing content" not in encoded
        assert "missing.txt" not in encoded


async def test_business_false_is_not_a_failure_and_parallel_reports_are_isolated() -> None:
    provider, exporter = _provider()
    tools = FunctionToolset()
    started = asyncio.Event()

    @tools.tool_plain
    async def business() -> dict[str, Any]:
        started.set()
        await asyncio.sleep(0)
        return {"ok": False, "error": {"code": "environment_not_found"}}

    @tools.tool_plain
    async def environment_failure() -> dict[str, Any]:
        await started.wait()
        result = shell_error_result(EnvironmentError("private exception", code="environment_unknown_outcome"))
        await asyncio.sleep(0)
        return result

    executable = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider)).build(
        AgentSpec(), output_type=str, model=TestModel(), capabilities=[Capability(toolsets=[tools])]
    )
    assert (await executable.run("inspect")).status == "completed"
    spans = {span.attributes.get("gen_ai.tool.name"): span for span in exporter.get_finished_spans()}
    assert spans["business"].attributes["a13n.tool.result.status"] == "returned"
    assert spans["business"].status.status_code is StatusCode.UNSET
    failure = spans["environment_failure"]
    assert failure.attributes["a13n.tool.failure.code"] == "environment_unknown_outcome"
    assert failure.status.status_code is StatusCode.ERROR
    assert "private exception" not in json.dumps(dict(failure.attributes))


@pytest.mark.parametrize("mode", ["disabled", "unsampled"])
async def test_inactive_tool_observation_does_not_enrich_host_span(mode: str) -> None:
    provider, exporter = _provider()
    configuration = None
    if mode == "metrics":
        configuration = HarnessInstrumentation(meter_provider=MeterProvider())
    elif mode == "unsampled":
        configuration = HarnessInstrumentation(tracer_provider=TracerProvider(sampler=ALWAYS_OFF))
    tools = FunctionToolset()

    @tools.tool_plain
    def failed() -> dict[str, Any]:
        record_tool_outcome_unknown()
        set_tool_span_attributes({"a13n.search.provider.type": "test"})
        return file_error_result(EnvironmentError("private exception", code="environment_not_found"))

    executable = HarnessBuilder(instrumentation=configuration).build(
        AgentSpec(), output_type=str, model=TestModel(), capabilities=[Capability(toolsets=[tools])]
    )
    with provider.get_tracer("host").start_as_current_span("host"):
        record_tool_operation_failure("environment_not_found")
        assert (await executable.run("inspect")).status == "completed"
        record_tool_operation_failure("environment_not_found")
    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    assert spans[0].status.status_code is StatusCode.UNSET
    assert not any("tool" in key for key in spans[0].attributes)


async def test_disabled_inline_run_masks_parent_tool_reporting() -> None:
    provider, exporter = _provider()
    child_tools = FunctionToolset()

    @child_tools.tool_plain
    def child_failure() -> dict[str, Any]:
        record_tool_outcome_unknown()
        set_tool_span_attributes({"a13n.search.provider.type": "test"})
        return file_error_result(EnvironmentError("private exception", code="environment_not_found"))

    child = HarnessBuilder(instrumentation=None).build(
        AgentSpec(), output_type=str, model=TestModel(), capabilities=[Capability(toolsets=[child_tools])]
    )
    parent_tools = FunctionToolset()

    @parent_tools.tool_plain
    async def parent() -> str:
        result = await child.run("inspect")
        assert result.status == "completed"
        return "child recovered"

    executable = HarnessBuilder(instrumentation=HarnessInstrumentation(tracer_provider=provider)).build(
        AgentSpec(), output_type=str, model=TestModel(), capabilities=[Capability(toolsets=[parent_tools])]
    )
    assert (await executable.run("inspect")).status == "completed"
    span = next(span for span in exporter.get_finished_spans() if span.attributes.get("gen_ai.tool.name") == "parent")
    assert span.attributes["a13n.tool.result.status"] == "returned"
    assert span.status.status_code is StatusCode.UNSET
    assert "a13n.search.provider.type" not in span.attributes


async def test_first_party_error_projectors_report_without_changing_results() -> None:
    from a13n_harness.toolsets._media import media_understanding_error
    from a13n_harness.toolsets.documents import _document_error
    from a13n_harness.toolsets.web import _web_error
    from a13n_harness.toolsets.working_state import _validate_note, _validate_note_key

    projectors = {
        "web": lambda: _web_error("web_timeout"),
        "documents": lambda: _document_error("document_conversion_failed"),
        "file_media": lambda: media_understanding_error("media_understanding_failed"),
        "note_key": lambda: _validate_note_key(""),
        "note_value": lambda: _validate_note("key", "\x00"),
    }
    expected = {name: fn() for name, fn in projectors.items()}
    provider, exporter = _provider()
    tools = FunctionToolset()
    returned: dict[str, Any] = {}

    for name, fn in projectors.items():

        def _make(tool_name: str, projector: Any):
            def _action() -> Any:
                result = projector()
                returned[tool_name] = result
                return result

            _action.__name__ = tool_name
            return _action

        tools.add_function(_make(name, fn), name=name)

    executable = HarnessBuilder(
        instrumentation=HarnessInstrumentation(tracer_provider=provider, trace_content=HarnessTraceContent.NONE)
    ).build(AgentSpec(), output_type=str, model=TestModel(), capabilities=[Capability(toolsets=[tools])])
    assert (await executable.run("inspect")).status == "completed"
    assert returned == expected
    spans = {
        span.attributes.get("gen_ai.tool.name"): span
        for span in exporter.get_finished_spans()
        if span.attributes.get("gen_ai.tool.name") in projectors
    }
    for name, exp in expected.items():
        assert exp is not None
        span = spans[name]
        assert span.attributes["a13n.tool.failure.code"] == exp["error"]["code"]
        assert span.attributes["a13n.tool.result.status"] == "operation_failed"
        assert span.status.status_code is StatusCode.ERROR
