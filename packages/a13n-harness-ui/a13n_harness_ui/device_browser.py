"""Process-local browser authority on authenticated reverse Device carriers."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache, partial
from importlib.util import find_spec
from time import monotonic
from typing import TYPE_CHECKING, Literal

from a13n_envd_client import EIPClientError, EIPDeviceConnection
from a13n_envd_client.eip.v1 import models as envd_models
from a13n_harness.capabilities.browser import BrowserBinding, BrowserError, BrowserQuery
from a13n_harness.capabilities.browser.cdp import Chromium
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend

from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.surfaces import SurfaceModel

if TYPE_CHECKING:
    from a13n_envd_client.browser import CdpTunnelTransport
    from a13n_envd_client.eip.v1.models import BrowserState

# The WebUI contract remains available before the Envd browser-capable client is released.
CDP_SUBPROTOCOL = "a13n.cdp.v1"
CDP_TUNNEL_TOKEN_HEADER = "X-A13n-Tunnel-Token"


class BrowserChannel(StrEnum):
    CHROME = "chrome"
    CHROME_BETA = "chrome-beta"
    CHROME_DEV = "chrome-dev"
    CHROME_CANARY = "chrome-canary"
    CHROMIUM = "chromium"
    EDGE = "edge"
    BRAVE = "brave"


class BrowserMode(StrEnum):
    ATTACH = "attach"
    MANAGED = "managed"


class BrowserPhase(StrEnum):
    IDLE = "idle"
    PREPARING = "preparing"
    AWAITING_APPROVAL = "awaiting_approval"
    LAUNCHING = "launching"
    PREPARED = "prepared"
    OPENING = "opening"
    CONNECTED = "connected"
    STOPPING = "stopping"
    STOPPED = "stopped"
    DISCONNECTED = "disconnected"
    FAILED = "failed"


class BrowserPolicy(StrEnum):
    OFF = "off"
    AUTO = "auto"
    ATTACH = "attach"
    MANAGED = "managed"


class BrowserStopAction(StrEnum):
    DISCONNECT = "disconnect"
    STOP = "stop"


_DEVICE_TOOLS = frozenset({"observe", "read", "navigate", "act", "wait", "tabs", "dialog", "screenshot", "js", "cdp"})
_PREPARING = {BrowserPhase.PREPARING, BrowserPhase.AWAITING_APPROVAL, BrowserPhase.LAUNCHING}
_TERMINAL = {BrowserPhase.FAILED, BrowserPhase.DISCONNECTED, BrowserPhase.STOPPED}
_RECOVERY_HINT = "Use the Device browser controls to Retry or Switch Mode."
_UPGRADE_HINT = "Upgrade a13n-envd-client to a version that supports Device browsers."
_STALE_BINDING = "This Run's Device browser binding is no longer valid. Start a new Run to use the browser."
_DEBUGGING_URL = "chrome://inspect/#remote-debugging"


class DeviceBrowserStatus(SurfaceModel):
    device_id: str
    online: bool
    browser_supported: bool
    policy: BrowserPolicy | None = None
    channel: BrowserChannel | None = None
    mode: BrowserMode | None = None
    phase: BrowserPhase
    reason: str | None = None
    browser_name: str | None = None
    guidance_url: str | None = None
    guidance: str | None = None
    human_control: Literal["none"] = "none"
    viewer: Literal["none"] = "none"
    host_files: Literal[False] = False


class DeviceBrowserPrepare(SurfaceModel):
    action: Literal["prepare", "retry", "switch"] = "prepare"
    mode: BrowserMode | None = None


class DeviceBrowserStop(SurfaceModel):
    action: BrowserStopAction


class DeviceBrowserError(HarnessUiError, BrowserError):
    pass


@dataclass(slots=True, eq=False)
class DeviceBrowserCarrier:
    device_id: str
    credential_digest: str = field(repr=False)
    connection: EIPDeviceConnection
    live: Callable[[], bool]
    state: BrowserState | None = None
    pending: PendingTunnel | None = None
    transport: CdpTunnelTransport | None = None
    chromium: Chromium | None = None
    scopes: dict[str, CdpBrowserBackend] = field(default_factory=dict)
    task: asyncio.Task[Chromium | None] | None = None
    command: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def advertises_browser(self) -> bool:
        return "browser.describe" in self.connection.descriptor.available_methods

    @property
    def supported(self) -> bool:
        return self.advertises_browser and _browser_client_available()


@dataclass(slots=True, eq=False, repr=False)
class PendingTunnel:
    carrier: DeviceBrowserCarrier
    slot: str
    generation: int
    token_digest: str
    expires: float
    accepted: asyncio.Future[CdpTunnelTransport]
    consumed: bool = False


class DeviceBrowsers:
    def __init__(self, *, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._carriers: dict[str, DeviceBrowserCarrier] = {}
        self._blocked: dict[str, tuple[BrowserPhase, str | None]] = {}
        self._requested_modes: dict[str, BrowserMode] = {}

    def connected(self, carrier: DeviceBrowserCarrier) -> bool:
        return self._carriers.get(carrier.device_id) is carrier and carrier.live() and not carrier.connection.is_closed

    def carrier(self, device_id: str) -> DeviceBrowserCarrier | None:
        carrier = self._carriers.get(device_id)
        return carrier if carrier is not None and self.connected(carrier) else None

    async def attach(self, carrier: DeviceBrowserCarrier) -> None:
        previous = self._carriers.get(carrier.device_id)
        self._carriers[carrier.device_id] = carrier
        if previous is not None:
            await self.disconnected(previous)

    async def disconnected(self, carrier: DeviceBrowserCarrier) -> None:
        if self._carriers.get(carrier.device_id) is carrier:
            del self._carriers[carrier.device_id]
        if carrier.task is not None or carrier.chromium is not None or carrier.pending is not None:
            self._blocked[carrier.device_id] = (BrowserPhase.DISCONNECTED, "carrier_lost")
        await self._retire(carrier)

    async def close(self) -> None:
        await asyncio.gather(*(self.disconnected(carrier) for carrier in tuple(self._carriers.values())))

    async def _retire(self, carrier: DeviceBrowserCarrier, *, cancel: bool = True) -> None:
        pending, carrier.pending = carrier.pending, None
        if pending is not None and not pending.accepted.done():
            pending.accepted.cancel()
        for scope in carrier.scopes.values():
            scope.retire()
        carrier.scopes.clear()
        chromium, carrier.chromium = carrier.chromium, None
        transport, carrier.transport = carrier.transport, None
        task = carrier.task
        if cancel and task is not None and task is not asyncio.current_task():
            task.cancel()
            carrier.task = None
        if chromium is not None:
            await chromium.close()
        elif transport is not None:
            await transport.close()
        if cancel and task is not None and task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)

    async def retire_thread(self, thread_id: str) -> None:
        for carrier in tuple(self._carriers.values()):
            if (scope := carrier.scopes.pop(thread_id, None)) is not None:
                with suppress(BrowserError):
                    await scope.close()

    def snapshot(self, device_id: str, carrier: DeviceBrowserCarrier | None = None) -> DeviceBrowserStatus:
        carrier = self.carrier(device_id) if carrier is None else carrier
        online = carrier is not None and self.connected(carrier)
        state = carrier.state if carrier is not None else None
        blocked = self._blocked.get(device_id)
        phase = BrowserPhase(state.phase) if state is not None else BrowserPhase.IDLE
        reason = state.reason if state is not None else None
        supported = bool(online and carrier is not None and carrier.supported)
        if not online:
            phase, reason = BrowserPhase.DISCONNECTED, "device_offline"
        elif carrier is not None and not carrier.advertises_browser:
            reason = "browser_disabled"
        elif blocked is not None:
            phase, reason = blocked
        elif carrier is not None and carrier.task is not None and phase in {BrowserPhase.IDLE, *_TERMINAL}:
            phase, reason = BrowserPhase.PREPARING, None
        elif carrier is not None and carrier.chromium is not None:
            if carrier.chromium.connected:
                phase = BrowserPhase.CONNECTED
            else:
                phase, reason = BrowserPhase.DISCONNECTED, "tunnel_closed"
        guidance = None
        if phase == BrowserPhase.AWAITING_APPROVAL:
            guidance = "Approve the remote debugging prompt in Chrome on the Device."
        elif reason in {"no_endpoint", "no_listener"}:
            guidance = "Enable remote debugging in the Device's Chrome to attach to your existing browser."
        guidance_url = _DEBUGGING_URL if guidance else None
        if online and carrier is not None and carrier.advertises_browser and not supported:
            phase, reason, guidance = BrowserPhase.FAILED, "envd_client_upgrade_required", _UPGRADE_HINT
        return DeviceBrowserStatus(
            device_id=device_id,
            online=online,
            browser_supported=supported,
            policy=BrowserPolicy(state.policy) if state is not None else None,
            channel=BrowserChannel(state.channel) if state is not None and state.channel is not None else None,
            mode=BrowserMode(state.mode) if state is not None and state.mode is not None else None,
            phase=phase,
            reason=reason,
            browser_name=state.browser_name if state is not None else None,
            guidance_url=guidance_url,
            guidance=guidance,
        )

    async def describe(self, device_id: str) -> DeviceBrowserStatus:
        if (carrier := self.carrier(device_id)) is not None and carrier.supported:
            # Preparation already polls the same resource. Do not overwrite its
            # newer state with a concurrent UI read.
            task = carrier.task
            if task is None:
                with suppress(EIPClientError, TimeoutError, DeviceBrowserError):
                    state = await self._describe(carrier)
                    if carrier.task is None and not carrier.command.locked():
                        carrier.state = state
        return self.snapshot(device_id)

    def binding(self, device_id: str, thread_id: str) -> BrowserBinding | None:
        carrier = self.carrier(device_id)
        if carrier is None or not carrier.supported:
            return None
        return BrowserBinding(device_id, DeviceBrowserBackend(self, carrier, thread_id), supported_tools=_DEVICE_TOOLS)

    def _require_carrier(self, device_id: str) -> DeviceBrowserCarrier:
        carrier = self.carrier(device_id)
        if carrier is None or not carrier.advertises_browser:
            raise DeviceBrowserError("Device browser is offline or unavailable.", code="device_browser_unavailable")
        if not carrier.supported:
            raise DeviceBrowserError(_UPGRADE_HINT, code="device_browser_unavailable")
        return carrier

    def _check_live(self, carrier: DeviceBrowserCarrier) -> None:
        if not self.connected(carrier):
            raise DeviceBrowserError("Device browser carrier disconnected.", code="device_browser_unavailable")

    async def _describe(self, carrier: DeviceBrowserCarrier) -> BrowserState:
        self._check_live(carrier)
        async with asyncio.timeout(5):
            state = await carrier.connection.browser_describe()
        self._check_live(carrier)
        return state

    async def prepare(self, device_id: str, command: DeviceBrowserPrepare) -> DeviceBrowserStatus:
        if (command.action == "switch") != (command.mode is not None):
            raise DeviceBrowserError(
                "Supply a mode only when switching browser mode.", code="device_browser_mode_invalid"
            )
        carrier = self._require_carrier(device_id)
        async with carrier.command:
            if command.mode is not None:
                try:
                    state = await self._describe(carrier)
                except (EIPClientError, TimeoutError):
                    raise DeviceBrowserError(
                        "Could not check Device browser policy.", code="device_browser_unavailable"
                    ) from None
                if not _allows_mode(state.policy, command.mode):
                    raise DeviceBrowserError(
                        f"Device browser policy {state.policy} does not allow {command.mode} mode.",
                        code="device_browser_mode_invalid",
                    )
            if command.action == "switch" or (command.action == "retry" and device_id in self._blocked):
                await self._stop_locked(carrier, BrowserStopAction.DISCONNECT)
            await self._start(carrier, explicit=command.action != "prepare", mode=command.mode)
        return self.snapshot(device_id, carrier)

    async def stop(self, device_id: str, action: BrowserStopAction) -> DeviceBrowserStatus:
        carrier = self._require_carrier(device_id)
        async with carrier.command:
            await self._stop_locked(carrier, action)
        return self.snapshot(device_id, carrier)

    async def _stop_locked(self, carrier: DeviceBrowserCarrier, action: BrowserStopAction) -> None:
        self._check_live(carrier)
        expected = BrowserPhase.STOPPED if action == BrowserStopAction.STOP else BrowserPhase.DISCONNECTED
        self._blocked[carrier.device_id] = (BrowserPhase.STOPPING, None)
        await self._retire(carrier)
        try:
            async with asyncio.timeout(15):
                state = await self._describe(carrier)
                if state.phase != BrowserPhase.STOPPING:
                    state = await carrier.connection.browser_stop(
                        state.slot, action=envd_models.BrowserStopAction(action)
                    )
                while state.phase == BrowserPhase.STOPPING:
                    carrier.state = state
                    await asyncio.sleep(0.5)
                    state = await self._describe(carrier)
                carrier.state = state
        except (EIPClientError, TimeoutError):
            if self.connected(carrier):
                self._blocked[carrier.device_id] = (BrowserPhase.FAILED, "stop_failed")
            raise DeviceBrowserError(
                "Device browser stop did not complete.", code="device_browser_stop_failed"
            ) from None
        self._check_live(carrier)
        self._blocked[carrier.device_id] = (BrowserPhase(state.phase), state.reason)
        if state.phase != expected:
            raise DeviceBrowserError("Device browser stop did not complete.", code="device_browser_stop_failed")

    async def _start(
        self, carrier: DeviceBrowserCarrier, *, explicit: bool = False, mode: BrowserMode | None = None
    ) -> asyncio.Task[Chromium | None] | None:
        self._check_live(carrier)
        if carrier.chromium is not None:
            if carrier.chromium.connected:
                return None
            self._blocked[carrier.device_id] = (BrowserPhase.DISCONNECTED, "tunnel_closed")
            await self._retire(carrier)
            self._check_live(carrier)
        if carrier.task is not None:
            return carrier.task
        if not explicit and carrier.device_id in self._blocked:
            raise DeviceBrowserError(
                f"Device browser needs owner recovery. {_RECOVERY_HINT}", code="device_browser_retry"
            )
        self._blocked.pop(carrier.device_id, None)
        task = asyncio.create_task(
            self._prepare(carrier, mode, explicit=explicit),
            name="harness-ui-device-browser-prepare",
        )
        carrier.task = task
        return task

    async def _prepare(
        self, carrier: DeviceBrowserCarrier, mode: BrowserMode | None, *, explicit: bool
    ) -> Chromium | None:
        failure_reason = "prepare_failed"
        device_id = carrier.device_id
        try:
            async with asyncio.timeout(150):
                state = carrier.state = await self._describe(carrier)
                if state.phase in _TERMINAL and not explicit:
                    self._blocked[device_id] = (BrowserPhase(state.phase), state.reason)
                    return None
                if mode is None:
                    mode = self._requested_modes.get(device_id)
                    if mode is not None and not _allows_mode(state.policy, mode):
                        self._requested_modes.pop(device_id)
                        mode = None
                elif not _allows_mode(state.policy, mode):
                    self._blocked[device_id] = (BrowserPhase.FAILED, "mode_disallowed")
                    return None
                state = await carrier.connection.browser_prepare(
                    state.slot, mode=None if mode is None else envd_models.BrowserMode(mode)
                )
                self._check_live(carrier)
                carrier.state = state
                if mode is not None:
                    self._requested_modes[device_id] = mode
                slot = state.slot
                delay = 0.5
                while state.phase in _PREPARING:
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 2)
                    state = await self._describe(carrier)
                    if state.slot != slot:
                        raise BrowserError("Device browser preparation changed slots.")
                    carrier.state = state
                if state.phase != BrowserPhase.PREPARED:
                    self._blocked[device_id] = (BrowserPhase(state.phase), state.reason)
                    return None
                failure_reason = "tunnel_failed"
                chromium = await self._open(carrier, state)
                carrier.chromium = chromium
                self._check_live(carrier)
                return chromium
        except (BrowserError, EIPClientError, TimeoutError) as error:
            if self.connected(carrier):
                reason = "timeout" if isinstance(error, TimeoutError) else failure_reason
                self._blocked[device_id] = (BrowserPhase.FAILED, reason)
            await self._retire(carrier, cancel=False)
            return None
        finally:
            if carrier.task is asyncio.current_task():
                carrier.task = None

    async def _open(self, carrier: DeviceBrowserCarrier, state: BrowserState) -> Chromium:
        self._check_live(carrier)
        # token_urlsafe(32) is unpadded base64url over 32 random bytes. Keep only
        # the digest in the pending registry; the plaintext goes to Envd once.
        token = secrets.token_urlsafe(32)
        pending = PendingTunnel(
            carrier,
            state.slot,
            state.generation,
            _digest(token),
            self._clock() + 15,
            asyncio.get_running_loop().create_future(),
        )
        carrier.pending = pending
        try:
            async with asyncio.timeout(15):
                opened = await carrier.connection.browser_open_cdp(state.slot, tunnel_token=token)
                if opened.slot != state.slot or opened.phase != BrowserPhase.OPENING:
                    raise BrowserError("Device changed the browser slot while opening the tunnel.")
                carrier.state = opened
                transport = await pending.accepted
            return await Chromium.from_transport(transport, verify_browser=True, discover_targets=True)
        finally:
            if carrier.pending is pending:
                carrier.pending = None
            if not pending.accepted.done():
                pending.accepted.cancel()

    def _valid_pending(self, pending: PendingTunnel) -> bool:
        carrier = pending.carrier
        return (
            self.connected(carrier)
            and carrier.pending is pending
            and self._clock() < pending.expires
            and carrier.connection.descriptor.generation == pending.generation
            and carrier.state is not None
            and carrier.state.slot == pending.slot
            and not pending.accepted.done()
        )

    async def claim(self, device_id: str, digest: str, token: str) -> PendingTunnel | None:
        carrier = self.carrier(device_id)
        pending = carrier.pending if carrier is not None else None
        if (
            pending is None
            or pending.consumed
            or not self._valid_pending(pending)
            or not hmac.compare_digest(pending.carrier.credential_digest, digest)
            or not hmac.compare_digest(pending.token_digest, _digest(token))
        ):
            return None
        try:
            state = await self._describe(pending.carrier)
        except (EIPClientError, DeviceBrowserError, TimeoutError):
            return None
        # No await between the final fence and consumption. A competing upgrade,
        # stop, carrier loss, or configuration change cannot claim this token.
        if (
            pending.consumed
            or not self._valid_pending(pending)
            or state.generation != pending.generation
            or state.slot != pending.slot
            or state.phase != BrowserPhase.OPENING
        ):
            return None
        pending.consumed = True
        return pending

    def activate(self, pending: PendingTunnel, transport: CdpTunnelTransport) -> bool:
        if not pending.consumed or not self._valid_pending(pending):
            return False
        pending.carrier.transport = transport
        pending.accepted.set_result(transport)
        return True

    async def tunnel_closed(self, pending: PendingTunnel, transport: CdpTunnelTransport) -> None:
        carrier = pending.carrier
        if carrier.transport is transport:
            if self.connected(carrier):
                self._blocked[carrier.device_id] = (BrowserPhase.DISCONNECTED, "tunnel_closed")
            await self._retire(carrier)

    async def scope(self, carrier: DeviceBrowserCarrier, thread_id: str) -> CdpBrowserBackend:
        def check() -> None:
            self._check_live(carrier)

        check()
        async with carrier.command:
            task = await self._start(carrier)
        try:
            chromium = carrier.chromium if task is None else await asyncio.shield(task)
        except asyncio.CancelledError:
            caller = asyncio.current_task()
            if task is not None and task.cancelled() and (caller is None or not caller.cancelling()):
                raise BrowserError(f"Device browser preparation was interrupted. {_RECOVERY_HINT}") from None
            raise
        check()
        if chromium is None or carrier.chromium is not chromium or not chromium.connected:
            status = self.snapshot(carrier.device_id, carrier)
            raise BrowserError(f"Device browser {status.phase}: {status.reason or 'unavailable'}. {_RECOVERY_HINT}")
        if thread_id not in carrier.scopes:
            carrier.scopes[thread_id] = CdpBrowserBackend(
                chromium, tab_access="global", tab_placement="target_only", fallback_selection=False, check_access=check
            )
        return carrier.scopes[thread_id]


@cache
def _browser_client_available() -> bool:
    """Probe the installed SDK without loading the optional CDP transport."""
    return (
        all(
            hasattr(EIPDeviceConnection, method)
            for method in ("browser_describe", "browser_prepare", "browser_open_cdp", "browser_stop")
        )
        and hasattr(envd_models, "BrowserMode")
        and hasattr(envd_models, "BrowserStopAction")
        and find_spec("a13n_envd_client.browser") is not None
    )


def _allows_mode(policy: str, mode: BrowserMode) -> bool:
    return policy in (BrowserPolicy.AUTO, mode)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class _LazyBrowserBackend:
    """Lazy browser facade. Binding/catalog creation never opens Chrome."""

    def __init__(self, open_scope: Callable[[], Awaitable[CdpBrowserBackend]]) -> None:
        self._open_scope = open_scope
        self._selected_scope: CdpBrowserBackend | None = None

    async def _scope(self) -> CdpBrowserBackend:
        if self._selected_scope is None:
            self._selected_scope = await self._open_scope()
        return self._selected_scope

    async def observe(self, query: BrowserQuery | None = None):
        return await (await self._scope()).observe(query)

    async def read(self, kind, **kwargs):
        return await (await self._scope()).read(kind, **kwargs)

    async def navigate(self, url="", **kwargs):
        return await (await self._scope()).navigate(url, **kwargs)

    async def interact(self, action, **kwargs):
        return await (await self._scope()).interact(action, **kwargs)

    async def wait(self, condition, **kwargs):
        return await (await self._scope()).wait(condition, **kwargs)

    async def tabs(self, action, **kwargs):
        return await (await self._scope()).tabs(action, **kwargs)

    async def dialog(self, action, **kwargs):
        return await (await self._scope()).dialog(action, **kwargs)

    async def screenshot(self, **kwargs):
        return await (await self._scope()).screenshot(**kwargs)

    async def js(self, expression):
        return await (await self._scope()).js(expression)

    async def cdp(self, method, params=None):
        return await (await self._scope()).cdp(method, params)

    async def upload(self, target, paths, *, revision):
        raise BrowserError("Device browser bindings do not accept Host files.")

    async def downloads(self):
        raise BrowserError("Device browser bindings do not expose Host files.")

    async def wait_for_handback(self):
        raise BrowserError("Device browsers do not use human takeover or handback.")


class DeviceBrowserBackend(_LazyBrowserBackend):
    def __init__(self, browsers: DeviceBrowsers, carrier: DeviceBrowserCarrier, thread_id: str) -> None:
        super().__init__(partial(browsers.scope, carrier, thread_id))
        self._browsers = browsers
        self._carrier = carrier
        self._thread_id = thread_id

    def _current(self) -> bool:
        carrier = self._carrier
        scope = self._selected_scope
        return self._browsers.connected(carrier) and (
            scope is None or (carrier.scopes.get(self._thread_id) is scope and scope.browser.connected)
        )

    async def _scope(self) -> CdpBrowserBackend:
        if not self._current():
            raise BrowserError(_STALE_BINDING)
        return await super()._scope()

    def status(self) -> str:
        if not self._current():
            return f"unavailable: {_STALE_BINDING}"
        carrier = self._carrier
        status = self._browsers.snapshot(carrier.device_id, carrier)
        phase = status.phase.value
        label = "ready" if phase == "connected" else "lazy" if phase == "idle" else phase
        if status.mode is not None:
            label = f"{label}, {status.mode.value}"
        return f"{label} ({status.reason})" if status.reason else label


def unavailable_browser_binding(key: str, reason: str) -> BrowserBinding:
    async def unavailable() -> CdpBrowserBackend:
        raise BrowserError(reason)

    return BrowserBinding(key, _LazyBrowserBackend(unavailable), supported_tools=frozenset())
