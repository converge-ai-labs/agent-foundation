"""Host-owned Envd Session continuity; acquisition never replays operations."""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import Literal, Protocol

from a13n_envd_client import EIPDeviceConnection, EIPSession, EIPSessionStateError, SessionSelector
from a13n_envd_client.eip.v1 import METHODS, ErrorType, SessionConfiguration, SessionDescriptor, decode_response
from a13n_envd_client.errors import EIPClientError, EIPMethodError
from anyio import CancelScope
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from a13n_harness.environment._session_notifications import (
    _SESSION_REPLACEMENT_NOTIFIER as _SESSION_REPLACEMENT_NOTIFIER,
)
from a13n_harness.environment._session_notifications import (
    SessionReplacementNotifier as SessionReplacementNotifier,
)
from a13n_harness.environment._session_notifications import (
    envd_session_notifications as envd_session_notifications,
)
from a13n_harness.environment.envd_policy import EnvdBoundaryRequirement, EnvdSessionConflict
from a13n_harness.environment.errors import SESSION_GENERATION_CHANGED, SESSION_GENERATION_LOST_MESSAGE
from a13n_harness.environment.models import EnvironmentError

# Version 1 deliberately fixes the nested field set. New wire fields do not change stored fingerprints.
_IMMUTABLE_FIELDS_V1 = {
    "boundary": {
        "identity": {"uid", "gid"},
        "sandbox": {"mode": True, "full_disk_read": True, "grants": {"__all__": {"path", "access"}}},
        "egress": True,
        "privilege_gain_blocked": True,
        "backend": True,
        "policy_digest": True,
        "vm": {
            "mode": True,
            "backend": True,
            "image": True,
            "cpus": True,
            "memory_mib": True,
            "mounts": {"__all__": {"source", "target", "access"}},
        },
        "landlock_abi": True,
    },
    "system_info": {"os", "os_version", "kernel_version", "architecture", "cpu_model"},
    "shell_profiles": {"__all__": {"profile_id", "display_name", "supports_login_mode", "max_script_bytes"}},
    "execution_features": {
        "process_count_limit",
        "memory_bytes_limit",
        "cpu_time_limit",
        "signal_interrupt",
        "signal_terminate",
    },
    "lifecycle": {"idle_timeout_ms", "max_lifetime_ms"},
}
_LIMIT_FIELDS_V1 = frozenset(
    {
        "max_request_bytes",
        "max_response_bytes",
        "max_concurrent_operations",
        "max_processes",
        "max_operation_duration_ms",
        "max_output_preview_bytes",
        "max_output_bytes_per_stream",
        "max_transfer_frame_bytes",
        "max_concurrent_file_transfers",
        "max_file_transfer_bytes",
        "max_file_bytes",
    }
)
_SESSION_GONE = {ErrorType.SESSION_EXPIRED, ErrorType.SESSION_NOT_FOUND}


class CarrierBoundDeviceConnection(EIPDeviceConnection):
    """A Device initialized on a stream that cannot switch responders (stdio or reverse WebSocket)."""


class RecoveryIdentityV1(BaseModel):
    """Stable Host checkpoint of one native Session incarnation and its authority ceiling."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    device_id: str = Field(min_length=1)
    generation: PositiveInt
    session_id: str = Field(min_length=1)
    owner_epoch: PositiveInt
    working_directory: str = Field(min_length=1)
    path_style: Literal["posix", "windows"]
    immutable_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    available_methods: tuple[str, ...]
    limits: dict[str, PositiveInt]

    @model_validator(mode="after")
    def _validate_ceiling(self) -> "RecoveryIdentityV1":
        if self.limits.keys() != _LIMIT_FIELDS_V1 or len(self.available_methods) != len(set(self.available_methods)):
            raise ValueError("invalid version 1 Session authority ceiling")
        return self

    @classmethod
    def from_descriptor(cls, descriptor: SessionDescriptor) -> "RecoveryIdentityV1":
        if len(set(descriptor.available_methods)) != len(descriptor.available_methods):
            raise ValueError("duplicate native Session methods")
        immutable = descriptor.model_dump(mode="json", include=_IMMUTABLE_FIELDS_V1)
        digest = hashlib.sha256(json.dumps(immutable, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return cls(
            device_id=descriptor.device_id,
            generation=descriptor.generation,
            session_id=descriptor.session_id,
            owner_epoch=descriptor.owner_epoch,
            working_directory=descriptor.working_directory,
            path_style=descriptor.path_style.value,
            immutable_digest=digest,
            available_methods=tuple(sorted(set(descriptor.available_methods) & METHODS.keys())),
            limits=descriptor.limits.model_dump(include=set(_LIMIT_FIELDS_V1)),
        )

    def require_same_or_narrower(self, descriptor: SessionDescriptor) -> None:
        current = self.from_descriptor(descriptor)
        if (
            (
                current.device_id,
                current.generation,
                current.session_id,
                current.working_directory,
                current.path_style,
                current.immutable_digest,
            )
            != (
                self.device_id,
                self.generation,
                self.session_id,
                self.working_directory,
                self.path_style,
                self.immutable_digest,
            )
            or not set(current.available_methods).issubset(self.available_methods)
            or any(value > self.limits[name] for name, value in current.limits.items())
        ):
            raise EnvdSessionConflict("Recovered Session changed its immutable identity or widened its authority")


class SessionRecoveryRecord(BaseModel):
    """Host-owned recovery record, independent from the native wire descriptor."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    target: str
    descriptor: RecoveryIdentityV1 = Field(repr=False)
    configuration_digest: str
    status: Literal["active", "retiring", "retired"] = "active"

    def is_previous_generation(self, device: EIPDeviceConnection, *, target: str, expected_device_id: str) -> bool:
        """Recognize a new generation of the same authenticated Device and target, not proof of owner loss."""
        current = device.descriptor
        return (
            self.status in {"active", "retiring"}
            and self.target == target
            and self.descriptor.device_id == current.device_id == expected_device_id
            and self.descriptor.generation != current.generation
        )

    @model_validator(mode="before")
    @classmethod
    def _read_legacy(cls, value: object) -> object:
        if not isinstance(value, dict) or "schema_version" in value:
            return value
        raw = value.get("descriptor")
        if isinstance(raw, (dict, SessionDescriptor)):
            descriptor = raw if isinstance(raw, SessionDescriptor) else decode_response(raw, SessionDescriptor)
            return {**value, "schema_version": 1, "descriptor": RecoveryIdentityV1.from_descriptor(descriptor)}
        return value

    @classmethod
    def from_descriptor(
        cls,
        *,
        target: str,
        descriptor: SessionDescriptor,
        configuration_digest: str,
        status: Literal["active", "retiring", "retired"] = "active",
    ) -> "SessionRecoveryRecord":
        return cls(
            target=target,
            descriptor=RecoveryIdentityV1.from_descriptor(descriptor),
            configuration_digest=configuration_digest,
            status=status,
        )


# Existing embeddings can continue to import the old type name.
EnvdSessionState = SessionRecoveryRecord


type SessionConfigurationSource = SessionConfiguration | Callable[[], Awaitable[SessionConfiguration]]


async def resolve_configuration(configuration: SessionConfigurationSource) -> SessionConfiguration:
    """Resolve startup inputs only when the owner needs ordinary acquisition."""
    return configuration if isinstance(configuration, SessionConfiguration) else await configuration()


class _ExecutionDevice(EIPDeviceConnection):
    """One execution's carrier, including any private route it needs."""

    resources: AsyncExitStack


class EnvdSessionBorrower(Protocol):
    def borrow(
        self,
        device: EIPDeviceConnection,
        *,
        target: str,
        expected_device_id: str,
        configuration: SessionConfigurationSource,
        required_methods: frozenset[str],
        expected_boundary: EnvdBoundaryRequirement | None,
    ) -> AbstractAsyncContextManager[EIPSession]: ...


@dataclass(frozen=True, slots=True)
class _ExactSession:
    owner: "EnvdSessionRecovery"
    session_id: str

    def borrow(
        self,
        device: EIPDeviceConnection,
        *,
        target: str,
        expected_device_id: str,
        configuration: SessionConfigurationSource,
        required_methods: frozenset[str],
        expected_boundary: EnvdBoundaryRequirement | None,
    ) -> AbstractAsyncContextManager[EIPSession]:
        return self.owner.borrow(
            device,
            target=target,
            expected_device_id=expected_device_id,
            configuration=configuration,
            required_methods=required_methods,
            expected_boundary=expected_boundary,
            original_session_id=self.session_id,
        )


@dataclass(slots=True, weakref_slot=True)
class EnvdSessionRecovery:
    """One logical context shared by compatible Runs and their retained work.

    The Host keys contexts by Thread and binding, reloads state under its ownership
    lock before borrowing, and persists checkpoints before acquisition is exposed.
    Live borrowers share one client; the final release detaches it.
    """

    state: SessionRecoveryRecord | None = field(default=None, repr=False)
    checkpoint: Callable[[SessionRecoveryRecord], Awaitable[None]] | None = field(default=None, repr=False)
    _scope: AsyncExitStack | None = field(default=None, init=False, repr=False)
    _session: EIPSession | None = field(default=None, init=False, repr=False)
    _users: int = field(default=0, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)

    def exact(self, session_id: str) -> EnvdSessionBorrower:
        """Pin retained work without creating another owner, client or lock."""
        return _ExactSession(self, session_id)

    def _check_original(self, session_id: str | None) -> None:
        if session_id is not None and (
            self.state is None or self.state.status != "active" or self.state.descriptor.session_id != session_id
        ):
            raise EnvironmentError("The original Session is no longer current", code="environment_not_found")

    @asynccontextmanager
    async def borrow(
        self,
        device: EIPDeviceConnection,
        *,
        target: str,
        expected_device_id: str,
        configuration: SessionConfigurationSource,
        required_methods: frozenset[str],
        expected_boundary: EnvdBoundaryRequirement | None,
        original_session_id: str | None = None,
        configuration_identity: str | None = None,
    ) -> AsyncIterator[EIPSession]:
        replacement = None
        async with self._lock:
            if device.descriptor.device_id != expected_device_id:
                raise EnvdSessionConflict("Session context belongs to another Device")
            if (
                original_session_id is not None
                and self.state is not None
                and self.state.descriptor.session_id == original_session_id
                and self.state.is_previous_generation(device, target=target, expected_device_id=expected_device_id)
            ):
                raise EnvironmentError(
                    SESSION_GENERATION_LOST_MESSAGE,
                    code=SESSION_GENERATION_CHANGED,
                    details={"dispatch_stage": "pre_dispatch"},
                )
            self._check_original(original_session_id)
            if original_session_id is None:
                configuration = await resolve_configuration(configuration)
                digest = configuration_digest(configuration, identity=configuration_identity)
            else:
                # Exact recovery uses the original worker's immutable startup inputs.
                # Its current secret sources need not still exist, and cannot reconfigure it.
                assert self.state is not None
                digest = self.state.configuration_digest
            if self._session is not None and self._session.is_closed:
                with CancelScope(shield=True):
                    await self._release()
            if self._session is not None:
                if not self._compatible(device, target, digest):
                    raise EnvdSessionConflict("Active Session context has an incompatible binding")
                session = self._session
            else:
                scope = AsyncExitStack()
                try:
                    compatible = self._compatible(device, target, digest)
                    session = None
                    previous = self.state
                    if previous is not None and previous.status == "retiring":
                        raise EnvdSessionConflict("Session retirement must finish before acquisition")
                    if previous is not None and previous.status == "active" and previous.configuration_digest != digest:
                        raise EnvdSessionConflict("Session configuration changed; retire the current binding first")
                    if compatible and previous is not None:
                        session = await self._attach(device, previous)
                    if session is None:
                        if previous is not None and previous.status == "active" and not compatible:
                            raise EnvdSessionConflict("Active Session belongs to another target or Device generation")
                        if original_session_id is not None:
                            raise EnvironmentError(
                                "The original Session is no longer available", code="environment_not_found"
                            )
                        assert isinstance(configuration, SessionConfiguration)
                        session = await device.open_session(
                            configuration=configuration,
                            required_methods=tuple(sorted(required_methods)),
                        )
                    # Only the opener owns the carrier used by this Session. Move its
                    # cleanup beneath detach; later borrowers keep their own cleanup.
                    if isinstance(device, _ExecutionDevice):
                        scope.push_async_callback(device.resources.pop_all().aclose)
                    scope.push_async_callback(session.detach)
                    if required_methods - set(session.descriptor.available_methods):
                        raise EnvdSessionConflict("Session does not expose the required methods")
                    if expected_boundary is not None:
                        expected_boundary.check(session.descriptor.boundary)
                    await self._save(
                        SessionRecoveryRecord.from_descriptor(
                            target=target,
                            descriptor=session.descriptor,
                            configuration_digest=digest,
                        )
                    )
                except BaseException:
                    with CancelScope(shield=True):
                        await scope.aclose()
                    raise
                self._scope = scope
                self._session = session
                if previous is not None and previous.descriptor.session_id != session.session_id:
                    replacement = session.session_id
            try:
                if required_methods - set(session.descriptor.available_methods):
                    raise EnvdSessionConflict("Session does not expose the required methods")
                if expected_boundary is not None:
                    expected_boundary.check(session.descriptor.boundary)
            except BaseException:
                if self._users == 0:
                    with CancelScope(shield=True):
                        await self._release()
                raise
            self._users += 1
        # Resolved values are startup inputs, not state retained for the borrower's lifetime.
        del configuration
        async with AsyncExitStack() as use_scope:
            try:
                if replacement is not None and (notify := _SESSION_REPLACEMENT_NOTIFIER.get()) is not None:
                    try:
                        await notify(replacement)
                    except Exception:
                        # A lifecycle hint must not undo an already checkpointed acquisition.
                        pass
                await use_scope.enter_async_context(session.use())
                yield session
            finally:
                with CancelScope(shield=True):
                    async with self._lock:
                        # A dead carrier may have been replaced while this borrower
                        # was still running. Its release cannot detach the new owner.
                        if self._session is session:
                            self._users -= 1
                            if self._users == 0:
                                # Detach refreshes native idle expiry itself. Release before
                                # use exits so it skips a redundant final keepalive round trip.
                                await self._release()

    async def _release(self) -> None:
        self._session = None
        self._users = 0
        scope, self._scope = self._scope, None
        if scope is not None:
            await scope.aclose()

    def _compatible(
        self,
        device: EIPDeviceConnection,
        target: str,
        digest: str,
    ) -> bool:
        previous = self.state
        if previous is None:
            return False
        descriptor = previous.descriptor
        if (
            previous.target != target
            or descriptor.device_id != device.descriptor.device_id
            or descriptor.generation != device.descriptor.generation
            or previous.configuration_digest != digest
            or previous.status != "active"
        ):
            return False
        return True

    async def retire(self, device: EIPDeviceConnection, *, target: str) -> None:
        """Close one incarnation durably before a successor can be opened.

        The Host settles retained work before calling this. A failed or uncertain
        close leaves a retiring reference that the next attempt must reconcile.
        """
        async with self._lock:
            if self._users:
                raise EIPSessionStateError("Session is busy; settle its borrowers before replacement")
            previous = self.state
            if previous is None or previous.status == "retired":
                return
            if previous.target != target or previous.descriptor.device_id != device.descriptor.device_id:
                raise EIPSessionStateError("Session retirement belongs to another Device")
            retiring = previous.model_copy(update={"status": "retiring"})
            await self._save(retiring)
            if previous.descriptor.generation != device.descriptor.generation:
                raise EIPSessionStateError("Session retirement requires the same Device generation")
            session = await self._attach(device, retiring)
            if session is not None:
                try:
                    try:
                        await session.close()
                    except EIPMethodError as error:
                        if not _confirmed_session_loss(device, retiring.descriptor, error):
                            raise
                except BaseException:
                    # A failure before dispatch can still leave the temporary
                    # attachment live; release it before another retirement attempt.
                    with CancelScope(shield=True), suppress(EIPClientError, TimeoutError):
                        await session.detach()
                    raise
            assert self.state is not None
            await self._save(self.state.model_copy(update={"status": "retired"}))

    async def retire_after_reset(self, expected: SessionRecoveryRecord) -> None:
        """Checkpoint the exact binding after a Host-authorized reset or proven owner loss.

        The Host establishes its authorization under durable ownership and settles all
        retained borrowers first. A new generation does not prove owner loss.
        The expected record prevents stale authority from retiring a newer binding.
        """
        async with self._lock:
            if self._users:
                raise EIPSessionStateError("Session is busy; settle its borrowers before replacement")
            if self.state != expected:
                raise EIPSessionStateError("Session reset no longer matches the stored binding")
            if expected.status != "retired":
                await self._save(expected.model_copy(update={"status": "retired"}))

    async def _attach(self, device: EIPDeviceConnection, previous: SessionRecoveryRecord) -> EIPSession | None:
        # Reserve the next epoch before takeover. An uncertain response retains
        # this reservation; a later attempt advances it without replaying work.
        epoch = previous.descriptor.owner_epoch + 1
        await self._save(
            previous.model_copy(update={"descriptor": previous.descriptor.model_copy(update={"owner_epoch": epoch})})
        )
        identity = previous.descriptor
        try:
            session = await device.attach_session(
                SessionSelector(identity.device_id, identity.generation, identity.session_id, epoch)
            )
        except EIPMethodError as error:
            if not _confirmed_session_loss(device, identity, error):
                raise
            return None
        try:
            identity.require_same_or_narrower(session.descriptor)
        except BaseException:
            with CancelScope(shield=True):
                await session.detach()
            raise
        return session

    async def _save(self, state: SessionRecoveryRecord) -> None:
        if self.checkpoint is not None:
            await self.checkpoint(state)
        self.state = state


def _confirmed_session_loss(device: EIPDeviceConnection, identity: RecoveryIdentityV1, error: EIPMethodError) -> bool:
    data = error.error.data
    if data.error_type not in _SESSION_GONE:
        return False
    responder = (data.device_id, data.generation)
    # A legacy response may omit both fields. Only a fixed stream ties that
    # response to the initialization descriptor; an HTTP route can move mid-use.
    if responder == (None, None) and isinstance(device, CarrierBoundDeviceConnection):
        responder = (device.descriptor.device_id, device.descriptor.generation)
    if responder != (identity.device_id, identity.generation):
        raise EIPSessionStateError("The original Device generation did not confirm Session loss") from error
    return True


def configuration_digest(configuration: SessionConfiguration, *, identity: str | None = None) -> str:
    """Hash the Host's nonsecret selection, or retain legacy resolved-configuration identity.

    A Host supplying identity must include every startup option and credential reference,
    but exclude credential values and their rotation versions. It owns synchronizing live
    credentials before exposing a recovered Session; borrowing alone never changes them.
    """
    value = configuration.model_dump_json() if identity is None else identity
    return hashlib.sha256(value.encode()).hexdigest()
