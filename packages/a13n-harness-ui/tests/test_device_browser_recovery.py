"""Deterministic Device browser control-plane and transport failures."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from a13n_envd_client import EIPClientError, EIPDeviceConnection, EIPHttpAdmissionError
from a13n_envd_client.browser import CdpTunnelError
from a13n_envd_client.eip.v1.models import BrowserState
from a13n_harness.capabilities.browser import BrowserError, BrowserRuntimeChanged
from a13n_harness.capabilities.browser.actions import LoadCondition
from a13n_harness_ui import device_browser as browser
from a13n_harness_ui.device_browser import (
    BrowserStopAction,
    DeviceBrowserCarrier,
    DeviceBrowserError,
    DeviceBrowserPrepare,
    DeviceBrowsers,
)
from a13n_harness_ui.device_transport import DeviceWebSocket
from starlette.websockets import WebSocket, WebSocketDisconnect

pytestmark = pytest.mark.anyio


class Peer:
    is_closed = False

    def __init__(self, browsers, *, generation=1, mode="attach"):
        self.browsers = browsers
        self.descriptor = SimpleNamespace(
            device_id="native",
            generation=generation,
            available_methods={"browser.describe", "browser.open_resumable_cdp"},
        )
        self.state = BrowserState.model_validate(
            dict(
                device_id="native",
                generation=generation,
                policy="auto",
                channel="chrome",
                phase="idle",
                slot="first",
                mode=mode,
            )
        )
        self.opens = []
        self.stops = []
        self.prepares = 0
        self.transient = []
        self.error = None
        self.root_sessions = True
        self.targets = {"owned", "selected", "foreign"}
        self.carrier = DeviceBrowserCarrier(
            "device", "digest", cast(EIPDeviceConnection, self), lambda: True, revision="rev"
        )

    async def browser_describe(self):
        if self.transient:
            return self.state.model_copy(update={"phase": self.transient.pop(0), "retained_slot": None})
        return self.state

    async def browser_prepare(self, expected_slot, *, mode):
        self.prepares += 1
        self.state = self.state.model_copy(update={"phase": "prepared"})
        return self.state

    async def browser_stop(self, expected_slot, *, action):
        self.stops.append((expected_slot, action))
        self.drop(reason=None, retained=None)
        return self.state

    def drop(self, reason="timeout", retained="first"):
        self.state = self.state.model_copy(
            update={"slot": "rotated", "retained_slot": retained, "phase": "disconnected", "reason": reason}
        )

    async def browser_open_resumable_cdp(self, expected_slot, *, tunnel_token, continuity_key):
        self.opens.append((expected_slot, tunnel_token, continuity_key))
        if self.error:
            raise self.error
        retained = self.state.retained_slot if self.state.phase != "prepared" else None
        self.state = self.state.model_copy(update={"retained_slot": retained, "phase": "opening", "reason": None})
        pending = await self.browsers.claim("device", "digest", tunnel_token)
        assert pending is not None and pending.slot == expected_slot
        self.pending = pending

        def verify():
            self.state = self.state.model_copy(
                update={
                    "phase": "connected",
                    "retained_slot": (retained or expected_slot) if self.root_sessions else None,
                }
            )

        async def send(method):
            assert method == "Target.getTargets"
            return {"targetInfos": [{"targetId": target, "type": "page"} for target in self.targets]}

        self.transport = SimpleNamespace(close=AsyncMock(), close_code=1006, verify=verify, send=send)
        assert self.browsers.activate(pending, self.transport)
        return self.state

    async def settle(self):
        task = self.carrier.task
        assert task is not None
        return await task

    async def start(self):
        await self.browsers.attach(self.carrier)
        await self.browsers.prepare("device", DeviceBrowserPrepare())
        assert await self.settle()
        assert self.browsers.snapshot("device").phase == "connected"

    async def disconnect(self):
        await self.browsers.tunnel_closed(self.pending, self.transport)
        await self.settle()


@pytest.fixture
def recovery(monkeypatch):
    delays = []

    async def sleep(delay):
        delays.append(delay)

    async def connect(transport, **kwargs):
        transport.verify()
        return SimpleNamespace(
            connected=True,
            close=AsyncMock(),
            scopes=set(),
            pages={},
            owners={},
            send=transport.send,
        )

    monkeypatch.setattr(browser, "_resumable_client_available", lambda: True)
    monkeypatch.setattr(browser.Chromium, "from_transport", connect)
    return DeviceBrowsers(clock=lambda: sum(delays), sleep=sleep), delays


@pytest.mark.parametrize("mode", ["attach", "managed"])
async def test_tunnel_reconnects_in_background_then_follows_a_matching_carrier(recovery, mode):
    browsers, delays = recovery
    peer = Peer(browsers, mode=mode)
    await peer.start()
    initial = peer.carrier.chromium
    peer.drop()
    peer.transient = ["connected", "stopping"]
    await peer.disconnect()
    assert delays == [0.5, 0.5]
    assert peer.carrier.chromium and peer.carrier.chromium is not initial
    assert peer.prepares == 1 and not peer.stops
    first, retry = peer.opens
    assert retry[0] == "rotated" and first[1] != retry[1] and first[2] == retry[2]
    assert len(first[2]) == 43 and first[2] not in browsers.snapshot("device").model_dump_json()
    unused = browsers.binding("device", "unused").backend
    await browsers.disconnected(peer.carrier)
    assert browsers.snapshot("device").auto_reconnect
    other = Peer(browsers, mode=mode)
    other.drop("carrier_lost")
    await browsers.attach(other.carrier)
    assert await other.settle()
    assert other.opens[0][2] == first[2] and other.prepares == 0
    assert (await unused._scope()).browser is other.carrier.chromium
    await browsers.close()


async def test_exhaustion_requires_owner_reconnect_without_reprepare(recovery):
    browsers, delays = recovery
    peer = Peer(browsers)
    await peer.start()
    binding = browsers.binding("device", "thread").backend
    await binding._scope()
    peer.drop()
    peer.error = EIPClientError()
    await peer.disconnect()
    assert len(peer.opens) == 7
    assert delays == pytest.approx([0.5, 1, 2, 4, 8], rel=0.101)
    status = await browsers.describe("device")
    assert status.resumable and not status.auto_reconnect and status.reason == "timeout"
    assert peer.carrier.owner.retained and peer.carrier.owner.key
    assert "Reconnect, Retry, or Switch Mode" in binding.status()
    with pytest.raises(DeviceBrowserError, match="Reconnect, Retry, or Switch Mode"):
        await binding._scope()
    with pytest.raises(DeviceBrowserError):
        await browsers.prepare("device", DeviceBrowserPrepare())
    peer.error = None
    assert (await browsers.prepare("device", DeviceBrowserPrepare(action="reconnect"))).auto_reconnect
    assert await peer.settle()
    assert peer.prepares == 1 and len(peer.opens) == 8 and not peer.stops
    await browsers.close()


@pytest.mark.parametrize(
    "reason, retained",
    [
        ("local_closed", None),
        ("timeout", "other"),
        ("carrier_lost", None),
        ("approval_rejected", None),
        ("approval_timeout", None),
        ("protocol_error", "first"),
        ("unauthorized", None),
    ],
)
async def test_loss_of_authority_does_not_reconnect(recovery, reason, retained):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    peer.drop(reason, retained)
    await peer.disconnect()
    status = browsers.snapshot("device")
    assert status.reason == reason and not status.auto_reconnect and not status.resumable
    assert len(peer.opens) == 1
    with pytest.raises(DeviceBrowserError):
        await browsers.prepare("device", DeviceBrowserPrepare(action="reconnect"))


@pytest.mark.parametrize("code", [401, 403])
async def test_authorization_failure_is_final(recovery, code):
    browsers, delays = recovery
    peer = Peer(browsers)
    await peer.start()
    peer.drop()
    peer.error = EIPHttpAdmissionError(code)
    await peer.disconnect()
    assert not delays and browsers.snapshot("device").reason == "unauthorized"


@pytest.mark.parametrize("cause", ["offline_cancel", "restart", "generation", "revision", "credential"])
async def test_orphan_is_disconnected_never_adopted(recovery, cause):
    browsers, _ = recovery
    old = Peer(browsers)
    await old.start()
    unused = browsers.binding("device", "unused").backend
    await browsers.disconnected(old.carrier)
    if cause == "offline_cancel":
        status = await browsers.stop("device", BrowserStopAction.DISCONNECT)
        assert status.disconnect_pending and not status.auto_reconnect
    elif cause == "restart":
        await browsers.close()
        browsers = DeviceBrowsers()
    peer = Peer(browsers, generation=2 if cause == "generation" else 1)
    if cause == "revision":
        peer.carrier.revision = "other"
    if cause == "credential":
        peer.carrier.credential_digest = "changed"
    peer.drop("carrier_lost")
    await browsers.attach(peer.carrier)
    await peer.settle()
    assert peer.stops == [("rotated", "disconnect")] and not peer.opens and not peer.prepares
    assert not browsers.snapshot("device").disconnect_pending
    with pytest.raises(BrowserError, match="Start a new Run"):
        await unused._scope()


@pytest.mark.parametrize("phase", ["opening", "connected", "stopping"])
async def test_unowned_active_prepare_reply_is_recoverable(recovery, phase):
    browsers, _ = recovery
    peer = Peer(browsers)
    await browsers.attach(peer.carrier)
    peer.browser_prepare = AsyncMock(return_value=peer.state.model_copy(update={"phase": phase}))
    await browsers.prepare("device", DeviceBrowserPrepare())
    await peer.settle()
    assert browsers.snapshot("device").phase == "failed"


async def test_carrier_lost_mid_stop_cannot_leave_stopping_cached(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()

    async def lose_carrier(*args, **kwargs):
        assert browsers.snapshot("device").phase == "stopping"
        await browsers.disconnected(peer.carrier)
        raise EIPClientError()

    peer.drop()
    peer.browser_stop = lose_carrier
    with pytest.raises(DeviceBrowserError):
        await browsers.stop("device", BrowserStopAction.STOP)
    other = Peer(browsers)
    other.drop("carrier_lost")
    await browsers.attach(other.carrier)
    await other.settle()
    assert browsers.snapshot("device").phase == "disconnected"
    assert not other.opens and other.stops == [("rotated", "disconnect")]


@pytest.mark.parametrize("code", [1000, 1002, 1007, 1008, 1009, 1011, 1013])
@pytest.mark.parametrize("exception", [True, False])
async def test_asgi_tunnel_preserves_peer_close_code(code, exception):
    receive = (
        AsyncMock(side_effect=WebSocketDisconnect(code))
        if exception
        else AsyncMock(return_value={"type": "websocket.disconnect", "code": code})
    )
    socket = WebSocket(
        {"type": "websocket"}, receive=AsyncMock(return_value={"type": "websocket.connect"}), send=AsyncMock()
    )
    await socket.accept()
    socket.receive = receive
    transport = DeviceWebSocket(socket).cdp_transport()
    with pytest.raises(CdpTunnelError) as error:
        await transport.recv()
    assert transport.close_code == error.value.close_code == code


async def test_stop_waits_for_slot_rotation_and_fences_unused_authorized_binding(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    unused = browsers.binding("device", "unused").backend
    peer.transient = ["connected", "stopping"]
    peer.drop()
    await browsers.stop("device", BrowserStopAction.DISCONNECT)
    assert peer.stops == [("rotated", "disconnect")]
    await browsers.prepare("device", DeviceBrowserPrepare(action="retry"))
    assert await peer.settle()
    with pytest.raises(BrowserError, match="Start a new Run"):
        await unused._scope()
    await browsers.close()


async def test_carrier_loss_during_inspection_does_not_cancel_tool_caller(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    entered = asyncio.Event()

    async def describe():
        entered.set()
        await asyncio.Future()

    peer.browser_describe = describe
    await browsers.attach(peer.carrier)
    backend = browsers.binding("device", "thread").backend
    caller = asyncio.create_task(backend.tabs("list"))
    await entered.wait()
    assert peer.carrier.command.locked()
    await browsers.disconnected(peer.carrier)
    with pytest.raises(BrowserError, match="Start a new Run"):
        await caller


async def test_browser_without_root_sessions_remains_usable_but_cannot_resume(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    peer.root_sessions = False
    await peer.start()
    assert (await browsers.describe("device")).phase == "connected"
    await browsers.disconnected(peer.carrier)
    assert not browsers.snapshot("device").auto_reconnect


async def test_unused_scope_waiting_for_recovery_can_follow_a_later_matching_carrier(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    binding = browsers.binding("device", "attempted").backend
    await browsers.disconnected(peer.carrier)
    recovering = Peer(browsers)
    recovering.drop("carrier_lost")
    entered = asyncio.Event()

    async def stall(*args, **kwargs):
        entered.set()
        await asyncio.Future()

    async def disconnect():
        await entered.wait()
        await browsers.disconnected(recovering.carrier)

    recovering.browser_open_resumable_cdp = stall
    await browsers.attach(recovering.carrier)
    loss = asyncio.create_task(disconnect())
    with pytest.raises(DeviceBrowserError, match="temporarily unavailable"):
        await binding._scope()
    await loss
    replacement = Peer(browsers)
    replacement.drop("carrier_lost")
    await browsers.attach(replacement.carrier)
    assert await replacement.settle()
    assert (await binding._scope()).browser is replacement.carrier.chromium
    await browsers.close()


@pytest.mark.parametrize("offline", [False, True])
async def test_disconnect_waits_for_slow_detach_and_releases_rotated_slot(recovery, offline):
    browsers, delays = recovery
    peer = Peer(browsers)
    await peer.start()
    if offline:
        await browsers.disconnected(peer.carrier)
        assert (await browsers.stop("device", BrowserStopAction.DISCONNECT)).disconnect_pending
        peer = Peer(browsers)
    peer.drop("carrier_lost")
    peer.transient = ["stopping"] * 24
    if offline:
        await browsers.attach(peer.carrier)
        await peer.settle()
    else:
        await browsers.stop("device", BrowserStopAction.DISCONNECT)
    assert sum(delays) == 12
    assert peer.stops == [("rotated", "disconnect")]
    assert not browsers.snapshot("device").disconnect_pending


async def test_offline_disconnect_timeout_keeps_cleanup_pending(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    await browsers.disconnected(peer.carrier)
    await browsers.stop("device", BrowserStopAction.DISCONNECT)
    replacement = Peer(browsers)
    replacement.transient = ["stopping"] * 40
    await browsers.attach(replacement.carrier)
    await replacement.settle()
    assert browsers.snapshot("device").disconnect_pending
    assert not replacement.stops


@pytest.mark.parametrize("fallback", ["no_endpoint", "no_listener"])
async def test_managed_fallback_reason_during_close_is_not_a_recovery_failure(recovery, fallback):
    browsers, _ = recovery
    peer = Peer(browsers, mode="managed")
    await peer.start()
    peer.drop("tunnel_closed")
    active = peer.state.model_copy(update={"phase": "connected", "reason": fallback})
    transitions = [active] * 10
    describe = peer.browser_describe

    async def delayed_describe():
        return transitions.pop() if transitions else await describe()

    peer.browser_describe = delayed_describe
    await peer.disconnect()
    assert browsers.snapshot("device").phase == "connected"
    assert peer.prepares == 1 and len(peer.opens) == 2 and peer.opens[0][2] == peer.opens[1][2]
    await browsers.close()


@pytest.mark.parametrize("retained", ["first", "unrelated"])
async def test_failed_initial_verification_releases_only_its_own_retained_socket(recovery, monkeypatch, retained):
    browsers, _ = recovery
    peer = Peer(browsers)

    async def fail_verification(transport, **kwargs):
        peer.drop("tunnel_closed", retained)
        peer.transient = ["stopping"] * 10
        await browsers.tunnel_closed(peer.pending, transport)
        raise BrowserError("CDP verification failed")

    monkeypatch.setattr(browser.Chromium, "from_transport", fail_verification)
    await browsers.attach(peer.carrier)
    await browsers.prepare("device", DeviceBrowserPrepare())
    assert await peer.settle() is None
    if peer.carrier.task is not None:
        await peer.settle()
    assert peer.stops == ([("rotated", "disconnect")] if retained == "first" else [])
    status = browsers.snapshot("device")
    assert status.phase == "failed" and not status.auto_reconnect and not status.resumable
    assert peer.prepares == len(peer.opens) == 1


async def test_unused_run_can_retry_while_offline_and_wait_for_single_flight(recovery, monkeypatch):
    browsers, _ = recovery
    initial = Peer(browsers)
    await initial.start()
    binding = browsers.binding("device", "unused").backend
    await browsers.disconnected(initial.carrier)
    assert "device_offline" in binding.status() and "Start a new Run" not in binding.status()
    with pytest.raises(DeviceBrowserError, match="temporarily unavailable"):
        await binding._scope()

    resumed = Peer(browsers)
    resumed.drop("carrier_lost")
    entered, release = asyncio.Event(), asyncio.Event()
    open_cdp = resumed.browser_open_resumable_cdp

    async def resume(*args, **kwargs):
        entered.set()
        await release.wait()
        return await open_cdp(*args, **kwargs)

    resumed.browser_open_resumable_cdp = resume
    await browsers.attach(resumed.carrier)
    await entered.wait()
    reconcile = resumed.carrier.task
    monkeypatch.setattr(browser, "_RUN_RECONNECT_TIMEOUT", 0.01)
    with pytest.raises(DeviceBrowserError, match="temporarily unavailable"):
        await binding._scope()
    assert resumed.carrier.task is reconcile and not reconcile.done()
    release.set()
    assert await reconcile
    assert (await binding._scope()).browser is resumed.carrier.chromium
    assert not resumed.prepares and len(resumed.opens) == 1
    await browsers.close()


@pytest.mark.parametrize("layer", ["cdp", "eip"])
@pytest.mark.parametrize("selected_survives", [True, False])
async def test_used_run_restores_only_live_exact_targets_and_fences_concurrent_references(
    recovery, layer, selected_survives
):
    browsers, _ = recovery
    initial = Peer(browsers)
    await initial.start()
    binding = browsers.binding("device", "used").backend
    other_binding = browsers.binding("device", "other").backend
    old = await binding._scope()
    other = await other_binding._scope()
    old.restore_targets(owned=frozenset({"owned", "gone"}), selected="selected", live={"owned", "gone", "selected"})
    other.restore_targets(owned=frozenset({"foreign"}), selected=None, live={"foreign"})
    old_epoch = binding.reference_scope.epoch

    if layer == "eip":
        await browsers.disconnected(initial.carrier)
        with pytest.raises(DeviceBrowserError, match="temporarily unavailable"):
            await binding._scope()
        resumed = Peer(browsers)
        resumed.drop("carrier_lost")
    else:
        resumed = initial
        resumed.drop("timeout")
    if not selected_survives:
        resumed.targets.remove("selected")
    if layer == "eip":
        await browsers.attach(resumed.carrier)
        assert await resumed.settle()
    else:
        await resumed.disconnect()
    assert resumed.prepares == int(layer == "cdp")
    assert resumed.carrier.owner.last_disconnect.reason == ("carrier_lost" if layer == "eip" else "tunnel_closed")

    async def stale_call():
        with binding.reference_scope.expect(old_epoch), pytest.raises(BrowserRuntimeChanged) as error:
            await binding._scope()
        assert error.value.dispatch == "not_dispatched"

    await asyncio.gather(stale_call(), stale_call())
    assert binding.reference_scope.epoch == old_epoch + 1
    fresh = await binding._scope()
    assert fresh is not old and fresh.browser is resumed.carrier.chromium
    assert fresh.targets == {"owned"}
    assert fresh.selected_target == ("selected" if selected_survives else None)
    assert resumed.carrier.scopes["other"].targets == {"foreign"}
    await browsers.close()


@pytest.mark.parametrize("boundary", ["stop", "generation", "chrome_exit", "retained_slot"])
async def test_used_run_requires_new_run_after_authority_loss(recovery, boundary):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    binding = browsers.binding("device", "used").backend
    await binding._scope()
    if boundary == "generation":
        await browsers.disconnected(peer.carrier)
        changed = Peer(browsers, generation=2)
        await browsers.attach(changed.carrier)
        await changed.settle()
        assert not changed.opens and not changed.prepares
    elif boundary == "stop":
        peer.drop()
        await browsers.stop("device", BrowserStopAction.DISCONNECT)
    else:
        peer.drop("local_closed" if boundary == "chrome_exit" else "timeout", None)
        await peer.disconnect()
    with pytest.raises(BrowserError, match="Start a new Run"):
        await binding._scope()
    assert len(peer.opens) == 1 and peer.prepares == 1
    await browsers.close()


async def test_reconnect_diagnostics_keep_only_safe_fields_after_success(recovery, caplog):
    browsers, _ = recovery
    peer = Peer(browsers)
    with caplog.at_level("INFO", logger=browser.__name__):
        await peer.start()
        peer.drop()
        peer.transport.timeout_kind = "assembly"
        peer.transport.exception_type = "TimeoutError"
        await browsers.tunnel_closed(peer.pending, peer.transport, 1011, initiator="host")
        assert await peer.settle()
    diagnostic = peer.carrier.owner.last_disconnect
    assert diagnostic is not None
    assert (diagnostic.close_code, diagnostic.reason, diagnostic.timeout_kind) == (1011, "timeout", "assembly")
    (disconnect,) = [record for record in caplog.records if record.msg == "device_browser_disconnect"]
    assert disconnect.device_id == "device" and disconnect.generation == 1
    assert disconnect.session_id == diagnostic.session_id
    assert disconnect.exception_type == "TimeoutError" and disconnect.close_initiator == "host"
    assert all(secret not in repr(vars(disconnect)) for _, token, key in peer.opens for secret in (token, key))
    assert any(getattr(record, "outcome", None) == "resumed" for record in caplog.records)
    await browsers.close()


async def test_interrupted_initial_open_cannot_bind_to_an_orphaned_socket(recovery):
    browsers, _ = recovery
    initial = Peer(browsers)
    entered = asyncio.Event()

    async def stalled_open(*args, **kwargs):
        entered.set()
        await asyncio.Future()

    initial.browser_open_resumable_cdp = stalled_open
    await browsers.attach(initial.carrier)
    binding = browsers.binding("device", "cold").backend
    opening = asyncio.create_task(binding._scope())
    await entered.wait()
    await browsers.disconnected(initial.carrier)
    with pytest.raises(BrowserError, match="Start a new Run"):
        await opening

    orphan = Peer(browsers)
    orphan.drop("carrier_lost")
    await browsers.attach(orphan.carrier)
    await orphan.settle()
    assert orphan.stops == [("rotated", "disconnect")] and not orphan.opens and not orphan.prepares
    with pytest.raises(BrowserError, match="Start a new Run"):
        await binding._scope()
    await browsers.close()


async def test_unused_cold_binding_can_start_only_after_matching_carrier_returns(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    await browsers.attach(peer.carrier)
    await peer.settle()  # Initial inspection does not prepare Chrome.
    binding = browsers.binding("device", "cold").backend
    assert binding.status().startswith("lazy")
    await browsers.disconnected(peer.carrier)
    assert "device_offline" in binding.status() and "Start a new Run" not in binding.status()
    with pytest.raises(DeviceBrowserError, match="temporarily unavailable"):
        await binding._scope()
    assert not peer.opens and not peer.prepares

    returned = Peer(browsers)
    await browsers.attach(returned.carrier)
    await returned.settle()
    assert binding.status().startswith("lazy")
    assert (await binding._scope()).browser is returned.carrier.chromium
    assert returned.prepares == len(returned.opens) == 1
    await browsers.close()


@pytest.mark.parametrize("operation,argument", [("wait", LoadCondition(kind="load")), ("navigate", "about:blank")])
async def test_tool_timeout_covers_binding_lock_and_passes_only_remaining_budget(recovery, operation, argument):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    binding = browsers.binding("device", "thread").backend
    scope = await binding._scope()
    native = AsyncMock(return_value="settled")
    setattr(scope, operation, native)
    call = getattr(binding, operation)

    async with binding._lock, asyncio.timeout(1):
        result = await call(argument, timeout=0.01)
    assert json.loads(result) == {"verification": "timed_out", "dispatch": "not_dispatched"}
    native.assert_not_awaited()
    assert await call(argument, timeout=1) == "settled"
    assert 0 < native.await_args.kwargs["timeout"] < 1
    await browsers.close()


@pytest.mark.parametrize("operation,argument", [("wait", LoadCondition(kind="load")), ("navigate", "about:blank")])
async def test_tool_timeout_during_reconnect_does_not_cancel_shared_reconcile(recovery, operation, argument):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    binding = browsers.binding("device", "thread").backend
    await binding._scope()
    peer.drop()
    entered, release = asyncio.Event(), asyncio.Event()
    original_open = peer.browser_open_resumable_cdp

    async def resume(*args, **kwargs):
        entered.set()
        await release.wait()
        return await original_open(*args, **kwargs)

    peer.browser_open_resumable_cdp = resume
    await browsers.tunnel_closed(peer.pending, peer.transport)
    async with asyncio.timeout(1):
        await entered.wait()
        reconcile = peer.carrier.task
        assert reconcile is not None
        try:
            result = await getattr(binding, operation)(argument, timeout=0.01)
            assert json.loads(result) == {"verification": "timed_out", "dispatch": "not_dispatched"}
            assert peer.carrier.task is reconcile and not reconcile.done()
        finally:
            release.set()
        assert await reconcile is peer.carrier.chromium
    assert peer.prepares == 1 and len(peer.opens) == 2
    await browsers.close()
