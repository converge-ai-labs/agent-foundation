from __future__ import annotations

import asyncio
import json
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import cast

import pytest
from a13n_harness import (
    AgentDefinition,
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessModelCharacteristics,
    LiveDesktopConfig,
    OverlayCapability,
)
from a13n_harness.capabilities.codeact import CodeActCapability
from a13n_harness.capabilities.overlay import (
    OVERLAY_CAPABILITY_ID,
    DesktopOverlayEvent,
    OverlayItem,
    OverlayTarget,
    _OverlayRunCapability,
)
from a13n_harness.environment import EnvironmentMount, dynamic
from a13n_harness.environment.computer import (
    ComputerPoint,
    ComputerRegion,
    ComputerScreenFrame,
    ComputerScreenStream,
)
from a13n_harness.environment.models import EnvironmentAction, EnvironmentError, EnvironmentPermissionSet
from a13n_harness.environment.operations import EnvironmentOperations
from a13n_harness.image_input import ImageInputPolicy
from a13n_harness.live_desktop import LiveControlGate
from a13n_harness.providers.model.realtime import (
    google_live_profile,
    live_desktop_media_policy,
    prepare_live_desktop_settings,
)
from a13n_harness.tools import permission_gate
from a13n_harness.tools.permissions import ToolPermissionsCapability
from pydantic import TypeAdapter
from pydantic_ai import BinaryContent, BinaryImage, ToolReturn
from pydantic_ai.capabilities import HandleDeferredToolCalls
from pydantic_ai.messages import CapabilityEvent, RealtimeSessionReconnectEvent
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.providers.azure import AzureProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.xai import XaiProvider
from pydantic_ai.realtime import RealtimeError
from pydantic_ai.realtime.azure import AzureRealtimeModel
from pydantic_ai.realtime.codec import CancelResponse, ResponseDone, ToolCall, ToolResult
from pydantic_ai.realtime.google import GoogleRealtimeModel, GoogleRealtimeModelSettings
from pydantic_ai.realtime.openai import OpenAIRealtimeModel
from pydantic_ai.realtime.openai_live import OpenAILiveModel
from pydantic_ai.realtime.xai import XaiRealtimeModel
from pydantic_ai.tools import DeferredToolResults, ToolDefinition

from .test_computer_environment import COMPUTER_ACTIONS, Computer
from .test_environment_core import _Binding
from .test_live import _call, _collect, _Model

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.filterwarnings("error:Capability .* implements .*which realtime sessions never call:UserWarning"),
]


class _ScreenComputer(Computer):
    def __init__(self, name: str) -> None:
        super().__init__()
        self.binding = _Binding(
            name,
            families=frozenset({"computer"}),
            permissions=COMPUTER_ACTIONS,
            operations=EnvironmentOperations(computer=self),
        )
        self.basis = deque(maxlen=16)
        self.observations = 0
        self.dimensions = (640, 480)
        self.frames = asyncio.Queue()
        self.first = asyncio.Event()
        self.close_count = 0
        self.open_targets = []
        self.hold_step = None
        self.input_started = asyncio.Event()
        self.release_input = asyncio.Event()

    def mount(self, actions=COMPUTER_ACTIONS, *, guard=None):
        return EnvironmentMount(self.binding, EnvironmentPermissionSet(operations=actions), computer_guard=guard)

    async def observe(self, *, target_id=None, max_dimension=1280):
        shot = await super().observe(target_id=target_id, max_dimension=max_dimension)
        self.observations += 1
        observation = shot.observation.model_copy(
            update={
                "observation_id": f"obs-{self.observations}",
                "target_id": target_id or "display-one",
                "width": self.dimensions[0],
                "height": self.dimensions[1],
            }
        )
        self.basis.append(observation.observation_id)
        return replace(shot, observation=observation)

    async def execute(self, request):
        if hasattr(request, "observation"):
            assert request.observation.observation_id in self.basis
        result = await super().execute(request)
        if self.hold_step == len(self.inputs):
            self.input_started.set()
            await self.release_input.wait()
        return result

    @asynccontextmanager
    async def open_screen_stream(self, *, target_id, max_dimension, min_interval_ms, diff_skip):
        assert (max_dimension, min_interval_ms, diff_skip) == (1280, 1000, True)
        self.open_targets.append(target_id or "display-one")

        async def frames():
            sequence = 0
            while True:
                jpeg, dimensions = await self.frames.get()
                sequence += 1
                self.dimensions = dimensions
                yield ComputerScreenFrame(sequence, 0, *dimensions, jpeg)

        self.first.set()
        try:
            yield ComputerScreenStream(
                self.open_targets[-1],
                frames(),
                self.binding.bound.execution_id,
                self.binding.bound.descriptor.generation,
            )
        finally:
            self.close_count += 1


def _executable(*extra, overlay=False):
    capabilities = [dynamic.DynamicEnvironmentCapability(dynamic.DynamicEnvironmentConfiguration()), *extra]
    if overlay:
        capabilities.append(OverlayCapability())
    return HarnessBuilder().build(AgentDefinition(agent=AgentSpec(), output_type=str, capabilities=tuple(capabilities)))


def _tools(stream):
    capability = stream.context._run_capability(dynamic.DYNAMIC_ENVIRONMENT_CAPABILITY_ID)
    assert isinstance(capability, dynamic._DynamicEnvironmentRunCapability)
    return capability._computer_toolset


async def _image(model):
    async with asyncio.timeout(3):
        while True:
            value = await model.connection.sent.get()
            if isinstance(value, BinaryImage):
                return value


async def _finish(stream):
    await stream.close()
    return [item async for item in stream]


async def test_1200_silent_frames_preserve_all_observation_slots_and_compact_state():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig(mount="desktop")
    )
    async with stream:
        await asyncio.wait_for(computer.first.wait(), 3)
        tools = _tools(stream)
        for _ in range(16):
            result = await tools.computer_observe(alias="desktop")
            assert isinstance(result, ToolReturn)
        original_slots = tuple(computer.basis)
        for index in range(1200):
            computer.frames.put_nowait((f"desktop-frame-{index}".encode(), (640, 480)))
        for index in range(1200):
            frame = await _image(model)
            assert frame.media_type == "image/jpeg"
            assert frame.data == f"desktop-frame-{index}".encode()
        assert computer.observations == 16
        assert tuple(computer.basis) == original_slots
        assert not (await stream.export_state()).message_history
        await _finish(stream)
    assert not (await stream.export_state()).message_history
    assert computer.close_count == 1


async def test_frame_delivery_scope_distinguishes_skipped_sent_and_failed_frames(monkeypatch):
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    original_send = model.connection.send
    entered = asyncio.Queue()
    completed = asyncio.Queue()
    sending = asyncio.Queue()
    suppressed = asyncio.Event()
    release = asyncio.Event()
    attempts = iter([(False, False), (True, True), (True, False), (True, False)])

    @asynccontextmanager
    async def frame_delivery():
        admitted, suppress_failure = next(attempts)
        entered.put_nowait(admitted)
        try:
            yield admitted
        except EnvironmentError:
            if not suppress_failure:
                raise
            suppressed.set()
        else:
            if admitted:
                completed.put_nowait(True)

    async def send(content):
        if isinstance(content, BinaryImage):
            sending.put_nowait(content.data)
            if content.data in (b"suppressed", b"failed"):
                raise EnvironmentError("Send failed", code="send_failed")
            await release.wait()
        return await original_send(content)

    monkeypatch.setattr(model.connection, "send", send)
    stream = _executable().live(
        model=model,
        environments={"desktop": computer.mount()},
        desktop=LiveDesktopConfig(mount="desktop", frame_delivery=frame_delivery),
    )
    async with stream, asyncio.timeout(3):
        desktop = stream.desktop
        assert desktop is not None
        computer.frames.put_nowait((b"skipped", (640, 480)))
        assert await entered.get() is False
        assert sending.empty() and completed.empty()
        assert desktop._binding.dimensions is None
        computer.frames.put_nowait((b"suppressed", (640, 480)))
        assert await entered.get() is True
        assert await sending.get() == b"suppressed"
        await suppressed.wait()
        assert desktop.error is None
        assert desktop._binding.dimensions is None
        assert completed.empty()
        computer.frames.put_nowait((b"sent", (640, 480)))
        assert await entered.get() is True
        assert await sending.get() == b"sent"
        assert completed.empty()
        release.set()
        assert await completed.get() is True
        assert (await _image(model)).data == b"sent"
        assert desktop._binding.dimensions == (640, 480)
        pump = desktop._pump
        assert pump is not None
        computer.frames.put_nowait((b"failed", (640, 480)))
        assert await entered.get() is True
        assert await sending.get() == b"failed"
        await pump
        assert desktop.error is not None and desktop.error.code == "send_failed"
        assert desktop._binding.dimensions is None
        assert completed.empty()
        await _finish(stream)


async def test_live_observation_anchor_rotates_only_on_demand(monkeypatch):
    now = 1.0
    monkeypatch.setattr("a13n_harness.live_desktop.monotonic", lambda: now)
    computer = _ScreenComputer("desktop")
    preview = _ScreenComputer("preview")
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model,
        environments={"desktop": computer.mount(), "preview": preview.mount()},
        desktop=LiveDesktopConfig("control", "desktop"),
    )
    async with stream:
        computer.frames.put_nowait((b"old target", (640, 480)))
        await _image(model)
        tools = _tools(stream)
        assert computer.observations == 0
        explicit = await tools.computer_observe(alias="desktop")
        point = ComputerPoint(x=500, y=250)
        assert (await tools.computer_click("live", point))["ok"]
        initial = computer.inputs[-1].observation
        assert computer.inputs[-1].point == ComputerPoint(x=320, y=120)
        region = ComputerRegion(left=250, top=500, right=1000, bottom=1000)
        zoomed = await tools.computer_zoom("live", region)
        assert isinstance(zoomed, ToolReturn)
        assert computer.zooms[-1][:2] == (initial, ComputerRegion(left=160, top=240, right=640, bottom=480))
        now += 89
        assert (await tools.computer_click("live", point))["ok"]
        assert computer.inputs[-1].observation == initial
        now += 1
        assert (await tools.computer_click("live", point))["ok"]
        assert computer.inputs[-1].observation.observation_id != initial.observation_id
        assert computer.observations == 3
        computer.frames.put_nowait((b"new geometry", (800, 400)))
        await _image(model)
        assert computer.observations == 3
        assert (await tools.computer_click("live", point))["ok"]
        assert computer.inputs[-1].point == ComputerPoint(x=400, y=100)
        assert computer.observations == 4
        assert (await tools.computer_click(explicit.return_value["observation_id"], point))["ok"]
        assert computer.inputs[-1].point == ComputerPoint(x=320, y=120)
        assert stream.desktop is not None
        await stream.desktop.pause()
        assert not (await tools.computer_click("live", point))["ok"]
        assert computer.observations == 4
        await stream.desktop.resume()
        computer.frames.put_nowait((b"resumed", (800, 400)))
        await _image(model)
        assert (await tools.computer_click("live", point))["ok"]
        assert computer.observations == 5
        await stream.desktop.switch(LiveDesktopConfig("control", "preview", "display-two"))
        preview.frames.put_nowait((b"other target", (300, 600)))
        await _image(model)
        assert preview.observations == 0
        assert not (await tools.computer_click(explicit.return_value["observation_id"], point))["ok"]
        assert (await tools.computer_click("live", point))["ok"]
        assert preview.inputs[-1].observation.target_id == "display-two"
        assert preview.inputs[-1].point == ComputerPoint(x=150, y=150)
        await _finish(stream)


async def test_live_rejects_geometry_disproved_before_the_next_delivered_frame():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream:
        computer.frames.put_nowait((b"landscape", (640, 480)))
        await _image(model)
        tools = _tools(stream)
        point = ComputerPoint(x=500, y=250)
        computer.dimensions = (480, 640)
        stale = await tools.computer_click("live", point)
        assert stale["error"]["code"] == "environment_stale_mount"
        assert stale["error"]["details"]["dispatch_stage"] == "pre_dispatch"
        assert not computer.inputs

        # Capture can already have buffered an old frame. It must not restore the stale basis.
        computer.frames.put_nowait((b"buffered landscape", (640, 480)))
        assert (await tools.computer_click("live", point))["error"]["code"] == "live_desktop_unavailable"
        computer.frames.put_nowait((b"portrait", (480, 640)))
        assert (await _image(model)).data == b"portrait"
        assert (await tools.computer_click("live", point))["ok"]
        assert computer.inputs[0].point == ComputerPoint(x=240, y=160)
        await _finish(stream)


@pytest.mark.parametrize("reason", ["barge_in", "yield", "target_changed", "reconnected"])
async def test_live_input_keeps_dispatched_receipt_and_revokes_queue(reason):
    computer = _ScreenComputer("desktop")
    computer.hold_step = 1
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream:
        assert stream.desktop is not None
        computer.frames.put_nowait((b"frame", (640, 480)))
        await _image(model)
        tools = _tools(stream)
        point = ComputerPoint(x=500, y=250)
        posted = asyncio.create_task(tools.computer_move("live", point))
        try:
            await asyncio.wait_for(computer.input_started.wait(), 3)
            queued = [asyncio.create_task(tools.computer_click("live", point)) for _ in range(2)]
            async with asyncio.timeout(3):
                while len(stream.desktop._binding.gate._waiters) != 2:
                    await asyncio.sleep(0)
            if reason == "barge_in":
                assert await stream.barge_in()
                assert isinstance(await model.connection.sent.get(), CancelResponse)
            elif reason == "yield":
                await stream.desktop.yield_control()
                assert not (await tools.computer_press_keys(("enter",)))["ok"]
            elif reason == "reconnected":
                await stream.desktop.on_reconnected(state_restored=True)
            else:
                await stream.desktop.switch(LiveDesktopConfig("control", "desktop", "display-two"))
            denied = await asyncio.wait_for(asyncio.gather(*queued), 3)
            assert all(value["error"]["code"] == "live_desktop_interrupted" for value in denied)
            assert all(value["error"]["details"]["reason"] == reason for value in denied)
            assert not posted.done()
            assert [step.kind for step in computer.inputs] == ["move"]
        finally:
            computer.release_input.set()
        outcome = await asyncio.wait_for(posted, 3)
        assert outcome["ok"] and outcome["effect"] == "executed"
        assert outcome["input_cleanup_complete"] and outcome["receipt"]["outcome"] == "succeeded"
        assert [step.kind for step in computer.inputs] == ["move"]
        await _finish(stream)


async def test_live_atomic_inputs_run_fifo():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model,
        environments={"desktop": computer.mount()},
        desktop=LiveDesktopConfig("control", "desktop"),
    )
    async with stream:
        computer.frames.put_nowait((b"frame", (640, 480)))
        await _image(model)
        tools = _tools(stream)
        point = ComputerPoint(x=500, y=500)
        computer.hold_step = 1
        first = asyncio.create_task(tools.computer_click("live", point))
        try:
            await asyncio.wait_for(computer.input_started.wait(), 3)
            second = asyncio.create_task(tools.computer_move("live", ComputerPoint(x=100, y=100)))
            third = asyncio.create_task(tools.computer_move("live", ComputerPoint(x=200, y=200)))
            assert stream.desktop is not None
            async with asyncio.timeout(3):
                while len(stream.desktop._binding.gate._waiters) != 2:
                    await asyncio.sleep(0)
        finally:
            computer.release_input.set()
        results = await asyncio.wait_for(asyncio.gather(first, second, third), 3)
        assert all(result["ok"] for result in results)
        assert [(request.kind, request.point.x) for request in computer.inputs] == [
            ("click", 320),
            ("move", 64),
            ("move", 128),
        ]
        await _finish(stream)


async def test_cancelling_tool_does_not_release_gate_until_dispatched_rpc_finishes():
    gate = LiveControlGate()
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def prepare():
        pass

    async def rpc(before_dispatch):
        before_dispatch()
        calls.append("dispatch")
        entered.set()
        await release.wait()
        calls.append("receipt")

    async def first(_):
        await gate.dispatch(gate.epoch, rpc)

    async def second(_):
        calls.append("next")

    prior = asyncio.create_task(gate.run(gate.epoch, prepare, first))
    await asyncio.wait_for(entered.wait(), 3)
    prior.cancel()
    next_call = asyncio.create_task(gate.run(gate.epoch, prepare, second))
    await asyncio.sleep(0)
    assert calls == ["dispatch"]
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(prior, 3)
    await asyncio.wait_for(next_call, 3)
    assert calls == ["dispatch", "receipt", "next"]


async def test_host_guide_coalesces_frames_and_has_no_computer_control():
    model = _Model(supports_image_input=True)
    stream = _executable().live(model=model, desktop=LiveDesktopConfig())
    async with stream:
        assert stream.desktop is not None
        assert stream.desktop.offer_frame(b"old", width=200, height=100)
        assert stream.desktop.offer_frame(b"latest", width=400, height=200)
        await stream.desktop.on_reconnected(state_restored=False)
        assert (await _image(model)).data == b"latest"
        assert not _tools(stream).get_toolset().tools
        await stream.desktop.pause()
        assert not stream.desktop.offer_frame(b"paused", width=400, height=200)
        await _finish(stream)


async def test_host_guide_rejects_frames_after_delivery_stops_until_resumed(monkeypatch):
    model = _Model(supports_image_input=True)
    stream = _executable().live(model=model, desktop=LiveDesktopConfig())

    async def fail(content):
        raise EnvironmentError("Delivery failed", code="delivery_failed")

    async with stream, asyncio.timeout(5):
        desktop = stream.desktop
        with monkeypatch.context() as patch:
            patch.setattr(model.connection, "send", fail)
            assert desktop.offer_frame(b"first", width=200, height=100)
            await desktop._pump
        assert desktop.error.code == "delivery_failed"
        assert not desktop.offer_frame(b"dropped", width=200, height=100)

        await desktop.pause()
        await desktop.resume()
        assert desktop.offer_frame(b"fresh", width=200, height=100)
        assert (await _image(model)).data == b"fresh"
        await _finish(stream)


async def test_screen_stream_uses_existing_observe_ceiling_and_guard():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    actions = []

    @asynccontextmanager
    async def record(call):
        actions.append(call.action)
        yield

    stream = _executable().live(
        model=model, environments={"desktop": computer.mount(guard=record)}, desktop=LiveDesktopConfig(mount="desktop")
    )
    async with stream:
        computer.frames.put_nowait((b"readable", (640, 480)))
        await _image(model)
        assert actions == [EnvironmentAction.COMPUTER_OBSERVE]
        await _finish(stream)
    assert computer.close_count == 1
    blocked = _executable().live(
        model=_Model(),
        environments={"desktop": computer.mount(frozenset({EnvironmentAction.COMPUTER_CLICK}), guard=record)},
    )
    async with blocked:
        with pytest.raises(EnvironmentError, match=r"not permitted|denied"):
            async with blocked.context.environment.computer.open_screen_stream(alias="desktop"):
                pytest.fail("Observe permission is required")
        await _finish(blocked)
    assert computer.open_targets == ["display-one"]


@pytest.mark.parametrize("level", ["MINIMAL", "low", "MEDIUM", "HIGH"])
async def test_gemini_four_live_uses_thinking_mode_profile_and_typed_turn_video(level):
    settings = cast(GoogleRealtimeModelSettings, {"google_thinking_config": {"thinking_level": level}})
    model = GoogleRealtimeModel(
        "gemini-4-live",
        provider=GoogleProvider(api_key="unused"),
        profile=google_live_profile("gemini-4-live", settings),
    )
    policy = live_desktop_media_policy(model)
    assert (policy.enabled, policy.min_interval_ms, policy.max_dimension, policy.diff_skip) == (True, 1000, 1280, True)
    profile = model.profile
    assert profile["async_tool_call_mode"] == ("optional" if level == "MINIMAL" else "always")
    assert profile["google_supports_async_tool_call_scheduling"] == (level == "MINIMAL")
    assert level.upper() in profile["google_thinking_levels"]
    prepared = cast(GoogleRealtimeModelSettings, prepare_live_desktop_settings(model, settings))
    assert prepared["google_turn_coverage"] == "all_video"
    assert prepared["google_thinking_config"]["thinking_level"] == level.upper()
    assert prepared.get("async_tool_calls") == (True if level == "MINIMAL" else None)
    assert "google_turn_coverage" not in settings
    connect = model._config("desktop", [ToolDefinition(name="desktop_action")], model_settings=prepared)
    assert connect.thinking_config.thinking_level == level.upper()
    assert connect.realtime_input_config.turn_coverage == "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO"
    assert connect.tools[0].function_declarations[0].behavior == "NON_BLOCKING"


async def test_unsupported_models_do_not_start_silent_media():
    provider = OpenAIProvider(api_key="unused")
    for model in (
        OpenAILiveModel("gpt-live", provider=provider),
        OpenAIRealtimeModel("gpt-realtime", provider=provider),
        XaiRealtimeModel("grok-voice-think-fast-1.0", provider=XaiProvider(api_key="unused")),
    ):
        assert not live_desktop_media_policy(model).enabled
    computer = _ScreenComputer("desktop")
    stream = _executable().live(
        model=_Model(), environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig(mount="desktop")
    )
    async with stream:
        assert stream.desktop is not None
        assert not stream.desktop.offer_frame(b"ignored", width=400, height=300)
        await _finish(stream)
    assert not computer.open_targets


async def test_control_without_media_keeps_explicit_observations_and_targetless_inputs():
    computer = _ScreenComputer("desktop")
    other = _ScreenComputer("other")
    model = _Model()
    stream = _executable().live(
        model=model,
        environments={"desktop": computer.mount(), "other": other.mount()},
        default_environment="other",
        desktop=LiveDesktopConfig("control", "desktop", "display-two"),
    )
    async with stream:
        consume = asyncio.create_task(_collect(stream))
        tools = _tools(stream)
        desktop = stream.desktop
        assert desktop is not None and not desktop.media_policy.enabled
        point = ComputerPoint(x=500, y=250)
        assert (await tools.computer_click("live", point))["error"]["code"] == "live_desktop_unavailable"

        other_display = await tools.computer_observe(alias="desktop", target_id="display-one")
        wrong_mount = await tools.computer_observe(alias="other", target_id="display-two")
        for shot in (other_display, wrong_mount):
            result = await tools.computer_click(shot.return_value["observation_id"], point)
            assert result["error"]["code"] == "environment_stale_mount"

        shot = await tools.computer_observe(alias="desktop", target_id="display-two")
        reference = shot.return_value["observation_id"]
        args = json.dumps({"observation_id": reference, "point": point.model_dump()})
        done = await asyncio.wait_for(_call(model, "computer_click", args), 3)
        assert json.loads(done.output)["ok"]
        assert (await tools.computer_press_keys(["enter"]))["ok"]
        assert (await tools.computer_write_clipboard("sample"))["ok"]
        assert (await tools.computer_press_keys(["enter"], alias="other"))["error"]["code"] == (
            "environment_selection_invalid"
        )

        await desktop.yield_control()
        denied = await asyncio.wait_for(_call(model, "computer_click", args, call_id="after-yield"), 3)
        assert json.loads(denied.output)["error"]["code"] == "environment_denied"
        assert (await tools.computer_press_keys(["enter"]))["error"]["code"] == "environment_denied"
        assert (await tools.computer_write_clipboard("denied"))["error"]["code"] == "environment_denied"
        assert [request.kind for request in computer.inputs] == ["click", "press_keys"]
        assert not other.inputs and not computer.open_targets
        await stream.close()
        await asyncio.wait_for(consume, 3)


async def test_ordinary_overlay_emits_initial_mount_target():
    calls = 0

    async def respond(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            assert "overlay_set" in {tool.name for tool in info.function_tools}
            yield {
                0: DeltaToolCall(
                    name="overlay_set", json_args='{"upsert":[{"id":"point","kind":"point","x":100,"y":200}]}'
                )
            }
        else:
            yield "Done"

    target = OverlayTarget("desktop", None, 0)
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=respond),
        output_type=str,
        capabilities=[OverlayCapability(default_target=target)],
    )
    async with executable.stream("Annotate the desktop") as stream:
        snapshots = [
            item.event.payload
            async for item in stream
            if isinstance(item, HarnessEvent) and isinstance(item.event, DesktopOverlayEvent)
        ]
    assert len(snapshots) == 1
    assert snapshots[0].target == target
    assert [item.id for item in snapshots[0].items] == ["point"]


async def test_overlay_emits_replacement_state_and_pointer_cursor():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable(overlay=True).live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream:
        computer.frames.put_nowait((b"shared", (640, 480)))
        await _image(model)
        overlay = stream.context._run_capability(OVERLAY_CAPABILITY_ID)
        assert isinstance(overlay, _OverlayRunCapability)
        adapter = TypeAdapter(OverlayItem)
        point = adapter.validate_python({"id": "a", "kind": "point", "x": 90, "y": 10})
        label = adapter.validate_python({"id": "b", "kind": "label", "x": 90, "y": 10, "text": "Submit"})
        assert (await overlay.overlay_set(upsert=[point], ttl_ms=None))["ok"]
        assert (await overlay.overlay_set(upsert=[label], remove=["a"]))["ok"]
        assert (await _tools(stream).computer_move("live", ComputerPoint(x=500, y=200)))["ok"]
        assert await stream.barge_in()
        assert (await overlay.overlay_set(upsert=[point], clear=True))["ok"]
        assert stream.desktop is not None
        await stream.desktop.yield_control()
        events = await _finish(stream)
    snapshots = [
        item.event.payload
        for item in events
        if isinstance(item, HarnessEvent)
        and isinstance(item.event, CapabilityEvent)
        and item.event.kind == "a13n.desktop.overlay"
    ]
    assert [snapshot.revision for snapshot in snapshots] == list(range(1, len(snapshots) + 1))
    assert [[item.id for item in snap.items] for snap in snapshots] == [[], [], ["a"], ["b"], ["b"], [], ["a"], [], []]
    cursor = snapshots[4].virtual_cursor
    assert (cursor.x, cursor.y, cursor.action) == (500, 200, "move")
    assert snapshots[4].target.target_id == "display-one"
    assert snapshots[-1].virtual_cursor is None


async def test_overlay_without_capture_binds_share_and_rejects_updates_until_resume():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=False)
    stream = _executable(overlay=True).live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig(mount="desktop")
    )
    async with stream, asyncio.timeout(5):
        collect = asyncio.create_task(_collect(stream))
        desktop = stream.desktop
        assert desktop is not None and not desktop.media_policy.enabled
        before = desktop.share_epoch

        async def draw(item_id):
            args = json.dumps({"upsert": [{"id": item_id, "kind": "point", "x": 100, "y": 200}]})
            return json.loads((await _call(model, "overlay_set", args, call_id=item_id)).output)

        assert (await draw("before"))["ok"]
        await desktop.pause()
        assert not (await draw("paused"))["ok"]
        await desktop.resume()
        after = desktop.share_epoch
        assert after > before
        assert (await draw("resumed"))["ok"]
        await stream.close()
        events = await collect

    assert not computer.open_targets
    snapshots = [
        item.event.payload
        for item in events
        if isinstance(item, HarnessEvent)
        and isinstance(item.event, CapabilityEvent)
        and item.event.kind == "a13n.desktop.overlay"
    ]
    assert [(snap.target.mount, snap.target.share_epoch, [item.id for item in snap.items]) for snap in snapshots] == [
        ("desktop", before, []),
        ("desktop", before, ["before"]),
        ("desktop", before, []),
        ("desktop", after, []),
        ("desktop", after, ["resumed"]),
        ("desktop", after, []),
    ]


async def test_overlay_stays_paused_when_live_session_opens_during_takeover():
    model = _Model(supports_image_input=False)
    stream = _executable(overlay=True).live(model=model, desktop=LiveDesktopConfig(mount="desktop"))
    desktop = stream.desktop
    assert desktop is not None
    await desktop.pause()
    async with stream, asyncio.timeout(5):
        args = '{"upsert":[{"id":"point","kind":"point","x":100,"y":200}]}'
        denied = await _call(model, "overlay_set", args, call_id="paused")
        assert not json.loads(denied.output)["ok"]
        await desktop.resume()
        accepted = await _call(model, "overlay_set", args, call_id="resumed")
        assert json.loads(accepted.output)["ok"]
        events = await _finish(stream)
    snapshots = [
        item.event.payload
        for item in events
        if isinstance(item, HarnessEvent)
        and isinstance(item.event, CapabilityEvent)
        and item.event.kind == "a13n.desktop.overlay"
    ]
    assert snapshots and all(snap.target.mount == "desktop" for snap in snapshots)


async def test_unknown_point_field_rejects_input_before_dispatch():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream:
        consume = asyncio.create_task(_collect(stream))
        try:
            computer.frames.put_nowait((b"desktop", (640, 480)))
            await _image(model)
            point = {"x": 125, "y": 550, "unknown": True}
            result = await _call(
                model, "computer_click", json.dumps({"observation_id": "live", "point": point}), call_id="bad-point"
            )
            assert result.failed and "unknown" in result.output
            assert not computer.inputs
        finally:
            await stream.close()
            await asyncio.wait_for(consume, 3)


async def test_computer_program_preserves_pixel_geometry_and_dispatches_input(tmp_path, monkeypatch):
    from .test_codeact import _tool_returns
    from .test_dynamic_environment import _local_mount
    from .test_image_filter import _images, _png

    computer = _ScreenComputer("desktop")
    observe = computer.observe
    png = _png(computer.dimensions)

    async def capture(**kwargs):
        return replace(await observe(**kwargs), data=png)

    monkeypatch.setattr(computer, "observe", capture)
    (tmp_path / "click.codeact.py").write_text(
        "async def main(inputs):\n"
        "    shot = await computer_observe(alias='desktop')\n"
        "    return await computer_click(observation_id=shot['observation_id'], point=inputs['point'])\n"
    )

    async def respond(messages, info):
        if not _tool_returns(messages, "run_program"):
            args = {"path": "click.codeact.py", "inputs": {"point": {"x": 400, "y": 275}}}
            yield {0: DeltaToolCall(name="run_program", json_args=json.dumps(args))}
        else:
            (image,) = _images(messages)
            assert isinstance(image, BinaryContent) and image.data == png
            yield "Done"

    policy = ImageInputPolicy(image_split_max_height=200, image_split_overlap=0)
    executable = HarnessBuilder().build(
        AgentSpec(model_characteristics=HarnessModelCharacteristics(image_input=policy)),
        model=FunctionModel(stream_function=respond),
        output_type=str,
        capabilities=(
            dynamic.DynamicEnvironmentCapability(dynamic.DynamicEnvironmentConfiguration()),
            CodeActCapability(),
        ),
    )
    result = await executable.run(
        "Run the program",
        environments={"local": _local_mount(tmp_path), "desktop": computer.mount()},
        default_environment="local",
    )
    assert result.output_or_raise() == "Done"
    assert [request.point for request in computer.inputs] == [ComputerPoint(x=400, y=275)]


async def test_live_codeact_guide_returns_one_image_and_projects_only_the_outer_result():
    from .test_accessibility_environment import _mount

    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    ax, provider = _mount("ax")
    stream = _executable(CodeActCapability(), overlay=True).live(
        model=model,
        environments={"desktop": computer.mount(), "ax": ax},
        default_environment="desktop",
        desktop=LiveDesktopConfig("guide", "desktop"),
    )
    async with stream, asyncio.timeout(5):
        consume = asyncio.create_task(_collect(stream))
        computer.frames.put_nowait((b"desktop", computer.dimensions))
        await _image(model)
        code = """await store(key='checked', value=True)
await computer_observe()
roots = await computer_accessibility_roots(alias='ax')
mark = await overlay_set(upsert=[{'kind':'point','id':'p','x':50,'y':100}])
write = await computer_type_text(text='blocked')
[roots['ok'], mark['ok'], write['error']['code']]"""
        result = await _call(model, "run_code", json.dumps({"code": code}))
        assert json.loads(result.output)[0] == [True, True, "environment_denied"]
        assert result.content and [item.data for item in result.content if isinstance(item, BinaryContent)] == [
            b"image"
        ]
        assert provider.calls == ["roots"] and not computer.inputs
        binding = stream.desktop._binding
        overlay = stream.context._run_capability(OVERLAY_CAPABILITY_ID)
        with binding.tool_entry(binding.snapshot(stream.context.environment)):
            await stream.desktop.yield_control()
            assert not (await overlay.overlay_set(clear=True))["ok"]
        await stream.close()
        await consume
        assert not stream._bridge.pending and not stream._bridge.unordered


@pytest.mark.parametrize("reason", ["barge_in", "yield", "reconnected"])
async def test_live_codeact_interrupt_drains_input_and_releases_the_sequential_barrier(reason):
    computer = _ScreenComputer("desktop")
    computer.hold_step = 1
    model = _Model()
    stream = _executable(CodeActCapability()).live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream, asyncio.timeout(5):
        consume = asyncio.create_task(_collect(stream))
        code = """import asyncio
await asyncio.gather(computer_type_text(text='first'), asyncio.sleep(60))
await computer_type_text(text='second')"""
        runner = asyncio.create_task(_call(model, "run_code", json.dumps({"code": code})))
        try:
            await computer.input_started.wait()
            if reason == "barge_in":
                await stream.barge_in()
            elif reason == "reconnected":
                await stream.desktop.on_reconnected(state_restored=True)
            else:
                await stream.desktop.yield_control()
        finally:
            computer.release_input.set()
        result = await runner
        assert result.failed
        failure = json.loads(json.loads(result.output)["error"])
        assert reason in failure["error"]["message"] and failure["error"]["inline_state"] == "reset"
        (call,) = failure["codeact"]["calls"]
        assert call["canonical_tool_name"] == "computer_type_text" and call["outcome"] == "completed"
        assert failure["codeact"]["side_effect_uncertain"]
        assert [request.text for request in computer.inputs] == ["first"]
        assert not (await _call(model, "computer_describe", call_id="next")).failed
        await stream.close()
        await consume


async def test_live_codeact_sequences_atomic_input():
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable(CodeActCapability()).live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream, asyncio.timeout(5):
        consume = asyncio.create_task(_collect(stream))
        computer.frames.put_nowait((b"desktop", (640, 480)))
        await _image(model)
        code = """click = await computer_click(observation_id='live', point={'x': 125, 'y': 550})
if click['ok']:
    typed = await computer_type_text(text='Sample', alias='desktop')
    if typed['ok']:
        await computer_press_keys(keys=['enter'], alias='desktop')"""
        result = await _call(model, "run_code", json.dumps({"code": code}))
        assert not result.failed, result.output
        assert [request.kind for request in computer.inputs] == ["click", "type_text", "press_keys"]
        assert computer.inputs[0].point == ComputerPoint(x=80, y=264)
        await stream.close()
        await consume


@pytest.mark.parametrize("interruption", ["target_changed", "barge_in", "approval"])
async def test_native_tool_keeps_validation_entry_across_permission_wait(monkeypatch, interruption):
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    waiting, release = asyncio.Event(), asyncio.Event()
    check = permission_gate.check_permission

    async def check_permission(ctx, tool_def, args):
        if tool_def.name == "computer_click" and ctx.tool_call_id == "waiting" and interruption != "approval":
            waiting.set()
            await release.wait()
        return await check(ctx, tool_def, args)

    async def approve(ctx, requests):
        (call,) = requests.approvals
        assert call.tool_call_id == "waiting"
        waiting.set()
        await release.wait()
        return DeferredToolResults(approvals={call.tool_call_id: True})

    extras = []
    if interruption == "approval":
        extras = [
            ToolPermissionsCapability.from_spec(rules={EnvironmentAction.COMPUTER_CLICK.value: "ask"}),
            HandleDeferredToolCalls(approve),
        ]
    monkeypatch.setattr(permission_gate, "check_permission", check_permission)
    stream = _executable(*extras).live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream:
        consume = asyncio.create_task(_collect(stream))
        computer.frames.put_nowait((b"display one", (640, 480)))
        await _image(model)
        args = '{"observation_id":"live","point":{"x":500,"y":250}}'
        await model.connection.events.put(
            ToolCall("waiting", tool_name="computer_click", args=args, response_usage_follows=True)
        )
        await model.connection.events.put(ResponseDone())
        try:
            await asyncio.wait_for(waiting.wait(), 3)
            assert not computer.inputs
            if interruption == "barge_in":
                assert await stream.barge_in()
                expected_reason = "barge_in"
            else:
                assert stream.desktop is not None
                await stream.desktop.switch(LiveDesktopConfig("control", "desktop", "display-two"))
                computer.frames.put_nowait((b"display two", (640, 480)))
                assert (await _image(model)).data == b"display two"
                assert computer.open_targets == ["display-one", "display-two"]
                expected_reason = "target_changed"
        finally:
            release.set()
        async with asyncio.timeout(3):
            sent = await model.connection.sent.get()
            while not isinstance(sent, ToolResult):
                sent = await model.connection.sent.get()
        assert sent.tool_call_id == "waiting"
        result = json.loads(sent.output)
        assert result["error"]["code"] == "live_desktop_interrupted"
        assert result["error"]["details"] == {"reason": expected_reason, "dispatch_stage": "pre_dispatch"}
        assert not computer.inputs and not computer.observations
        await stream.close()
        await asyncio.wait_for(consume, 3)


@pytest.mark.parametrize("reason", ["yield", "reconnected"])
async def test_interrupt_cancels_guard_wait_before_provider_dispatch(reason):
    computer = _ScreenComputer("desktop")
    guard_started = asyncio.Event()
    guard_released = asyncio.Event()

    @asynccontextmanager
    async def guard(call):
        if call.action is EnvironmentAction.COMPUTER_CLICK:
            guard_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                guard_released.set()
        yield

    stream = _executable().live(
        model=(model := _Model(supports_image_input=True)),
        environments={"desktop": computer.mount(guard=guard)},
        desktop=LiveDesktopConfig("control", "desktop"),
    )
    async with stream:
        computer.frames.put_nowait((b"desktop", (640, 480)))
        await _image(model)
        tools = _tools(stream)
        point = ComputerPoint(x=125, y=550)
        click = asyncio.create_task(tools.computer_click("live", point))
        await asyncio.wait_for(guard_started.wait(), 3)
        if reason == "yield":
            await stream.desktop.yield_control()
        else:
            await stream.desktop.on_reconnected(state_restored=True)
        outcome = await asyncio.wait_for(click, 3)
        assert guard_released.is_set()
        assert outcome["error"]["code"] == "live_desktop_interrupted"
        assert outcome["error"]["details"] == {"reason": reason, "dispatch_stage": "pre_dispatch"}
        assert not computer.inputs
        await _finish(stream)


async def test_eip_adapter_opens_existing_session_stream_and_closes_reader():
    from types import SimpleNamespace

    from a13n_envd_client import ScreenFrame
    from a13n_harness.providers.environment.eip.computer import EIPComputerOperations

    calls = []

    class Reader:
        opened = SimpleNamespace(target_id="display-resolved")

        async def __aiter__(self):
            yield ScreenFrame(1, 42, 640, 480, b"jpeg")

    class Session:
        descriptor = SimpleNamespace(available_methods={"computer.open_screen_stream", "computer.close_screen_stream"})

        @asynccontextmanager
        async def open_screen_stream(self, **options):
            calls.append(options)
            try:
                yield Reader()
            finally:
                calls.append("closed")

    session = Session()
    ops = EIPComputerOperations(session, execution_id="execution", generation="generation")
    async with ops.open_screen_stream(max_dimension=640, min_interval_ms=500, diff_skip=False) as stream:
        assert stream.target_id == "display-resolved"
        assert (stream.execution_id, stream.generation) == ("execution", "generation")
        assert await anext(aiter(stream)) == ComputerScreenFrame(1, 42, 640, 480, b"jpeg")
    assert calls == [
        {"target_id": None, "max_dimension": 640, "min_interval_ms": 500, "diff_skip": False},
        "closed",
    ]
    session.descriptor = SimpleNamespace(available_methods={"computer.open_screen_stream"})
    with pytest.raises(EnvironmentError) as failure:
        async with ops.open_screen_stream():
            pytest.fail("The close RPC must be negotiated")
    assert failure.value.code == "environment_unsupported"


def test_live_defaults_respect_model_and_call_settings_without_desktop():
    provider = OpenAIProvider(api_key="unused")
    azure = AzureProvider(
        api_key="unused", azure_endpoint="https://fixture.openai.azure.com", api_version="2025-01-01-preview"
    )
    executable = _executable()
    for model in (
        OpenAIRealtimeModel("gpt-realtime", provider=provider),
        AzureRealtimeModel("gpt-realtime", provider=azure),
    ):
        assert executable.live(model=model)._live_model_settings == {
            "reconnect": {},
            "openai_truncation": {"type": "retention_ratio", "retention_ratio": 0.8},
        }
        settings = {"reconnect": None, "openai_truncation": "disabled"}
        assert executable.live(model=model, model_settings=settings)._live_model_settings == settings
    for model in (
        OpenAILiveModel("gpt-live", provider=provider),
        XaiRealtimeModel("grok-voice-think-fast-1.0", provider=XaiProvider(api_key="unused")),
    ):
        assert executable.live(model=model)._live_model_settings == {"reconnect": {}}
    assert executable.live(model=_Model())._live_model_settings == {}
    google = GoogleRealtimeModel(
        "gemini-4-live",
        provider=GoogleProvider(api_key="unused"),
        settings=GoogleRealtimeModelSettings(google_enable_session_resumption=False),
    )
    assert executable.live(model=google)._live_model_settings == {
        "google_context_compression": {},
        "google_enable_session_resumption": False,
    }
    override = {"google_enable_session_resumption": True, "google_context_compression": {"trigger_tokens": 1000}}
    assert executable.live(model=google, model_settings=override)._live_model_settings == {**override, "reconnect": {}}
    assert executable.live(model=google, model_settings={"reconnect": {"max_attempts": 1}})._live_model_settings[
        "reconnect"
    ] == {"max_attempts": 1}


@pytest.mark.parametrize("restored", [True, False])
async def test_reconnect_fences_control_and_requires_fresh_environment_frame(restored):
    computer = _ScreenComputer("desktop")
    model = _Model(supports_image_input=True)
    stream = _executable().live(
        model=model, environments={"desktop": computer.mount()}, desktop=LiveDesktopConfig("control", "desktop")
    )
    async with stream, asyncio.timeout(5):
        desktop = stream.desktop
        computer.frames.put_nowait((b"first", (640, 480)))
        await _image(model)
        tools = _tools(stream)
        point = ComputerPoint(x=100, y=100)
        assert (await tools.computer_click("live", point))["ok"]
        epoch = desktop.share_epoch
        model.connection.events.put_nowait(RealtimeSessionReconnectEvent(state_restored=restored))
        async for event in stream:
            if isinstance(event, HarnessEvent) and isinstance(event.event, RealtimeSessionReconnectEvent):
                assert desktop.config.mode == ("control" if restored else "guide")
                assert desktop.share_epoch == epoch + 1 and computer.close_count == 1
                assert desktop._binding.dimensions is None and desktop._binding._anchor is None
                assert not (await tools.computer_click("live", point))["ok"]
                computer.frames.put_nowait((b"first", (640, 480)))
                assert (await _image(model)).data == b"first"
                assert (await tools.computer_click("live", point))["ok"] is restored
                assert computer.observations == (2 if restored else 1)
                await desktop.pause()
                await desktop.on_reconnected(state_restored=True)
                assert desktop._binding.paused and desktop._pump is None
                await stream.close()
        assert computer.open_targets == ["display-one", "display-one"]
    await desktop.on_reconnected(state_restored=True)
    assert desktop._pump is None


async def test_reconnecting_frame_exits_delivery_exceptionally_and_permanent_failure_stops_capture(monkeypatch):
    model = _Model(supports_image_input=True)
    computer = _ScreenComputer("desktop")
    monkeypatch.setattr(type(model.connection), "transport_errors", (OSError,))
    monkeypatch.setattr(type(model.connection), "_can_reconnect", True)
    attempts = asyncio.Queue()
    completed = []

    @asynccontextmanager
    async def delivery():
        try:
            yield True
        except RealtimeError:
            attempts.put_nowait("failed")
            raise
        completed.append(True)

    async def send(content):
        raise OSError("disconnected")

    monkeypatch.setattr(model.connection, "send", send)
    stream = _executable().live(
        model=model,
        environments={"desktop": computer.mount()},
        desktop=LiveDesktopConfig(mount="desktop", frame_delivery=delivery),
    )
    async with stream, asyncio.timeout(5):
        desktop = stream.desktop
        computer.frames.put_nowait((b"dropped", (640, 480)))
        await attempts.get()
        assert not completed and desktop._binding.dimensions is None and desktop.error is None
        monkeypatch.setattr(type(model.connection), "_can_reconnect", False)
        computer.frames.put_nowait((b"permanent", (640, 480)))
        await desktop._pump
        failure = desktop.error
        assert failure.code == "live_desktop_delivery_failed" and not completed
        await desktop.on_reconnected(state_restored=True)
        assert desktop.error is failure and desktop._pump is None
        await _finish(stream)
