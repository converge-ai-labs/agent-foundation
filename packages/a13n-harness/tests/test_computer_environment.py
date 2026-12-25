from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from a13n_harness.environment import EnvironmentMount
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.computer import (
    ComputerActionResult,
    ComputerCall,
    ComputerClick,
    ComputerClickStep,
    ComputerClipboard,
    ComputerClipboardWriteResult,
    ComputerDescription,
    ComputerDragStep,
    ComputerObservation,
    ComputerPoint,
    ComputerPressKeysStep,
    ComputerRegion,
    ComputerScreenshot,
    ComputerScrollStep,
    ComputerTypeText,
    ComputerTypeTextStep,
    ComputerZoom,
    ComputerZoomImage,
)
from a13n_harness.environment.models import (
    ACCESSIBILITY_MUTATION_ACTIONS,
    ACCESSIBILITY_READ_ACTIONS,
    FILE_EXECUTION_ACTIONS,
    EnvironmentAction,
    EnvironmentError,
    EnvironmentOperationReceipt,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.models import (
    COMPUTER_ACTIONS as ALL_COMPUTER_ACTIONS,
)
from a13n_harness.environment.operations import EnvironmentOperations
from a13n_harness.toolsets.computer import ComputerToolset
from pydantic import ValidationError
from pydantic_ai import BinaryContent, ToolReturn

from .test_environment_core import _Binding, _instance

pytestmark = pytest.mark.anyio

COMPUTER_ACTIONS = ALL_COMPUTER_ACTIONS - ACCESSIBILITY_READ_ACTIONS - ACCESSIBILITY_MUTATION_ACTIONS


class Computer:
    def __init__(self) -> None:
        self.binding = None
        self.inputs = []
        self.zooms = []
        self.clipboard = None
        self.clipboard_effect = "executed"
        self.clipboard_cleanup = True

    async def read_clipboard(self, *, max_bytes=16384):
        if self.clipboard is None:
            return ComputerClipboard(status="no_content")
        return ComputerClipboard(status="text", text=self.clipboard)

    async def write_clipboard(self, text):
        self.clipboard = text
        return ComputerClipboardWriteResult(
            receipt=EnvironmentOperationReceipt(
                execution_id=self.binding.bound.execution_id,
                observed_generation=self.binding.bound.descriptor.generation,
                operation_id="op-clipboard",
                stage="completed",
                outcome="succeeded" if self.clipboard_effect == "executed" and self.clipboard_cleanup else "failed",
            ),
            effect=self.clipboard_effect,
            cleanup_complete=self.clipboard_cleanup,
        )

    async def describe(self):
        return ComputerDescription(targets=(), observe_ready=True, input_ready=True)

    async def observe(self, *, target_id=None, max_dimension=1280):
        return ComputerScreenshot(
            ComputerObservation(
                execution_id=self.binding.bound.execution_id,
                observed_generation=self.binding.bound.descriptor.generation,
                observation_id="native-observation",
                target_id="display-one",
                width=640,
                height=480,
                mime_type="image/png",
                captured_at=datetime.now(UTC),
            ),
            b"image",
        )

    async def zoom(self, observation, region, *, max_dimension=1280):
        self.zooms.append((observation, region, max_dimension))
        return ComputerZoom(
            ComputerZoomImage(
                source_observation_id=observation.observation_id,
                target_id=observation.target_id,
                source_width=observation.width,
                source_height=observation.height,
                region=region,
                image_width=900,
                image_height=600,
                mime_type="image/png",
                captured_at=datetime.now(UTC),
            ),
            b"detail-image",
        )

    async def execute(self, request):
        self.inputs.append(request)
        return ComputerActionResult(
            receipt=EnvironmentOperationReceipt(
                execution_id=self.binding.bound.execution_id,
                observed_generation=self.binding.bound.descriptor.generation,
                operation_id="op-one",
                stage="completed",
                outcome="succeeded",
            ),
            effect="executed",
            input_cleanup_complete=True,
        )


def mount(actions, *, guard=None, computer_guard=None):
    computer = Computer()
    binding = _Binding(
        "desktop",
        families=frozenset({"computer"}),
        operations=EnvironmentOperations(computer=computer),
        permissions=COMPUTER_ACTIONS,
    )
    computer.binding = binding
    runtime = create_environment_runtime(
        mounts={
            "desktop": EnvironmentMount(
                source=binding,
                permission_ceiling=EnvironmentPermissionSet(operations=actions),
                operation_guard=guard,
                computer_guard=computer_guard,
            )
        },
        default_mount="desktop",
    )
    return runtime, computer


async def test_computer_guard_receives_typed_result_before_admission_exits(monkeypatch):
    calls = []

    @asynccontextmanager
    async def guard(call: ComputerCall):
        assert call.result is None
        try:
            yield
        finally:
            calls.append(call)

    runtime, computer = mount(COMPUTER_ACTIONS, computer_guard=guard)
    original = computer.execute
    effect, cleanup = "executed", True

    async def execute(request):
        return replace(await original(request), effect=effect, input_cleanup_complete=cleanup)

    monkeypatch.setattr(computer, "execute", execute)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        screenshot = await environment.computer.observe()
        assert calls[0].result is screenshot
        for effect in ("not_executed", "executed", "partial", "unknown"):
            for cleanup in (False, True):
                result = await environment.computer.execute(
                    ComputerClick(observation=screenshot.observation, point=ComputerPoint(x=0, y=0))
                )
                assert calls[-1].observation is screenshot.observation
                assert calls[-1].result is result
                assert result.effect == effect and result.input_cleanup_complete is cleanup


async def test_computer_guard_exposes_results_and_propagates_cancellation(monkeypatch):
    calls = []

    @asynccontextmanager
    async def guard(call: ComputerCall):
        try:
            yield
        finally:
            calls.append(call)

    runtime, computer = mount(COMPUTER_ACTIONS, computer_guard=guard)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        with pytest.raises(EnvironmentError):
            await environment.computer.write_clipboard("\0")
        assert calls[-1].result is None
        computer.clipboard_cleanup = False
        with pytest.raises(EnvironmentError):
            await environment.computer.write_clipboard("text")
        assert isinstance(calls[-1].result, ComputerClipboardWriteResult)
        assert not calls[-1].result.cleanup_complete

        async def cancelled(request):
            raise asyncio.CancelledError

        monkeypatch.setattr(computer, "execute", cancelled)
        with pytest.raises(asyncio.CancelledError):
            await environment.computer.execute(ComputerTypeText(text="text"))
        assert calls[-1].result is None


async def test_computer_guard_propagates_provider_error(monkeypatch):
    for stage in ("pre_dispatch", "dispatched"):
        calls = []
        failure = EnvironmentError(
            "Input failed", code="environment_operation_failed", details={"dispatch_stage": stage}
        )

        @asynccontextmanager
        async def guard(call: ComputerCall, *, failure=failure, calls=calls):
            try:
                yield
            except EnvironmentError as error:
                assert error is failure
                calls.append(call)
                raise

        runtime, computer = mount(COMPUTER_ACTIONS, computer_guard=guard)

        async def fail(request, *, failure=failure):
            raise failure

        monkeypatch.setattr(computer, "execute", fail)
        async with runtime.bind(
            thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
        ) as environment:
            with pytest.raises(EnvironmentError) as raised:
                await environment.computer.execute(ComputerTypeText(text="text"))
            assert raised.value is failure
            assert calls[-1].result is None


async def test_computer_guard_rejection_never_dispatches():
    @asynccontextmanager
    async def guard(call: ComputerCall):
        raise EnvironmentError("Human controls this desktop", code="environment_denied")
        yield

    runtime, computer = mount(COMPUTER_ACTIONS, computer_guard=guard)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        with pytest.raises(EnvironmentError, match="Human controls"):
            await environment.computer.execute(ComputerTypeText(text="text"))
        assert computer.inputs == []


async def test_legacy_permission_default_never_exposes_desktop_and_denies_dispatch():
    runtime, computer = mount(FILE_EXECUTION_ACTIONS)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        assert not ComputerToolset(environment).get_toolset().tools
        with pytest.raises(EnvironmentError) as denied:
            await environment.computer.execute(ComputerTypeText(text="hello"))
        assert denied.value.code == "environment_denied"
        assert computer.inputs == []


async def test_observe_only_mount_returns_direct_image_and_does_not_allow_input():
    runtime, computer = mount(frozenset({EnvironmentAction.COMPUTER_OBSERVE}))
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        tools = ComputerToolset(environment)
        assert set(tools.get_toolset().tools) == {"computer_observe"}
        result = await tools.computer_observe(alias="desktop")
        assert isinstance(result, ToolReturn)
        assert isinstance(result.content[0], BinaryContent)
        assert result.content[0].vendor_metadata is None
        again = await tools.computer_observe(alias="desktop")
        assert result.content[0].identifier != again.content[0].identifier
        assert result.content[0].data == again.content[0].data
        assert not {"execution_id", "observed_generation"}.intersection(result.return_value)
        denied = await tools.computer_click(result.return_value["observation_id"], ComputerPoint(x=1, y=1))
        assert denied["ok"] is False and denied["error"]["code"] == "environment_denied"
        assert computer.inputs == []


async def test_pointer_reference_is_bound_to_mount_and_tool_cache_is_bounded():
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        tools = ComputerToolset(environment)
        result = await tools.computer_observe()
        reference = result.return_value["observation_id"]
        clicked = await tools.computer_click(reference, ComputerPoint(x=10, y=20))
        assert clicked["ok"] and len(computer.inputs) == 1
        assert computer.inputs[0].observation.observation_id == "native-observation"
        screenshot = await environment.computer.observe()
        stale = screenshot.observation.model_copy(update={"observed_generation": "old"})
        with pytest.raises(EnvironmentError) as failure:
            await environment.computer.execute(ComputerClick(observation=stale, point=ComputerPoint(x=0, y=0)))
        assert failure.value.code == "environment_stale_mount"
        for _ in range(16):
            await tools.computer_observe()
        expired = await tools.computer_click(reference, ComputerPoint(x=0, y=0))
        assert expired["ok"] is False and len(computer.inputs) == 1


async def test_step_scroll_is_explicit_and_bounded_before_dispatch():
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        tools = ComputerToolset(environment)
        image = await tools.computer_observe()
        reference = image.return_value["observation_id"]
        rejected = await tools.computer_scroll(reference, ComputerPoint(x=0, y=0), delta_y=101, unit="steps")
        assert not rejected["ok"] and not computer.inputs
        accepted = await tools.computer_scroll(reference, ComputerPoint(x=0, y=0), delta_y=100, unit="steps")
        assert accepted["ok"] and computer.inputs[-1].unit == "steps"
        accepted = await tools.computer_scroll(reference, ComputerPoint(x=0, y=0), delta_y=10000)
        assert accepted["ok"] and computer.inputs[-1].unit == "pixels"


async def test_eip_scroll_preserves_legacy_pixels_and_requires_step_advertisement(monkeypatch):
    from a13n_envd_client.eip import v1 as eip
    from a13n_harness.environment.computer import ComputerScroll
    from a13n_harness.providers.environment.eip import computer as adapter

    units = ()
    sent = []

    class Client:
        async def computer_describe(self, request):
            return eip.ComputerDescribeResult(targets=(), observe_ready=True, input_ready=True, scroll_units=units)

        async def computer_scroll(self, request):
            sent.append(request.model_dump(mode="json", exclude_none=True))
            raise RuntimeError("sent")

    monkeypatch.setattr(adapter, "session_client", lambda _: Client())
    provider = adapter.EIPComputerOperations(None, execution_id="desktop", generation="one")
    observation = ComputerObservation(
        execution_id="desktop",
        observed_generation="one",
        observation_id="obs-one",
        target_id="display-one",
        width=100,
        height=100,
        mime_type="image/jpeg",
        captured_at=datetime.now(UTC),
    )
    assert (await provider.describe()).scroll_units == ("pixels",)
    with pytest.raises(EnvironmentError, match="does not support") as refused:
        await provider.execute(ComputerScroll(observation=observation, point=ComputerPoint(x=0, y=0), unit="steps"))
    assert refused.value.details["dispatch_stage"] == "pre_dispatch"
    assert sent == []
    with pytest.raises(EnvironmentError, match="EIP provider operation failed"):
        await provider.execute(ComputerScroll(observation=observation, point=ComputerPoint(x=0, y=0)))
    assert "unit" not in sent[-1]
    units = (eip.ComputerScrollUnit.STEPS,)
    with pytest.raises(EnvironmentError, match="EIP provider operation failed"):
        await provider.execute(ComputerScroll(observation=observation, point=ComputerPoint(x=0, y=0), unit="steps"))
    assert sent[-1]["unit"] == "steps"


async def test_text_input_denial_explains_selected_alias_without_switching_desktops():
    text_action = EnvironmentAction.COMPUTER_TYPE_TEXT
    no_text = COMPUTER_ACTIONS - {text_action}
    for provider_supports_text in (False, True):
        computers = {}
        mounts = {}
        for name, permissions, ceiling in (
            (
                "linux-desktop",
                COMPUTER_ACTIONS if provider_supports_text else no_text,
                no_text if provider_supports_text else COMPUTER_ACTIONS,
            ),
            ("mac-desktop", COMPUTER_ACTIONS, COMPUTER_ACTIONS),
        ):
            computer = Computer()
            binding = _Binding(
                name,
                families=frozenset({"computer"}),
                operations=EnvironmentOperations(computer=computer),
                permissions=permissions,
            )
            computer.binding = binding
            computers[name] = computer
            mounts[name] = EnvironmentMount(
                source=binding, permission_ceiling=EnvironmentPermissionSet(operations=ceiling)
            )
        runtime = create_environment_runtime(mounts=mounts, default_mount="linux-desktop")
        async with runtime.bind(
            thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
        ) as environment:
            tools = ComputerToolset(environment)
            assert "computer_type_text" in tools.get_toolset().tools
            assert (await tools.computer_type_text("allowed", alias="mac-desktop"))["ok"]

            # An omitted alias uses the default, not the last successful desktop.
            for alias in (None, "linux-desktop"):
                rejected = await tools.computer_type_text("private text must not appear in errors", alias=alias)
                assert rejected["ok"] is False
                error = rejected["error"]
                assert error["code"] == "environment_denied"
                assert error["details"]["reason"] == "mount_action_denied"
                assert error["details"]["field"] == "alias"
                assert error["details"]["dispatch_stage"] == "pre_dispatch"
                hint = error["details"]["hint"]
                assert "Mount 'linux-desktop'" in hint
                assert "No text input was dispatched" in hint
                assert "Do not retry unchanged or automatically switch desktops" in hint
                assert "physical key chords, not literal text" in hint
                assert "do not change tools or mounts to bypass a denial" in hint
                assert "private text" not in str(rejected)
                assert not computers["linux-desktop"].inputs
                assert [request.text for request in computers["mac-desktop"].inputs] == ["allowed"]


async def test_text_input_provider_failure_does_not_claim_pre_dispatch_or_replace_evidence(monkeypatch):
    runtime, computer = mount(COMPUTER_ACTIONS)

    async def fail(request):
        computer.inputs.append(request)
        raise EnvironmentError(
            "private provider failure",
            code="environment_provider_failure",
            retry_hint="reconcile_first",
            details={"dispatch_stage": "unknown", "hint": "Reconcile possible effects before retrying."},
        )

    monkeypatch.setattr(computer, "execute", fail)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        result = await ComputerToolset(environment).computer_type_text("private text")
        assert result["error"]["code"] == "environment_provider_failure"
        assert result["error"]["details"]["dispatch_stage"] == "unknown"
        assert result["error"]["details"]["hint"] == "Reconcile possible effects before retrying."
        assert result["error"]["retry_hint"] == "reconcile_first"
        assert "private" not in str(result)
        assert len(computer.inputs) == 1


async def test_batch_only_toolset_exposes_key_schema_and_input_guidance():
    runtime, _ = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment, coordinate_space="normalized_1000")
        toolset = tools.get_toolset(allowed_names=frozenset({"computer_batch"}))
        assert set(toolset.tools) == {"computer_batch"}
        schema = toolset.tools["computer_batch"].function_schema.json_schema
        items = schema["properties"]["steps"]["items"]
        if "$ref" in items:
            items = schema["$defs"][items["$ref"].removeprefix("#/$defs/")]
        step = items["discriminator"]["mapping"]["press_keys"]
        description = schema["$defs"][step.removeprefix("#/$defs/")]["properties"]["keys"]["description"]
        assert "lowercase" in description and "enter" in description
        assert "meta for Command/Super" in description and "alt for Option/Alt" in description
        standalone_schema = tools.get_toolset().tools["computer_press_keys"].function_schema.json_schema
        assert standalone_schema["properties"]["keys"]["description"] == description

        ctx = SimpleNamespace(deps=SimpleNamespace(toolset_instructions=True, instruction_reference_root=None))
        instructions = await toolset.get_instructions(ctx)
        assert instructions is not None
        text = "\n".join(part.content for part in instructions)
        assert "<computer-input>" in text
        assert "Computer coordinate_space is normalized_1000." in text


@pytest.mark.parametrize("key", ["Enter", "Return"])
async def test_batch_rejects_noncanonical_key_names_with_self_contained_hint(key):
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        reference = (await tools.computer_observe()).return_value["observation_id"]
        result = await tools.computer_batch(
            reference,
            [
                ComputerTypeTextStep(kind="type_text", text="first"),
                ComputerPressKeysStep(kind="press_keys", keys=(key,)),
            ],
        )
        assert result["error"]["code"] == "environment_request_invalid"
        details = result["error"]["details"]
        assert details["step"] == 2 and details["field"] == "keys" and details["dispatch_stage"] == "pre_dispatch"
        assert "lowercase" in details["hint"] and "enter" in details["hint"]
        assert "meta for Command/Super" in details["hint"] and "alt for Option/Alt" in details["hint"]
        assert "computer_press_keys" not in details["hint"]
        assert not computer.inputs


@pytest.mark.parametrize("outcome", ["timed_out", "cancelled"])
async def test_batch_stops_when_posted_input_has_an_unsuccessful_receipt(monkeypatch, outcome):
    runtime, computer = mount(COMPUTER_ACTIONS)
    execute = computer.execute

    async def interrupted(request):
        posted = await execute(request)
        return replace(posted, receipt=posted.receipt.model_copy(update={"outcome": outcome}))

    monkeypatch.setattr(computer, "execute", interrupted)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        reference = (await tools.computer_observe()).return_value["observation_id"]
        result = await tools.computer_batch(
            reference,
            [
                ComputerClickStep(kind="click", point=ComputerPoint(x=1, y=1)),
                ComputerTypeTextStep(kind="type_text", text="stop"),
            ],
        )
        assert not result["ok"] and result["failed_step"] == 1 and result["completed_steps"] == 0
        failure = result["failure"]
        assert failure["effect"] == "executed" and failure["input_cleanup_complete"]
        assert failure["receipt"]["outcome"] == outcome
        assert "do not automatically replay" in failure["hint"]
        assert [step.kind for step in computer.inputs] == ["click"]


@pytest.mark.parametrize(
    ("step", "field"),
    [
        (ComputerTypeTextStep(kind="type_text", text="é" * 8193), "text"),
        (ComputerDragStep(kind="drag", start=ComputerPoint(x=1, y=1), end=ComputerPoint(x=640, y=0)), "end"),
        (ComputerScrollStep(kind="scroll", point=ComputerPoint(x=1, y=1), unit="steps", delta_y=-101), "delta_y"),
    ],
)
async def test_batch_rejects_invalid_input_before_dispatch_with_field_guidance(step, field):
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        reference = (await tools.computer_observe()).return_value["observation_id"]
        result = await tools.computer_batch(reference, [ComputerTypeTextStep(kind="type_text", text="first"), step])
        details = result["error"]["details"]
        assert details["step"] == 2 and details["field"] == field and details["hint"]
        assert not computer.inputs


async def test_incomplete_input_explains_reconciliation_and_never_replays(monkeypatch):
    runtime, computer = mount(COMPUTER_ACTIONS)
    original = computer.execute
    effect, cleanup = "partial", True

    async def incomplete(request):
        result = await original(request)
        return ComputerActionResult(receipt=result.receipt, effect=effect, input_cleanup_complete=cleanup)

    monkeypatch.setattr(computer, "execute", incomplete)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        tools = ComputerToolset(environment)
        for effect, cleanup in (("partial", True), ("unknown", True), ("executed", False)):
            computer.inputs.clear()
            result = await tools.computer_type_text("private text")
            assert not result["ok"]
            assert result["effect"] == effect
            assert result["input_cleanup_complete"] == cleanup
            assert "do not automatically replay" in result["hint"]
            assert ("may remain held" in result["hint"]) == (not cleanup)
            assert len(computer.inputs) == 1
            assert "private text" not in str(result)


async def test_eip_computer_transport_loss_requires_inspection_not_new_run_replay(monkeypatch):
    from a13n_envd_client import EIPTransportClosedError
    from a13n_harness.providers.environment.eip import computer as adapter

    for clipboard in (False, True):
        sent = []

        class Client:
            async def computer_type_text(self, request, *, sent=sent):
                sent.append(request)
                raise EIPTransportClosedError("private connection detail")

            computer_write_clipboard = computer_type_text

        monkeypatch.setattr(adapter, "session_client", lambda _, cls=Client: cls())
        provider = adapter.EIPComputerOperations(None, execution_id="desktop", generation="one")
        with pytest.raises(EnvironmentError) as caught:
            if clipboard:
                await provider.write_clipboard("private text")
            else:
                await provider.execute(ComputerTypeText(text="private text"))
        projection = caught.value.safe_projection()
        assert projection["retry_hint"] == "reconcile_first"
        assert projection["details"]["dispatch_stage"] == "unknown"
        assert "before repeating any side effect" in projection["details"]["hint"].lower()
        assert "private" not in str(projection)
        assert len(sent) == 1


async def test_host_admission_spans_dispatch_and_cannot_broaden_permissions():
    from contextlib import asynccontextmanager

    events = []
    deny = False

    @asynccontextmanager
    async def guard(action):
        events.append(("enter", action))
        if deny:
            raise EnvironmentError("Reserved by Host", code="environment_denied")
        try:
            yield
        finally:
            events.append(("exit", action))

    runtime, computer = mount(COMPUTER_ACTIONS, guard=guard)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        await environment.computer.describe()
        assert events == [("enter", EnvironmentAction.COMPUTER_DESCRIBE), ("exit", EnvironmentAction.COMPUTER_DESCRIBE)]
        deny = True
        with pytest.raises(EnvironmentError, match="Reserved by Host"):
            await environment.computer.execute(ComputerTypeText(text="blocked"))
        assert not computer.inputs
    events.clear()
    runtime, _ = mount(frozenset({EnvironmentAction.COMPUTER_OBSERVE}), guard=guard)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        with pytest.raises(EnvironmentError):
            await environment.computer.execute(ComputerTypeText(text="permission denied first"))
        assert not events


async def test_relative_coordinates_use_observation_geometry_for_all_pointer_actions():
    runtime, computer = mount(COMPUTER_ACTIONS)
    original = computer.observe
    width, height = 1280, 800

    async def observe(**kwargs):
        screenshot = await original(**kwargs)
        return ComputerScreenshot(
            screenshot.observation.model_copy(update={"width": width, "height": height}), screenshot.data
        )

    computer.observe = observe
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        tools = ComputerToolset(environment, coordinate_space="normalized_1000")
        assert (await tools.computer_describe())["coordinate_space"] == "normalized_1000"
        for width, height, x, y in ((1280, 800, 747, 528), (800, 1280, 467, 844), (1, 1, 0, 0)):
            image = await tools.computer_observe()
            assert image.return_value["coordinate_space"] == "normalized_1000"
            reference = image.return_value["observation_id"]
            point = ComputerPoint(x=584, y=660)
            expected = ComputerPoint(x=x, y=y)
            assert (await tools.computer_click(reference, point))["ok"]
            assert computer.inputs[-1].point == expected
            assert (await tools.computer_move(reference, point))["ok"]
            assert computer.inputs[-1].point == expected
            assert (await tools.computer_drag(reference, ComputerPoint(x=0, y=0), ComputerPoint(x=1000, y=1000)))["ok"]
            assert computer.inputs[-1].start == ComputerPoint(x=0, y=0)
            assert computer.inputs[-1].end == ComputerPoint(x=width - 1, y=height - 1)
            assert (await tools.computer_scroll(reference, point, delta_y=7, unit="steps"))["ok"]
            assert computer.inputs[-1].point == expected
            assert computer.inputs[-1].delta_y == 7 and computer.inputs[-1].unit == "steps"


async def test_relative_coordinate_rejection_and_reference_recovery_never_dispatch():
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(
        thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}
    ) as environment:
        tools = ComputerToolset(environment, coordinate_space="normalized_1000")
        reference = (await tools.computer_observe()).return_value["observation_id"]
        invalid = ComputerPoint(x=1001, y=500)
        for result in (
            await tools.computer_click(reference, invalid),
            await tools.computer_move(reference, invalid),
            await tools.computer_drag(reference, ComputerPoint(x=0, y=0), invalid),
            await tools.computer_scroll(reference, invalid),
        ):
            assert not result["ok"]
            assert result["error"]["details"]["dispatch_stage"] == "pre_dispatch"
        assert computer.inputs == []
        # A new Run cannot reuse an earlier Run's geometry, regardless of coordinate mode.
        new_tools = ComputerToolset(environment, coordinate_space="normalized_1000")
        assert not (await new_tools.computer_click(reference, ComputerPoint(x=500, y=500)))["ok"]
        assert computer.inputs == []
        pixels = ComputerToolset(environment)
        observed = await pixels.computer_observe()
        assert observed.return_value["coordinate_space"] == "pixels"
        assert (await pixels.computer_click(observed.return_value["observation_id"], ComputerPoint(x=500, y=400)))["ok"]
        assert computer.inputs[-1].point == ComputerPoint(x=500, y=400)


async def test_zoom_keeps_full_frame_reference_and_converts_exclusive_edges():
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        for mode, region, expected in (
            ("pixels", (320, 120, 640, 480), (320, 120, 640, 480)),
            ("normalized_1000", (501, 251, 1000, 1000), (320, 120, 640, 480)),
            ("normalized_1000", (0, 0, 1, 1), (0, 0, 1, 1)),
        ):
            tools = ComputerToolset(environment, coordinate_space=mode)
            reference = (await tools.computer_observe()).return_value["observation_id"]
            box = ComputerRegion(**dict(zip(("left", "top", "right", "bottom"), region, strict=True)))
            for _ in range(20):
                result = await tools.computer_zoom(reference, box)
                assert isinstance(result, ToolReturn)
                assert result.return_value["source_observation_id"] == reference
                assert "observation_id" not in result.return_value
                assert result.return_value["coordinate_space"] == mode
                assert tuple(result.return_value["region_pixels"].values()) == expected
                assert result.metadata == {"a13n.computer.screenshot": True}
                assert result.content[0].data == b"detail-image"
            assert len(tools._observations) == 1
            assert tuple(computer.zooms[-1][1].model_dump().values()) == expected
            clicked = await tools.computer_click(reference, ComputerPoint(x=100, y=100))
            assert clicked["ok"]
            assert computer.inputs[-1].point == (
                ComputerPoint(x=64, y=48) if mode == "normalized_1000" else ComputerPoint(x=100, y=100)
            )
            assert computer.inputs[-1].observation.width == 640
            assert computer.inputs[-1].observation.height == 480


async def test_unknown_region_field_rejects_zoom_before_dispatch():
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        reference = (await tools.computer_observe()).return_value["observation_id"]
        schema = tools.get_toolset().tools["computer_zoom"].function_schema
        region = {"left": 0, "top": 0, "right": 100, "bottom": 100}
        args = {"observation_id": reference, "region": {**region, "unknown": True}}
        with pytest.raises(ValidationError) as exc:
            await schema.call(schema.validator.validate_python(args), None)
        assert exc.value.errors()[0]["loc"] == ("region", "unknown")
        assert exc.value.errors()[0]["type"] == "extra_forbidden"
        assert not computer.zooms

        args["region"] = region
        result = await schema.call(schema.validator.validate_python(args), None)
        assert isinstance(result, ToolReturn)
        assert len(computer.zooms) == 1


async def test_zoom_permission_binding_and_invalid_regions_reject_before_provider():
    region = ComputerRegion(left=0, top=0, right=640, bottom=480)
    runtime, computer = mount(frozenset({EnvironmentAction.COMPUTER_OBSERVE}))
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        reference = (await tools.computer_observe()).return_value["observation_id"]
        assert "computer_zoom" not in tools.get_toolset().tools
        assert not (await tools.computer_zoom(reference, region))["ok"]
        assert not computer.zooms
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment, coordinate_space="normalized_1000")
        reference = (await tools.computer_observe()).return_value["observation_id"]
        assert not (await tools.computer_zoom(reference, ComputerRegion(left=0, top=0, right=1001, bottom=1)))["ok"]
        assert not (await tools.computer_zoom(reference, ComputerRegion(left=1, top=0, right=1, bottom=1)))["ok"]
        observation = tools._observations[reference]
        for update in ({"execution_id": "missing"}, {"observed_generation": "old"}):
            with pytest.raises(EnvironmentError):
                await environment.computer.zoom(observation.model_copy(update=update), region)
        with pytest.raises(EnvironmentError):
            await environment.computer.zoom(observation, region, max_dimension=2049)
        assert not computer.zooms
        assert not (await ComputerToolset(environment).computer_zoom(reference, region))["ok"]


async def test_eip_zoom_round_trips_the_region_through_the_provider():
    from types import SimpleNamespace

    from a13n_envd_client.eip import v1 as eip
    from a13n_harness.providers.environment.eip.computer import EIPComputerOperations

    captured_at = datetime.now(UTC)
    observation = ComputerObservation(
        execution_id="desktop",
        observed_generation="one",
        observation_id="obs-one",
        target_id="display-one",
        width=100,
        height=100,
        mime_type="image/jpeg",
        captured_at=captured_at,
    )
    region = ComputerRegion(left=10, top=20, right=30, bottom=50)

    @asynccontextmanager
    async def zoom_computer(*, observation_id, region, max_dimension):
        assert observation_id == observation.observation_id
        assert region == eip.ComputerRegion(left=10, top=20, right=30, bottom=50)
        assert max_dimension == 1280
        image = eip.ComputerZoomImage(
            source_observation_id=observation_id,
            target_id=observation.target_id,
            source_width=100,
            source_height=100,
            region=region,
            image_width=20,
            image_height=30,
            mime_type="image/jpeg",
            captured_at=captured_at,
        )

        async def chunks():
            yield b"detail-image"

        yield _ZoomReader(image, chunks())

    class _ZoomReader:
        def __init__(self, image, chunks):
            self.opened = SimpleNamespace(image=image, size_bytes=len(b"detail-image"))
            self._chunks = chunks

        def __aiter__(self):
            return self._chunks

    provider = EIPComputerOperations(
        SimpleNamespace(zoom_computer=zoom_computer), execution_id="desktop", generation="one"
    )
    zoom = await provider.zoom(observation, region)
    assert zoom.image.region == region
    assert zoom.data == b"detail-image"


def test_eip_zoom_advertisement_requires_exact_method_and_reader_cleanup():
    from types import SimpleNamespace

    from a13n_envd_client.eip import v1 as eip
    from a13n_envd_client.transport import MIN_RESPONSE_BYTES, MIN_TRANSFER_FRAME_BYTES, EffectiveLimits
    from a13n_harness.providers.environment.eip.binding import EIPEnvironmentSession, _convert_descriptor

    for methods, expected in (
        (("computer.observe", "computer.close_observation"), {EnvironmentAction.COMPUTER_OBSERVE}),
        (("computer.zoom",), set()),
        (("computer.read_clipboard",), {EnvironmentAction.COMPUTER_READ_CLIPBOARD}),
        (("computer.write_clipboard",), {EnvironmentAction.COMPUTER_WRITE_CLIPBOARD}),
        (("computer.zoom", "computer.close_observation"), {EnvironmentAction.COMPUTER_ZOOM}),
        (
            ("computer.observe", "computer.zoom", "computer.close_observation"),
            {EnvironmentAction.COMPUTER_OBSERVE, EnvironmentAction.COMPUTER_ZOOM},
        ),
    ):
        for path_style in ("posix", "windows"):
            descriptor = eip.SessionDescriptor(
                boundary=eip.ExecutionBoundary.model_validate(
                    {
                        "sandbox": {"mode": "disabled"},
                        "egress": "inherit",
                        "privilege_gain_blocked": False,
                        "backend": "native",
                        "policy_digest": "a" * 64,
                    }
                ),
                device_id="device-zoom",
                session_id="ses-zoom",
                path_style=eip.PathStyle(path_style),
                system_info=eip.SystemInfo(
                    os=eip.OperatingSystem.WINDOWS if path_style == "windows" else eip.OperatingSystem.LINUX
                ),
                owner_epoch=1,
                generation=1,
                working_directory="/C:/" if path_style == "windows" else "/",
                lifecycle=eip.SessionLifecyclePolicy(idle_timeout_ms=30000),
                available_methods=methods,
                limits=eip.EIPLimits(
                    max_request_bytes=1024,
                    max_response_bytes=MIN_RESPONSE_BYTES,
                    max_concurrent_operations=4,
                    max_processes=1,
                    max_operation_duration_ms=1000,
                    max_output_preview_bytes=1,
                    max_output_bytes_per_stream=1,
                    max_transfer_frame_bytes=MIN_TRANSFER_FRAME_BYTES,
                    max_concurrent_file_transfers=2,
                    max_file_transfer_bytes=1024,
                    max_file_bytes=1024,
                ),
                execution_features=eip.ExecutionFeatures(
                    process_count_limit=False,
                    memory_bytes_limit=False,
                    cpu_time_limit=False,
                    signal_interrupt=False,
                    signal_terminate=False,
                ),
            )
            session = SimpleNamespace(
                descriptor=descriptor,
                effective_limits=EffectiveLimits(
                    descriptor.limits.max_request_bytes,
                    descriptor.limits.max_response_bytes,
                    descriptor.limits.max_transfer_frame_bytes,
                ),
            )
            assert _convert_descriptor(session).permissions.operations == expected
            adapter = EIPEnvironmentSession(
                session=session,
                provider_key="http_envd",
                environment_id="env-test",
                execution_id="exec-test",
            )
            assert adapter.descriptor.environment_case_sensitive == (path_style == "posix")


async def test_clipboard_permissions_are_independent_and_empty_text_is_content():
    read = EnvironmentAction.COMPUTER_READ_CLIPBOARD
    write = EnvironmentAction.COMPUTER_WRITE_CLIPBOARD
    runtime, computer = mount(frozenset({read, write}))
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        assert set(tools.get_toolset().tools) == {"computer_read_clipboard", "computer_write_clipboard"}
        assert await tools.computer_read_clipboard() == {"ok": True, "status": "no_content"}
        assert (await tools.computer_write_clipboard(""))["ok"]
        assert await tools.computer_read_clipboard() == {"ok": True, "status": "text", "text": ""}
        assert computer.inputs == []
    runtime, _ = mount(frozenset({read}))
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        assert set(tools.get_toolset().tools) == {"computer_read_clipboard"}
        assert (await tools.computer_write_clipboard("blocked"))["error"]["code"] == "environment_denied"


async def test_clipboard_invalid_text_is_rejected_before_provider():
    runtime, computer = mount(COMPUTER_ACTIONS)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        for text in ("é" * 8193, "bad\0text", "\ud800"):
            result = await tools.computer_write_clipboard(text)
            assert result["error"]["code"] == "environment_request_invalid"
            assert result["error"]["details"]["dispatch_stage"] == "pre_dispatch"
            assert computer.clipboard is None


async def test_clipboard_uncertainty_reaches_operation_guard():
    from contextlib import asynccontextmanager

    failures = []

    @asynccontextmanager
    async def guard(request):
        try:
            yield
        except EnvironmentError as error:
            failures.append(error)
            raise

    runtime, computer = mount(COMPUTER_ACTIONS, guard=guard)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        tools = ComputerToolset(environment)
        for effect, cleanup in (("partial", True), ("unknown", True), ("executed", False)):
            computer.clipboard_effect = effect
            computer.clipboard_cleanup = cleanup
            result = await tools.computer_write_clipboard("new text")
            assert not result["ok"]
            assert failures[-1].details["dispatch_stage"] == "dispatched"
            assert failures[-1].details["effect"] == effect
            assert failures[-1].details["cleanup_complete"] == cleanup


@pytest.mark.parametrize("mode", ["pixels", "normalized_1000"])
async def test_computer_capture_preserves_pixel_geometry_only_in_pixel_mode(monkeypatch, mode):
    from io import BytesIO

    from a13n_harness.filters.image import ImageFilterCapability
    from a13n_harness.image_input import ImageInputPolicy
    from PIL import Image
    from pydantic_ai import BinaryContent
    from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart
    from pydantic_ai.models.test import TestModel

    runtime, computer = mount(COMPUTER_ACTIONS)
    original = computer.observe
    data = BytesIO()
    with Image.new("RGB", (100, 280), "red") as image:
        image.save(data, "PNG")

    async def capture(**kwargs):
        result = await original(**kwargs)
        return replace(
            result,
            data=data.getvalue(),
            observation=result.observation.model_copy(
                update={"width": 100, "height": 280},
            ),
        )

    monkeypatch.setattr(computer, "observe", capture)
    async with runtime.bind(thread_id="t", run_id="r", instance=_instance(), host_refs={}) as environment:
        result = await ComputerToolset(environment, coordinate_space=mode).computer_observe()
    assert isinstance(result, ToolReturn)
    assert result.metadata["a13n.computer.screenshot"] is True
    assert result.metadata.get("a13n.image.geometry") == ("pixel" if mode == "pixels" else None)
    history = [
        ModelRequest(
            parts=[
                ToolReturnPart("computer_observe", result.return_value, metadata=result.metadata),
                UserPromptPart(result.content),
            ]
        )
    ]
    filter = ImageFilterCapability(ImageInputPolicy(image_split_max_height=100, image_split_overlap=0))
    projected = await filter.project_for_model(history, TestModel())
    images = projected[0].parts[-1].content
    assert all(isinstance(item, BinaryContent) for item in images)
    if mode == "pixels":
        assert images == result.content
        for policy in [ImageInputPolicy(max_image_dimension=140), ImageInputPolicy(max_image_bytes=64)]:
            projected = await ImageFilterCapability(policy).project_for_model(history, TestModel())
            (reminder,) = projected[0].parts[-1].content
            assert reminder.startswith("<system-reminder>") and "smaller max_dimension" in reminder
            assert history[0].parts[-1].content == result.content
    else:
        assert len(images) == 3
