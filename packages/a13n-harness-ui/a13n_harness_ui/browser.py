"""Shared headed Chromium: cdp-use automation and platform-native viewing."""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import anyio
from a13n_harness.capabilities.browser import (
    BrowserError,
    BrowserHumanControl,
    BrowserObservation,
    BrowserQuery,
    BrowserScreenshot,
    BrowserTab,
    BrowserTabAction,
)
from a13n_harness.capabilities.browser.actions import Action, Clip, Condition
from a13n_harness.capabilities.browser.cdp import Chromium, Page
from a13n_harness.capabilities.browser.geometry import (
    BrowserResizeResult,
    BrowserSize,
    DisplaySize,
    ViewportSize,
    display_bounds,
)
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from pydantic import Field, JsonValue

from a13n_harness_ui.browser_capture import window_ids
from a13n_harness_ui.browser_display import VncDesktop, sway_command, sway_windows
from a13n_harness_ui.browser_drivers import (
    A13nRuntimeDriver,
    BrowserAttachment,
    BrowserDriver,
    BrowserFeatures,
    BrowserPresentation,
    ExternalCdpDriver,
    LocalBrowserDriver,
    LocalLinuxDriver,
    LocalMacDriver,
    LocalPresentation,
    OwnerFenced,
    ViewerChannel,
    destination_display,
)
from a13n_harness_ui.browser_handback import BrowserHandback
from a13n_harness_ui.browser_macos import MacDesktop, open_capture_settings
from a13n_harness_ui.browser_setup import BrowserPlatform, BrowserSetup, host_platform, inspect_browser
from a13n_harness_ui.configuration.models import (
    A13nRuntimeBrowserBackend,
    BrowserConfiguration,
    ExternalCdpBrowserBackend,
)
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.surfaces import SurfaceModel

CONTROL_LEASE_SECONDS = 300


class BrowserState(SurfaceModel):
    platform: BrowserPlatform = Field(default_factory=host_platform)
    session_id: str = ""
    status: Literal["disabled", "starting", "enabled", "ready", "stopped", "failed"] = "disabled"
    page_count: int = 0
    control: Literal["agent", "human"] = "agent"
    control_episode: int = 0
    control_remaining_seconds: float | None = None
    url: str = ""
    error: str | None = None
    features: BrowserFeatures = Field(default_factory=BrowserFeatures)
    resize_available: bool = True
    viewport_resize_available: bool = False
    display_size: BrowserSize | None = None
    page_viewport: BrowserSize | None = None
    geometry_revision: int = 0
    runtime_generation: str = ""


class BrowserBackendSummary(SurfaceModel):
    kind: Literal["local", "external_cdp", "a13n_runtime"] = "local"
    endpoint_display: str | None = None


class BrowserConfigurationSummary(SurfaceModel):
    mode: Literal["auto", "disabled"] = "auto"
    backend: BrowserBackendSummary = Field(default_factory=BrowserBackendSummary)
    executable: str | None = None
    vnc_executable: str | None = None
    default_display_size: DisplaySize | None = None

    @classmethod
    def from_configuration(cls, configuration: BrowserConfiguration) -> BrowserConfigurationSummary:
        backend = configuration.backend
        address = (
            destination_display(backend.endpoint)
            if isinstance(backend, ExternalCdpBrowserBackend)
            else destination_display(backend.base_url)
            if isinstance(backend, A13nRuntimeBrowserBackend)
            else None
        )
        return cls(
            mode=configuration.mode,
            backend=BrowserBackendSummary(kind=backend.kind, endpoint_display=address),
            executable=configuration.executable,
            vnc_executable=configuration.vnc_executable,
            default_display_size=configuration.default_display_size,
        )


class BrowserRuntimeState(SurfaceModel):
    platform: BrowserPlatform = Field(default_factory=host_platform)
    status: Literal["disabled", "starting", "ready", "failed"] = "disabled"
    configuration: BrowserConfigurationSummary = Field(default_factory=BrowserConfigurationSummary)
    features: BrowserFeatures = Field(default_factory=BrowserFeatures)
    available: bool = False
    restart_required: bool = False
    error: str | None = None


class BrowserCommand(SurfaceModel):
    session_id: str = Field(min_length=1, max_length=80)


class BrowserHandbackRequest(BrowserCommand):
    control_episode: int = Field(ge=0)


class BrowserAccessRequest(BrowserCommand):
    control_token: str = Field(default="", max_length=80, repr=False)


class BrowserGeometryRequest(BrowserAccessRequest):
    control_episode: int = Field(ge=0)
    runtime_generation: str = Field(min_length=1, max_length=80)
    mode: Literal["desktop", "viewport"]
    size: ViewportSize


class BrowserGeometryChange(SurfaceModel):
    result: BrowserResizeResult
    state: BrowserState


class BrowserAccess(SurfaceModel):
    protocol: Literal["vnc", "jpeg"] = "vnc"
    ticket: str
    control: bool
    password: str | None = Field(repr=False)


class BrowserControl(SurfaceModel):
    state: BrowserState
    control_token: str = Field(repr=False)


class HostBrowserError(HarnessUiError, BrowserError):
    pass


class CannotFitViewport(BrowserError):
    """The requested native window exceeds the available work area."""


class HumanBrowserControl(HarnessUiError, BrowserHumanControl):
    pass


def failure(message: str, code: str = "operation_failed") -> HarnessUiError:
    if code == "human_control":
        return HumanBrowserControl(message, code="browser_human_control")
    return HostBrowserError(message, code="browser_" + code)


async def require_browser(configuration: BrowserConfiguration, *, no_sandbox: bool = False) -> BrowserSetup:
    setup = await inspect_browser(configuration, no_sandbox=no_sandbox)
    if not setup.ready or setup.browser is None:
        raise failure(setup.message, "runtime_not_ready")
    return setup


@dataclass
class Binding:
    identity: str = field(default_factory=lambda: "browser_" + secrets.token_hex(12))
    status: Literal["enabled", "ready", "stopped", "failed"] = "enabled"
    scope: CdpBrowserBackend | None = None
    preview_window: int | None = None
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    retiring: bool = False
    error: str | None = None

    @property
    def selected_target(self) -> str | None:
        return self.scope.selected_target if self.scope else None

    @property
    def page(self) -> Page | None:
        if self.scope is None or not self.scope.targets:
            return None
        try:
            return self.scope.page
        except BrowserError:
            return None


class HostBrowsers:
    def __init__(
        self,
        *,
        root: Path,
        available: bool,
        authorize: Callable[[str], Awaitable[None]],
        configuration: BrowserConfiguration | None = None,
        no_sandbox: bool = False,
        api_keys: ApiKeyStore | None = None,
    ) -> None:
        self.configuration = configuration or BrowserConfiguration()
        self.no_sandbox = no_sandbox
        self.api_keys = api_keys
        self.driver = self.external_driver(self.configuration)
        self.local_driver: LocalBrowserDriver | None = None
        self.attachment: BrowserAttachment | None = None
        self.remote_viewport_resize: Literal["native", "unsupported", "unknown"] = "unknown"
        self.root = root / "profile"
        self.available, self.authorize = available, authorize
        self.handback = BrowserHandback()
        self.bindings: dict[str, Binding] = {}
        self.human_tabs: dict[str, tuple[str, str]] = {}
        self.detached_urls: dict[str, str] = {}
        self.runtime: Chromium | None = None
        self.runtime_failed = False
        self.runtime_ready = False
        self.local_standby = False
        self.prepared = False
        self.startup_error: str | None = None
        self.keepalive: str | None = None
        self.desktop: VncDesktop | MacDesktop | None = None
        self.native_windows: dict[int, int] = {}
        self.process: asyncio.subprocess.Process | None = None
        self.monitor: asyncio.Task | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        self.lifecycle = asyncio.Lock()
        self.control_lock = asyncio.Lock()
        self.operations: set[asyncio.Future[None]] = set()
        self.released = asyncio.Event()
        self.released.set()
        self.human_thread = ""
        self.control_token = ""
        self.control_deadline: float | None = None
        self.lease_task: asyncio.Task[None] | None = None
        self.control_episode = 0
        self.tickets: dict[str, tuple[str, str, int, bool, float]] = {}
        self.connections: dict[ViewerChannel, str] = {}
        self.controller: ViewerChannel | None = None
        self.generation = 0
        self.control_generation = 0
        self.runtime_generation = ""
        self.geometry_revision = 0
        self.geometry_changed = asyncio.Event()
        self.measured_viewports: dict[str, BrowserSize] = {}
        self.display_unconfirmed = False
        self.geometry_changing = False

    def external_driver(self, configuration: BrowserConfiguration) -> BrowserDriver | None:
        match configuration.backend:
            case ExternalCdpBrowserBackend() as backend:
                return ExternalCdpDriver(backend, self.api_keys)
            case A13nRuntimeBrowserBackend() as backend:
                return A13nRuntimeDriver(backend, self.api_keys)
            case _:
                return None

    @property
    def features(self) -> BrowserFeatures:
        if self.driver is not None:
            return self.driver.features.model_copy(update={"viewport_resize": self.remote_viewport_resize})
        viewer = self.desktop.viewer if self.desktop else {"macos": "jpeg", "linux": "vnc"}.get(host_platform())
        if viewer == "jpeg":
            return LocalMacDriver.features
        if viewer == "vnc":
            return LocalLinuxDriver.features.model_copy(
                update={
                    "desktop_resize": bool(self.desktop and self.desktop.resize_available),
                    "clipboard": "unicode_text" if self.desktop and self.desktop.wayland else "text",
                }
            )
        return BrowserFeatures()

    @property
    def presentation(self) -> BrowserPresentation | None:
        if self.attachment is not None:
            return self.attachment.presentation
        if self.desktop is not None:
            return LocalPresentation(self.desktop, "jpeg" if self.features.viewer == "jpeg" else "vnc")
        return None

    def make_scope(self, thread_id: str, item: Binding, runtime: Chromium | None = None) -> CdpBrowserBackend:
        browser = runtime or self.runtime
        assert browser is not None

        def check_access() -> None:
            self.checked(thread_id, item.identity)

        return CdpBrowserBackend(
            browser,
            new_window=not isinstance(self.driver, ExternalCdpDriver),
            check_access=check_access,
            tab_placement="target_only" if self.driver is not None else "thread_window",
        )

    def publish_geometry(self, *, changed: bool = False) -> None:
        if changed:
            self.geometry_revision += 1
        previous, self.geometry_changed = self.geometry_changed, asyncio.Event()
        previous.set()

    def display_size(self) -> BrowserSize | None:
        if self.runtime_failed or self.display_unconfirmed:
            return None
        if isinstance(self.driver, A13nRuntimeDriver):
            return self.driver.size
        if isinstance(self.desktop, VncDesktop):
            return BrowserSize(width=self.desktop.size[0], height=self.desktop.size[1])
        return None

    @property
    def owners(self) -> dict[str, str]:
        return {
            target: thread
            for thread, item in self.bindings.items()
            if item.scope is not None
            for target in item.scope.targets
        }

    @property
    def _standby_ready(self) -> bool:
        return self.driver is None and self.local_standby and not self.runtime_failed

    def runtime_state(self) -> BrowserRuntimeState:
        enabled = self.available and self.configuration.mode != "disabled"
        return BrowserRuntimeState(
            status=(
                "disabled"
                if not enabled
                else "ready"
                if self.runtime_ready or self._standby_ready
                else "failed"
                if self.startup_error
                else "starting"
            ),
            configuration=BrowserConfigurationSummary.from_configuration(self.configuration),
            features=self.features,
            available=self.available,
            error=self.startup_error if enabled else self.unavailable_reason(),
        )

    def state(self, thread_id: str) -> BrowserState:
        item = self.bindings.get(thread_id)
        if item is None:
            if not self.available or self.configuration.mode == "disabled":
                return BrowserState()
            return BrowserState(
                status=(
                    "failed"
                    if self.startup_error
                    else "enabled"
                    if self.runtime_ready or self._standby_ready
                    else "starting"
                ),
                features=self.features,
                error=self.startup_error,
                geometry_revision=self.geometry_revision,
                runtime_generation=self.runtime_generation,
            )
        target, page = item.selected_target, item.page
        return BrowserState(
            session_id=item.identity,
            status=item.status,
            page_count=len(item.scope.targets) if item.scope else 0,
            control="human" if self.human_thread else "agent",
            control_episode=self.control_episode,
            control_remaining_seconds=(
                max(0, self.control_deadline - time.monotonic()) if self.control_deadline is not None else None
            ),
            url=page.url if page else self.detached_urls.get(target or "", ""),
            error=item.error,
            features=self.features,
            resize_available=self.features.desktop_resize,
            viewport_resize_available=(
                self.features.viewport_resize != "unsupported" and item.status == "ready" and target is not None
            ),
            display_size=self.display_size(),
            page_viewport=self.measured_viewports.get(target or ""),
            geometry_revision=self.geometry_revision,
            runtime_generation=self.runtime_generation,
        )

    async def prepare_startup(self) -> None:
        """Prepare remote backends at startup; keep local Chromium lazy until first use."""
        if not self.available or self.configuration.mode == "disabled":
            return
        if self.driver is not None:
            await self.prepare()
            return
        async with self.control_lock, self.lifecycle:
            if self.runtime_ready or self.local_standby or self.prepared:
                return
            self.startup_error = None
            try:
                await require_browser(self.configuration, no_sandbox=self.no_sandbox)
                self.runtime_failed = False
                self.local_standby = True
                self.publish_geometry()
            except Exception as exc:
                self.failed(str(exc))

    async def prepare(self, *, retry: bool = False) -> None:
        """Prepare the shared process without allocating conversation pages."""
        if not self.available or self.configuration.mode == "disabled":
            return
        async with self.control_lock, self.lifecycle:
            if self.prepared and not retry:
                return
            self.prepared = True
            self.startup_error = None
            try:
                await self.launch()
                self.runtime_failed = False
                self.runtime_ready = True
                if self.driver is None:
                    self.local_standby = True
                self.publish_geometry()
            except Exception as exc:
                self.failed(str(exc))

    def unavailable_reason(self) -> str:
        if not self.available:
            return "Host computer sharing is unavailable."
        if self.configuration.mode == "disabled":
            return "Browser is disabled in settings."
        if self.startup_error:
            return f"Browser startup failed: {self.startup_error}"
        if not self.runtime_ready and not self._standby_ready:
            return "Browser is still starting."
        return "Thread browser binding is being retired."

    async def admit(self, thread_id: str) -> str | None:
        """Capture only a ready runtime or verified local standby; never launch Chromium here."""
        if not self.available or self.configuration.mode == "disabled":
            return None
        await self.authorize(thread_id)
        if self.runtime_failed:
            return None
        if not self.runtime_ready and not self._standby_ready:
            return None
        if self.runtime_ready and self.runtime is None:
            return None
        item = self.bindings.get(thread_id)
        if item is not None and (item.retiring or (item.closed.is_set() and item.status not in {"stopped", "failed"})):
            return None
        if item is None or item.status in {"stopped", "failed"}:
            item = self.bindings[thread_id] = Binding(status="ready")
            if self.runtime is not None:
                item.scope = self.make_scope(thread_id, item)
        return item.identity

    async def ensure_scope(self, thread_id: str, binding: str) -> CdpBrowserBackend:
        """Wake a local standby Chromium runtime on demand for the first browser operation."""
        item = self.checked(thread_id, binding)
        if item.scope is not None and self.runtime_ready and not self.runtime_failed:
            return item.scope
        if not self._standby_ready or item.status != "ready":
            raise failure("Browser is not running.", "not_ready")
        async with self.control_lock, self.lifecycle:
            item = self.checked(thread_id, binding)
            if self.human_thread:
                raise failure("The user controls the browser. Ask for handback.", "human_control")
            if item.status != "ready" or self.runtime_failed:
                raise failure("Browser is not running.", "not_ready")
            if not self.runtime_ready or self.runtime is None:
                self.prepared = True
                self.startup_error = None
                try:
                    await self.launch()
                    self.runtime_failed = False
                    self.runtime_ready = True
                    self.publish_geometry()
                except Exception as exc:
                    self.failed(str(exc))
                    raise failure(f"Chromium startup failed: {exc}", "runtime_unavailable") from exc
            if item.scope is None:
                item.scope = self.make_scope(thread_id, item)
            return item.scope

    async def open(self, thread_id: str) -> BrowserState:
        await self.authorize(thread_id)
        if self.configuration.mode == "disabled":
            raise failure("Browser is disabled in settings.", "disabled")
        await self.prepare(retry=True)
        binding = await self.admit(thread_id)
        if binding is None:
            raise failure(self.startup_error or "Hand back browser control before opening a page.", "not_ready")
        item = self.checked(thread_id, binding)
        if item.status == "ready" and item.selected_target is None:
            await self.backend(thread_id, binding).tabs("new")
            return self.state(thread_id)
        return await self.start(thread_id, binding)

    def binding(self, thread_id: str) -> str | None:
        item = self.bindings.get(thread_id)
        return item.identity if item and item.status not in {"stopped", "failed"} else None

    def checked(self, thread_id: str, identity: str) -> Binding:
        item = self.bindings.get(thread_id)
        if item is None or item.identity != identity:
            raise failure("Browser session changed. Refresh before acting.", "session_conflict")
        return item

    async def inspect(self, configuration: BrowserConfiguration) -> BrowserSetup:
        if configuration.mode == "disabled":
            return await inspect_browser(configuration, no_sandbox=self.no_sandbox)
        driver = self.external_driver(configuration)
        return await driver.check() if driver else await inspect_browser(configuration, no_sandbox=self.no_sandbox)

    def require_macos(self) -> None:
        if not self.available:
            raise failure("Enable WebUI Host computer sharing first.", "disabled")
        if self.features.settings_action != "screen_recording":
            raise failure("Screen Recording settings require a macOS Host.", "unsupported")

    async def open_macos_settings(self) -> None:
        self.require_macos()
        try:
            await open_capture_settings()
        except (OSError, TimeoutError):
            raise failure("Could not open Screen Recording settings on this Mac.", "settings_unavailable") from None

    async def enable(self, thread_id: str) -> BrowserState:
        await self.authorize(thread_id)
        if self.driver is None:
            await require_browser(self.configuration, no_sandbox=self.no_sandbox)
        else:
            result = await self.driver.check()
            if not result.ready:
                raise failure(result.message, "runtime_not_ready")
        self.bindings.setdefault(thread_id, Binding())
        return self.state(thread_id)

    def revoke_viewers(self, thread_id: str | None = None) -> None:
        for connection, owner in tuple(self.connections.items()):
            if thread_id is None or owner == thread_id:
                connection.close()
        self.tickets = {
            key: value for key, value in self.tickets.items() if thread_id is not None and value[0] != thread_id
        }

    async def settle_viewers(self) -> None:
        connections = tuple(self.connections)
        self.revoke_viewers()
        async with asyncio.timeout(5):
            await asyncio.gather(*(connection.wait_closed() for connection in connections))
        for connection in connections:
            self.connections.pop(connection, None)

    async def revoke(self) -> None:
        self.control_generation += 1
        self.control_token = ""
        controller, self.controller = self.controller, None
        try:
            if isinstance(self.driver, A13nRuntimeDriver):
                self.tickets = {key: value for key, value in self.tickets.items() if not value[3]}
                if controller is not None:
                    controller.close()
                    self.connections.pop(controller, None)
                    async with asyncio.timeout(5):
                        await controller.wait_closed()
            else:
                self.generation += 1
                await self.settle_viewers()
            if presentation := self.presentation:
                await presentation.settle_input()
        except Exception:
            self.failed("VNC input authority could not be renewed. Start the browser again.")
            raise

    def failed(self, reason: str) -> None:
        self.clear_lease()
        self.handback.stop()
        self.runtime_failed = True
        self.runtime_ready = False
        self.local_standby = False
        self.startup_error = reason
        self.generation += 1
        self.controller = None
        for item in self.bindings.values():
            item.closed.set()
            if item.scope:
                item.scope.retire()
            item.status, item.error = "failed", reason
        self.human_thread = self.control_token = ""
        self.released.set()
        self.revoke_viewers()
        self.measured_viewports.clear()
        self.publish_geometry()

    create_linux_desktop = staticmethod(VncDesktop)

    async def launch(self) -> None:
        if self.driver is not None:
            if self.runtime_failed or self.runtime is None or not self.runtime.connected:
                await self.close_runtime()
                self.attachment = await self.driver.attach()
                self.install_external(self.attachment, new_generation=True)
                self.monitor = asyncio.create_task(self.watch_external())
            return
        if (
            not self.runtime_failed
            and self.runtime is not None
            and self.process is not None
            and self.process.returncode is None
        ):
            return
        await self.close_runtime()
        preparation = await require_browser(self.configuration, no_sandbox=self.no_sandbox)
        driver: LocalBrowserDriver
        if preparation.platform == "macos":
            driver = LocalMacDriver(preparation, MacDesktop(), self.root, self.no_sandbox)
        else:
            desktop = LocalLinuxDriver.make_desktop(preparation, self.configuration, self.create_linux_desktop)
            driver = LocalLinuxDriver(preparation, desktop, self.root, self.no_sandbox)
        self.local_driver = driver
        self.desktop = driver.desktop
        try:
            self.attachment = await driver.attach()
            self.runtime = self.attachment.chromium
            self.process = driver.process
            address = driver.address
            assert address is not None and self.process is not None
            self.runtime_generation = secrets.token_hex(12)
            self.display_unconfirmed = False
            self.measured_viewports.clear()
            self.publish_geometry()
            self.runtime.opened = self.opened
            self.runtime.closed = self.page_closed
            initial = (await self.runtime.send("Target.getTargets"))["targetInfos"]
            keepalive = next(target for target in initial if target["type"] == "page")
            internal = await self.runtime.attach(keepalive["targetId"], keepalive.get("url", "about:blank"))
            self.keepalive = internal.target
            await self.runtime.evaluate(internal, "document.title='A13n Harness browser runtime'")
            if self.desktop.wayland:
                await sway_command(self.desktop.env, await self.native_window(internal), "move scratchpad")
            else:
                identity = (await self.runtime.window(internal))["windowId"]
                await self.runtime.window_bounds(identity, {"windowState": "minimized"})
            await self.runtime.detach_page(internal.target)
            process = self.process

            async def watch() -> None:
                assert self.desktop is not None
                waits: list[asyncio.Task] = [
                    asyncio.create_task(component.wait())
                    for component in [process, *(component for component, _ in self.desktop.processes)]
                ]
                connection = asyncio.create_task(self.watch_connection(address))
                try:
                    done, _ = await asyncio.wait([*waits, connection], return_when=asyncio.FIRST_COMPLETED)
                    if connection in done:
                        await connection
                    elif self.process is process:
                        self.failed("Browser or display exited. Start the browser to continue.")
                finally:
                    for task in [*waits, connection]:
                        task.cancel()
                    await asyncio.gather(*waits, connection, return_exceptions=True)

            self.monitor = asyncio.create_task(watch())
            self.runtime_failed = False
            self.startup_error = None
            self.runtime_ready = True
        except BaseException:
            await self.close_runtime()
            raise

    def install_external(self, attachment: BrowserAttachment, *, new_generation: bool) -> None:
        self.attachment = attachment
        self.runtime = attachment.chromium
        self.runtime.closed = self.page_closed
        self.runtime.opened = self.opened
        self.runtime_failed = False
        self.display_unconfirmed = False
        if new_generation:
            self.runtime_generation = secrets.token_hex(12)
            self.remote_viewport_resize = "unknown"
        self.measured_viewports.clear()
        self.publish_geometry(changed=True)

    async def watch_external(self) -> None:
        driver = self.driver
        assert driver is not None
        while self.attachment is not None and not self.runtime_failed:
            previous = self.attachment
            await previous.chromium.wait_disconnected()
            if self.attachment is not previous:
                return
            self.runtime_ready = False
            self.generation += 1
            self.revoke_viewers()
            self.publish_geometry()
            async with self.control_lock, self.lifecycle:
                if self.attachment is not previous or self.runtime_failed:
                    return
                if previous.chromium.transport_close_code == 4003 and isinstance(driver, A13nRuntimeDriver):
                    self.failed(str(driver.mark_fenced()))
                    return
                scopes = [
                    (thread, item, item.scope.targets, item.page.target if item.page else None)
                    for thread, item in self.bindings.items()
                    if item.scope is not None and not item.retiring and item.status == "ready"
                ]
                for item in self.bindings.values():
                    if item.scope:
                        item.scope.retire()
                try:
                    await self.settle_viewers()
                    await previous.chromium.close()
                    replacement = await driver.attach(previous)
                    same = previous.incarnation is not None and previous.incarnation == replacement.incarnation
                    self.install_external(replacement, new_generation=not same)
                    if same and replacement.presentation is not None:
                        await replacement.presentation.settle_input()
                    self.clear_lease()
                    self.human_thread = self.control_token = ""
                    self.controller = None
                    self.released.set()
                    self.handback.stop()
                    live = (
                        {
                            info["targetId"]
                            for info in (await replacement.chromium.send("Target.getTargets"))["targetInfos"]
                        }
                        if same
                        else set()
                    )
                    for thread, item, targets, selected in scopes:
                        if not same:
                            item.retiring = True
                            item.closed.set()
                            item = self.bindings[thread] = Binding(status="ready")
                        scope = self.make_scope(thread, item, replacement.chromium)
                        await self.restore_scope(scope, targets & live, selected)
                        item.scope = scope
                except (BrowserError, OSError, TimeoutError):
                    self.failed(
                        "Browser connection could not be restored. Open the browser to retry."
                        if not (isinstance(driver, A13nRuntimeDriver) and driver.fenced)
                        else str(OwnerFenced())
                    )
                    return
                self.runtime_ready = True
                self.publish_geometry()

    async def watch_connection(self, address: str) -> None:
        """Reconnect only the transport to this launch's exact browser endpoint."""
        while self.runtime is not None and not self.runtime_failed:
            previous = self.runtime
            await previous.wait_disconnected()
            async with self.control_lock, self.lifecycle:
                if self.runtime is not previous or self.runtime_failed:
                    return
                self.runtime_ready = False
                try:
                    async with asyncio.timeout(20):
                        await self.reconnect(previous, address)
                except Exception as exc:
                    self.failed(f"Browser connection could not be restored: {exc}")
                    return
                self.runtime_ready = True

    async def reconnect(self, previous: Chromium, address: str) -> None:
        # Do not move scopes with in-flight commands onto a new connection.
        # Retire them and give the same bindings fresh page sessions and refs.
        bindings = [
            (item, item.scope, item.selected_target)
            for item in self.bindings.values()
            if item.status == "ready" and item.scope is not None and not item.retiring
        ]
        await previous.close()
        runtime = await Chromium.connect(address, endpoint_policy=None, use_proxy=False)
        try:
            await runtime.configure_downloads(str(self.root.parent / "downloads"))
            infos = (await runtime.send("Target.getTargets"))["targetInfos"]
            urls = {info["targetId"]: info.get("url", "") for info in infos if info["type"] == "page"}
            live = set(urls)
            if self.keepalive not in live:
                raise BrowserError("The browser runtime window closed.")
            runtime.closed = self.page_closed
            replacements = []
            for item, old, selected in bindings:
                scope = CdpBrowserBackend(runtime, new_window=old.new_window, check_access=old.check_access)
                targets = old.targets & live
                if self.human_thread:
                    await scope.pause()
                    for target in sorted(targets, key=lambda identity: (identity != selected, identity)):
                        scope.claim_host_target(target, select=scope.selected_target is None)
                else:
                    await self.restore_scope(scope, targets, selected)
                replacements.append((item, scope))
            if self.runtime_failed:
                raise BrowserError("Browser runtime stopped during reconnection.")
            runtime.opened = self.opened
            self.runtime = runtime
            self.detached_urls = urls if self.human_thread else {}
            for item, scope in replacements:
                item.scope = scope
        except BaseException:
            await runtime.close()
            raise

    @staticmethod
    async def restore_scope(scope: CdpBrowserBackend, targets: frozenset[str], selected: str | None) -> None:
        # Attach the old selection first. A page can close between discovery and attach.
        for target in sorted(targets, key=lambda identity: (identity != selected, identity)):
            try:
                await scope.attach(target, select=not scope.targets)
            except BrowserError:
                await scope.tabs("list")
                remaining = await scope.browser.send("Target.getTargets")
                if any(info["targetId"] == target for info in remaining["targetInfos"]):
                    raise

    def preview_windows(self) -> set[int] | None:
        if self.features.viewer != "jpeg" or not self.process:
            return set()
        try:
            return window_ids(self.process.pid)
        except (ImportError, OSError):
            # An unknown baseline cannot establish a newly created window.
            return None

    async def bind_preview(self, item: Binding, before: set[int] | None) -> None:
        if self.features.viewer != "jpeg" or before is None:
            return
        # A preview must belong to the exact newly created native window.
        for _ in range(40):
            after = self.preview_windows()
            if after is None:
                break
            candidates = after - before
            if candidates:
                if len(candidates) == 1:
                    item.preview_window = candidates.pop()
                break
            await asyncio.sleep(0.05)

    async def native_window_for_id(self, identity: int, page: Page | None = None) -> int:
        assert self.runtime and self.desktop
        if identity in self.native_windows:
            return self.native_windows[identity]
        if page is None:
            windows = await sway_windows(self.desktop.env)
            candidates = set(windows) - set(self.native_windows.values())
            if len(candidates) != 1:
                raise BrowserError("The selected native window is unavailable.")
            self.native_windows[identity] = candidates.pop()
            return self.native_windows[identity]
        async with asyncio.timeout(5):
            while True:
                windows = await sway_windows(self.desktop.env)
                candidates = set(windows) - set(self.native_windows.values())
                if len(candidates) > 1:
                    if page.dialog is not None:
                        raise TimeoutError("The selected window is blocked by a dialog.")
                    async with asyncio.timeout(1):
                        title = await self.runtime.evaluate(page, "document.title")
                    candidates = {
                        key for key in candidates if windows[key] == title or windows[key].startswith(title + " - ")
                    }
                if len(candidates) == 1:
                    self.native_windows[identity] = candidates.pop()
                    break
                await asyncio.sleep(0.025)
        return self.native_windows[identity]

    async def native_window(self, page: Page) -> int:
        assert self.runtime and self.desktop
        identity = (await self.runtime.window(page))["windowId"]
        return await self.native_window_for_id(identity, page)

    async def focus(self, page: Page) -> None:
        if self.driver is not None:
            if self.features.viewer != "none" and self.runtime is not None:
                await self.runtime.send("Page.bringToFront", page=page)
            return
        assert self.runtime and self.desktop
        await self.runtime.activate(page)
        if self.desktop.wayland:
            await sway_command(self.desktop.env, await self.native_window(page), "focus")

    async def layout(self, page: Page) -> None:
        if self.driver is not None:
            await self.measure_viewport(page)
            return
        assert self.runtime and self.desktop
        identity = (await self.runtime.window(page))["windowId"]
        if isinstance(self.desktop, VncDesktop):
            width, height = self.desktop.size
            await self.runtime.window_bounds(identity, {"windowState": "normal"})
            if self.desktop.wayland:
                # Native Wayland placement belongs to the compositor.
                await sway_command(
                    self.desktop.env,
                    await self.native_window(page),
                    f"resize set {width} px {height} px, move position 0 px 0 px",
                )
            else:
                await self.runtime.window_bounds(identity, {"left": 0, "top": 0, "width": width, "height": height})
            if self.desktop.window_manager:
                await self.runtime.window_bounds(identity, {"windowState": "maximized"})
        else:
            await self.runtime.window_bounds(identity, {"windowState": "maximized"})
        await self.measure_viewport(page)

    def opened(self, info: dict) -> None:
        # Harness claims opener-linked popups. The Host records exact targets
        # created during human input and admits them only after revoking input.
        if info.get("type") != "page":
            return
        if self.driver is not None:
            self.publish_geometry()
        elif self.human_thread:
            if self.runtime is not None and info["targetId"] in self.runtime.owners:
                return
            item = self.bindings.get(self.human_thread)
            if item and item.status == "ready":
                self.human_tabs[info["targetId"]] = (self.human_thread, item.identity)

    def _schedule_local_cleanup(self) -> None:
        if self.driver is not None or self.process is None or self.process.returncode is not None:
            return
        if self._cleanup_task is not None and not self._cleanup_task.done():
            return

        async def cleanup() -> None:
            async with self.control_lock, self.lifecycle:
                if self.runtime_failed and self.process is not None:
                    await self.close_runtime()

        with suppress(RuntimeError):
            self._cleanup_task = asyncio.create_task(cleanup())

    def page_closed(self, target: str) -> None:
        if target == self.keepalive:
            self.failed("The browser runtime window closed. Start the browser to continue.")
            self._schedule_local_cleanup()
            return
        self.human_tabs.pop(target, None)
        self.detached_urls.pop(target, None)
        self.measured_viewports.pop(target, None)
        # Closing a tab changes membership, not the binding or input authority.
        # Empty scopes remain usable until explicit Stop/Reset or runtime failure.
        self.publish_geometry()

    async def start(self, thread_id: str, binding: str, *, explicit: bool = False) -> BrowserState:
        await self.authorize(thread_id)
        existing = self.checked(thread_id, binding)
        if existing.status == "ready":
            return self.state(thread_id)
        async with self.control_lock, self.lifecycle:
            item = self.checked(thread_id, binding)
            if item.status in {"stopped", "failed"}:
                if not explicit:
                    raise failure("Browser stopped. Start it explicitly.", "session_conflict")
                item.retiring = True
                item.closed.set()
                if self.runtime_failed:
                    await self.close_runtime()
                elif item.scope:
                    await item.scope.close()
                item = self.bindings[thread_id] = Binding()
            if self.human_thread:
                raise failure("Hand back browser control before opening a page.", "human_control")
            try:
                await self.launch()
                assert self.runtime is not None
                if item.page is None:
                    before = self.preview_windows()
                    if item.scope is None:
                        item.scope = self.make_scope(thread_id, item)
                    await item.scope.tabs("new")
                    page = item.scope.page
                    await self.initialize_first_page(item, page, before)
                    # This first page has no prior observations or input authority to invalidate.
                    page.requires_observation = False
                item.status = "ready"
            except Exception as exc:
                item.status, item.error = "failed", str(exc)
                self.publish_geometry()
                raise failure(f"Chromium startup failed: {exc}", "runtime_unavailable") from exc
            self.publish_geometry()
            return self.state(thread_id)

    async def initialize_first_page(self, item: Binding, page: Page, before: set[int] | None) -> None:
        await self.layout(page)
        await self.focus(page)
        await self.bind_preview(item, before)

    async def stop(self, thread_id: str, binding: str) -> BrowserState:
        await self.authorize(thread_id)
        async with self.control_lock, self.lifecycle:
            item = self.checked(thread_id, binding)
            item.retiring = True
            item.closed.set()
            self.revoke_viewers(thread_id)
            if self.human_thread == thread_id:
                await self.release()
            item.status = "stopped"
            if item.scope:
                await item.scope.close()
            self.bindings[thread_id] = Binding(status="stopped")
            self.publish_geometry()
            return self.state(thread_id)

    async def close_pages(self, thread_id: str, binding: str) -> BrowserState:
        """Drain and close this Thread's pages without revoking its Run binding."""
        await self.authorize(thread_id)
        async with self.control_lock, self.lifecycle:
            item = self.checked(thread_id, binding)
            self.revoke_viewers(thread_id)
            if self.human_thread == thread_id:
                await self.release()
            if item.scope:
                await item.scope.close()
            if self.runtime is not None and not self.runtime_failed:
                item.scope = self.make_scope(thread_id, item)
                item.preview_window = None
            self.publish_geometry()
            return self.state(thread_id)

    async def reset(self, thread_id: str, binding: str) -> BrowserState:
        if self.human_thread and self.human_thread != thread_id:
            raise failure("Hand back control before resetting another page.", "human_control")
        stopped = await self.stop(thread_id, binding)
        return await self.start(thread_id, stopped.session_id, explicit=True)

    @staticmethod
    def display_bounds(width: int, height: int) -> DisplaySize:
        # Keep native chrome inside the display, with one pixel of headroom for
        # WMs that constrain normal windows strictly below the framebuffer.
        try:
            return display_bounds(width, height)
        except ValueError as exc:
            raise CannotFitViewport("The native window exceeds the supported display size.") from exc

    async def settle_geometry(
        self, page: Page | None, operation: Awaitable[BrowserResizeResult]
    ) -> BrowserResizeResult:
        """Keep the Host barrier held until admitted native work settles."""

        async def run() -> BrowserResizeResult:
            try:
                return await operation
            except (BrowserError, TimeoutError, OSError, RuntimeError) as error:
                if self.runtime is not None and not self.runtime_failed:
                    self.runtime.invalidate_display()
                    self.measured_viewports.clear()
                    if isinstance(self.desktop, VncDesktop):
                        self.display_unconfirmed = True
                        with suppress(TimeoutError, OSError, RuntimeError), anyio.fail_after(2):
                            self.desktop.size = await self.desktop.measure()
                            self.display_unconfirmed = False
                    elif isinstance(self.driver, A13nRuntimeDriver):
                        self.display_unconfirmed = True
                        with suppress(BrowserError, TimeoutError, OSError), anyio.fail_after(3):
                            self.display_unconfirmed = await self.driver.measure() is None
                    if page is not None:
                        await self.measure_viewport(page)
                    self.publish_geometry(changed=True)
                if isinstance(error, OwnerFenced):
                    self.failed(str(error))
                    raise failure(str(error), "owner_fenced") from None
                if isinstance(error, HarnessUiError):
                    raise
                if isinstance(error, BrowserError) and error.dispatch != "unknown":
                    raise failure(str(error), "geometry_refused") from error
                raise failure("Browser resize could not be verified.", "geometry_unconfirmed") from error

        task = asyncio.create_task(run())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # A disconnected caller does not release the control/lifecycle gate.
            with anyio.CancelScope(shield=True), suppress(Exception):
                await task
            raise

    async def resize_page(
        self, page: Page, size: ViewportSize, *, tight: bool, authorize_write: Callable[[], None] | None = None
    ) -> BrowserResizeResult:
        assert self.runtime and self.desktop
        runtime, desktop = self.runtime, self.desktop
        before = self.display_size()
        display_changed = False

        async def prepare(width: int, height: int) -> None:
            nonlocal display_changed
            if not isinstance(desktop, VncDesktop):
                return  # The native macOS window manager enforces its work area.
            if self.display_unconfirmed:
                desktop.size = await desktop.measure()
                self.display_unconfirmed = False
            current = desktop.size
            if width < current[0] and height < current[1]:
                return
            if not desktop.resize_available:
                raise CannotFitViewport("The native window exceeds the fixed desktop.")
            dimensions = self.display_bounds(max(width, current[0] - 1), max(height, current[1] - 1))
            display_changed = True
            await desktop.resize(dimensions.width, dimensions.height, authorize_write=authorize_write)

        async def place(width: int, height: int) -> None:
            identity = await self.native_window(page)
            await sway_command(
                desktop.env,
                identity,
                f"resize set {width} px {height} px, move position 0 px 0 px",
                authorize_write=authorize_write,
            )

        try:
            if desktop.wayland:
                current = await runtime.viewport(page)
                if (current.width, current.height) != (size.width, size.height):
                    identity = await self.native_window(page)
                    await sway_command(desktop.env, identity, "fullscreen disable", authorize_write=authorize_write)
            result = await runtime.resize_viewport(
                page,
                size,
                prepare_bounds=prepare,
                place=place if desktop.wayland else None,
                authorize_write=authorize_write,
            )
            if tight and isinstance(desktop, VncDesktop) and desktop.resize_available:
                bounds = (await runtime.window(page))["bounds"]
                dimensions = self.display_bounds(bounds["width"], bounds["height"])
                if desktop.size != (dimensions.width, dimensions.height):
                    display_changed = True
                    await desktop.resize(dimensions.width, dimensions.height, authorize_write=authorize_write)
                    self.display_unconfirmed = False
                    actual = await runtime.viewport(page)
                    result = BrowserResizeResult(
                        status="ok" if actual.width == size.width and actual.height == size.height else "clamped",
                        requested=size,
                        actual=actual,
                        reobserve=True,
                    )
        except CannotFitViewport:
            result = BrowserResizeResult(
                status="cannot_fit", requested=size, actual=await runtime.viewport(page), reobserve=True
            )
        finally:
            if display_changed:
                runtime.invalidate_display()
                self.measured_viewports.clear()
            else:
                self.measured_viewports.pop(page.target, None)
        if result.actual is not None:
            self.measured_viewports[page.target] = result.actual
        self.publish_geometry(changed=result.reobserve or before != self.display_size())
        return result.model_copy(
            update={"display": self.display_size(), "reobserve": result.reobserve or before != self.display_size()}
        )

    async def change_geometry(self, thread_id: str, request: BrowserGeometryRequest) -> BrowserGeometryChange:
        await self.authorize(thread_id)
        async with self.control_lock, self.lifecycle:
            item = self.require_control(thread_id, request.session_id, request.control_token)
            if request.control_episode != self.control_episode or request.runtime_generation != self.runtime_generation:
                raise failure(
                    "Browser control or runtime has changed. Observe the current size first.", "control_conflict"
                )
            target, runtime, scope = item.selected_target, self.runtime, item.scope
            if target is None or runtime is None or scope is None:
                raise failure("Open a tab before resizing the browser.", "not_ready")

            def authorize_write() -> None:
                if self.control_expired():
                    raise failure("Human control has expired.", "control_conflict")
                if self.runtime_failed or item.selected_target != target or self.runtime is not runtime:
                    raise failure("The selected page changed before resize.", "session_conflict")

            authorize_write()
            if self.driver is None:
                if request.mode == "viewport":

                    async def resize_local_viewport() -> BrowserResizeResult:
                        try:
                            page = await self.attach_local_target(target, enable_timeout=1)
                        except TimeoutError as error:
                            raise failure(
                                "The selected tab did not respond. Close any open dialog before resizing.",
                                "geometry_refused",
                            ) from error
                        if page is None:
                            raise failure("The selected tab closed before resize.", "session_conflict")
                        try:
                            async with page.lock:
                                authorize_write()
                                return await self.resize_page(
                                    page, request.size, tight=True, authorize_write=authorize_write
                                )
                        finally:
                            self.detached_urls[target] = page.url
                            try:
                                await runtime.detach_page(target)
                            except BrowserError:
                                self.failed("Browser page could not be detached. Start the browser again.")
                                raise

                    result = await self.settle_geometry(None, resize_local_viewport())
                elif isinstance(self.desktop, VncDesktop) and self.desktop.resize_available:
                    result = await self.settle_geometry(
                        None,
                        self.resize_desktop(
                            target, self.control_display_size(request), runtime, self.desktop, authorize_write
                        ),
                    )
                else:
                    result = BrowserResizeResult(
                        status="unsupported", requested=request.size, actual=self.display_size()
                    )
            else:
                if (page := item.page) is None:
                    raise failure("The selected page is unavailable.", "not_ready")
                async with page.lock:
                    authorize_write()
                    if request.mode == "viewport":
                        result = await self.settle_geometry(
                            page,
                            self.remote_resize_viewport(
                                scope, page, request.size, tight=True, authorize_write=authorize_write
                            ),
                        )
                    elif isinstance(self.driver, A13nRuntimeDriver) and self.features.desktop_resize:
                        driver = self.driver
                        size = self.control_display_size(request)

                        async def resize_remote() -> BrowserResizeResult:
                            authorize_write()
                            display = await driver.resize(size, controlling=True)
                            self.display_unconfirmed = False
                            runtime.invalidate_display()
                            self.measured_viewports.clear()
                            await self.measure_viewport(page)
                            self.publish_geometry(changed=True)
                            return BrowserResizeResult(
                                status="ok"
                                if (display.width, display.height) == (size.width, size.height)
                                else "clamped",
                                requested=size,
                                actual=display,
                                display=display,
                                reobserve=True,
                            )

                        result = await self.settle_geometry(page, resize_remote())
                    else:
                        result = BrowserResizeResult(
                            status="unsupported", requested=request.size, actual=self.display_size()
                        )
            return BrowserGeometryChange(result=result, state=self.state(thread_id))

    @staticmethod
    def control_display_size(request: BrowserGeometryRequest) -> DisplaySize:
        try:
            return DisplaySize(width=request.size.width, height=request.size.height)
        except ValueError as exc:
            raise failure("Desktop width and height must be even and in range.", "invalid_size") from exc

    async def resize_desktop(
        self,
        target: str,
        size: DisplaySize,
        runtime: Chromium,
        desktop: VncDesktop,
        authorize_write: Callable[[], None],
    ) -> BrowserResizeResult:
        window = (await runtime.window_for_target(target))["windowId"]
        native = await self.native_window_for_id(window) if desktop.wayland else None
        try:
            await desktop.resize(size.width, size.height, authorize_write=authorize_write)
            self.display_unconfirmed = False
            authorize_write()
            if native is not None:
                await sway_command(desktop.env, native, "fullscreen enable", authorize_write=authorize_write)
            elif desktop.window_manager:
                await runtime.window_bounds(window, {"windowState": "maximized"})
            else:
                await runtime.window_bounds(window, {"windowState": "normal"})
                authorize_write()
                await runtime.window_bounds(window, {"left": 0, "top": 0, "width": size.width, "height": size.height})
        finally:
            runtime.invalidate_display()
            self.measured_viewports.clear()
        self.publish_geometry(changed=True)
        display = BrowserSize(width=desktop.size[0], height=desktop.size[1])
        return BrowserResizeResult(
            status="ok" if desktop.size == (size.width, size.height) else "clamped",
            requested=size,
            actual=display,
            display=display,
            reobserve=True,
        )

    async def agent_resize(self, thread_id: str, binding: str, size: ViewportSize) -> BrowserResizeResult:
        await self.authorize(thread_id)
        async with self.control_lock, self.lifecycle:
            item = self.checked(thread_id, binding)
            if self.human_thread:
                raise failure("The user controls the browser. Ask for handback.", "human_control")
            if item.page is None:
                raise failure("Open a tab before resizing the browser.", "not_ready")
            self.geometry_changing = True
            try:
                # Geometry may change all pages. Drain without a queued resize
                # participating in operations (takeover drains that set too).
                await asyncio.gather(*(asyncio.shield(operation) for operation in tuple(self.operations)))
                item = self.checked(thread_id, binding)
                if item.page is None:
                    raise failure("The selected page is no longer available.", "not_ready")
                page = item.page
                async with page.lock:
                    if self.driver is not None and item.scope is not None:
                        return await self.settle_geometry(page, self.remote_resize_viewport(item.scope, page, size))
                    return await self.settle_geometry(page, self.resize_page(page, size, tight=False))
            finally:
                self.geometry_changing = False

    async def remote_resize_viewport(
        self,
        scope: CdpBrowserBackend,
        page: Page,
        size: ViewportSize,
        *,
        tight: bool = False,
        authorize_write: Callable[[], None] | None = None,
    ) -> BrowserResizeResult:
        driver = self.driver if isinstance(self.driver, A13nRuntimeDriver) and self.features.desktop_resize else None
        display_changed = False

        async def resize_display(dimensions: DisplaySize) -> None:
            assert driver is not None
            if authorize_write is not None:
                authorize_write()
            await driver.resize(dimensions, controlling=tight)
            self.display_unconfirmed = False

        async def prepare(width: int, height: int) -> None:
            nonlocal display_changed
            assert driver is not None
            current = driver.size or await driver.measure()
            if current is None:
                raise BrowserError("Could not verify the remote framebuffer size.", dispatch="unknown")
            if width >= current.width or height >= current.height:
                dimensions = self.display_bounds(max(width, current.width - 1), max(height, current.height - 1))
                if (dimensions.width, dimensions.height) != (current.width, current.height):
                    await resize_display(dimensions)
                    display_changed = True

        try:
            result = await scope.resize_owned_viewport(
                page, size, prepare_bounds=prepare if driver is not None else None, authorize_write=authorize_write
            )
            if result.status != "unsupported":
                self.remote_viewport_resize = "native"
                if tight and driver is not None:
                    runtime = scope.browser
                    bounds = (await runtime.window(page))["bounds"]
                    dimensions = self.display_bounds(bounds["width"], bounds["height"])
                    current = driver.size
                    if current is None or (current.width, current.height) != (dimensions.width, dimensions.height):
                        await resize_display(dimensions)
                        display_changed = True
                        actual = await runtime.viewport(page)
                        result = BrowserResizeResult(
                            status="ok" if (actual.width, actual.height) == (size.width, size.height) else "clamped",
                            requested=size,
                            actual=actual,
                            reobserve=True,
                        )
        finally:
            if display_changed:
                scope.browser.invalidate_display()
                self.measured_viewports.clear()
        if result.actual is not None:
            self.measured_viewports[page.target] = result.actual
        self.publish_geometry(changed=True)
        return result.model_copy(
            update={"display": self.display_size(), "reobserve": result.reobserve or display_changed}
        )

    async def release_keys(self, thread: str) -> None:
        item = self.bindings.get(thread)
        if self.runtime and item and item.page:
            async with item.page.lock:
                await self.runtime.release_keys(item.page)

    async def local_targets(self) -> dict[str, str]:
        assert self.runtime is not None
        infos = (await self.runtime.send("Target.getTargets"))["targetInfos"]
        return {info["targetId"]: info.get("url", "about:blank") for info in infos if info["type"] == "page"}

    async def attach_local_target(
        self, target: str, url: str | None = None, *, enable_timeout: float | None = None
    ) -> Page | None:
        assert self.runtime is not None
        if page := self.runtime.pages.get(target):
            return page
        if url is None:
            url = (await self.local_targets()).get(target)
        if url is None:
            return None
        try:
            page = await self.runtime.attach(target, url, enable_timeout=enable_timeout)
        except BrowserError:
            if target in await self.local_targets():
                raise
            return None  # Native input may close a tab after inventory.
        page.requires_observation = True
        return page

    async def focus_detached_target(self, target: str) -> None:
        assert self.runtime is not None
        try:
            async with self.runtime.presentation_page(target) as page:
                await self.focus(page)
        except TimeoutError:
            if not (self.desktop and self.desktop.wayland):
                raise
        except BrowserError:
            if target in await self.local_targets():
                raise

    async def detach_local_pages(self) -> None:
        assert self.runtime is not None
        self.detached_urls.update({target: page.url for target, page in self.runtime.pages.items()})
        await self.runtime.detach_all_pages()

    async def prepare_local_takeover(self, thread: str, item: Binding) -> None:
        async def prepare() -> None:
            if page := item.page:
                try:
                    await self.focus(page)
                except TimeoutError:
                    if not (self.desktop and self.desktop.wayland):
                        raise
                if not page.dialog:
                    await self.release_keys(thread)
            elif (target := item.selected_target) is not None:
                await self.focus_detached_target(target)
            await self.detach_local_pages()

        # Hold the gate through transient attachment and detachment, even if
        # the request is canceled while Chrome is establishing the session.
        task = asyncio.create_task(prepare())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            with anyio.CancelScope(shield=True):
                await task
            raise

    async def sync_selected_tab(self, thread_id: str) -> None:
        item = self.bindings.get(thread_id)
        if not item or not self.runtime:
            return
        runtime = self.runtime
        pages = [page for key, page in runtime.pages.items() if self.owners.get(key) == thread_id]

        async def visibility(page: Page):
            if page.dialog:
                return page, {"visible": True, "focused": True}
            try:
                async with asyncio.timeout(1):
                    state = await runtime.evaluate(
                        page, "({visible:document.visibilityState==='visible',focused:document.hasFocus()})"
                    )
                    return page, state if isinstance(state, dict) else {}
            except (BrowserError, TimeoutError):
                return page, {}

        states = await asyncio.gather(*(visibility(page) for page in pages))
        live_states = [
            (page, state)
            for page, state in states
            if runtime.pages.get(page.target) is page and self.owners.get(page.target) == thread_id
        ]
        focused = next((page for page, state in live_states if state.get("focused")), None)
        visible = [page for page, state in live_states if state.get("visible")]
        detached_selected = item.selected_target is not None and item.page is None
        selected = focused or (visible[-1] if not detached_selected and item.page not in visible and visible else None)
        if selected and item.scope:
            if self.driver is None:
                item.scope.select_host_target(selected.target)
            else:
                await item.scope.tabs("select", target=selected.target)

    def handback_viewports(self) -> dict[str, BrowserSize]:
        return {
            thread: size
            for thread, item in self.bindings.items()
            if item.page is not None and (size := self.measured_viewports.get(item.page.target)) is not None
        }

    async def measure_viewport(self, page: Page) -> None:
        if self.runtime is not None:
            self.measured_viewports.pop(page.target, None)
            with suppress(BrowserError, TimeoutError):
                async with asyncio.timeout(1):
                    actual = await self.runtime.viewport(page)
                    if isinstance(actual, BrowserSize):
                        self.measured_viewports[page.target] = actual

    def clear_lease(self) -> None:
        self.control_episode += 1
        task, self.lease_task = self.lease_task, None
        self.control_deadline = None
        if task and task is not asyncio.current_task():
            task.cancel()

    async def expire_control(self, episode: int) -> None:
        while episode == self.control_episode and self.control_deadline is not None:
            await asyncio.sleep(max(0, self.control_deadline - time.monotonic()))
            # Cut the active VNC transport at the lease boundary, even if a
            # previously admitted geometry request still holds the lifecycle gate.
            if episode == self.control_episode and self.control_expired() and self.controller is not None:
                self.controller.close()
            async with self.control_lock:
                if episode != self.control_episode or self.control_deadline is None:
                    return
                if time.monotonic() >= self.control_deadline:
                    await self.release()
                    return

    async def renew_control(self, thread_id: str, request: BrowserAccessRequest) -> BrowserState:
        await self.authorize(thread_id)
        async with self.control_lock:
            self.require_control(thread_id, request.session_id, request.control_token)
            if self.control_deadline is None or time.monotonic() >= self.control_deadline:
                raise failure("Human control has expired.", "control_conflict")
            if isinstance(self.driver, A13nRuntimeDriver):
                try:
                    await self.driver.take_control(CONTROL_LEASE_SECONDS)
                except OwnerFenced as error:
                    self.failed(str(error))
                    raise failure(str(error), "owner_fenced") from None
                except BrowserError:
                    raise failure(
                        "Remote input was not renewed. Hand back or take control again.", "control_conflict"
                    ) from None
            self.control_deadline = time.monotonic() + CONTROL_LEASE_SECONDS
            self.publish_geometry()
            return self.state(thread_id)

    async def restore_local_pages(self) -> None:
        assert self.runtime is not None
        urls = await self.local_targets()
        restoring = tuple(
            (thread, item)
            for thread, item in self.bindings.items()
            if item.status == "ready" and not item.retiring and item.scope is not None
        )
        live = set(urls)
        for _, item in restoring:
            assert item.scope is not None
            item.scope.reconcile_targets(live)
        for target, (thread, identity) in tuple(self.human_tabs.items()):
            item = self.bindings.get(thread)
            if (
                target in urls
                and target not in self.runtime.owners
                and item
                and item.identity == identity
                and item.status == "ready"
                and item.scope
            ):
                item.scope.claim_host_target(target, select=item.selected_target is None)
        self.human_tabs.clear()

        closed: set[str] = set()

        async def restore(target: str) -> None:
            try:
                page = await self.attach_local_target(target, urls[target], enable_timeout=1)
            except TimeoutError:
                # A dialog opened without a Page subscription can block the renderer's
                # Page.enable reply. Leave this target owned and available to the viewer.
                return
            if page is None:
                closed.add(target)

        tasks = [
            asyncio.create_task(restore(target))
            for _, item in restoring
            if item.scope is not None
            for target in item.scope.targets
        ]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in tasks:
                task.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*tasks, return_exceptions=True)
            raise
        for result in results:
            if isinstance(result, BaseException):
                raise result
        for thread, item in restoring:
            assert item.scope is not None
            if closed:
                item.scope.drop_closed_targets(closed)
            await self.sync_selected_tab(thread)
            if item.page is not None and not item.page.dialog:
                with suppress(BrowserError, TimeoutError):
                    async with asyncio.timeout(1):
                        await self.release_keys(thread)
        self.detached_urls = {target: urls[target] for target in live - closed if target not in self.runtime.pages}

    async def release(self) -> None:
        if self.control_deadline is not None:
            self.control_deadline = min(self.control_deadline, time.monotonic())
        previous = self.human_thread
        try:
            await self.revoke()
            if previous and self.driver is None and self.runtime:
                await self.restore_local_pages()
            if self.driver is not None:
                self.resume_scopes()
                if previous and self.features.viewer != "none":
                    for thread, item in tuple(self.bindings.items()):
                        if item.status == "ready" and item.scope:
                            await self.sync_selected_tab(thread)
                            await self.release_keys(thread)
            if previous:
                if isinstance(self.desktop, VncDesktop):
                    with suppress(RuntimeError, TimeoutError, OSError):
                        self.desktop.size = await self.desktop.measure()
                        self.display_unconfirmed = False
                await asyncio.gather(
                    *(self.measure_viewport(item.page) for item in self.bindings.values() if item.page is not None)
                )
            if self.driver is None:
                self.resume_scopes()
        except BaseException:
            self.failed("Browser handback failed. Start the browser again.")
            raise
        finally:
            self.clear_lease()
            self.human_thread = ""
            self.released.set()
            self.publish_geometry()
        self.handback.released(self.display_size(), self.handback_viewports())

    def resume_scopes(self) -> None:
        for item in self.bindings.values():
            if item.status == "ready" and item.scope:
                item.scope.resume()

    async def control(self, thread_id: str, binding: str, *, human: bool, episode: int | None = None) -> BrowserControl:
        if episode is None:
            episode = self.control_episode
        await self.authorize(thread_id)
        async with self.control_lock:
            item = self.checked(thread_id, binding)
            if human:
                reconnecting = bool(self.human_thread)
                # Explicit transfer or recovery replaces the previous controller
                # without briefly releasing the automation barrier.
                if item.status != "ready" or (self.driver is not None and not self.runtime_ready):
                    raise failure("Start the browser before taking control.", "not_ready")
                if not reconnecting:
                    self.human_thread = thread_id
                self.released.clear()
                self.handback.takeover()
                # Existing per-target operations settle; newly admitted ones see
                # the barrier. Ordinary Agent work has no browser-wide queue.
                drain = asyncio.gather(
                    *(
                        candidate.scope.pause()
                        for candidate in self.bindings.values()
                        if candidate.status == "ready" and candidate.scope
                    ),
                    *tuple(self.operations),
                    return_exceptions=True,
                )
                try:
                    results = await asyncio.shield(drain)
                    for result in results:
                        if isinstance(result, BaseException):
                            raise result
                    self.checked(thread_id, binding)
                    await self.revoke()
                    if self.driver is None and self.runtime is not None:
                        await self.prepare_local_takeover(thread_id, item)
                    elif item.page is not None:
                        await self.focus(item.page)
                    if isinstance(self.driver, A13nRuntimeDriver):
                        await self.driver.take_control(CONTROL_LEASE_SECONDS)
                    # Keep the previous Thread as the target owner until its
                    # native input is settled, the new window is focused, and
                    # any remote control grant is confirmed.
                    self.human_thread = thread_id
                    if self.features.human_control == "remote_input" or (
                        self.features.viewer != "none" and self.features.viewport_resize != "unsupported"
                    ):
                        self.control_token = secrets.token_urlsafe(24)
                    self.clear_lease()
                    self.control_deadline = time.monotonic() + CONTROL_LEASE_SECONDS
                    self.lease_task = asyncio.create_task(self.expire_control(self.control_episode))
                    if self.runtime:
                        for page in self.runtime.pages.values():
                            page.invalidate()
                            page.requires_observation = True
                except BaseException:
                    try:
                        # Cancellation must not cancel completion futures or
                        # resume a scope whose pause is still draining.
                        results = await asyncio.shield(drain)
                        if any(isinstance(result, BaseException) for result in results):
                            self.failed("Browser takeover failed. Start the browser again.")
                        if not self.runtime_failed:
                            if reconnecting:
                                await self.revoke()
                                if self.control_expired():
                                    await self.release()
                                else:
                                    if self.driver is None and self.runtime is not None:
                                        await self.detach_local_pages()
                                    if self.control_deadline is not None and (
                                        self.lease_task is None or self.lease_task.done()
                                    ):
                                        self.lease_task = asyncio.create_task(self.expire_control(self.control_episode))
                            else:
                                await self.release()
                    except BaseException:
                        self.failed("Browser takeover cleanup failed. Start the browser again.")
                    raise
            else:
                if episode != self.control_episode:
                    raise failure("Browser control has changed. Refresh and try again.", "control_conflict")
                await self.release()
            self.publish_geometry()
            return BrowserControl(state=self.state(thread_id), control_token=self.control_token)

    def control_expired(self) -> bool:
        return self.control_deadline is not None and time.monotonic() >= self.control_deadline

    def require_control(self, thread: str, binding: str, token: str) -> Binding:
        item = self.checked(thread, binding)
        if not token or self.human_thread != thread or not secrets.compare_digest(token, self.control_token):
            raise failure("Take control before operating this page.", "control_required")
        if self.control_expired():
            raise failure("Human control has expired.", "control_conflict")
        return item

    async def access(self, thread_id: str, request: BrowserAccessRequest) -> BrowserAccess:
        await self.authorize(thread_id)
        async with self.control_lock:
            item = self.checked(thread_id, request.session_id)
            presentation = self.presentation
            viewer = self.features.viewer
            if (
                item.status != "ready"
                or presentation is None
                or viewer == "none"
                or (self.driver is not None and not self.runtime_ready)
            ):
                raise failure("This browser has no available live viewer.", "not_ready")
            controlling = (
                self.features.human_control == "remote_input"
                and self.human_thread == thread_id
                and not self.control_expired()
                and bool(request.control_token)
                and secrets.compare_digest(request.control_token, self.control_token)
            )
            if request.control_token and not controlling and self.features.human_control == "remote_input":
                raise failure("Human input authority has been revoked.", "control_conflict")
            if item.page is not None and (not self.human_thread or (controlling and self.driver is not None)):
                await self.focus(item.page)
            now = time.monotonic()
            self.tickets = {key: value for key, value in self.tickets.items() if value[4] > now}
            if len(self.tickets) >= 128:
                raise failure("Too many pending viewers.", "limit")
            ticket = secrets.token_urlsafe(24)
            self.tickets[ticket] = (thread_id, request.session_id, self.generation, controlling, now + 30)
            return BrowserAccess(
                protocol=viewer,
                ticket=ticket,
                control=controlling,
                password=presentation.password(controlling=controlling),
            )

    async def connect(self, thread: str, ticket: str) -> ViewerChannel:
        claim = self.tickets.pop(ticket, None)
        if claim is None or claim[0] != thread or claim[4] <= time.monotonic():
            raise failure("Viewer access expired.", "access_expired")
        _, binding, generation, controlling, _ = claim
        control_generation = self.control_generation
        await self.authorize(thread)
        item = self.checked(thread, binding)
        presentation = self.presentation
        if (
            generation != self.generation
            or presentation is None
            or item.status != "ready"
            or (controlling and (self.control_expired() or self.control_generation != control_generation))
        ):
            raise failure("Viewer access was revoked.", "access_expired")
        if len(self.connections) >= 8 or (controlling and self.controller is not None):
            raise failure("Too many viewers or another controller is connected.", "limit")
        try:
            connection = await presentation.connect(
                controlling=controlling,
                pid=self.process.pid if self.process else None,
                window=item.preview_window,
            )
        except OwnerFenced as error:
            self.failed(str(error))
            raise failure(str(error), "owner_fenced") from None
        except BrowserError as error:
            raise failure(
                str(error), "preview_unavailable" if self.features.viewer == "jpeg" else "access_expired"
            ) from None
        try:
            await self.authorize(thread)
            item = self.checked(thread, binding)
            if (
                item.closed.is_set()
                or item.status != "ready"
                or generation != self.generation
                or len(self.connections) >= 8
                or (
                    controlling
                    and (
                        self.controller is not None
                        or self.control_expired()
                        or self.control_generation != control_generation
                    )
                )
            ):
                raise failure("Viewer access was revoked.", "access_expired")
        except BaseException:
            connection.close()
            await connection.wait_closed()
            raise
        self.connections[connection] = thread
        if controlling:
            self.controller = connection
        return connection

    async def disconnect(self, connection: ViewerChannel) -> None:
        connection.close()
        if self.controller is connection:
            async with self.control_lock:
                if self.controller is connection:
                    # Revoke native input without silently resuming Agent tools.
                    await self.revoke()
        self.connections.pop(connection, None)

    def backend(self, thread_id: str, binding: str) -> HostBrowserBackend:
        return HostBrowserBackend(self, thread_id, binding)

    async def close_runtime(self) -> None:
        self.runtime_ready = False
        self.clear_lease()
        self.generation += 1
        self.controller = None
        self.control_token = ""
        try:
            # Release native input before closing browser windows on the shared desktop.
            await self.settle_viewers()
        except (OSError, TimeoutError):
            pass
        cleanup, self._cleanup_task = self._cleanup_task, None
        if cleanup is not None and cleanup is not asyncio.current_task():
            cleanup.cancel()
            await asyncio.gather(cleanup, return_exceptions=True)
        monitor, self.monitor = self.monitor, None
        if monitor:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
        runtime, self.runtime = self.runtime, None
        self.attachment = None
        if self.driver is not None:
            if runtime is not None:
                await runtime.close()
            await self.driver.detach()
            for item in self.bindings.values():
                if item.scope is not None:
                    item.scope.retire()
                    item.scope = None
            self.connections.clear()
            return
        self.keepalive = None
        self.detached_urls.clear()
        process, self.process = self.process, None
        if runtime:
            try:
                if process is not None and process.returncode is None:
                    # Settle page-owned native UI before shutting down the process.
                    # Chromium can otherwise crash after password autofill and
                    # lose profile writes that have not reached disk yet.
                    for item in self.bindings.values():
                        if item.scope:
                            await item.scope.close()
                    await runtime.close_browser()
            except BrowserError:
                pass
            finally:
                if process is not None and process.returncode is None:
                    try:
                        await asyncio.wait_for(process.wait(), 8)
                    except TimeoutError:
                        pass  # The local driver terminates the process below.
                    else:
                        if self.local_driver is not None:
                            self.local_driver.process = None
                        process = None
                await runtime.close()
                for item in self.bindings.values():
                    item.scope = None
        self.connections.clear()
        desktop, self.desktop = self.desktop, None
        driver, self.local_driver = self.local_driver, None
        if driver is not None:
            await driver.detach()
        else:
            await LocalBrowserDriver.stop(process, desktop)
        self.native_windows.clear()
        self.human_tabs.clear()

    async def close(self) -> None:
        self.failed("Browser stopped.")
        await self.close_runtime()
        self.bindings.clear()


class HostBrowserBackend:
    def __init__(self, browsers: HostBrowsers, thread_id: str, binding: str) -> None:
        self.browsers, self.thread_id, self.binding = browsers, thread_id, binding

    async def wait_for_handback(self) -> None:
        item = self.browsers.checked(self.thread_id, self.binding)
        waits = [asyncio.create_task(self.browsers.released.wait()), asyncio.create_task(item.closed.wait())]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waits:
                task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        self.browsers.checked(self.thread_id, self.binding)
        if item.closed.is_set():
            raise failure("Browser session changed. Refresh before acting.", "session_conflict")

    @asynccontextmanager
    async def operation(self) -> AsyncIterator[CdpBrowserBackend]:
        await self.browsers.authorize(self.thread_id)
        item = self.browsers.checked(self.thread_id, self.binding)
        if self.browsers.human_thread:
            raise failure("The user controls the browser. Ask for handback.", "human_control")
        if self.browsers.geometry_changing:
            raise BrowserError("The browser geometry is changing. Observe before continuing.")
        scope = item.scope
        if scope is None and item.status == "ready" and self.browsers._standby_ready:
            scope = await self.browsers.ensure_scope(self.thread_id, self.binding)
            item = self.browsers.checked(self.thread_id, self.binding)
        if (
            item.status != "ready"
            or scope is None
            or (self.browsers.driver is not None and not self.browsers.runtime_ready)
        ):
            raise failure("Browser is not running.", "not_ready")
        completion = asyncio.get_running_loop().create_future()
        self.browsers.operations.add(completion)
        try:
            yield scope
        finally:
            self.browsers.operations.discard(completion)
            completion.set_result(None)

    async def resize_viewport(self, size: ViewportSize) -> BrowserResizeResult:
        return await self.browsers.agent_resize(self.thread_id, self.binding, size)

    async def observe(self, query: BrowserQuery | None = None) -> BrowserObservation:
        async with self.operation() as scope:
            item = self.browsers.checked(self.thread_id, self.binding)
            observation = await scope.observe(query)
            page = item.page
            if (
                page is not None
                and not item.retiring
                and not self.browsers.runtime_failed
                and page.revision == observation.revision
                and observation.viewport is not None
                and self.browsers.measured_viewports.get(page.target) != observation.viewport
            ):
                self.browsers.measured_viewports[page.target] = observation.viewport
                self.browsers.publish_geometry(changed=True)
            return observation

    async def read(
        self,
        kind: Literal["text", "links", "tables", "forms"],
        *,
        target: str = "",
        revision: str = "",
        frame_index: int = 0,
        offset: int = 0,
        limit: int = 100,
    ) -> str:
        async with self.operation() as scope:
            return await scope.read(
                kind, target=target, revision=revision, frame_index=frame_index, offset=offset, limit=limit
            )

    async def js(self, expression: str) -> JsonValue:
        async with self.operation() as scope:
            return await scope.js(expression)

    async def cdp(self, method: str, params: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
        async with self.operation() as scope:
            return await scope.cdp(method, params)

    async def screenshot(self, *, full_page: bool = False, clip: Clip | None = None) -> BrowserScreenshot:
        async with self.operation() as scope:
            return await scope.screenshot(full_page=full_page, clip=clip)

    async def navigate(
        self,
        url: str = "",
        *,
        action: Literal["goto", "back", "forward", "reload"] = "goto",
        timeout: float = 25,
    ) -> str:
        item = self.browsers.checked(self.thread_id, self.binding)
        if item.status == "ready" and item.selected_target is None and action == "goto":
            await self.tabs("new")
            await self.observe()
        else:
            await self.browsers.start(self.thread_id, self.binding)
        async with self.operation() as scope:
            return await scope.navigate(url, action=action, timeout=timeout)

    async def interact(self, action: Action, *, revision: str = "") -> str:
        async with self.operation() as scope:
            return await scope.interact(action, revision=revision)

    async def wait(self, condition: Condition, *, revision: str = "", timeout: float = 10) -> str:
        async with self.operation() as scope:
            return await scope.wait(condition, revision=revision, timeout=timeout)

    async def tabs(self, action: BrowserTabAction, *, target: str = "", url: str = "") -> tuple[BrowserTab, ...]:
        if action == "list":
            await self.browsers.authorize(self.thread_id)
            item = self.browsers.checked(self.thread_id, self.binding)
            if self.browsers.human_thread:
                raise failure("The user controls the browser. Ask for handback.", "human_control")
            if item.status == "ready" and item.scope is None and self.browsers._standby_ready:
                return ()
        async with self.operation() as scope:
            empty = action == "new" and not await scope.tabs("list")
            before = self.browsers.preview_windows() if empty else None
            tabs = await scope.tabs(action, target=target, url=url)
            page = scope.page if empty else None
            if page is None and action in {"select", "close", "new"}:
                item = self.browsers.checked(self.thread_id, self.binding)
                if (selected := item.page) is not None:
                    async with selected.lock:
                        await self.browsers.measure_viewport(selected)
        if page is not None:
            # Finish creation's admission before waiting for lifecycle locks:
            # Stop/takeover must still retire/drain an in-flight tab creation.
            async with self.browsers.control_lock, self.browsers.lifecycle:
                item = self.browsers.checked(self.thread_id, self.binding)
                if self.browsers.human_thread:
                    # Creation completed before takeover. Return that result
                    # without changing the human-controlled desktop.
                    return tabs
                async with self.operation() as scope:
                    item = self.browsers.checked(self.thread_id, self.binding)
                    if page.target not in scope.targets:
                        raise BrowserError("New tab closed before layout. List tabs before continuing.")
                    async with page.lock:
                        await self.browsers.initialize_first_page(item, page, before)
        if action != "list":
            self.browsers.publish_geometry()
        return tabs

    async def dialog(self, action: Literal["inspect", "accept", "dismiss"], *, text: str = "") -> str:
        async with self.operation() as scope:
            return await scope.dialog(action, text=text)

    async def upload(self, target: str, paths: tuple[str, ...], *, revision: str) -> str:
        if not self.browsers.features.host_files:
            raise BrowserError("Host browser files are unavailable on external browsers.")
        async with self.operation() as scope:
            return await scope.upload(target, paths, revision=revision)

    async def downloads(self) -> str:
        if not self.browsers.features.host_files:
            raise BrowserError("Host browser files are unavailable on external browsers.")
        async with self.operation() as scope:
            return await scope.downloads()
