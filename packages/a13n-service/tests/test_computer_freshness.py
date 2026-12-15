"""Request-pinned Computer freshness through real Harness and owned CodeAct execution."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness import HarnessBuilder, RunBindings
from a13n_harness.capabilities import CodeActCapability
from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
from a13n_harness.environment import EnvironmentMount
from a13n_harness.environment.computer import (
    ComputerActionResult,
    ComputerCall,
    ComputerObservation,
    ComputerScreenshot,
)
from a13n_harness.environment.dynamic import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.environment.models import (
    ACCESSIBILITY_MUTATION_ACTIONS,
    ACCESSIBILITY_READ_ACTIONS,
    EnvironmentAction,
    EnvironmentAvailability,
    EnvironmentError,
    EnvironmentOperationReceipt,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.operations import EnvironmentOperations
from a13n_harness.tool_execution import ToolExecutionConfig, ToolExecutionRuntime
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from a13n_service.providers.realtime import PROTOCOLS
from a13n_service.runs.environments.desktop.freshness import Freshness, Invocation, Observation, current
from PIL import Image
from pydantic_ai import BinaryContent, ToolReturn
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelRequest, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.xai import XaiProvider
from pydantic_ai.realtime.codec import ResponseDone, ToolCall, ToolResult
from pydantic_ai.realtime.google import GoogleRealtimeModel
from pydantic_ai.realtime.xai import XaiRealtimeModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import FunctionToolset

from . import environments_support as support
from .test_realtime import ScriptedRealtimeProvider

pytestmark = pytest.mark.anyio


def observation(episode=1, reference="frame"):
    return Observation(
        "control",
        1,
        episode,
        ComputerObservation(
            execution_id="environment",
            observed_generation="execution-generation",
            observation_id=reference,
            target_id="screen",
            width=100,
            height=100,
            mime_type="image/png",
            captured_at=datetime.now(UTC),
        ),
    )


def png():
    image = BytesIO()
    Image.new("RGB", (100, 100)).save(image, format="PNG")
    return image.getvalue()


def captured(source):
    native = BinaryContent(png(), media_type="image/png", identifier="fresh-frame")
    source.observed(observation(), native.identifier)
    return ToolReturn(return_value="new screenshot", content=[native])


def check_input(source, *, episode=1, reference=None):
    source.require(
        "control",
        1,
        episode,
        ComputerCall(
            EnvironmentAction.COMPUTER_CLICK if reference else EnvironmentAction.COMPUTER_TYPE_TEXT,
            observation=reference,
        ),
    )


def test_freshness_is_immutable_target_episode_and_instance_specific():
    capability = Freshness()
    old = Invocation("agent", (), capability)
    payload = captured(old)
    observed = capability.observations["agent"]["fresh-frame"]
    messages = [ModelRequest(parts=[UserPromptPart(content=payload.content)])]
    with pytest.raises(EnvironmentError):
        check_input(old)
    new = capability.invocation("agent", messages)
    check_input(new, reference=observed.reference)
    with pytest.raises(EnvironmentError):
        check_input(new, episode=2)
    with pytest.raises(EnvironmentError):
        check_input(new, reference=observation(reference="old-frame").reference)
    sibling = capability.invocation("sibling", messages)
    with pytest.raises(EnvironmentError):
        check_input(sibling)
    with pytest.raises(EnvironmentError):
        check_input(Invocation("agent", (), Freshness()))


async def test_realtime_freezes_visual_delivery_at_validation_including_across_revalidation_and_codeact():
    capability = Freshness(realtime=True)
    context = SimpleNamespace(deps=SimpleNamespace(instance=SimpleNamespace(agent_instance_id="agent")), messages=[])

    def tool(name, id):
        call = ToolCallPart(name, {}, id)
        definition = ToolDefinition(name=name)

        async def validate():
            return await capability.wrap_tool_validate(
                context,
                call=call,
                tool_def=definition,
                args={},
                handler=AsyncMock(return_value={}),
            )

        async def execute(handler):
            return await capability.wrap_tool_execute(
                context,
                call=call,
                tool_def=definition,
                args={},
                handler=handler,
            )

        return validate, execute

    observe_validate, observe_execute = tool("computer_observe", "observe")
    _, nested_observe_execute = tool("computer_observe", "nested-observe")
    script_validate, script_execute = tool("code_act", "script")
    click_validate, click_execute = tool("computer_click", "parallel")
    new_validate, new_execute = tool("computer_click", "later")
    started, finish = asyncio.Event(), asyncio.Event()

    async def capture(_):
        payload = captured(current.get())
        started.set()
        await finish.wait()
        return payload

    def reject(_):
        with pytest.raises(EnvironmentError, match="Observe the desktop after handback"):
            check_input(current.get())

    async def script(_):
        finish.set()
        await nested_observe_execute(capture)
        reject(None)

    # A nested observation can mint geometry, but returning to the script does not reach the model.
    await script_validate()
    await script_execute(script)
    assert not context.messages
    started.clear()
    finish.clear()
    await observe_validate()
    async with asyncio.TaskGroup() as group:
        completed = group.create_task(observe_execute(capture))
        await started.wait()
        await click_validate()
        finish.set()
    payload = completed.result()
    assert isinstance(payload, ToolReturn)
    context.messages.append(
        ModelRequest(parts=[ToolReturnPart("computer_observe", [payload.return_value, *payload.content])])
    )
    # Revalidation after an approval cannot upgrade the original decision.
    await click_validate()
    await click_execute(AsyncMock(side_effect=reject))

    async def new_click(_):
        source = current.get()
        old = observation(episode=0, reference="old")
        source.observed(old, "old")
        with pytest.raises(EnvironmentError):
            check_input(source, reference=old.reference)
        anchor = observation(reference="lazy-live")
        source.observed(anchor, "lazy-live")
        check_input(source, reference=anchor.reference)
        with pytest.raises(EnvironmentError):
            check_input(source, episode=2)

    await new_validate()
    await new_execute(new_click)
    stream_validate, stream_execute = tool("computer_click", "streaming")
    capability.frame_delivered(("control", 1, 2))
    await stream_validate()
    await stream_execute(AsyncMock(side_effect=lambda _: check_input(current.get(), episode=2)))


@pytest.mark.parametrize("mode", ["delivered", "pending", "failed", "no_images"])
async def test_realtime_observation_requires_successful_visual_send(monkeypatch, mode):
    permissions = EnvironmentPermissionSet(operations={"environment.computer.observe", "environment.computer.click"})
    monkeypatch.setattr(
        support,
        "DESCRIPTOR",
        support.DESCRIPTOR.model_copy(update={"operation_families": {"computer"}, "permissions": permissions}),
    )

    class ReadyDesktop(support.FakeConnector):
        async def ensure_ready(self):
            return self

    connector = ReadyDesktop("desktop", None)
    execution = support.FakeExecution(connector)
    monkeypatch.setattr(connector, "open", AsyncMock(return_value=execution))
    shot = ComputerScreenshot(
        observation().reference.model_copy(
            update={"execution_id": execution.execution_id, "observed_generation": execution.descriptor.generation}
        ),
        png(),
    )
    provider_input = AsyncMock(
        return_value=ComputerActionResult(
            receipt=EnvironmentOperationReceipt(
                execution_id=execution.execution_id,
                observed_generation=execution.descriptor.generation,
                operation_id="op-click",
                stage="completed",
                outcome="succeeded",
            ),
            effect="executed",
            input_cleanup_complete=True,
        )
    )
    computer = SimpleNamespace(observe=AsyncMock(return_value=shot), execute=provider_input)
    monkeypatch.setattr(
        support.FakeExecution, "operations", property(lambda _: EnvironmentOperations(computer=computer))
    )
    monkeypatch.setattr(
        support.FakeExecution,
        "availability",
        property(lambda _: EnvironmentAvailability(status="available", ready_families={"computer"})),
    )
    checked = asyncio.Event()
    input_checks = []

    @asynccontextmanager
    async def guard(call):
        source = current.get()
        assert source is not None
        if call.action == EnvironmentAction.COMPUTER_CLICK:
            try:
                source.require("control", 1, 1, call)
            except EnvironmentError as exc:
                input_checks.append(exc.details["reason"])
                raise
            else:
                input_checks.append("allowed")
            finally:
                checked.set()
        yield
        if isinstance(call.result, ComputerScreenshot):
            source.observed(Observation("control", 1, 1, call.result.observation), call.result.image_identifier)

    if mode == "no_images":
        model_name, api = "grok-voice-latest", "xai.realtime"
        model = XaiRealtimeModel(model_name, provider=XaiProvider(api_key="test-key"))
    else:
        model_name, api = "gemini-3.1-flash-live-preview", "google.realtime"
        model = GoogleRealtimeModel(model_name, provider=GoogleProvider(api_key="test-key"))
    capability = Freshness(
        realtime=True, supports_images=bool(PROTOCOLS[api].model_profile(model_name).get("supports_image_input"))
    )
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(type(model), "connect", provider.connect)
    connection = provider.connection
    send = connection.send
    attempts = asyncio.Queue()
    failed = asyncio.Event()
    release = asyncio.Event()

    async def send_result(content):
        if isinstance(content, ToolResult) and content.tool_call_id == "observe" and mode in {"pending", "failed"}:
            if content.failed:
                # The visual send already failed. Keep the fallback response open while a later call validates.
                failed.set()
                await checked.wait()
            else:
                attempts.put_nowait(content)
                await release.wait()
                if mode == "failed":
                    raise OSError("visual tool result send failed")
        return await send(content)

    monkeypatch.setattr(connection, "send", send_result)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        capabilities=(capability, DynamicEnvironmentCapability(DynamicEnvironmentConfiguration())),
    )
    mount = EnvironmentMount(connector, permissions, computer_guard=guard)
    stream = executable.live(model=model, environments={"desktop": mount}, retain_images_max=0)

    async def call(name, id, args):
        await connection.incoming.put(ToolCall(id, tool_name=name, args=json.dumps(args), response_usage_follows=True))
        await connection.incoming.put(ResponseDone())

    async with asyncio.timeout(5), stream:
        assert {"computer_observe", "computer_click"} <= provider.tools
        await call("computer_observe", "observe", {})
        if mode in {"pending", "failed"}:
            observed = await attempts.get()
        else:
            observed = await connection.outgoing.get()
        assert isinstance(observed, ToolResult) and observed.tool_call_id == "observe"
        assert observed.content and any(isinstance(item, BinaryContent) for item in observed.content)
        observation_id = json.loads(observed.output)[0]["observation_id"]
        assert observation_id.startswith("obs-")
        if mode == "failed":
            release.set()
            await failed.wait()
        await call("computer_click", "click", {"observation_id": observation_id, "point": {"x": 5, "y": 5}})
        await checked.wait()
        if mode == "pending":
            release.set()
            await connection.outgoing.get()  # Observe finishes after click admission has frozen.
        if mode != "failed":
            clicked = await connection.outgoing.get()
            assert isinstance(clicked, ToolResult) and clicked.tool_call_id == "click"
            if mode == "delivered":
                assert json.loads(clicked.output)["ok"] is True
            else:
                assert "desktop_observation_required" in clicked.output
        await stream.close()

    assert input_checks == ["allowed" if mode == "delivered" else "desktop_observation_required"]
    assert provider_input.await_count == (1 if mode == "delivered" else 0)


@pytest.mark.parametrize("mode", ["same_response", "delivered", "runner_failed", "invalid_image"])
async def test_observation_requires_a_subsequent_real_model_request(mode):
    outcomes = []
    requests = 0

    async def observe() -> ToolReturn:
        source = current.get()
        assert source is not None
        payload = captured(source)
        if mode == "invalid_image":
            payload.content = [BinaryContent(b"invalid", media_type="image/png", identifier="fresh-frame")]
        return payload

    async def click() -> str:
        source = current.get()
        assert source is not None
        try:
            check_input(source)
        except EnvironmentError:
            outcomes.append("blocked")
            return "blocked"
        outcomes.append("allowed")
        return "allowed"

    async def model(messages, info):
        nonlocal requests
        requests += 1
        if requests == 1:
            code = "await observe()"
            if mode == "same_response":
                code += "\nawait click()"
            elif mode == "runner_failed":
                code += "\nraise ValueError('failed after capture')"
        elif requests == 2 and mode != "same_response":
            code = "await click()"
        else:
            yield "done"
            return
        yield {0: DeltaToolCall(name="run_code", tool_call_id=f"call-{requests}", json_args=json.dumps({"code": code}))}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            Freshness(),
            CodeActCapability(),
            Capability(
                toolsets=[
                    CodeActPolicyToolset(
                        wrapped=FunctionToolset([observe, click], id="desktop-test"),
                        policy=CodeActToolPolicy(default=True),
                    )
                ]
            ),
        ),
    )
    result = await executable.run("test")
    assert result.status == "completed", result
    assert outcomes == (["allowed"] if mode == "delivered" else ["blocked"])


async def test_old_owned_runner_does_not_borrow_new_model_permission():
    entered, release = asyncio.Event(), asyncio.Event()
    requests, outcomes, receipts = 0, [], []

    async def observe() -> ToolReturn:
        source = current.get()
        assert source is not None
        return captured(source)

    async def delayed_click() -> str:
        source = current.get()
        assert source is not None
        entered.set()
        await release.wait()
        # Nested dispatch after the new request must still use this old immutable source.
        assert current.get() is source
        try:
            check_input(source)
        except EnvironmentError:
            outcomes.append("blocked")
            return "blocked"
        outcomes.append("allowed")
        return "allowed"

    async def click() -> str:
        source = current.get()
        assert source is not None
        check_input(source)
        release.set()
        return "allowed"

    async def model(messages, info):
        nonlocal requests
        requests += 1
        for message in messages:
            if isinstance(message, ModelRequest):
                for part in message.parts:
                    if (
                        isinstance(part, ToolReturnPart)
                        and isinstance(part.content, dict)
                        and "execution_id" in part.content
                    ):
                        receipts.append(part.content["execution_id"])
        if requests == 1:
            yield {0: DeltaToolCall(name="delayed_click", tool_call_id="old-click", json_args="{}")}
            return
        elif requests == 2:
            await asyncio.wait_for(entered.wait(), 2)
            yield {0: DeltaToolCall(name="observe", tool_call_id="fresh-observe", json_args="{}")}
            return
        elif requests == 3:
            yield {0: DeltaToolCall(name="click", tool_call_id="fresh-click", json_args="{}")}
            return
        else:
            yield "done"
            return

    runtime = ToolExecutionRuntime()
    # A non-sequential owned tool allows the next request to observe concurrently.
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            Freshness(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0.05)),
            Capability(
                toolsets=[
                    CodeActPolicyToolset(
                        wrapped=FunctionToolset(
                            [observe, delayed_click, click],
                            id="desktop-test",
                            metadata={"a13n.tool-execution": "owned"},
                        ),
                        policy=CodeActToolPolicy(default=True),
                    )
                ]
            ),
        ),
    )
    try:
        result = await asyncio.wait_for(
            executable.run("test", bindings=RunBindings.embedded(tool_execution=runtime)), 10
        )
        assert result.status == "completed", result
        assert receipts
        release.set()
        outcome = await runtime.wait(result.thread_id, receipts[0])
        assert outcomes == ["blocked"]
        assert outcome.record.status == "succeeded"
    finally:
        release.set()
        await runtime.close()


@pytest.mark.parametrize("surface", ["user", "tool", "nested_json", "segment", "summary"])
def test_only_native_whole_images_in_the_actual_request_authorize_input(surface):
    capability = Freshness()
    payload = captured(Invocation("agent", (), capability))
    image = payload.content[0]
    if surface == "user":
        part = UserPromptPart(content=[image])
    elif surface == "tool":
        part = ToolReturnPart(tool_name="observe", tool_call_id="observe", content=[image])
    elif surface == "nested_json":
        part = ToolReturnPart(tool_name="observe", tool_call_id="observe", content={"image": image})
    elif surface == "segment":
        part = UserPromptPart(
            content=[BinaryContent(image.data, media_type="image/png", identifier="fresh-frame-segment-1")]
        )
    else:
        part = UserPromptPart(content="Summary: observed fresh-frame and the desktop is ready.")
    invocation = capability.invocation("agent", [ModelRequest(parts=[part])])
    if surface in {"user", "tool"}:
        check_input(invocation)
    else:
        with pytest.raises(EnvironmentError):
            check_input(invocation)
    # A later compacted request cannot borrow permission from an earlier request.
    with pytest.raises(EnvironmentError):
        check_input(capability.invocation("agent", []))


def test_retained_payload_preserves_capture_identity():
    from a13n_harness.tool_execution_payload import ToolExecutionPayload as Payload

    capability = Freshness()
    payload = captured(Invocation("agent", (), capability))
    restored = Payload.model_validate_json(Payload(wrapped=True, result=payload, artifacts=[]).model_dump_json())
    check_input(capability.invocation("agent", [ModelRequest(parts=[UserPromptPart(content=restored.result.content)])]))


async def test_owned_capture_completion_requires_result_retrieval_and_a_new_request():
    captured_event, finish = asyncio.Event(), asyncio.Event()
    runtime = ToolExecutionRuntime()
    requests, receipts, outcomes = 0, [], []

    async def observe() -> ToolReturn:
        source = current.get()
        assert source is not None
        payload = captured(source)
        captured_event.set()
        await finish.wait()
        return payload

    async def click() -> str:
        source = current.get()
        assert source is not None
        try:
            check_input(source)
            outcomes.append("allowed")
        except EnvironmentError:
            outcomes.append("blocked")
        finish.set()
        return outcomes[-1]

    async def model(messages, info):
        nonlocal requests
        requests += 1
        for message in messages:
            if isinstance(message, ModelRequest):
                for part in message.parts:
                    if (
                        isinstance(part, ToolReturnPart)
                        and isinstance(part.content, dict)
                        and "execution_id" in part.content
                    ):
                        receipts.append(part.content["execution_id"])
        if requests == 1:
            name, args = "observe", {}
        elif requests == 2:
            await asyncio.wait_for(captured_event.wait(), 2)
            name, args = "click", {}
        elif requests == 3:
            assert outcomes == ["blocked"]
            name, args = "tool_execution_wait", {"execution_id": receipts[0], "timeout_seconds": 2}
        elif requests == 4:
            name, args = "click", {}
        else:
            yield "done"
            return
        yield {0: DeltaToolCall(name=name, tool_call_id=f"call-{requests}", json_args=json.dumps(args))}

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            Freshness(),
            ToolExecutionCapability(ToolExecutionConfig(mode="auto", foreground_wait_seconds=0.05)),
            Capability(toolsets=[FunctionToolset([observe, click], metadata={"a13n.tool-execution": "owned"})]),
        ),
    )
    try:
        result = await asyncio.wait_for(
            executable.run("test", bindings=RunBindings.embedded(tool_execution=runtime)), 10
        )
        assert result.status == "completed", result
        assert outcomes == ["blocked", "allowed"]
    finally:
        finish.set()
        await runtime.close()


def test_accessibility_reads_are_allowed_without_crediting_screenshot_freshness():
    capability = Freshness()
    source = Invocation("agent", (), capability)
    for action in sorted(ACCESSIBILITY_READ_ACTIONS):
        source.require("control", 1, 1, ComputerCall(action))
        assert capability.observations == {}, action
    with pytest.raises(EnvironmentError):
        check_input(source)


def test_semantic_mutations_require_post_handback_model_observation():
    capability = Freshness()
    old = Invocation("agent", (), capability)
    image = captured(old)
    fresh = capability.invocation("agent", [ModelRequest(parts=[UserPromptPart(content=image.content)])])
    # The invocations are immutable snapshots. Every mutation must honor the same
    # authority, independent of how many actions share these two invocations.
    for action in sorted(ACCESSIBILITY_MUTATION_ACTIONS):
        call = ComputerCall(action)
        with pytest.raises(EnvironmentError, match="Observe the desktop after handback"):
            old.require("control", 1, 1, call)
        fresh.require("control", 1, 1, call)
        with pytest.raises(EnvironmentError, match="Observe the desktop after handback"):
            fresh.require("control", 1, 2, call)
