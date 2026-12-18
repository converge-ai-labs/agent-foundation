"""App-owned local envd installation, subprocesses and readiness observations."""

from __future__ import annotations

import asyncio
import secrets
import sys
from collections.abc import Coroutine, Iterable
from contextlib import AsyncExitStack
from functools import partial
from inspect import signature
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from a13n_harness.environment.computer import ComputerTarget
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.providers.environment.local_envd.configuration import local_envd_path
from a13n_harness.providers.environment.local_envd.runtime import (
    LocalEnvdProviderRuntime,
    TemporaryLocalEnvdRuntimeAllocator,
    resolve_a13n_envd_executable,
)
from anyio import CancelScope, Lock, fail_after, to_thread
from pydantic import BaseModel, ConfigDict

from a13n_harness_ui.composition import ResolvedEnvironmentProfile
from a13n_harness_ui.configuration.models import EnvdConfiguration, canonical_digest
from a13n_harness_ui.environment_monitoring import MonitoringSource
from a13n_harness_ui.environment_profiles import LocalProfileId, built_in_environment_profile
from a13n_harness_ui.errors import EnvironmentLifecycleError, HarnessUiError
from a13n_harness_ui.extensions.environment_adapters import LocalEnvdProfileConfiguration, LocalEnvdProjectConfiguration
from a13n_harness_ui.managed_runtime import EnvdRuntimeStatus, ManagedEnvdRuntime
from a13n_harness_ui.sandbox import probe_local_envd_runtime, project_sandbox
from a13n_harness_ui.settings import EnvdRuntimeSettings
from a13n_harness_ui.setup import EnvironmentReadiness
from a13n_harness_ui.storage.ownership import OwnershipLocks

if TYPE_CHECKING:
    from a13n_envd_client import EIPDeviceConnection


class EnvdInstanceStatus(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    device_id: str
    sandbox: bool
    computer_use: bool
    running: bool
    roots: tuple[str, ...]


class EnvdStatus(EnvdRuntimeStatus):
    computer_use: bool = False
    computer_use_allowed: bool = True
    macos_settings: bool = False
    configured_executable: str | None = None
    restart_required: bool = False
    preparing: bool = False
    instances: tuple[EnvdInstanceStatus, ...] = ()
    readiness: tuple[EnvironmentReadiness, ...] = ()
    desktop_targets: tuple[ComputerTarget, ...] = ()


class EnvdRuntimeManager:
    """Cache launch authority independently of Thread Session policy and directory views."""

    def __init__(
        self,
        *,
        settings: EnvdRuntimeSettings,
        runtime_parent: Path | None,
        protected_roots: tuple[Path, ...] = (),
        configuration: EnvdConfiguration | None = None,
        computer_use_allowed: bool = True,
    ) -> None:
        self.configuration = configuration
        self._base_settings = settings
        self._computer_use_allowed = computer_use_allowed
        self.settings = self._settings_for(configuration)
        self.synthetic_event_tag = (1 + secrets.randbelow((1 << 63) - 1)) if sys.platform == "darwin" else None
        self._parent = runtime_parent
        self._device_owners = None if runtime_parent is None else OwnershipLocks(runtime_parent / "local-envd-owners")
        self._protected_roots = protected_roots
        self._runtimes: dict[str, LocalEnvdProviderRuntime] = {}
        self._pending_shutdowns: dict[str, asyncio.Task[None]] = {}
        self._monitored_builtins: set[str] = set()
        self.readiness_revision = 0
        self._lock = Lock()
        self._actions = Lock()
        self._preparing = False
        self._readiness: dict[LocalProfileId, EnvironmentReadiness] = {}
        self._desktop_targets: tuple[ComputerTarget, ...] = ()
        self._managed = self._managed_runtime()

    @property
    def monitoring_interval_seconds(self) -> int:
        return (self.configuration or EnvdConfiguration()).monitoring_interval_seconds

    @property
    def computer_use(self) -> bool:
        return self._computer_use_allowed and self.configuration is not None and self.configuration.computer_use

    def _settings_for(self, desired: EnvdConfiguration | None) -> EnvdRuntimeSettings:
        if desired is None:
            return self._base_settings
        executable = Path(desired.executable).expanduser() if desired.executable else None
        return self._base_settings.model_copy(update={"executable": executable})

    def _managed_runtime(self) -> ManagedEnvdRuntime | None:
        if self._parent is None:
            return None
        return ManagedEnvdRuntime(
            cache_root=self._parent / "managed", staging_root=self._parent / "staging", settings=self.settings
        )

    async def apply_configuration(self, desired: EnvdConfiguration | None) -> bool:
        """Apply saved settings; return whether non-desktop readiness was invalidated."""
        if desired == self.configuration:
            return False
        async with self._actions, self._lock:
            if desired == self.configuration:
                return False
            old_interval = self.monitoring_interval_seconds
            was_enabled = self.computer_use
            settings = self._settings_for(desired)
            executable_changed = settings.executable != self.settings.executable
            self.configuration = desired
            monitoring_changed = old_interval != self.monitoring_interval_seconds
            desktop_changed = was_enabled != self.computer_use
            if executable_changed:
                self.settings = settings
                self._managed = self._managed_runtime()
            if executable_changed or monitoring_changed or desktop_changed:
                self._desktop_targets = ()
            if executable_changed or monitoring_changed:
                self._readiness.clear()
                self.readiness_revision += 1
            elif desktop_changed:
                self._readiness.pop("environment-desktop", None)
                self.readiness_revision += 1
            with CancelScope(shield=True):
                async with AsyncExitStack() as stack:
                    for key, runtime in tuple(self._runtimes.items()):
                        if (
                            executable_changed
                            or (monitoring_changed and key in self._monitored_builtins)
                            or (desktop_changed and not self.computer_use and runtime.configuration.computer_use)
                        ):
                            stack.push_async_callback(self._close_runtime, runtime)
                            del self._runtimes[key]
                            self._monitored_builtins.discard(key)
            return executable_changed or monitoring_changed

    def require_computer_use(self) -> None:
        if not self._computer_use_allowed:
            raise EnvironmentLifecycleError(
                "This listener was started with computer sharing disabled.", code="envd_computer_sharing_disabled"
            )
        if not self.computer_use:
            raise EnvironmentLifecycleError(
                "Enable Computer Use in Runtime settings before using the Host desktop.", code="envd_computer_disabled"
            )

    async def resolve_executable(self) -> Path:
        if self.settings.executable is not None:
            return await to_thread.run_sync(partial(resolve_a13n_envd_executable, self.settings.executable))
        if self._managed is None:
            raise EnvironmentLifecycleError(
                "Local envd runtime cache is unavailable.", code="local_envd_runtime_unavailable"
            )
        return await self._managed.resolve()

    async def runtime(
        self,
        *,
        profile: ResolvedEnvironmentProfile | None = None,
    ) -> LocalEnvdProviderRuntime:
        launch = LocalEnvdProfileConfiguration.model_validate(
            {} if profile is None else profile.provider_configuration
        ).launch
        async with self._lock:
            builtin = profile is None or profile.profile_id in {
                "environment-sandbox",
                "environment-envd",
                "environment-desktop",
            }
            monitored = builtin and launch.monitoring is not None
            if monitored and launch.monitoring is not None:
                launch = launch.model_copy(
                    update={
                        "monitoring": launch.monitoring.model_copy(
                            update={"sample_interval_ms": self.monitoring_interval_seconds * 1000}
                        )
                    }
                )
            if launch.computer_use:
                self.require_computer_use()
            key = canonical_digest(launch.model_dump(mode="json"))
            if key not in self._runtimes:
                executable = await self.resolve_executable()
                if self._parent is not None:
                    await to_thread.run_sync(partial(self._parent.mkdir, parents=True, exist_ok=True))
                create = partial(
                    LocalEnvdProviderRuntime,
                    executable=executable,
                    allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(parent=self._parent),
                    configuration=launch,
                )
                runtime = (
                    create(macos_event_user_data=self.synthetic_event_tag)
                    if launch.computer_use and "macos_event_user_data" in signature(LocalEnvdProviderRuntime).parameters
                    else create()
                )
                with CancelScope(shield=True):
                    if self._device_owners is not None and not await self._device_owners.acquire(runtime.device_id):
                        raise EnvironmentLifecycleError(
                            "The local Envd owner is already registered", code="environment_busy"
                        )
                    self._runtimes[key] = runtime
            if monitored:
                self._monitored_builtins.add(key)
            return self._runtimes[key]

    async def retirement_device(self, device_id: str) -> EIPDeviceConnection | None:
        """Find this App's exact owner, or establish that its stdio ownership ended."""
        async with self._lock:
            pending = self._pending_shutdowns.get(device_id)
            if pending is not None and not pending.done():
                raise EnvironmentLifecycleError("This App is still stopping the local Envd", code="envd_not_ready")
            for runtime in self._runtimes.values():
                if runtime.device_id == device_id:
                    device = runtime.running_device()
                    if device is None:
                        raise EnvironmentLifecycleError(
                            "Restart the local Envd runtime before replacing its Sessions", code="envd_not_ready"
                        )
                    return device
            probe = None if self._device_owners is None else OwnershipLocks(self._device_owners.directory)
            if probe is None or not await probe.acquire(device_id):
                raise EnvironmentLifecycleError("Another App still owns the local Envd", code="environment_busy")
            # The previous App held this lock until shutdown or process exit.
            # Its private stdio carrier cannot survive loss of that process.
            await probe.release(device_id)
            return None

    def _track_shutdown(self, device_id: str, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work, name="envd-owner-shutdown")
        self._pending_shutdowns[device_id] = task

        def finished(completed: asyncio.Task[None]) -> None:
            if self._pending_shutdowns.get(device_id) is completed:
                del self._pending_shutdowns[device_id]
            if not completed.cancelled():
                # The caller may have been cancelled while this task finished.
                completed.exception()

        task.add_done_callback(finished)
        return task

    async def _close_runtime(self, runtime: LocalEnvdProviderRuntime) -> None:
        task = self._pending_shutdowns.get(runtime.device_id)
        if task is None:
            task = self._track_shutdown(runtime.device_id, self._shutdown_runtime(runtime))
        await asyncio.shield(task)

    async def _shutdown_runtime(self, runtime: LocalEnvdProviderRuntime) -> None:
        try:
            await runtime.close()
        finally:
            if self._device_owners is not None:
                if runtime.shutdown_confirmed:
                    await self._device_owners.release(runtime.device_id)
                else:
                    self._track_shutdown(runtime.device_id, self._release_after_exit(runtime))

    async def _release_after_exit(self, runtime: LocalEnvdProviderRuntime) -> None:
        assert self._device_owners is not None
        await runtime.wait_for_exit()
        await self._device_owners.release(runtime.device_id)

    async def session_profile(
        self, profile: ResolvedEnvironmentProfile, roots: tuple[Path, ...], *, thread_files_root: Path
    ) -> ResolvedEnvironmentProfile:
        """Resolve the one Session configuration shared by all captured directory views."""
        from a13n_envd_client.eip.v1 import DisabledSandbox

        selected = LocalEnvdProfileConfiguration.model_validate(profile.provider_configuration)
        adapter = LocalEnvdProjectConfiguration.model_validate(profile.adapter_configuration)
        session = selected.session.session
        sandbox = session.sandbox
        if sandbox is not None and not isinstance(sandbox, DisabledSandbox):
            sandbox = await to_thread.run_sync(
                partial(
                    project_sandbox,
                    sandbox,
                    roots=(*roots, thread_files_root),
                    protected_roots=self._protected_roots,
                    thread_files_root=thread_files_root,
                    project_access=adapter.project_access,
                )
            )
        session = session.model_copy(
            update={
                "sandbox": sandbox,
                "working_directory": local_envd_path(thread_files_root / "tmp"),
            }
        )
        selected = selected.model_copy(update={"session": selected.session.model_copy(update={"session": session})})
        return profile.model_copy(update={"provider_configuration": selected.model_dump(mode="json")})

    def desktop_readiness(self) -> tuple[EnvironmentReadiness | None, tuple[ComputerTarget, ...]]:
        return self._readiness.get("environment-desktop"), self._desktop_targets

    def record_readiness(self, result: EnvironmentReadiness) -> None:
        self._readiness[result.profile_id] = result

    async def start(
        self,
        profile_id: Literal["environment-envd", "environment-desktop"],
        probe_root: Path,
        *,
        restart: bool = False,
        reinstall: bool = False,
    ) -> EnvironmentReadiness:
        async with self._actions:
            self._preparing = True
            self._readiness.pop(profile_id, None)
            if profile_id == "environment-desktop":
                self._desktop_targets = ()
            try:
                with fail_after(300):
                    if reinstall and (self.settings.executable is not None or self._managed is None):
                        raise EnvironmentLifecycleError(
                            "Custom executables must be updated on the Host, then restarted here.",
                            code="envd_custom_executable",
                        )
                    if restart or reinstall:
                        async with self._lock:
                            await self._stop_owned()
                            if reinstall:
                                assert self._managed is not None
                                await self._managed.resolve(reinstall=True)
                    builtin = built_in_environment_profile(profile_id)
                    assert builtin is not None
                    profile = ResolvedEnvironmentProfile(
                        profile_id=profile_id,
                        behavior_digest=canonical_digest(builtin.provider_configuration),
                        provider_key=builtin.provider_key,
                        adapter_key=builtin.adapter_key,
                        provider_configuration=builtin.provider_configuration,
                    )
                    runtime = await self.runtime(profile=profile)
                    # Explicit start can replace a disconnected owner. Acquiring first
                    # distinguishes a never-launched lazy runtime from a dead carrier.
                    if (await runtime.acquire_device()).is_closed:
                        async with self._lock:
                            with CancelScope(shield=True):
                                for key, owner in tuple(self._runtimes.items()):
                                    if owner is runtime:
                                        del self._runtimes[key]
                                        self._monitored_builtins.discard(key)
                                await self._close_runtime(runtime)
                        runtime = await self.runtime(profile=profile)
                    desktop = await probe_local_envd_runtime(
                        runtime, probe_root, computer_use=profile_id == "environment-desktop"
                    )
                if desktop is not None:
                    self._desktop_targets = desktop.targets
                ready = desktop is None or (desktop.observe_ready and desktop.input_ready)
                result = EnvironmentReadiness(
                    profile_id=profile_id,
                    ready=ready,
                    code="envd_ready" if ready else "computer_not_ready",
                    message=(
                        "Compatible release installed and runtime started."
                        if reinstall
                        else "Runtime restarted. Previous Sessions are closed."
                        if restart
                        else "Runtime is ready."
                    )
                    if ready
                    else "Runtime started, but Host screen observation or input is unavailable.",
                    observe_ready=None if desktop is None else desktop.observe_ready,
                    input_ready=None if desktop is None else desktop.input_ready,
                )
            except (HarnessUiError, EnvironmentError, EnvironmentProviderError, OSError, TimeoutError) as exc:
                result = EnvironmentReadiness(
                    profile_id=profile_id,
                    ready=False,
                    code="envd_not_ready",
                    message=str(exc) or "Runtime did not become ready.",
                )
            finally:
                self._preparing = False
            self.record_readiness(result)
            return result

    async def status(self) -> EnvdStatus:
        if self._managed is None:
            raise EnvironmentLifecycleError(
                "Local envd runtime cache is unavailable.", code="local_envd_runtime_unavailable"
            )
        from a13n_envd_client.eip.v1 import DisabledSandbox

        installation = await self._managed.status()
        instances = tuple(
            EnvdInstanceStatus(
                device_id=runtime.device_id,
                sandbox=runtime.configuration.sandbox.mode != "disabled",
                computer_use=runtime.configuration.computer_use,
                running=runtime.running_device() is not None,
                roots=tuple(grant.path for grant in runtime.configuration.sandbox.grants)
                if not isinstance(runtime.configuration.sandbox, DisabledSandbox)
                else (),
            )
            for runtime in self._runtimes.values()
        )
        return EnvdStatus.model_validate(
            {
                **installation.model_dump(),
                "running_devices": sum(item.running for item in instances),
                "computer_use": self.computer_use,
                "computer_use_allowed": self._computer_use_allowed,
                "configured_executable": None if self.settings.executable is None else str(self.settings.executable),
                "preparing": self._preparing,
                "instances": instances,
                "readiness": tuple(self._readiness.values()),
                "desktop_targets": self._desktop_targets,
            }
        )

    def monitoring_sources(self) -> Iterable[MonitoringSource]:
        for revision, runtime in self._runtimes.items():
            yield MonitoringSource(
                id="local-" + runtime.device_id,
                name="Local envd",
                transport="stdio",
                revision=revision,
                roots=(),
                acquire=partial(_running_device, runtime),
            )

    async def stop(self) -> None:
        """Explicitly stop all owned daemons, including their active Sessions."""
        async with self._actions, self._lock:
            await self._stop_owned()

    async def _stop_owned(self) -> None:
        with CancelScope(shield=True):
            try:
                async with AsyncExitStack() as stack:
                    for runtime in self._runtimes.values():
                        stack.push_async_callback(self._close_runtime, runtime)
            finally:
                self._runtimes.clear()
                self._monitored_builtins.clear()
                self._desktop_targets = ()
                self._readiness.clear()
                self.readiness_revision += 1

    async def close(self) -> None:
        await self.stop()


async def _running_device(runtime: LocalEnvdProviderRuntime) -> EIPDeviceConnection | None:
    return runtime.running_device()
