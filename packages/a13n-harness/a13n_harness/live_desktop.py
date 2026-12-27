"""Live desktop media, coordinate anchors, and run-local control authority."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import AbstractAsyncContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal

import anyio
from a13n_logging import get_logger
from pydantic_ai import BinaryImage
from pydantic_ai.realtime import RealtimeError, RealtimeSession

from a13n_harness.capabilities.overlay import OVERLAY_CAPABILITY_ID, OverlayTarget, _OverlayRunCapability
from a13n_harness.environment.computer import ComputerDispatchCheck, ComputerObservation
from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
from a13n_harness.errors import RunError
from a13n_harness.providers.model.realtime import LiveDesktopMediaPolicy, reconnecting_send

if TYPE_CHECKING:
    from a13n_harness.context import AgentContext
    from a13n_harness.environment.mounts import EnvironmentMountInfo
    from a13n_harness.environment.providers import BoundEnvironment


type LiveDesktopMode = Literal["guide", "control"]
type _InterruptReason = Literal["barge_in", "yield", "target_changed", "reconnected", "stopped"]
_ANCHOR_SECONDS = 90


@dataclass(frozen=True, slots=True)
class LiveDesktopConfig:
    """Select an Environment mount or a Host-pushed, guide-only source."""

    mode: LiveDesktopMode = "guide"
    mount: str | None = None
    target_id: str | None = None
    frame_delivery: Callable[[], AbstractAsyncContextManager[bool]] | None = None

    def __post_init__(self) -> None:
        if self.mode not in {"guide", "control"}:
            raise ValueError("Desktop mode must be guide or control")
        if self.mount is None and (self.mode == "control" or self.target_id is not None):
            raise ValueError("Desktop control and display IDs require an Environment mount")


@dataclass(frozen=True, slots=True)
class _ControlEpoch:
    share_epoch: int
    control_epoch: int


class _ControlInterrupted(EnvironmentError):
    def __init__(self, reason: _InterruptReason) -> None:
        super().__init__(
            "Live desktop control was interrupted.",
            code="live_desktop_interrupted",
            details={"reason": reason, "dispatch_stage": "pre_dispatch"},
        )


@dataclass(slots=True)
class _PendingDispatch:
    task: asyncio.Task[Any] | None = None
    started: bool = False
    interrupted: _InterruptReason | None = None


class LiveControlGate:
    """Admit validated mutations in FIFO order and fence every dispatch by epoch."""

    def __init__(self) -> None:
        self._epoch = _ControlEpoch(0, 0)
        self._reason: _InterruptReason = "stopped"
        self._validating = asyncio.Lock()
        self._busy = False
        self._dispatch: _PendingDispatch | None = None
        self._waiters: deque[asyncio.Future[_InterruptReason | None]] = deque()
        self._watchers: set[Callable[[_InterruptReason], None]] = set()

    @property
    def epoch(self) -> _ControlEpoch:
        return self._epoch

    def check(self, epoch: _ControlEpoch) -> None:
        if epoch != self._epoch:
            raise _ControlInterrupted(self._reason)

    @contextmanager
    def watch(self, epoch: _ControlEpoch, notify: Callable[[_InterruptReason], None]) -> Iterator[None]:
        if epoch != self._epoch:
            notify(self._reason)
        else:
            self._watchers.add(notify)
        try:
            yield
        finally:
            self._watchers.discard(notify)

    def interrupt(self, reason: _InterruptReason, *, new_share: bool = False) -> None:
        self._epoch = _ControlEpoch(self._epoch.share_epoch + new_share, self._epoch.control_epoch + 1)
        self._reason = reason
        while self._watchers:
            notify = self._watchers.pop()
            notify(reason)
        pending = self._dispatch
        if pending is not None and pending.task is not None and not pending.started:
            pending.interrupted = reason
            pending.task.cancel()
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(reason)

    def _release(self) -> None:
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(None)
                return
        self._busy = False

    async def run[T, R](
        self,
        epoch: _ControlEpoch,
        prepare: Callable[[], Awaitable[T]],
        execute: Callable[[T], Awaitable[R]],
    ) -> R:
        waiter: asyncio.Future[_InterruptReason | None] | None = None
        async with self._validating:
            self.check(epoch)
            prepared = await prepare()
            self.check(epoch)
            if self._busy:
                waiter = asyncio.get_running_loop().create_future()
                self._waiters.append(waiter)
            else:
                self._busy = True
        if waiter is not None:
            try:
                reason = await waiter
            except asyncio.CancelledError:
                if not waiter.cancelled() and waiter.result() is None:
                    self._release()
                raise
            if reason is not None:
                raise _ControlInterrupted(reason)
        try:
            self.check(epoch)
            return await execute(prepared)
        finally:
            self._release()

    async def dispatch[R](
        self,
        epoch: _ControlEpoch,
        invoke: Callable[[ComputerDispatchCheck], Coroutine[Any, Any, R]],
    ) -> R:
        pending = self._dispatch = _PendingDispatch()

        def before_dispatch() -> None:
            self.check(epoch)
            pending.started = True

        async def checked() -> R:
            self.check(epoch)
            return await invoke(before_dispatch)

        task = pending.task = asyncio.create_task(checked())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            caller = asyncio.current_task()
            if pending.interrupted is not None and caller is not None and not caller.cancelling():
                raise _ControlInterrupted(pending.interrupted) from None
            if not pending.started:
                task.cancel()
            # Once the provider starts input, keep the gate until the receipt and cleanup settle.
            await self.drain()
            raise
        finally:
            self._dispatch = None

    async def drain(self) -> None:
        task = self._dispatch.task if self._dispatch is not None else None
        if task is None:
            return
        with anyio.CancelScope(shield=True):
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
        if not task.cancelled():
            task.exception()


@dataclass(frozen=True, slots=True)
class _LiveTarget:
    mount: str
    target_id: str | None
    execution_id: str
    generation: str


@dataclass(frozen=True, slots=True)
class _ControlSnapshot:
    epoch: _ControlEpoch
    mode: LiveDesktopMode
    target: _LiveTarget | None
    dimensions: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _Admission:
    epoch: _ControlEpoch
    target: _LiveTarget
    dimensions: tuple[int, int] | None


class LiveDesktopBinding:
    """Local tools share one live target and a lazy EIP coordinate anchor."""

    def __init__(self, config: LiveDesktopConfig, *, max_dimension: int = 1280) -> None:
        self.config = config
        self.paused = False
        self._tool_entry: ContextVar[_ControlSnapshot | None] = ContextVar("live_desktop_tool_entry", default=None)
        self.gate = LiveControlGate()
        self.target: _LiveTarget | None = None
        self.dimensions: tuple[int, int] | None = None
        self._stale_dimensions: tuple[int, int] | None = None
        self.overlay: _OverlayRunCapability | None = None
        self._max_dimension = max_dimension
        self._anchor: ComputerObservation | None = None
        self._anchor_at = 0.0
        self._anchor_lock = asyncio.Lock()

    def interrupt(self, reason: _InterruptReason, *, new_share: bool = False) -> None:
        self.gate.interrupt(reason, new_share=new_share)
        if reason != "barge_in":
            self._anchor = None
        if new_share:
            self.target = None
            self.dimensions = None
            self._stale_dimensions = None

    def begin_frame(self, dimensions: tuple[int, int]) -> bool:
        if dimensions == self._stale_dimensions:
            return False
        if self.dimensions is not None and self.dimensions != dimensions:
            self.interrupt("target_changed")
            self.dimensions = None
        return True

    def delivered_frame(self, dimensions: tuple[int, int], share_epoch: int) -> None:
        # An in-flight send can finish after a lazy observation disproves its geometry.
        if share_epoch == self.gate.epoch.share_epoch and dimensions != self._stale_dimensions:
            self._stale_dimensions = None
            self.dimensions = dimensions

    def snapshot(self, environment: BoundEnvironment) -> _ControlSnapshot:
        target = self.target
        mount = self.config.mount
        if target is None and mount is not None and not self.paused:
            try:
                execution_id, generation = environment._mount_execution(mount)
            except EnvironmentError:
                pass  # Preserve the unavailable target if the mount opens during validation.
            else:
                target = _LiveTarget(mount, self.config.target_id, execution_id, generation)
        return _ControlSnapshot(self.gate.epoch, self.config.mode, target, self.dimensions)

    @contextmanager
    def tool_entry(self, snapshot: _ControlSnapshot | None) -> Iterator[None]:
        token = self._tool_entry.set(snapshot)
        try:
            yield
        finally:
            self._tool_entry.reset(token)

    def tool_entry_current(self) -> bool:
        entry = self._tool_entry.get()
        return entry is None or entry.epoch == self.gate.epoch

    def admit(
        self,
        environment: BoundEnvironment,
        *,
        alias: str | None = None,
        mutate: bool = False,
        require_live_frame: bool = True,
    ) -> _Admission:
        entry = self._tool_entry.get()
        if entry is not None:
            self.gate.check(entry.epoch)
        current = self.snapshot(environment)
        if entry is not None and entry != current:
            raise EnvironmentError(
                "The live desktop changed during tool validation.",
                code="environment_stale_mount",
                details={"dispatch_stage": "pre_dispatch"},
            )
        if mutate and current.mode != "control":
            raise EnvironmentError("Live desktop is in guide mode.", code="environment_denied")
        target = current.target
        if target is None or (require_live_frame and (self.target is None or current.dimensions is None)):
            raise EnvironmentError("No Environment desktop is active for this input.", code="live_desktop_unavailable")
        if alias is not None and alias != target.mount:
            raise EnvironmentError("The active desktop is on another mount.", code="environment_selection_invalid")
        return _Admission(current.epoch, target, current.dimensions if require_live_frame else None)

    def require_mount(self, environment: BoundEnvironment, admission: _Admission) -> EnvironmentMountInfo:
        self.gate.check(admission.epoch)
        target = admission.target
        for mount in environment.snapshot.mounts:
            if mount.name == target.mount and environment._mount_execution(target.mount) == (
                target.execution_id,
                target.generation,
            ):
                return mount
        raise EnvironmentError(
            "The active desktop mount changed.",
            code="environment_stale_mount",
            details={"dispatch_stage": "pre_dispatch"},
        )

    def check_observation(self, admission: _Admission, observation: ComputerObservation) -> None:
        target = admission.target
        if (
            observation.execution_id != target.execution_id
            or observation.observed_generation != target.generation
            or (target.target_id is not None and observation.target_id != target.target_id)
        ):
            raise EnvironmentError(
                "Observation belongs to another desktop target.",
                code="environment_stale_mount",
                details={"dispatch_stage": "pre_dispatch"},
            )

    async def resolve(self, environment: BoundEnvironment, admission: _Admission) -> ComputerObservation:
        """Stream frames allocate no Basis slots. Only a live tool resolves an ordinary observe anchor."""
        async with self._anchor_lock:
            mount = self.require_mount(environment, admission)
            if EnvironmentAction.COMPUTER_OBSERVE not in mount.permission_ceiling.operations:
                raise EnvironmentError("Desktop observation is denied.", code="environment_denied")
            if self._anchor is None or monotonic() - self._anchor_at >= _ANCHOR_SECONDS:
                started = monotonic()
                screenshot = await environment.computer.observe(
                    alias=admission.target.mount,
                    target_id=admission.target.target_id,
                    max_dimension=self._max_dimension,
                    expected_execution_id=admission.target.execution_id,
                )
                self.require_mount(environment, admission)
                self.check_observation(admission, screenshot.observation)
                if (screenshot.observation.width, screenshot.observation.height) != admission.dimensions:
                    self._stale_dimensions = admission.dimensions
                    self.dimensions = None
                    self.interrupt("target_changed")
                    raise EnvironmentError(
                        "The observed desktop geometry differs from the delivered frame.",
                        code="environment_stale_mount",
                        details={"dispatch_stage": "pre_dispatch"},
                    )
                self._anchor = screenshot.observation
                self._anchor_at = started
            return self._anchor


class LiveDesktopController:
    """Share one desktop through a running native live session."""

    def __init__(self, config: LiveDesktopConfig, policy: LiveDesktopMediaPolicy) -> None:
        self.media_policy = policy
        self.error: EnvironmentError | None = None
        self._binding = LiveDesktopBinding(config, max_dimension=policy.max_dimension)
        self._session: RealtimeSession | None = None
        self._environment: BoundEnvironment | None = None
        self._pump: asyncio.Task[None] | None = None
        self._change = asyncio.Lock()
        self._pending = asyncio.Event()
        self._latest: tuple[bytes, int, int] | None = None
        self._closed = False
        self._resolved_target_id: str | None = None

    @property
    def config(self) -> LiveDesktopConfig:
        return self._binding.config

    @property
    def share_epoch(self) -> int:
        """Identity of the current share within this session, including repeated targets."""
        return self._binding.gate.epoch.share_epoch

    @property
    def target_id(self) -> str | None:
        """Resolved display ID, or the requested display while capture is opening."""
        return self._resolved_target_id or self.config.target_id

    async def _start(self, context: AgentContext, session: RealtimeSession) -> None:
        self._session = session
        self._environment = context.environment
        overlay = context._run_capability(OVERLAY_CAPABILITY_ID)
        if isinstance(overlay, _OverlayRunCapability):
            self._binding.overlay = overlay
            overlay.updates_paused = self._binding.paused
        await self._restart_pump()

    async def _restart_pump(self) -> None:
        self.error = None
        if self._session is None or self._binding.paused or self._closed:
            return
        await self._set_overlay_target(self.config.mount, self.config.target_id)
        self._pause_overlay_updates(False)
        if self.media_policy.enabled:
            self._pump = asyncio.create_task(self._run_pump(self._session, self.config))

    def _pause_overlay_updates(self, paused: bool) -> None:
        if self._binding.overlay is not None:
            self._binding.overlay.updates_paused = paused

    async def _stop_pump(self) -> None:
        task, self._pump = self._pump, None
        self._latest = None
        self._pending.clear()
        self._resolved_target_id = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _clear_overlay(self) -> None:
        if self._binding.overlay is not None:
            await self._binding.overlay.clear()

    async def _set_overlay_target(self, mount: str | None, target_id: str | None) -> None:
        if self._binding.overlay is not None:
            await self._binding.overlay.set_target(OverlayTarget(mount, target_id, self.share_epoch))

    async def _run_pump(self, session: RealtimeSession, config: LiveDesktopConfig) -> None:
        try:
            if config.mount is None:
                while True:
                    await self._pending.wait()
                    frame, self._latest = self._latest, None
                    self._pending.clear()
                    if frame is not None:
                        await self._send_frame(session, *frame)
            else:
                assert self._environment is not None
                async with self._environment.computer.open_screen_stream(
                    alias=config.mount,
                    target_id=config.target_id,
                    max_dimension=self.media_policy.max_dimension,
                    min_interval_ms=self.media_policy.min_interval_ms,
                    diff_skip=self.media_policy.diff_skip,
                ) as stream:
                    target = _LiveTarget(config.mount, stream.target_id, stream.execution_id, stream.generation)
                    self._resolved_target_id = target.target_id
                    self._binding.target = target
                    await self._set_overlay_target(target.mount, target.target_id)
                    async for frame in stream:
                        await self._send_frame(session, frame.jpeg, frame.width, frame.height)
        except EnvironmentError as error:
            self.error = error
            get_logger(__name__).warning("Live desktop capture stopped", extra={"code": error.code})
        except Exception:
            self.error = EnvironmentError("Desktop frame delivery failed.", code="live_desktop_delivery_failed")
            get_logger(__name__).exception("Live desktop pump failed")
        finally:
            # An explicit stop has already fenced the share with the Host's reason.
            if self._pump is asyncio.current_task():
                self._binding.interrupt("stopped", new_share=True)
                self._resolved_target_id = None
                await self._clear_overlay()

    async def _send_frame(self, session: RealtimeSession, jpeg: bytes, width: int, height: int) -> None:
        dimensions = (width, height)
        share_epoch = self._binding.gate.epoch.share_epoch
        if not self._binding.begin_frame(dimensions):
            return
        image = BinaryImage(data=jpeg, media_type="image/jpeg")
        delivery = self.config.frame_delivery
        sent = False
        try:
            if delivery is None:
                await session.send(image, respond=False)
                sent = True
            else:
                async with delivery() as allowed:
                    if not allowed:
                        return
                    await session.send(image, respond=False)
                    sent = True
        except RealtimeError as error:
            # The delivery scope must observe a failed send before we drop a stale frame.
            if reconnecting_send(session, error):
                return
            raise
        if sent:
            self._binding.delivered_frame(dimensions, share_epoch)

    def offer_frame(self, jpeg: bytes, *, width: int, height: int) -> bool:
        """Offer a Host guide frame; replace an older pending frame if the provider is busy."""
        if (
            not self.media_policy.enabled
            or self.config.mount is not None
            or self._binding.paused
            or self._closed
            or self.error is not None
        ):
            return False
        if not jpeg or width < 1 or height < 1:
            raise ValueError("A desktop frame requires JPEG data and positive pixel dimensions")
        self._latest = (jpeg, width, height)
        self._pending.set()
        return True

    async def switch(self, config: LiveDesktopConfig) -> None:
        """Revoke the current share, close its stream, and select a new source or mode."""
        async with self._change:
            if self._closed:
                raise RunError("Live desktop is closed.", code="live_desktop_closed")
            if (self.config.mount, self.config.target_id, self.config.frame_delivery) == (
                config.mount,
                config.target_id,
                config.frame_delivery,
            ):
                if config.mode != self.config.mode:
                    self._binding.interrupt("yield" if config.mode == "guide" else "target_changed")
                    self._binding.config = config
                    await self._clear_overlay()
                return
            self._pause_overlay_updates(True)
            self._binding.interrupt("target_changed", new_share=True)
            self._binding.config = config
            await self._stop_pump()
            await self._clear_overlay()
            await self._restart_pump()

    async def on_reconnected(self, *, state_restored: bool) -> None:
        """Fence old desktop work and get a fresh first frame from the Environment."""
        async with self._change:
            if self._closed or self.config.mount is None:
                return
            self._binding.interrupt("reconnected", new_share=True)
            if not state_restored and self.config.mode == "control":
                self._binding.config = replace(self.config, mode="guide")
            self._pause_overlay_updates(True)
            await self._stop_pump()
            await self._clear_overlay()
            if self.error is None and not self._binding.paused:
                await self._restart_pump()

    async def pause(self) -> None:
        async with self._change:
            if not self._binding.paused and not self._closed:
                self._binding.paused = True
                self._pause_overlay_updates(True)
                self._binding.interrupt("yield", new_share=True)
                await self._stop_pump()
                await self._clear_overlay()

    async def resume(self) -> None:
        async with self._change:
            if self._binding.paused and not self._closed:
                self._binding.paused = False
                await self._restart_pump()

    async def yield_control(self) -> None:
        """Return control to the human while continuing to share the desktop in guide mode."""
        async with self._change:
            self._binding.interrupt("yield")
            self._binding.config = replace(self.config, mode="guide")
            await self._clear_overlay()

    async def _barge_in(self) -> None:
        self._binding.interrupt("barge_in")
        await self._clear_overlay()

    async def _close(self) -> None:
        async with self._change:
            if not self._closed:
                self._closed = True
                self._binding.paused = True
                self._pause_overlay_updates(True)
                self._binding.interrupt("stopped", new_share=True)
                await self._stop_pump()
                await self._binding.gate.drain()
                try:
                    await self._clear_overlay()
                except RunError as error:
                    if error.code not in {"event_emitter_closed", "event_consumer_stopped"}:
                        raise
