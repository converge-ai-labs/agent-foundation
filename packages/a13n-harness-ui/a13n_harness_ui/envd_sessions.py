"""Thread / Device admission and retirement around the shared Harness Session owner."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from a13n_harness.environment.envd_policy import EnvdBoundaryRequirement
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.session_recovery import (
    EnvdSessionRecovery,
    SessionConfigurationSource,
    SessionRecoveryRecord,
    configuration_digest,
    resolve_configuration,
)
from a13n_harness.providers.environment.local_envd.configuration import LocalEnvdLaunchConfiguration
from a13n_harness.tool_execution import current_execution
from anyio import CancelScope, fail_after

from a13n_harness_ui.configuration.models import DeviceResource
from a13n_harness_ui.storage.envd_sessions import EnvdSessionRepository, SessionBindingHead, SessionTarget
from a13n_harness_ui.storage.ownership import OwnershipLocks

if TYPE_CHECKING:
    from a13n_envd_client import EIPDeviceConnection, EIPSession


class SessionBinding:
    """Serialize selection/acquisition; keep OS ownership until the final borrower exits."""

    def __init__(
        self,
        *,
        thread_id: str,
        device_key: str,
        repository: EnvdSessionRepository,
        owners: OwnershipLocks,
        require_idle: Callable[[str | None], Awaitable[None]],
        retirement_device: Callable[[SessionTarget, SessionRecoveryRecord], Awaitable[EIPDeviceConnection | None]],
    ) -> None:
        self.thread_id = thread_id
        self.device_key = device_key
        self._identity = f"{thread_id}:{device_key}"
        self._repository = repository
        self._owners = owners
        self._require_idle = require_idle
        self._retirement_device = retirement_device
        self._lock = asyncio.Lock()
        self._users = 0
        self._head: SessionBindingHead | None = None
        self._recovery = EnvdSessionRecovery(checkpoint=self._checkpoint)

    @asynccontextmanager
    async def _ownership(self) -> AsyncIterator[None]:
        # Called under _lock. Live borrowers already hold this binding's OS lock.
        acquired = self._users == 0
        if acquired:
            if not await self._owners.acquire(self._identity):
                raise EnvironmentError("Another App owns this Envd binding.", code="environment_busy")
        try:
            if acquired:
                self._head = await self._repository.get(self.thread_id, self.device_key)
                self._recovery.state = None if self._head is None else self._head.session
            yield
        finally:
            if acquired and self._users == 0:
                await self._owners.release(self._identity)

    @asynccontextmanager
    async def selection(
        self, digest: str | None
    ) -> AsyncIterator[tuple[SessionBindingHead | None, SessionBindingHead]]:
        """Hold admission stable until the caller commits every selected Device together."""
        async with self._lock, self._ownership():
            previous = self._head
            replacement = previous
            if previous is None:
                replacement = SessionBindingHead(version=1, configuration_digest=digest)
            elif previous.configuration_digest != digest:
                await self._idle()
                replacement = previous.model_copy(
                    update={"version": previous.version + 1, "configuration_digest": digest}
                )
            assert replacement is not None
            yield previous, replacement
            self._head = replacement

    async def validate(self, version: int) -> None:
        head = await self._repository.get(self.thread_id, self.device_key)
        if head is None or head.version != version or head.configuration_digest is None:
            raise EnvironmentError("The captured Session selection is no longer current.", code="envd_session_conflict")

    def _validate(self, version: int) -> SessionBindingHead:
        if self._head is None or self._head.version != version or self._head.configuration_digest is None:
            raise EnvironmentError("The captured Session selection is no longer current.", code="envd_session_conflict")
        return self._head

    async def _idle(self, *, acquiring: bool = False) -> None:
        if self._users:
            raise EnvironmentError("Session borrowers must finish before replacement.", code="environment_busy")
        # Owned runners are admitted before their first lazy mount access. Only
        # acquisition may exclude the caller; selection changes still require idle work.
        caller = current_execution() if acquiring else None
        excluded = caller.execution_id if caller is not None and caller.thread_id == self.thread_id else None
        await self._require_idle(excluded)

    async def _save(self, replacement: SessionBindingHead) -> None:
        with CancelScope(shield=True), fail_after(30):
            await self._repository.select(self.thread_id, self.device_key, expected=self._head, replacement=replacement)
            self._head = replacement

    async def _checkpoint(self, state: SessionRecoveryRecord) -> None:
        assert self._head is not None
        update: dict[str, object] = {"session": state}
        if state.status == "active":
            update["session_selection_digest"] = self._head.configuration_digest
        await self._save(self._head.model_copy(update=update))

    async def _retire(self) -> None:
        assert self._head is not None
        previous = self._head.session
        if previous is None or previous.status == "retired":
            return
        await self._idle(acquiring=True)
        old_target = self._head.session_target
        assert old_target is not None
        device = await self._retirement_device(old_target, previous)
        if device is None:
            await self._recovery.retire_after_reset(previous)
        else:
            await self._recovery.retire(device, target=previous.target)

    @asynccontextmanager
    async def borrow(
        self,
        device: EIPDeviceConnection,
        *,
        version: int,
        recipe: SessionTarget,
        original_session_id: str | None,
        target: str,
        expected_device_id: str,
        configuration: SessionConfigurationSource,
        required_methods: frozenset[str],
        expected_boundary: EnvdBoundaryRequirement | None,
    ) -> AsyncIterator[EIPSession]:
        scope = AsyncExitStack()
        async with self._lock, self._ownership():
            head = self._validate(version)
            replace = head.session_version != version
            if original_session_id is None:
                configuration = await resolve_configuration(configuration)
                previous = head.session
                digest = configuration_digest(configuration)
                if (
                    previous is not None
                    and previous.configuration_digest == digest
                    and (
                        head.session_selection_digest is None
                        or head.session_selection_digest == head.configuration_digest
                    )
                    and isinstance(recipe, DeviceResource)
                    and isinstance(head.session_target, DeviceResource)
                    and head.session_target.model_dump(exclude={"name"}) == recipe.model_dump(exclude={"name"})
                    and previous.is_previous_generation(device, target=target, expected_device_id=expected_device_id)
                ):
                    await self._idle(acquiring=True)
                    # This Host authorizes replacing this binding; the old daemon's outcome remains unknown.
                    await self._recovery.retire_after_reset(previous)
                    previous = self._recovery.state
                replace = replace or (
                    previous is not None
                    and (
                        previous.status == "retiring"
                        or (
                            previous.status == "active"
                            and (
                                previous.configuration_digest != digest
                                or (
                                    isinstance(head.session_target, LocalEnvdLaunchConfiguration)
                                    and previous.descriptor.device_id != device.descriptor.device_id
                                )
                            )
                        )
                    )
                )
            if replace:
                if original_session_id is not None:
                    raise EnvironmentError("The original Session is no longer current.", code="environment_not_found")
                await self._retire()
                assert self._head is not None
                await self._save(
                    self._head.model_copy(
                        update={
                            "session_version": version,
                            "session_target": recipe,
                        }
                    )
                )
            try:
                session = await scope.enter_async_context(
                    self._recovery.borrow(
                        device,
                        target=target,
                        expected_device_id=expected_device_id,
                        configuration=configuration,
                        required_methods=required_methods,
                        expected_boundary=expected_boundary,
                        original_session_id=original_session_id,
                    )
                )
            except BaseException:
                with CancelScope(shield=True):
                    await scope.aclose()
                raise
            self._users += 1
        try:
            yield session
        finally:
            # Harness can natively cancel provider teardown after its wait deadline.
            # Finish the return under its own task so cancellation cannot strand
            # the borrower while it is waiting for the binding lock.
            with CancelScope(shield=True):
                cleanup = asyncio.create_task(self._return_borrow(scope))
                cancelled = None
                while not cleanup.done():
                    try:
                        await asyncio.wait({cleanup})
                    except asyncio.CancelledError as exc:
                        cancelled = exc
                cleanup.result()
                if cancelled is not None:
                    raise cancelled

    async def _return_borrow(self, scope: AsyncExitStack) -> None:
        async with self._lock:
            try:
                await scope.aclose()
            finally:
                self._users -= 1
                if self._users == 0:
                    await self._owners.release(self._identity)


@dataclass(frozen=True, slots=True)
class AdmittedSession:
    owner: SessionBinding
    version: int
    recipe: SessionTarget
    original_session_id: str | None = None

    def borrow(
        self,
        device: EIPDeviceConnection,
        *,
        target: str,
        expected_device_id: str,
        configuration: SessionConfigurationSource,
        required_methods: frozenset[str],
        expected_boundary: EnvdBoundaryRequirement | None,
    ):
        return self.owner.borrow(
            device,
            version=self.version,
            recipe=self.recipe,
            original_session_id=self.original_session_id,
            target=target,
            expected_device_id=expected_device_id,
            configuration=configuration,
            required_methods=required_methods,
            expected_boundary=expected_boundary,
        )
