"""Deterministic Device browser control-plane and transport failures."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from a13n_envd_client import EIPClientError, EIPDeviceConnection, EIPHttpAdmissionError
from a13n_envd_client.browser import CdpTunnelError
from a13n_envd_client.eip.v1.models import BrowserState
from a13n_harness.capabilities.browser import BrowserError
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
        retained = None if self.state.phase == "prepared" else "first"
        self.state = self.state.model_copy(update={"retained_slot": retained, "phase": "opening", "reason": None})
        pending = await self.browsers.claim("device", "digest", tunnel_token)
        assert pending is not None and pending.slot == expected_slot
        self.pending = pending
        self.transport = SimpleNamespace(close=AsyncMock(), close_code=1006)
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

    async def connect(*args, **kwargs):
        return SimpleNamespace(connected=True, close=AsyncMock(), scopes=set(), pages={})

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
    peer.drop()
    peer.error = EIPClientError()
    await peer.disconnect()
    assert len(peer.opens) == 7
    assert delays == pytest.approx([0.5, 1, 2, 4, 8], rel=0.101)
    status = await browsers.describe("device")
    assert status.resumable and not status.auto_reconnect and status.reason == "timeout"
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
    with pytest.raises(BrowserError, match="interrupted"):
        await caller


async def test_browser_without_root_sessions_remains_usable_but_cannot_resume(recovery):
    browsers, _ = recovery
    peer = Peer(browsers)
    await peer.start()
    peer.state = peer.state.model_copy(update={"phase": "connected", "retained_slot": None})
    assert (await browsers.describe("device")).phase == "connected"
    await browsers.disconnected(peer.carrier)
    assert not browsers.snapshot("device").auto_reconnect


async def test_interrupted_first_scope_cannot_follow_a_later_carrier(recovery):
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
    with pytest.raises(BrowserError, match="interrupted"):
        await binding._scope()
    await loss
    replacement = Peer(browsers)
    replacement.drop("carrier_lost")
    await browsers.attach(replacement.carrier)
    assert await replacement.settle()
    assert "Start a new Run" in binding.status()
    with pytest.raises(BrowserError, match="Start a new Run"):
        await binding._scope()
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
    peer.browser_describe = AsyncMock(
        side_effect=[active] * 10 + [peer.state, peer.state.model_copy(update={"phase": "opening"})]
    )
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
