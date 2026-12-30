"""Process-local browser authority on authenticated reverse Device carriers."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from functools import cache
from importlib.util import find_spec
from time import monotonic
from typing import TYPE_CHECKING, Literal, Never, Protocol, runtime_checkable

from a13n_envd_client import (
    EIPClientError,
    EIPDeviceConnection,
    EIPHttpAdmissionError,
    EIPMethodError,
    EIPProtocolError,
)
from a13n_envd_client.eip.v1 import models as envd_models
from a13n_harness.capabilities.browser import (
    BrowserBinding,
    BrowserError,
    BrowserQuery,
    BrowserReferenceScope,
    BrowserRuntimeChanged,
)
from a13n_harness.capabilities.browser.actions import Condition
from a13n_harness.capabilities.browser.cdp import Chromium
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from a13n_logging import get_logger, log_context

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
_TEMPORARY = "Device browser is temporarily unavailable. Retry after the Device browser reconnects."
_ADMISSION_TIMED_OUT = '{"verification":"timed_out","dispatch":"not_dispatched"}'
_RUN_RECONNECT_TIMEOUT = 5
_DEBUGGING_URL = "chrome://inspect/#remote-debugging"
_LOGGER = get_logger(__name__)


class DeviceBrowserStatus(SurfaceModel):
    device_id: str
    online: bool
    browser_supported: bool
    resumable: bool = False
    auto_reconnect: bool = False
    disconnect_pending: bool = False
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
    action: Literal["prepare", "retry", "switch", "reconnect"] = "prepare"
    mode: BrowserMode | None = None


class DeviceBrowserStop(SurfaceModel):
    action: BrowserStopAction


class DeviceBrowserError(HarnessUiError, BrowserError):
    pass


@runtime_checkable
class _ResumableConnection(Protocol):
    async def browser_open_resumable_cdp(
        self, expected_slot: str, *, tunnel_token: str, continuity_key: str
    ) -> BrowserState: ...


@runtime_checkable
class _RetainedState(Protocol):
    @property
    def retained_slot(self) -> str | None: ...


def _retained(state: BrowserState | None) -> str | None:
    return state.retained_slot if isinstance(state, _RetainedState) else None


_RETRYABLE = {None, "carrier_lost", "tunnel_closed", "timeout", "tunnel_failed"}
_CLOSE_REASONS = {
    1002: "protocol_error",
    1007: "invalid_utf8",
    1008: "unauthorized",
    1009: "message_too_large",
    1011: "tunnel_failed",
    1013: "tunnel_failed",
    4401: "unauthorized",
    4403: "unauthorized",
}


def _failure_reason(error: Exception, default: str) -> str:
    if isinstance(error, EIPHttpAdmissionError) and error.status_code in (401, 403):
        return "unauthorized"
    if isinstance(error, EIPMethodError):
        if error.error.data.error_type in ("denied", "not_found_or_denied"):
            return "unauthorized"
        if error.error.data.error_type in ("protocol_incompatible", "stale_generation"):
            return "protocol_error"
    if isinstance(error, EIPProtocolError):
        return "protocol_error"
    return "timeout" if isinstance(error, TimeoutError) else default


@dataclass(frozen=True, slots=True)
class _Identity:
    device_id: str
    revision: str
    digest: str = field(repr=False)
    native_id: str
    generation: int


@dataclass(frozen=True, slots=True)
class _Disconnect:
    session_id: str
    generation: int
    reason: str
    close_initiator: str
    close_code: int | None = None
    exception_type: str | None = None
    timeout_kind: str | None = None


@dataclass(frozen=True, slots=True)
class _TabState:
    selected: str | None
    owned: frozenset[str]


@dataclass(slots=True, repr=False)
class _Owner:
    identity: _Identity
    epoch: int = 0
    intent: Literal["cold", "wanted", "owner_stopped", "needs_owner"] = "cold"
    requested_mode: BrowserMode | None = None
    active_mode: BrowserMode | None = None
    key: str | None = None
    retained: str | None = None
    terminal: BrowserPhase | None = None
    reason: str | None = None
    disconnect_pending: bool = False
    last_disconnect: _Disconnect | None = None
    tabs: dict[str, _TabState] = field(default_factory=dict)

    def release(self, *, stopped: bool = False) -> None:
        self.epoch += 1
        self.intent = "owner_stopped" if stopped else "needs_owner"
        self.key = self.retained = None
        self.active_mode = None
        self.tabs.clear()
        self.terminal = BrowserPhase.DISCONNECTED
        self.reason = None
        self.disconnect_pending = stopped

    def failed(self, reason: str | None, phase: BrowserPhase = BrowserPhase.FAILED) -> None:
        self.release()
        self.terminal = phase if phase in _TERMINAL else BrowserPhase.FAILED
        self.reason = reason


@dataclass(slots=True, eq=False)
class DeviceBrowserCarrier:
    device_id: str
    credential_digest: str = field(repr=False)
    connection: EIPDeviceConnection
    live: Callable[[], bool]
    revision: str = ""
    session_id: str = field(default_factory=lambda: secrets.token_hex(8))
    owner: _Owner = field(init=False, repr=False)
    stopping: bool = False
    inspecting: bool = False
    attempts: int = 0
    started: float = 0
    ready_since: float = 0
    state: BrowserState | None = None
    pending: PendingTunnel | None = None
    transport: CdpTunnelTransport | None = None
    chromium: Chromium | None = None
    scopes: dict[str, CdpBrowserBackend] = field(default_factory=dict)
    task: asyncio.Task[Chromium | None] | None = None
    command: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def resumable(self) -> bool:
        return (
            "browser.open_resumable_cdp" in self.connection.descriptor.available_methods
            and _resumable_client_available()
        )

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
    session_id: str = field(default_factory=lambda: secrets.token_hex(8))


class DeviceBrowsers:
    def __init__(
        self, *, clock: Callable[[], float] = monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._carriers: dict[str, DeviceBrowserCarrier] = {}
        self._owners: dict[str, _Owner] = {}

    def invalidate(self, device_id: str, *, digest: str | None = None) -> None:
        owner = self._owners.get(device_id)
        if owner is not None and owner.identity.digest != digest:
            owner.failed("unauthorized")

    def connected(self, carrier: DeviceBrowserCarrier) -> bool:
        return self._carriers.get(carrier.device_id) is carrier and carrier.live() and not carrier.connection.is_closed

    def carrier(self, device_id: str) -> DeviceBrowserCarrier | None:
        carrier = self._carriers.get(device_id)
        return carrier if carrier is not None and self.connected(carrier) else None

    async def attach(self, carrier: DeviceBrowserCarrier) -> None:
        device_id = carrier.device_id
        previous = self._carriers.get(device_id)
        if previous is not None:
            await self.disconnected(previous)
        descriptor = carrier.connection.descriptor
        identity = _Identity(
            device_id, carrier.revision, carrier.credential_digest, descriptor.device_id, descriptor.generation
        )
        owner = self._owners.get(device_id)
        if owner is None:
            owner = _Owner(identity)
        elif owner.identity != identity:
            owner = _Owner(identity, epoch=owner.epoch, last_disconnect=owner.last_disconnect)
            owner.failed("device_changed", BrowserPhase.DISCONNECTED)
        elif owner.intent == "wanted" and not (carrier.supported and carrier.resumable and owner.key):
            owner.failed("carrier_lost", BrowserPhase.DISCONNECTED)
        self._owners[device_id] = carrier.owner = owner
        self._carriers[device_id] = carrier
        if carrier.supported and (carrier.resumable or owner.disconnect_pending):
            self._schedule(carrier)

    async def disconnected(
        self,
        carrier: DeviceBrowserCarrier,
        *,
        initiator: str = "carrier",
        code: int | None = None,
        exception_type: str | None = None,
    ) -> None:
        if self._carriers.get(carrier.device_id) is carrier:
            del self._carriers[carrier.device_id]
            owner = carrier.owner
            self._record_disconnect(
                carrier,
                _Disconnect(
                    carrier.session_id,
                    owner.identity.generation,
                    "carrier_lost",
                    initiator,
                    code,
                    exception_type,
                ),
            )
            if owner.intent == "wanted" and owner.key:
                owner.reason = "carrier_lost"
            elif owner.intent == "wanted" or (owner.intent == "cold" and carrier.task and not carrier.inspecting):
                owner.failed("carrier_lost", BrowserPhase.DISCONNECTED)
        await self._retire(carrier)

    async def close(self) -> None:
        for owner in self._owners.values():
            owner.release()
        await asyncio.gather(
            *(self.disconnected(carrier, initiator="shutdown") for carrier in tuple(self._carriers.values()))
        )

    def _record_disconnect(self, carrier: DeviceBrowserCarrier, diagnostic: _Disconnect) -> None:
        carrier.owner.last_disconnect = diagnostic
        _LOGGER.info("device_browser_disconnect", extra={"device_id": carrier.device_id, **asdict(diagnostic)})

    async def _retire(self, carrier: DeviceBrowserCarrier, *, cancel: bool = True) -> None:
        pending, carrier.pending = carrier.pending, None
        if pending is not None and not pending.accepted.done():
            pending.accepted.cancel()
        for thread_id, scope in carrier.scopes.items():
            if carrier.owner.intent == "wanted" and carrier.owner.key:
                carrier.owner.tabs[thread_id] = _TabState(scope.selected_target, scope.targets)
            scope.retire()
        carrier.scopes.clear()
        chromium, carrier.chromium = carrier.chromium, None
        transport, carrier.transport = carrier.transport, None
        task = carrier.task
        if cancel and task is not None and task is not asyncio.current_task():
            task.cancel()
            carrier.task = None
            carrier.inspecting = False
        if chromium is not None:
            await chromium.close()
        elif transport is not None:
            await transport.close()
        if cancel and task is not None and task is not asyncio.current_task():
            await asyncio.gather(task, return_exceptions=True)

    async def retire_thread(self, thread_id: str) -> None:
        for owner in self._owners.values():
            owner.tabs.pop(thread_id, None)
        for carrier in tuple(self._carriers.values()):
            if (scope := carrier.scopes.pop(thread_id, None)) is not None:
                with suppress(BrowserError):
                    await scope.close()

    def snapshot(self, device_id: str, carrier: DeviceBrowserCarrier | None = None) -> DeviceBrowserStatus:
        carrier = self.carrier(device_id) if carrier is None else carrier
        online = carrier is not None and self.connected(carrier)
        state = carrier.state if carrier is not None else None
        owner = self._owners.get(device_id)
        phase = BrowserPhase(state.phase) if state is not None else BrowserPhase.IDLE
        reason: str | None = state.reason if state is not None else None
        supported = bool(online and carrier is not None and carrier.supported)
        auto = False
        resumable = False
        if not online or carrier is None:
            phase, reason = BrowserPhase.DISCONNECTED, "device_offline"
            auto = bool(owner and owner.intent == "wanted" and owner.key)
        elif not carrier.advertises_browser:
            reason = "browser_disabled"
        elif carrier.stopping:
            phase, reason = BrowserPhase.STOPPING, None
        elif carrier.chromium is not None and carrier.chromium.connected:
            phase = BrowserPhase.CONNECTED
            if reason not in ("no_endpoint", "no_listener"):
                reason = None
        elif owner is not None and owner.intent == "wanted" and owner.key:
            phase, reason = BrowserPhase.DISCONNECTED, owner.reason
            auto = carrier.task is not None
        elif carrier.task is not None and not carrier.inspecting:
            if phase not in _PREPARING:
                phase = BrowserPhase.OPENING if carrier.pending else BrowserPhase.PREPARING
            reason = None
        elif owner is not None and owner.terminal is not None:
            phase, reason = owner.terminal, owner.reason
        elif phase in {BrowserPhase.CONNECTED, BrowserPhase.OPENING, BrowserPhase.STOPPING, *_PREPARING}:
            phase, reason = BrowserPhase.DISCONNECTED, reason or "tunnel_closed"
        if online and owner is not None and owner.key and state is not None:
            resumable = (
                state.phase == BrowserPhase.DISCONNECTED
                and _retained(state) == owner.retained
                and state.reason in _RETRYABLE
            )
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
            resumable=resumable,
            auto_reconnect=auto,
            disconnect_pending=bool(owner and owner.disconnect_pending),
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
            if task is None and not carrier.command.locked():
                with suppress(EIPClientError, TimeoutError, DeviceBrowserError):
                    previous = carrier.state
                    state = await self._describe(carrier)
                    if carrier.task is None and not carrier.command.locked() and previous is carrier.state:
                        carrier.state = state
                        owner = carrier.owner
                        if state.phase == BrowserPhase.CONNECTED and owner.key and _retained(state) is None:
                            # Chrome can decline the root session while CDP itself remains usable.
                            owner.key = None
                        if state.phase in _TERMINAL and state.reason and owner.intent != "owner_stopped":
                            if owner.key and (state.reason not in _RETRYABLE or _retained(state) != owner.retained):
                                owner.failed(state.reason, BrowserPhase(state.phase))
                            elif owner.reason in _RETRYABLE:
                                owner.reason = state.reason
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
            if command.action == "reconnect":
                if not self.snapshot(device_id).resumable:
                    raise DeviceBrowserError(
                        "No approved Device browser session to reconnect.", code="device_browser_retry"
                    )
                if carrier.task is None:
                    carrier.attempts = 0
                    carrier.owner.intent = "wanted"
                    self._schedule(carrier)
                return self.snapshot(device_id)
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
            if command.action == "switch" or (command.action == "retry" and carrier.owner.terminal is not None):
                await self._stop_locked(carrier, BrowserStopAction.DISCONNECT)
            await self._start(carrier, explicit=command.action != "prepare", mode=command.mode)
        return self.snapshot(device_id, carrier)

    async def stop(self, device_id: str, action: BrowserStopAction) -> DeviceBrowserStatus:
        owner = self._owners.get(device_id)
        if self.carrier(device_id) is None and action == BrowserStopAction.DISCONNECT and owner and owner.key:
            owner.release(stopped=True)
            return self.snapshot(device_id)
        carrier = self._require_carrier(device_id)
        async with carrier.command:
            await self._stop_locked(carrier, action)
        return self.snapshot(device_id)

    async def _stop_locked(self, carrier: DeviceBrowserCarrier, action: BrowserStopAction) -> None:
        self._check_live(carrier)
        owner = carrier.owner
        closing = carrier.resumable and (carrier.transport is not None or carrier.pending is not None)
        self._record_disconnect(
            carrier,
            _Disconnect(
                carrier.session_id,
                owner.identity.generation,
                action.value,
                "owner",
            ),
        )
        owner.release(stopped=True)
        carrier.stopping = True
        try:
            await self._retire(carrier)
            async with asyncio.timeout(15):
                state = await self._describe(carrier)
                state = await self._stop_remote(carrier, state, action, closing=closing)
                owner.terminal, owner.reason = BrowserPhase(state.phase), state.reason
                owner.disconnect_pending = False
        except (BrowserError, EIPClientError, TimeoutError):
            if self.connected(carrier):
                owner.disconnect_pending = False
                owner.terminal, owner.reason = BrowserPhase.FAILED, "stop_failed"
            raise DeviceBrowserError(
                "Device browser stop did not complete.", code="device_browser_stop_failed"
            ) from None
        finally:
            carrier.stopping = False

    async def _settled(
        self, carrier: DeviceBrowserCarrier, state: BrowserState, *, closing: bool = False
    ) -> BrowserState:
        # Envd can drain a 10s write before the 3s detach acknowledgement.
        deadline = self._clock() + 15
        while state.phase == BrowserPhase.STOPPING or (
            closing and state.phase in (BrowserPhase.CONNECTED, BrowserPhase.OPENING)
        ):
            if self._clock() >= deadline:
                raise TimeoutError
            await self._sleep(0.5)
            state = await self._describe(carrier)
        carrier.state = state
        return state

    async def _stop_remote(
        self, carrier: DeviceBrowserCarrier, state: BrowserState, action: BrowserStopAction, *, closing: bool = False
    ) -> BrowserState:
        expected = BrowserPhase.STOPPED if action == BrowserStopAction.STOP else BrowserPhase.DISCONNECTED
        state = await self._settled(carrier, state, closing=closing)
        if state.phase != expected or _retained(state):
            state = await carrier.connection.browser_stop(state.slot, action=envd_models.BrowserStopAction(action))
            self._check_live(carrier)
            state = await self._settled(carrier, state)
        if state.phase != expected or _retained(state):
            raise BrowserError("Device browser stop did not complete.")
        return state

    async def _start(
        self, carrier: DeviceBrowserCarrier, *, explicit: bool = False, mode: BrowserMode | None = None
    ) -> asyncio.Task[Chromium | None] | None:
        if carrier.inspecting and carrier.task is not None:
            await _join(carrier.task)
        self._check_live(carrier)
        if carrier.task is not None:
            return carrier.task
        if carrier.chromium is not None:
            if carrier.chromium.connected:
                return None
            raise DeviceBrowserError("Device browser tunnel is closing.", code="device_browser_retry")
        owner = carrier.owner
        if not explicit and owner.intent != "cold":
            raise DeviceBrowserError(
                f"Device browser needs owner recovery. {_RECOVERY_HINT}", code="device_browser_retry"
            )
        owner.intent = "cold"
        owner.terminal = owner.reason = None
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
        opening_slot: str | None = None
        owner = carrier.owner
        try:
            async with asyncio.timeout(150):
                state = carrier.state = await self._describe(carrier)
                if state.phase in _TERMINAL and not explicit:
                    owner.failed(state.reason, BrowserPhase(state.phase))
                    return None
                if mode is None:
                    mode = owner.requested_mode
                    if mode is not None and not _allows_mode(state.policy, mode):
                        owner.requested_mode = None
                        mode = None
                elif not _allows_mode(state.policy, mode):
                    owner.failed("mode_disallowed")
                    return None
                state = await carrier.connection.browser_prepare(
                    state.slot, mode=None if mode is None else envd_models.BrowserMode(mode)
                )
                self._check_live(carrier)
                carrier.state = state
                if mode is not None:
                    owner.requested_mode = mode
                slot = state.slot
                delay = 0.5
                while state.phase in _PREPARING:
                    await self._sleep(delay)
                    delay = min(delay * 2, 2)
                    state = await self._describe(carrier)
                    if state.slot != slot:
                        raise BrowserError("Device browser preparation changed slots.")
                    carrier.state = state
                if state.phase != BrowserPhase.PREPARED:
                    owner.failed(state.reason or "prepare_failed", BrowserPhase(state.phase))
                    return None
                failure_reason = "tunnel_failed"
                carrier.attempts = 0
                if carrier.resumable:
                    opening_slot = state.slot
                    return await self._open(carrier, state, secrets.token_urlsafe(32))
                return await self._open(carrier, state, None)
        except (BrowserError, EIPClientError, TimeoutError) as error:
            if self.connected(carrier):
                reason = _failure_reason(error, owner.reason or failure_reason)
                owner.failed(reason)
            epoch = owner.epoch
            await self._retire(carrier, cancel=False)
            if (
                opening_slot is not None
                and self.connected(carrier)
                and carrier.task is asyncio.current_task()
                and owner.epoch == epoch
                and owner.key is None
            ):
                # Verification can fail after Envd accepted the tunnel. Release only
                # this attempt's socket, without granting it recovery authority.
                self._schedule(carrier, orphan_slot=opening_slot)
            return None
        finally:
            if carrier.task is asyncio.current_task():
                carrier.task = None

    async def _open(self, carrier: DeviceBrowserCarrier, state: BrowserState, key: str | None) -> Chromium:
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
                if key is not None:
                    connection = carrier.connection
                    if not isinstance(connection, _ResumableConnection):
                        raise BrowserError("Resumable Device browser client unavailable.")
                    opened = await connection.browser_open_resumable_cdp(
                        state.slot, tunnel_token=token, continuity_key=key
                    )
                    # Initial opening precedes root-session attachment. Only a resume
                    # must already name the original retained socket at this point.
                    if state.phase == BrowserPhase.DISCONNECTED and _retained(opened) != carrier.owner.retained:
                        raise EIPProtocolError("Device browser authorization changed.")
                else:
                    opened = await carrier.connection.browser_open_cdp(state.slot, tunnel_token=token)
                if opened.slot != state.slot or opened.phase != BrowserPhase.OPENING:
                    raise EIPProtocolError("Device changed the browser slot while opening the tunnel.")
                carrier.state = opened
                transport = await pending.accepted
            with log_context(device_id=carrier.device_id, generation=pending.generation, session_id=pending.session_id):
                chromium = await Chromium.from_transport(transport, verify_browser=True, discover_targets=True)
            owner = carrier.owner
            resuming = state.phase == BrowserPhase.DISCONNECTED
            verified = opened
            try:
                if key is not None:
                    verified = await self._describe(carrier)
                    retained = _retained(verified)
                    if verified.phase != BrowserPhase.CONNECTED or verified.slot != state.slot:
                        raise BrowserError("Device browser tunnel closed before verification.")
                    if (resuming and (retained != owner.retained or verified.mode != owner.active_mode)) or (
                        not resuming and retained is not None and retained != state.slot
                    ):
                        raise EIPProtocolError("Device browser authorization changed.")
                    key = key if retained is not None else None
                live: set[str] = set()
                if resuming and owner.tabs:
                    targets = (await chromium.send("Target.getTargets"))["targetInfos"]
                    live = {info["targetId"] for info in targets if info["type"] == "page"}
                if not self.connected(carrier) or carrier.pending is not pending or not chromium.connected:
                    raise BrowserError("Device browser tunnel closed.")
            except BaseException:
                await chromium.close()
                raise
            carrier.chromium = chromium
            carrier.state = verified
            carrier.ready_since = self._clock()
            owner.intent = "wanted"
            owner.active_mode = BrowserMode(verified.mode) if verified.mode is not None else None
            owner.key = key
            owner.retained = _retained(verified) if key is not None else None
            for thread_id, tabs in owner.tabs.items():
                self._create_scope(carrier, chromium, thread_id).restore_targets(
                    owned=tabs.owned, selected=tabs.selected, live=live
                )
            owner.tabs.clear()
            owner.terminal = owner.reason = None
            return chromium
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

    async def tunnel_closed(
        self,
        pending: PendingTunnel,
        transport: CdpTunnelTransport,
        code: int | None = None,
        *,
        initiator: str = "transport",
        exception_type: str | None = None,
    ) -> None:
        carrier = pending.carrier
        if carrier.transport is not transport or not self.connected(carrier):
            return
        owner = carrier.owner
        code = code or transport.close_code or 1006
        # Diagnostics are optional on older compatible client versions.
        timeout_kind = getattr(transport, "timeout_kind", None)
        reason = "timeout" if timeout_kind else _CLOSE_REASONS.get(code, "tunnel_closed")
        self._record_disconnect(
            carrier,
            _Disconnect(
                pending.session_id,
                pending.generation,
                reason,
                initiator,
                code,
                exception_type or getattr(transport, "exception_type", None),
                timeout_kind,
            ),
        )
        if carrier.task is not None:
            # The in-flight handshake owns its failure and cleanup.
            owner.reason = reason
            return
        if not owner.key or reason not in _RETRYABLE:
            owner.failed(reason, BrowserPhase.DISCONNECTED)
        else:
            owner.reason = reason
        if self._clock() - carrier.ready_since >= 60:
            carrier.attempts = 0
        self._schedule(carrier)
        await self._retire(carrier, cancel=False)

    def _schedule(self, carrier: DeviceBrowserCarrier, *, orphan_slot: str | None = None) -> None:
        carrier.inspecting = carrier.owner.intent != "wanted"
        carrier.task = asyncio.create_task(
            self._reconcile(carrier, carrier.owner.epoch, orphan_slot), name="harness-ui-device-browser-reconcile"
        )

    async def _reconcile(self, carrier: DeviceBrowserCarrier, epoch: int, orphan_slot: str | None) -> Chromium | None:
        owner = carrier.owner
        outcome = "not_resumed"
        fields = {
            "device_id": carrier.device_id,
            "generation": owner.identity.generation,
            "session_id": carrier.session_id,
            "owner_epoch": epoch,
        }
        _LOGGER.info("device_browser_reconcile_started", extra={**fields, "inspect_only": carrier.inspecting})
        try:
            if carrier.inspecting:
                async with asyncio.timeout(15):
                    state = await self._settled(carrier, await self._describe(carrier), closing=carrier.resumable)
                    if owner.epoch != epoch or (orphan_slot is not None and _retained(state) != orphan_slot):
                        return None
                    if _retained(state) and _retained(state) != owner.retained:
                        await self._stop_remote(carrier, state, BrowserStopAction.DISCONNECT)
                        if owner.intent == "cold":
                            owner.failed("carrier_lost", BrowserPhase.DISCONNECTED)
                    elif state.reason and owner.reason in _RETRYABLE and owner.intent != "owner_stopped":
                        owner.reason = state.reason
                    owner.disconnect_pending = False
                return None
            if not carrier.attempts:
                carrier.started = self._clock()
            async with asyncio.timeout(max(0, carrier.started + 60 - self._clock())):
                for delay in (0, 0.5, 1, 2, 4, 8)[carrier.attempts :]:
                    if delay:
                        await self._sleep(delay * (0.9 + secrets.randbelow(201) / 1000))
                    if self._clock() - carrier.started >= 60 or owner.epoch != epoch:
                        break
                    carrier.attempts += 1
                    _LOGGER.info("device_browser_reconcile_attempt", extra={**fields, "attempt": carrier.attempts})
                    stage = "describe"
                    try:
                        state = await self._describe(carrier)
                        # An active managed browser may still report the original
                        # attach fallback. Only the settled reason diagnoses loss.
                        if state.phase in (BrowserPhase.CONNECTED, BrowserPhase.STOPPING, BrowserPhase.OPENING):
                            stage = "detach_or_close"
                            state = await self._settled(carrier, state, closing=True)
                        carrier.state = state
                        if owner.epoch != epoch or owner.key is None:
                            return None
                        if state.reason not in _RETRYABLE:
                            owner.failed(state.reason, BrowserPhase(state.phase))
                            return None
                        if (
                            state.phase != BrowserPhase.DISCONNECTED
                            or _retained(state) != owner.retained
                            or state.mode != owner.active_mode
                        ):
                            owner.failed(state.reason or owner.reason, BrowserPhase.DISCONNECTED)
                            if _retained(state):
                                await self._stop_remote(carrier, state, BrowserStopAction.DISCONNECT)
                            return None
                        owner.reason = state.reason or owner.reason
                        stage = "open"
                        chromium = await self._open(carrier, state, owner.key)
                        outcome = "resumed"
                        return chromium
                    except (EIPClientError, BrowserError, TimeoutError) as error:
                        _LOGGER.info(
                            "device_browser_reconcile_attempt_failed",
                            extra={
                                **fields,
                                "attempt": carrier.attempts,
                                "stage": stage,
                                "exception_type": type(error).__name__,
                                "timeout_kind": stage if isinstance(error, TimeoutError) else None,
                            },
                        )
                        if owner.epoch != epoch:
                            return None
                        owner.reason = _failure_reason(error, owner.reason or "tunnel_failed")
                        if owner.reason not in _RETRYABLE:
                            owner.failed(owner.reason)
                        await self._retire(carrier, cancel=False)
                        if not self.connected(carrier) or owner.epoch != epoch:
                            return None
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except (EIPClientError, BrowserError, TimeoutError) as error:
            outcome = "timed_out" if isinstance(error, TimeoutError) else "failed"
            if self.connected(carrier) and owner.epoch == epoch:
                reason = _failure_reason(error, "tunnel_failed")
                if reason not in _RETRYABLE:
                    owner.failed(reason)
                elif owner.intent == "wanted":
                    owner.reason = reason
                await self._retire(carrier, cancel=False)
        finally:
            if carrier.task is asyncio.current_task():
                if (
                    self.connected(carrier)
                    and owner.intent == "wanted"
                    and carrier.chromium is None
                    and owner.epoch == epoch
                ):
                    owner.intent = "needs_owner"
                    owner.terminal = BrowserPhase.DISCONNECTED
                carrier.inspecting = False
                carrier.task = None
            _LOGGER.info(
                "device_browser_reconcile_finished",
                extra={
                    **fields,
                    "outcome": outcome,
                    "attempts": carrier.attempts,
                },
            )
        return None

    def _create_scope(self, carrier: DeviceBrowserCarrier, chromium: Chromium, thread_id: str) -> CdpBrowserBackend:
        epoch = carrier.owner.epoch

        def check() -> None:
            self._check_live(carrier)
            if carrier.owner.epoch != epoch or carrier.chromium is not chromium:
                raise BrowserError("Device browser scope has been retired.")

        scope = CdpBrowserBackend(
            chromium, tab_access="global", tab_placement="target_only", fallback_selection=False, check_access=check
        )
        carrier.scopes[thread_id] = scope
        return scope


async def _join(task: asyncio.Task[Chromium | None]) -> Chromium | None:
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        caller = asyncio.current_task()
        if task.cancelled() and (caller is None or not caller.cancelling()):
            raise DeviceBrowserError(
                f"Device browser preparation was interrupted. {_RECOVERY_HINT}", code="device_browser_retry"
            ) from None
        raise


def _resumable_client_available() -> bool:
    return hasattr(EIPDeviceConnection, "browser_open_resumable_cdp")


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

    @asynccontextmanager
    async def _use_scope(self) -> AsyncIterator[CdpBrowserBackend]:
        yield await self._open_scope()

    async def _scope(self) -> CdpBrowserBackend:
        async with self._use_scope() as scope:
            return scope

    async def observe(self, query: BrowserQuery | None = None):
        async with self._use_scope() as scope:
            return await scope.observe(query)

    async def read(self, kind, **kwargs):
        async with self._use_scope() as scope:
            return await scope.read(kind, **kwargs)

    async def _timed_call(self, timeout: float, operation: Callable[[CdpBrowserBackend, float], Awaitable[str]]) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        admission = asyncio.timeout_at(deadline)
        try:
            async with admission, self._use_scope() as scope:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return _ADMISSION_TIMED_OUT
                # Keep scope serialization, but let the native operation report
                # whether its remaining budget expired before or after dispatch.
                admission.reschedule(None)
                return await operation(scope, remaining)
        except TimeoutError:
            if admission.expired():
                return _ADMISSION_TIMED_OUT
            raise

    async def navigate(
        self, url: str = "", *, action: Literal["goto", "back", "forward", "reload"] = "goto", timeout: float = 25
    ) -> str:
        return await self._timed_call(
            timeout, lambda scope, remaining: scope.navigate(url, action=action, timeout=remaining)
        )

    async def interact(self, action, **kwargs):
        async with self._use_scope() as scope:
            return await scope.interact(action, **kwargs)

    async def wait(self, condition: Condition, *, revision: str = "", timeout: float = 10) -> str:
        return await self._timed_call(
            timeout, lambda scope, remaining: scope.wait(condition, revision=revision, timeout=remaining)
        )

    async def tabs(self, action, **kwargs):
        async with self._use_scope() as scope:
            return await scope.tabs(action, **kwargs)

    async def dialog(self, action, **kwargs):
        async with self._use_scope() as scope:
            return await scope.dialog(action, **kwargs)

    async def screenshot(self, **kwargs):
        async with self._use_scope() as scope:
            return await scope.screenshot(**kwargs)

    async def js(self, expression):
        async with self._use_scope() as scope:
            return await scope.js(expression)

    async def cdp(self, method, params=None):
        async with self._use_scope() as scope:
            return await scope.cdp(method, params)

    async def upload(self, target, paths, *, revision):
        raise BrowserError("Device browser bindings do not accept Host files.")

    async def downloads(self):
        raise BrowserError("Device browser bindings do not expose Host files.")

    async def wait_for_handback(self):
        raise BrowserError("Device browsers do not use human takeover or handback.")


class DeviceBrowserBackend(_LazyBrowserBackend):
    def __init__(self, browsers: DeviceBrowsers, carrier: DeviceBrowserCarrier, thread_id: str) -> None:
        super().__init__(self._resolve_scope)
        self._browsers = browsers
        self._identity = carrier.owner.identity
        self._owner_epoch = carrier.owner.epoch
        self._retained = carrier.owner.retained
        self._key = carrier.owner.key
        self._mode = carrier.owner.active_mode
        self._thread_id = thread_id
        self._first_open_interrupted = False
        self._selected_scope: CdpBrowserBackend | None = None
        self._lock = asyncio.Lock()
        self.reference_scope = BrowserReferenceScope()

    def _stale_reason(self, owner: _Owner | None) -> str | None:
        if self._first_open_interrupted:
            return "first_open_interrupted"
        if owner is None or owner.identity != self._identity:
            return "device_authority_changed"
        if owner.epoch != self._owner_epoch:
            return "owner_epoch_changed"
        if self._retained is not None and (owner.retained != self._retained or owner.key != self._key):
            return "retained_authority_changed"
        if self._mode is not None and owner.active_mode != self._mode:
            return "mode_changed"
        return None

    def _raise_stale(self, reason: str) -> Never:
        owner = self._browsers._owners.get(self._identity.device_id)
        diagnostic = owner.last_disconnect if owner is not None else None
        _LOGGER.info(
            "device_browser_binding_stale",
            extra={
                "device_id": self._identity.device_id,
                "generation": self._identity.generation,
                "owner_epoch": self._owner_epoch,
                "reason": reason,
                "owner_reason": owner.reason if owner is not None else None,
                "last_disconnect_reason": diagnostic.reason if diagnostic is not None else None,
            },
        )
        raise BrowserError(_STALE_BINDING)

    def _check_authority(self) -> _Owner:
        owner = self._browsers._owners.get(self._identity.device_id)
        if (reason := self._stale_reason(owner)) is not None:
            self._raise_stale(reason)
        assert owner is not None
        return owner

    def _can_wait_for_carrier(self, owner: _Owner) -> bool:
        return (owner.intent == "wanted" and owner.key is not None) or (
            owner.intent == "cold" and self._selected_scope is None and not self._first_open_interrupted
        )

    @staticmethod
    def _owner_recovery_message(owner: _Owner) -> str:
        hint = "Use the Device browser controls to Reconnect, Retry, or Switch Mode." if owner.key else _RECOVERY_HINT
        return f"Device browser needs owner recovery. {hint}"

    async def _resolve_scope(self) -> CdpBrowserBackend:
        owner = self._check_authority()
        if owner.intent == "needs_owner":
            raise DeviceBrowserError(self._owner_recovery_message(owner), code="device_browser_retry")
        device_id = self._identity.device_id
        carrier = self._browsers.carrier(device_id)
        if carrier is None:
            if self._can_wait_for_carrier(owner):
                raise DeviceBrowserError(_TEMPORARY, code="device_browser_retry")
            self._raise_stale("carrier_lost_without_retention")
        if not carrier.supported:
            self._raise_stale("browser_unsupported")
        if owner.intent == "owner_stopped":
            raise DeviceBrowserError(self._owner_recovery_message(owner), code="device_browser_retry")

        chromium = carrier.chromium
        if chromium is None or not chromium.connected:
            first = self._selected_scope is None
            # Wait only for the existing single flight once any authority has been
            # approved. This path cannot prepare, change mode or obtain approval.
            if not first or owner.intent != "cold":
                task = carrier.task if owner.intent == "wanted" else None
                if task is None:
                    raise DeviceBrowserError(_TEMPORARY, code="device_browser_retry")
                try:
                    async with asyncio.timeout(_RUN_RECONNECT_TIMEOUT):
                        chromium = await _join(task)
                except TimeoutError:
                    raise DeviceBrowserError(_TEMPORARY, code="device_browser_retry") from None
                except DeviceBrowserError:
                    self._check_authority()
                    raise DeviceBrowserError(_TEMPORARY, code="device_browser_retry") from None
            else:
                task = None
                try:
                    async with carrier.command:
                        self._check_authority()
                        task = await self._browsers._start(carrier)
                    chromium = carrier.chromium if task is None else await _join(task)
                except asyncio.CancelledError:
                    if task is not None:
                        self._first_open_interrupted = True
                    raise
                except DeviceBrowserError:
                    if not self._browsers.connected(carrier):
                        self._first_open_interrupted = True
                    self._check_authority()
                    raise
                if chromium is None:
                    status = self._browsers.snapshot(device_id, carrier)
                    raise BrowserError(
                        f"Device browser {status.phase}: {status.reason or 'unavailable'}. {_RECOVERY_HINT}"
                    )

        owner = self._check_authority()
        if owner.intent == "needs_owner":
            raise DeviceBrowserError(self._owner_recovery_message(owner), code="device_browser_retry")
        if chromium is None or carrier.chromium is not chromium or not chromium.connected:
            raise DeviceBrowserError(_TEMPORARY, code="device_browser_retry")
        if not self._browsers.connected(carrier):
            raise DeviceBrowserError(_TEMPORARY, code="device_browser_retry")
        if self._selected_scope is not None and self._retained is None and self._selected_scope.browser is not chromium:
            self._raise_stale("tunnel_replaced_without_retention")
        scope = carrier.scopes.get(self._thread_id)
        return scope if scope is not None else self._browsers._create_scope(carrier, chromium, self._thread_id)

    @asynccontextmanager
    async def _use_scope(self) -> AsyncIterator[CdpBrowserBackend]:
        # Reference validation and dispatch share admission. Concurrent calls queued
        # behind a disrupted operation must check the epoch before borrowing a scope.
        async with self._lock:
            self.reference_scope.check()
            scope = await self._open_scope()
            previous, self._selected_scope = self._selected_scope, scope
            if previous is None:
                owner = self._check_authority()
                self._mode, self._retained, self._key = owner.active_mode, owner.retained, owner.key
            elif previous is not scope:
                self.reference_scope.advance()
                raise BrowserRuntimeChanged("Device browser connection changed.")
            yield scope

    def status(self) -> str:
        device_id = self._identity.device_id
        owner = self._browsers._owners.get(device_id)
        if owner is None or self._stale_reason(owner) is not None:
            return f"unavailable: {_STALE_BINDING}"
        if owner.intent == "needs_owner":
            return f"unavailable: {self._owner_recovery_message(owner)}"
        if self._browsers.carrier(device_id) is None and not self._can_wait_for_carrier(owner):
            return f"unavailable: {_STALE_BINDING}"
        status = self._browsers.snapshot(device_id)
        phase = status.phase.value
        label = "ready" if phase == "connected" else "lazy" if phase == "idle" else phase
        if status.mode is not None:
            label = f"{label}, {status.mode.value}"
        return f"{label} ({status.reason})" if status.reason else label


def unavailable_browser_binding(key: str, reason: str) -> BrowserBinding:
    async def unavailable() -> CdpBrowserBackend:
        raise BrowserError(reason)

    return BrowserBinding(key, _LazyBrowserBackend(unavailable), supported_tools=frozenset())
