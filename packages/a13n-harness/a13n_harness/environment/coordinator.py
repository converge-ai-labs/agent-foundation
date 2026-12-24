"""Aggregate Environment entry, dynamic routing, leases, and lifecycle ownership."""

from __future__ import annotations

import asyncio
import math
import secrets
import sys
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NoReturn, cast

from pydantic import JsonValue

from a13n_harness._json import dump_json_bytes
from a13n_harness.environment.commands import BoundProcessHandle, CommandRequest, ProcessIdentity
from a13n_harness.environment.files import FileOperator
from a13n_harness.environment.models import (
    DEFAULT_ENVIRONMENT_CLEANUP_TIMEOUT_SECONDS,
    DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS,
    ENVIRONMENT_ACTION_DISPATCH,
    EnvironmentAction,
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentError,
    EnvironmentInvocationError,
    EnvironmentOperationFamily,
    EnvironmentPermissionSet,
    EnvironmentState,
)
from a13n_harness.environment.mounts import (
    EnvironmentChange,
    EnvironmentMountInfo,
    EnvironmentMountObservation,
    EnvironmentPath,
    EnvironmentReadinessRequirement,
    EnvironmentSnapshot,
)
from a13n_harness.environment.operations import EnvironmentOperations as EnvironmentProviderOperations
from a13n_harness.environment.variables import validate_variables, with_defaults
from a13n_harness.errors import EnvironmentActivationError
from a13n_harness.identity import AgentInstanceContext

from ._activation import _MountExecution, _validate_operation_facets
from ._cleanup import _await_cleanup_shielded, _supervise_cleanup_task
from ._mount_path import (
    mount_path_from_provider_path,
    normalize_operation_path,
    parse_mount_path,
    provider_path_from_suffix,
    provider_path_suffix,
)
from .bootstrap import BootstrapContext, Observation, ObservationReader
from .changes import EnvironmentChangeJournal
from .execution import EnvironmentExecution
from .extensions import EnvironmentRunExtension, EnvironmentRunExtensionContext
from .providers import (
    BoundComputerOperations,
    BoundEnvironment,
    BoundOutputOperations,
    BoundPortOperations,
    BoundProcessOperations,
    BoundShellOperations,
    DeferredFilePath,
    EnvironmentRuntime,
    FileScopeSelection,
)
from .sources import BootstrapEnvironmentSource, EnvironmentEntry, EnvironmentMount, EnvironmentScope, _normalize_entry
from .virtual_files import VirtualFileOperator, _PreparedFile

if TYPE_CHECKING:
    from a13n_harness.model_context import ModelContextProjection, ModelContextProjectionRequest

from ._facades import _ComputerFacade, _OutputFacade, _PortFacade, _ProcessFacade, _ShellFacade
from ._mount import (
    _EnteredMount,
    _MountKey,
    _MountRequest,
    _OwnedProviderScope,
    _ResolvedPath,
    _validate_artifact_identity,
    _validate_provider_artifacts,
)

_MAX_ENVIRONMENT_EXTENSION_ID_LENGTH = 200
_MAX_MODEL_CONTEXT_BINDINGS = 64
_MAX_MODEL_CONTEXT_BYTES = 64 * 1024


def _action_denied(entered: _EnteredMount, action: EnvironmentAction) -> EnvironmentError:
    return EnvironmentInvocationError(
        "Environment operation is denied by the mount permission ceiling.",
        code="environment_denied",
        details={
            "action": action.value,
            "mount_id": entered.mount_id,
            "reason": "mount_action_denied",
            "hint": (
                f"Mount '{entered.public.name}' does not allow {action.value}. "
                "Check its operations in the latest Environment context. Tool availability does not grant "
                "access on every mount; do not change tools or mounts to bypass a denial."
            ),
        },
    )


def _bounded_snapshot_json(payload: dict[str, JsonValue], max_bytes: int) -> str:
    mounts = cast(list[JsonValue], payload["mounts"])
    while True:
        encoded = dump_json_bytes(payload, sort_keys=True)
        if len(encoded) <= max_bytes:
            return encoded.decode("utf-8")
        if mounts:
            mounts.pop()
            payload["truncated"] = True
            continue
        minimal: dict[str, JsonValue] = {"mounts": [], "truncated": True}
        encoded = dump_json_bytes(minimal, sort_keys=True)
        if len(encoded) > max_bytes:
            raise EnvironmentInvocationError(
                "Environment snapshot byte limit cannot encode a minimal value.",
                code="environment_projection_limit_invalid",
            )
        return encoded.decode("utf-8")


class CompositeBoundEnvironment(BoundEnvironment):
    """One stable read-only facade over a mutable run-local mount set."""

    def __init__(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance: AgentInstanceContext,
        host_refs: Mapping[str, str],
        snapshot: EnvironmentSnapshot,
        entered: Mapping[str, _EnteredMount],
        owned_scopes: Mapping[_MountKey, _OwnedProviderScope],
        journal: EnvironmentChangeJournal,
        runtime: ManagedEnvironmentRuntime,
        extensions: tuple[tuple[str, EnvironmentRunExtension], ...],
    ) -> None:
        self._thread_id = thread_id
        self._run_id = run_id
        self._instance = instance
        self._host_refs = dict(host_refs)
        self._snapshot = snapshot
        self._entered = dict(entered)
        self._entered_by_id = {item.mount_id: item for item in entered.values()}
        self._owned_scopes = dict(owned_scopes)
        self._journal = journal
        self._runtime = runtime
        self._extensions = extensions
        self._extension_scopes: list[tuple[str, AbstractAsyncContextManager[None]]] = []
        self._activation_state = "not_started"
        self._readiness_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()
        self._mutation_lock = asyncio.Lock()
        self._closed = False
        self._operation_tasks: dict[asyncio.Task[Any], int] = {}
        self._mount_tasks: dict[_MountKey, dict[asyncio.Task[Any], int]] = {}
        self._mount_drained: dict[_MountKey, asyncio.Event] = {}
        self._active_process_handles: dict[_MountKey, set[BoundProcessHandle]] = {}
        self._readiness_tasks: dict[tuple[str, str, str], asyncio.Task[None]] = {}
        self._readiness_waiters: dict[asyncio.Task[None], int] = {}
        self._retirement_tasks: set[asyncio.Task[None]] = set()
        self._retirement_failures: list[BaseException] = []
        self._owner: CompositeBoundEnvironment = self
        self._bind_facades()

    def _bind_facades(self) -> None:
        self._files = VirtualFileOperator(
            self.select_files,
            self._prepare_file,
        )
        self._computer = _ComputerFacade(self)
        self._shell = _ShellFacade(self)
        self._processes = _ProcessFacade(self)
        self._ports = _PortFacade(self)
        self._outputs = _OutputFacade(self)

    @property
    def snapshot(self) -> EnvironmentSnapshot:
        return self._snapshot

    @property
    def _routes(self) -> Mapping[str, _EnteredMount]:
        return self._entered

    @property
    def _routes_by_id(self) -> Mapping[str, _EnteredMount]:
        return self._entered_by_id

    def select_mounts(self, names: frozenset[str], *, default_mount: str | None) -> BoundEnvironment:
        self._assert_open()
        if not names <= self._routes.keys() or (default_mount is not None and default_mount not in names):
            raise EnvironmentInvocationError("Unknown Environment mount.", code="environment_selection_invalid")
        return _MountView(self, names, default_mount)

    @property
    def files(self) -> FileOperator:
        return self._files

    async def project_model_context(
        self,
        request: ModelContextProjectionRequest,
    ) -> ModelContextProjection:
        from a13n_harness.model_context import (
            ModelContextBlock,
            ModelContextPlacement,
            ModelContextProjection,
            ModelContextRequestKind,
        )

        snapshot = self.snapshot
        selected = snapshot.mounts[:_MAX_MODEL_CONTEXT_BINDINGS]
        mounts: list[dict[str, JsonValue]] = []
        for mount in selected:
            availability = "unavailable"
            ready: list[str] = []
            reason: str | None = None
            try:
                observation = await self.describe(mount.name)
                availability = observation.availability.status
                ready = sorted(observation.availability.ready_families)
                reason = observation.availability.reason_code
            except EnvironmentError:
                pass
            operations: dict[str, list[str]] = {}
            for action in sorted(mount.permission_ceiling.operations):
                family = ENVIRONMENT_ACTION_DISPATCH[action].family
                if family != "state":
                    operations.setdefault(family, []).append(action.value.rsplit(".", 1)[-1])
            projected: dict[str, JsonValue] = {
                "name": mount.name,
                "root": _preferred_mount_path(mount, snapshot.default_mount),
                "operations": cast(JsonValue, operations),
                "operations_source": "configured" if mount.descriptor.generation == "unprepared" else "execution",
                "availability": availability,
                "ready": cast(JsonValue, ready),
            }
            if reason is not None:
                projected["reason"] = reason
            mounts.append(projected)
        payload: dict[str, JsonValue] = {
            "default_mount": snapshot.default_mount,
            "mounts": cast(JsonValue, mounts),
            "truncated": len(selected) < len(snapshot.mounts),
        }
        prefix = "Current Environment mounts (trusted dynamic context):\n"
        content = prefix + _bounded_snapshot_json(
            payload,
            _MAX_MODEL_CONTEXT_BYTES - len(prefix.encode("utf-8")),
        )
        block = ModelContextBlock(
            source_id="a13n.environment-mounts",
            context_group="environment_context",
            placement=(
                ModelContextPlacement.INPUT_PREAMBLE
                if request.kind is ModelContextRequestKind.INPUT
                else ModelContextPlacement.REQUEST_EPILOGUE
            ),
            content=content,
        )
        if request.history.matches_latest(block):
            return ModelContextProjection()
        return ModelContextProjection(blocks=(block,))

    def bootstrap_context(self, path: str, actions: frozenset[EnvironmentAction]) -> BootstrapContext | None:
        route = self._resolve_path(path)
        entered, mount_path = route.entered, route.mount_path
        source = entered.provider.source
        if not isinstance(source, BootstrapEnvironmentSource):
            return None
        if not actions <= entered.public.permission_ceiling.operations:
            raise EnvironmentInvocationError("File observation is not permitted.", code="environment_permission_denied")
        root = entered.public.provider_root
        try:
            if root is not None and route.provider_path is not None:
                suffix = provider_path_suffix(route.provider_path, root)
            elif _is_absolute_path(path := _normalize_operation_path(path)):
                suffix = _scoped_suffix(path, mount_path)
            elif root is None and entered.public.default_working_directory is None:
                # Both paths are based on the same deferred directory.
                suffix = () if path == "." else tuple(path.split("/"))
            else:
                return None
        except ValueError as exc:
            raise EnvironmentInvocationError(
                "File observation is outside the mount root.", code="environment_selection_invalid"
            ) from exc

        def observe(key: tuple[str, ...], read: ObservationReader) -> None:
            async def capture(execution: EnvironmentExecution) -> Observation | None:
                backend = execution.operations.files
                if backend is None or not actions <= execution.descriptor.permissions.operations:
                    return None

                # The enclosing mount has detached its execution before close-time capture.
                generation = execution.descriptor.generation
                cwd = entered.configured.default_working_directory or execution.descriptor.require_working_directory()
                live_root = entered.configured.provider_root or cwd

                def select(path: str) -> FileScopeSelection:
                    return FileScopeSelection(
                        path,
                        EnvironmentPath(
                            mount_id=entered.mount_id,
                            execution_id=execution.execution_id,
                            path=_scoped_provider_path(path, mount_path, live_root, cwd),
                        ),
                        generation,
                        mount_path,
                    )

                @asynccontextmanager
                async def prepare(
                    selection: FileScopeSelection, action: EnvironmentAction
                ) -> AsyncGenerator[_PreparedFile]:
                    if action not in actions:
                        raise EnvironmentInvocationError(
                            "File observation is not permitted.", code="environment_permission_denied"
                        )
                    async with entered.provider.admit(action):
                        yield _PreparedFile(
                            selection.require_resolved_path(),
                            backend,
                            lambda value: _validate_artifact_identity(execution.execution_id, generation, value),
                            lambda value: mount_path_from_provider_path(mount_path, value, live_root),
                        )

                return await read(VirtualFileOperator(select, prepare))

            source.observe_bootstrap(key, capture)

        return BootstrapContext(
            "/".join(suffix) or ".",
            _append_mount_suffix(mount_path, suffix),
            source.defer_bootstrap and entered.provider.execution_id == "unprepared",
            source.bootstrap_snapshot,
            observe,
        )

    @property
    def _file_route_stamp(self) -> tuple[int, bool, tuple[str, ...]]:
        # The journal covers topology, default routing, and published generations.
        # Execution identity is visible to resolution even before readiness publishes it.
        return (
            self._change_sequence,
            self._owner._closed,
            tuple(item.provider.execution_id for item in self._routes.values()),
        )

    def select_files(self, path: str, *, alias: str | None = None) -> FileScopeSelection:
        route = self._resolve_path(path, alias=alias)
        return _file_selection(path, route.entered, route.mount_path, route.provider_path)

    async def resolve_files(self, path: str, *, alias: str | None = None) -> FileScopeSelection:
        route = self._resolve_path(path, alias=alias)
        async with self._operation_scope(route.entered, "files") as entered:
            return self._select_scoped_file(path, entered, route.mount_path)

    @asynccontextmanager
    async def open_files(self, selection: FileScopeSelection) -> AsyncGenerator[FileOperator]:
        if not isinstance(selection, FileScopeSelection) or not isinstance(selection.mount_path, str):
            raise EnvironmentInvocationError("File scope selection is invalid.", code="environment_request_invalid")
        mount_path = selection.mount_path
        entered = self._routes_by_id.get(selection.resolved_path.mount_id)
        if (
            entered is None
            or self._routes.get(entered.public.name) is not entered
            or selection.observed_generation not in {"unprepared", entered.public.descriptor.generation}
        ):
            raise EnvironmentInvocationError("File scope selection is stale.", code="environment_stale_mount")
        async with self._mount_slot(entered):
            if entered.provider.execution_id != "unprepared":
                await self._ensure_provider_family(entered, "files")
                entered = self._current_publication(entered)
                self._validate_live_observation(entered, entered.provider.availability, frozenset({"files"}))
            yield VirtualFileOperator(
                lambda path: self._select_scoped_file(path, self._current_publication(entered), mount_path),
                lambda selection, action: self._prepare_scoped_file(entered, mount_path, selection, action),
            )

    @property
    def shell(self) -> BoundShellOperations:
        return self._shell

    @property
    def computer(self) -> BoundComputerOperations:
        return self._computer

    @property
    def processes(self) -> BoundProcessOperations:
        return self._processes

    @property
    def ports(self) -> BoundPortOperations:
        return self._ports

    @property
    def outputs(self) -> BoundOutputOperations:
        return self._outputs

    async def _activate(self) -> None:
        self._assert_open()
        if self._activation_state == "active":
            return
        if self._activation_state == "failed":
            raise EnvironmentInvocationError(
                "Environment run extension activation previously failed.",
                code="environment_extension_bind_failed",
            )
        if self._activation_state != "not_started":
            raise EnvironmentInvocationError("The Environment is closing.", code="environment_closed")
        self._activation_state = "activating"
        context = EnvironmentRunExtensionContext(
            run_id=self._run_id,
            instance=self._instance,
            environment=self,
        )
        try:
            for extension_id, extension in self._extensions:
                try:
                    scope = extension.bind(context=context)
                    if not isinstance(scope, AbstractAsyncContextManager):
                        raise TypeError("extension bind did not return an async context manager")
                    await scope.__aenter__()
                except Exception:
                    raise EnvironmentInvocationError(
                        "Environment run extension setup failed.",
                        code="environment_extension_bind_failed",
                        details={"extension_id": extension_id},
                    ) from None
                self._extension_scopes.append((extension_id, scope))
        except BaseException as primary:
            self._activation_state = "failed"
            extension_scopes = tuple(self._extension_scopes)
            self._extension_scopes.clear()
            try:
                await _await_cleanup_shielded(_close_extension_scopes(extension_scopes))
            except BaseException as cleanup_error:
                if cleanup_error is not primary:
                    raise BaseExceptionGroup(
                        "Environment run extension activation and cleanup failed",
                        [primary, cleanup_error],
                    ) from None
            finally:
                self._runtime._activation_failed()
            raise
        self._activation_state = "active"
        self._runtime._activated(self)

    async def _read_changes(
        self,
        *,
        after_sequence: int,
        wait: bool = False,
    ) -> tuple[EnvironmentChange, ...]:
        return await self._journal.read(after_sequence=after_sequence, wait=wait)

    @property
    def _change_sequence(self) -> int:
        return self._journal.current_sequence

    @staticmethod
    def _mount_key(entered: _EnteredMount) -> _MountKey:
        return entered.mount_id

    def _track_process_handle(self, handle: BoundProcessHandle, *, added: bool) -> None:
        if self._owner is not self:
            return self._owner._track_process_handle(handle, added=added)
        key = self._entered_for_execution(handle.execution_id).mount_id
        if added:
            self._active_process_handles.setdefault(key, set()).add(handle)
        else:
            handles = self._active_process_handles.get(key)
            if handles is not None:
                handles.discard(handle)
                if not handles:
                    self._active_process_handles.pop(key, None)
        self._refresh_mount_drained(key)

    async def _mount(
        self,
        name: str,
        mount: EnvironmentMount,
        *,
        make_default: bool,
    ) -> EnvironmentChange:
        _validate_mount_name(name)
        if not isinstance(mount, EnvironmentMount):
            raise EnvironmentInvocationError("Environment mount input is invalid.", code="environment_request_invalid")
        async with self._mutation_lock:
            self._assert_mutable()
            if name in self._entered:
                raise EnvironmentInvocationError("Environment mount already exists.", code="environment_conflict")
            previous_default = self._snapshot.default_mount
            current_default = name if make_default else previous_default
            _validate_route_paths(
                (
                    *((item.public.name, item.public.mount_path) for item in self._entered.values()),
                    (name, mount.mount_path),
                ),
                current_default,
            )
            owned = await self._prepare_runtime_mount(name, mount)
            try:
                async with self._operation_lock:
                    self._assert_mutable()
                    self._owned_scopes[self._mount_key(owned.entered)] = owned
                    self._entered[name] = owned.entered
                    self._entered_by_id[owned.entered.mount_id] = owned.entered
                    self._snapshot = EnvironmentSnapshot(
                        mounts=tuple(item.public for item in self._entered.values()),
                        default_mount=current_default,
                    )
                    change = EnvironmentChange(
                        sequence=self._journal.current_sequence + 1,
                        kind="mounted",
                        name=name,
                        previous_default=previous_default,
                        current_default=current_default,
                    )
                    self._journal.publish(change)
            except BaseException as primary:
                await _raise_with_provider_cleanup(primary, owned.scope)
            return change

    async def _replace(self, name: str, mount: EnvironmentMount) -> EnvironmentChange:
        _validate_mount_name(name)
        if not isinstance(mount, EnvironmentMount):
            raise EnvironmentInvocationError("Environment mount input is invalid.", code="environment_request_invalid")
        async with self._mutation_lock:
            self._assert_mutable()
            current = self._entered.get(name)
            if current is None:
                raise EnvironmentInvocationError("Environment mount does not exist.", code="environment_not_found")
            _validate_route_paths(
                (
                    *(
                        (item.public.name, item.public.mount_path)
                        for item in self._entered.values()
                        if item is not current
                    ),
                    (name, mount.mount_path),
                ),
                self._snapshot.default_mount,
            )
            owned = await self._prepare_runtime_mount(name, mount)
            old_key = self._mount_key(current)
            try:
                async with self._operation_lock:
                    self._assert_mutable()
                    old_owned = self._owned_scopes.pop(old_key)
                    self._owned_scopes[self._mount_key(owned.entered)] = owned
                    self._entered[name] = owned.entered
                    self._entered_by_id[owned.entered.mount_id] = owned.entered
                    self._snapshot = EnvironmentSnapshot(
                        mounts=tuple(item.public for item in self._entered.values()),
                        default_mount=self._snapshot.default_mount,
                    )
                    change = EnvironmentChange(
                        sequence=self._journal.current_sequence + 1,
                        kind="replaced",
                        name=name,
                        previous_default=self._snapshot.default_mount,
                        current_default=self._snapshot.default_mount,
                    )
                    self._journal.publish(change)
            except BaseException as primary:
                await _raise_with_provider_cleanup(primary, owned.scope)
            self._schedule_retirement(old_key, old_owned)
            return change

    async def _unmount(self, name: str) -> EnvironmentChange:
        _validate_mount_name(name)
        async with self._mutation_lock:
            self._assert_mutable()
            current = self._entered.get(name)
            if current is None:
                raise EnvironmentInvocationError("Environment mount does not exist.", code="environment_not_found")
            key = self._mount_key(current)
            previous_default = self._snapshot.default_mount
            current_default = None if previous_default == name else previous_default
            async with self._operation_lock:
                self._assert_mutable()
                old_owned = self._owned_scopes.pop(key)
                self._entered.pop(name)
                self._snapshot = EnvironmentSnapshot(
                    mounts=tuple(item.public for item in self._entered.values()),
                    default_mount=current_default,
                )
                change = EnvironmentChange(
                    sequence=self._journal.current_sequence + 1,
                    kind="unmounted",
                    name=name,
                    previous_default=previous_default,
                    current_default=current_default,
                )
                self._journal.publish(change)
            self._schedule_retirement(key, old_owned)
            return change

    async def _set_default(self, name: str | None) -> EnvironmentChange:
        if name is not None:
            _validate_mount_name(name)
        async with self._mutation_lock:
            self._assert_mutable()
            if name is not None and name not in self._entered:
                raise EnvironmentInvocationError("Environment mount does not exist.", code="environment_not_found")
            _validate_route_paths(
                tuple((item.public.name, item.public.mount_path) for item in self._entered.values()),
                name,
            )
            previous_default = self._snapshot.default_mount
            async with self._operation_lock:
                self._assert_mutable()
                self._snapshot = EnvironmentSnapshot(mounts=self._snapshot.mounts, default_mount=name)
                change = EnvironmentChange(
                    sequence=self._journal.current_sequence + 1,
                    kind="default_changed",
                    previous_default=previous_default,
                    current_default=name,
                )
                self._journal.publish(change)
            return change

    async def _prepare_runtime_mount(
        self,
        name: str,
        mount: EnvironmentMount,
    ) -> _OwnedProviderScope:
        if not isinstance(mount, EnvironmentMount):
            raise EnvironmentInvocationError("Environment mount input is invalid.", code="environment_request_invalid")
        request = _MountRequest(
            name=name,
            permission_ceiling=mount.permission_ceiling.model_copy(deep=True),
            default_working_directory=mount.working_directory,
            mount_path=mount.mount_path,
            provider_root=mount.provider_root,
            mount=mount,
        )
        mount_id = _new_mount_id()
        scope = _mount_scope(
            request, EnvironmentScope(self._thread_id, self._run_id, self._instance.agent_instance_id, mount_id)
        )
        provider = await scope.__aenter__()
        entered = _validate_entered(request, mount_id, provider)
        return _OwnedProviderScope(entered=entered, scope=scope)

    def _assert_mutable(self) -> None:
        self._assert_open()
        if self._activation_state != "active" or not self._runtime._accepting_mutations:
            raise EnvironmentInvocationError("The Environment run is not active.", code="run_not_active")

    def _schedule_retirement(self, key: _MountKey, owned: _OwnedProviderScope) -> None:
        owned.entered.provider.fence_activation(cancel=True)
        task = asyncio.create_task(self._retire_scope(key, owned))
        self._retirement_tasks.add(task)
        task.add_done_callback(self._retirement_finished)

    def _retirement_finished(self, task: asyncio.Task[None]) -> None:
        self._retirement_tasks.discard(task)
        if not task.cancelled():
            error = task.exception()
            if error is not None:
                self._retirement_failures.append(error)

    async def _retire_scope(self, key: _MountKey, owned: _OwnedProviderScope) -> None:
        while True:
            async with self._operation_lock:
                drained = self._mount_drained.setdefault(key, asyncio.Event())
                self._refresh_mount_drained(key)
                ready = self._mount_retirement_ready(key)
                if ready:
                    self._entered_by_id.pop(owned.entered.mount_id, None)
            if ready:
                break
            await drained.wait()
        await _close_provider_scopes([owned.scope])
        async with self._operation_lock:
            self._mount_drained.pop(key, None)
            self._active_process_handles.pop(key, None)

    def _mount_execution(self, alias: str) -> tuple[str, str]:
        entered = self._select_entered(alias)
        return entered.provider.execution_id, entered.public.descriptor.generation

    def resolve_path(self, path: str, *, alias: str | None = None) -> EnvironmentPath:
        """Resolve one aggregate or relative path to a provider-local path."""
        return self.select_files(path, alias=alias).require_resolved_path()

    def _resolve_path(self, path: str, *, alias: str | None = None) -> _ResolvedPath:
        self._assert_open()
        path = _normalize_operation_path(path)

        if _is_absolute_path(path):
            try:
                parsed = parse_mount_path(path)
            except ValueError as exc:
                raise _invalid_operation_path(
                    "Use an absolute POSIX, Windows drive, or UNC path with forward-slash separators."
                ) from exc
            matches: list[tuple[int, _EnteredMount, str, tuple[str, ...]]] = []
            default = self.snapshot.default_mount
            # An excluded nested mount still shadows its parent. Resolve the most
            # specific route before enforcing the selected view.
            for entered in self._owner._entered.values():
                for root in _mount_paths(entered.public, default):
                    parsed_root = parse_mount_path(root)
                    suffix = parsed.suffix_below(parsed_root)
                    if suffix is not None:
                        matches.append((parsed_root.depth, entered, root, suffix))
            best_depth = max((item[0] for item in matches), default=-1)
            selected_matches = [item for item in matches if item[0] == best_depth]
            if not selected_matches or selected_matches[0][1].mount_id not in self._routes_by_id:
                raise EnvironmentInvocationError(
                    "The absolute path is outside the available Environment mounts.",
                    code="environment_selection_invalid",
                    details={
                        "field": "path",
                        "reason": "path_outside_mounts",
                        "hint": (
                            "Path is outside mounted roots; existence was not checked. Check the active Environment roots. "
                            "If Shell access to this location is authorized, use Shell with cwd inside a mounted root. "
                            "Do not move files or worktrees just to make file-tool routing succeed."
                        ),
                    },
                )
            selected_ids = {item[1].mount_id for item in selected_matches}
            if len(selected_ids) != 1:
                raise EnvironmentInvocationError(
                    "The absolute path matches multiple Environment mounts.",
                    code="environment_selection_invalid",
                )
            _depth, selected, mount_path, suffix = selected_matches[0]
            if alias is not None and alias != selected.public.name:
                raise EnvironmentInvocationError(
                    "The mount name and absolute path select different mounts.",
                    code="environment_selection_invalid",
                    details={
                        "field": "alias",
                        "reason": "alias_path_mismatch",
                        "hint": (
                            f"The absolute path selects mount '{selected.public.name}'. "
                            "Use that alias or a path under the intended mount's root. "
                            "An alias cannot reinterpret an absolute path as provider-local."
                        ),
                    },
                )
            return _ResolvedPath(
                entered=selected,
                provider_path=_absolute_provider_path(suffix, selected),
                mount_path=mount_path,
            )

        selected = self._select_entered(alias)
        return _ResolvedPath(
            entered=selected,
            provider_path=_relative_provider_path(path, selected),
            mount_path=_preferred_mount_path(selected.public, self.snapshot.default_mount),
        )

    def _select_entered(self, alias: str | None) -> _EnteredMount:
        self._assert_open()
        if alias is None:
            entered = self._routes.get(self.snapshot.default_mount or "")
        else:
            entered = next(
                (item for item in self._routes.values() if item.public.name == alias),
                None,
            )
        if entered is None:
            raise EnvironmentInvocationError(
                "The selected Environment mount is unavailable.",
                code="environment_selection_invalid",
                details={
                    "field": "alias",
                    "reason": "default_mount_unavailable" if alias is None else "mount_selection_unavailable",
                    "hint": (
                        "No default mount is configured. Select an existing alias explicitly, or use an absolute "
                        "path under the intended mount's root for file/cwd routing."
                        if alias is None
                        else "Select an existing mount name from the latest Environment context, not a process label. "
                        "Do not invent an alias. Omit it only when the default mount is the intended target."
                    ),
                },
            )
        return entered

    def _select_command_mount(
        self,
        request: CommandRequest,
        *,
        alias: str | None,
    ) -> tuple[str, frozenset[EnvironmentAction]]:
        entered, _ = self._route_command(request, alias=alias)
        return entered.mount_id, entered.public.permission_ceiling.operations

    def _route_command(self, request: CommandRequest, *, alias: str | None) -> tuple[_EnteredMount, str | None]:
        if request.cwd is None:
            return self._select_entered(alias), None
        route = self._resolve_path(request.cwd, alias=alias)
        return route.entered, route.mount_path

    def _prepare_command(
        self, request: CommandRequest, entered: _EnteredMount, mount_path: str | None
    ) -> CommandRequest:
        if request.cwd is None:
            cwd = entered.public.default_working_directory
        else:
            assert mount_path is not None
            cwd = self._select_scoped_file(request.cwd, entered, mount_path).require_resolved_path().path
        if cwd is None:
            raise EnvironmentInvocationError(
                "The mount working directory is missing.", code="environment_provider_failure"
            )
        limits = request.limits
        ceiling = entered.public.descriptor.limits.get("max_wall_time_seconds")
        ceiling_value: float | None = None
        if not isinstance(ceiling, bool) and isinstance(ceiling, int | float):
            try:
                candidate = float(ceiling)
            except OverflowError:
                pass
            else:
                if math.isfinite(candidate) and candidate > 0:
                    ceiling_value = candidate
        if ceiling_value is not None:
            requested = limits.wall_time_seconds
            effective = ceiling_value if requested is None else min(requested, ceiling_value)
            limits = limits.model_copy(update={"wall_time_seconds": effective})
        request = with_defaults(
            request,
            self._runtime._command_environment,
            windows=not entered.public.descriptor.environment_case_sensitive,
        )
        return request.model_copy(update={"cwd": cwd, "limits": limits})

    @asynccontextmanager
    async def retained_process_lease(
        self,
        handle: BoundProcessHandle,
        *,
        owner: BoundEnvironment,
        backing_identity: str | None,
        actions: frozenset[EnvironmentAction],
        alias: str | None = None,
        timeout_seconds: float = 0,
    ) -> AsyncGenerator[BoundProcessOperations]:
        async with self.authorize_retained_process(
            handle.identity,
            backing_identity=backing_identity,
            actions=actions,
            alias=alias,
            timeout_seconds=timeout_seconds,
        ):
            async with owner.retained_process_dispatch(handle, actions=actions) as processes:
                yield processes

    @asynccontextmanager
    async def retained_process_dispatch(
        self, handle: BoundProcessHandle, *, actions: frozenset[EnvironmentAction]
    ) -> AsyncGenerator[BoundProcessOperations]:
        original = self._entered_for_handle(handle)
        async with self._mount_slot(original, allow_retired=True):
            yield _ProcessFacade(self, retained_handle=handle, authorized_actions=actions)

    @asynccontextmanager
    async def authorize_retained_process(
        self,
        identity: ProcessIdentity,
        *,
        backing_identity: str | None,
        actions: frozenset[EnvironmentAction],
        alias: str | None = None,
        timeout_seconds: float = 0,
    ) -> AsyncGenerator[None]:
        self._assert_open()
        matches = [
            item
            for item in self._routes.values()
            if item.public.provider_type == identity.provider_type
            and item.environment_id == identity.environment_id
            and (alias is None or item.public.name == alias)
        ]
        if len(matches) != 1:
            raise EnvironmentInvocationError(
                "The retained process target is not uniquely attached.", code="environment_selection_invalid"
            )
        entered = matches[0]
        if not actions:
            raise EnvironmentInvocationError("Process control requires an action.", code="environment_request_invalid")
        for action in actions:
            self.require_action(entered.mount_id, action)
        async with AsyncExitStack() as stack:
            current = await stack.enter_async_context(
                self._operation_scope(entered, "processes", timeout_seconds=timeout_seconds)
            )
            descriptor = current.public.descriptor
            same_scope = descriptor.generation == identity.generation
            same_backing = backing_identity is not None and descriptor.backing_identity == backing_identity
            if not (same_scope or same_backing):
                raise EnvironmentInvocationError(
                    "The retained process target has changed.", code="environment_stale_mount"
                )
            for action in actions:
                self.require_action(current.mount_id, action)
            try:
                for action in sorted(actions, key=lambda action: action.value):
                    await stack.enter_async_context(current.provider.admit(action))
            except EnvironmentError as exc:
                # Already-entered Host guards must know no native control ran.
                exc.details["dispatch_stage"] = "pre_dispatch"
                raise
            yield

    def _entered_for_process_identity(self, identity: ProcessIdentity) -> _EnteredMount:
        if not isinstance(identity, ProcessIdentity):
            raise EnvironmentInvocationError("Process identity is invalid.", code="environment_request_invalid")
        matches = tuple(
            item
            for item in self._routes.values()
            if item.public.provider_type == identity.provider_type and item.environment_id == identity.environment_id
        )
        if not matches:
            raise EnvironmentInvocationError(
                "The process Environment instance is not attached.",
                code="environment_selection_invalid",
            )
        if len(matches) != 1:
            raise EnvironmentInvocationError(
                "The process Environment instance is attached more than once.",
                code="environment_conflict",
            )
        entered = matches[0]
        if entered.public.descriptor.generation not in {"unprepared", identity.generation}:
            raise EnvironmentInvocationError(
                "The process belongs to another Environment generation.",
                code="environment_process_generation_mismatch",
            )
        return entered

    def _entered_for_execution(self, execution_id: str) -> _EnteredMount:
        matches = [mount for mount in self._routes_by_id.values() if mount.provider.execution_id == execution_id]
        if len(matches) != 1:
            raise EnvironmentInvocationError(
                "Execution reference is stale or ambiguous.", code="environment_stale_mount"
            )
        return matches[0]

    def _entered_for_handle(self, handle: BoundProcessHandle) -> _EnteredMount:
        if not isinstance(handle, BoundProcessHandle):
            raise EnvironmentInvocationError("Process handle is invalid.", code="environment_request_invalid")
        entered = self._entered_for_execution(handle.execution_id)
        if (
            handle.observed_generation != entered.public.descriptor.generation
            or handle.identity.provider_type != entered.public.provider_type
            or handle.identity.environment_id != entered.environment_id
            or handle.identity.generation != entered.public.descriptor.generation
        ):
            raise EnvironmentInvocationError("Process handle is stale.", code="environment_stale_mount")
        return entered

    def require_action(self, mount_id: str, action: EnvironmentAction) -> _EnteredMount:
        """Fail closed unless one exact catalog action is effective for the mount."""
        self._assert_open()
        if not isinstance(action, EnvironmentAction):
            raise EnvironmentInvocationError(
                "Environment authorization requires an exact catalog action.",
                code="environment_request_invalid",
            )
        entered = self._routes_by_id.get(mount_id)
        if entered is None:
            raise EnvironmentInvocationError("Unknown Environment mount.", code="environment_selection_invalid")
        if action not in entered.public.permission_ceiling.operations:
            raise _action_denied(entered, action)
        return entered

    def _select_scoped_file(self, path: str, entered: _EnteredMount, mount_path: str) -> FileScopeSelection:
        provider_path = _scoped_provider_path(
            path, mount_path, entered.public.provider_root, entered.public.default_working_directory
        )
        return _file_selection(path, entered, mount_path, provider_path)

    @asynccontextmanager
    async def _prepare_scoped_file(
        self,
        entered: _EnteredMount,
        mount_path: str,
        selection: FileScopeSelection,
        action: EnvironmentAction,
    ) -> AsyncGenerator[_PreparedFile]:
        if selection.resolved_path.mount_id != entered.mount_id:
            raise EnvironmentInvocationError(
                "The scoped file path selects another mount incarnation.",
                code="environment_selection_invalid",
            )
        current = self._current_publication(entered)
        if selection.observed_generation not in {"unprepared", current.public.descriptor.generation}:
            raise EnvironmentInvocationError("File scope selection is stale.", code="environment_stale_mount")
        try:
            async with self._operation_lease(current, action, "files", allow_retired=True) as entered:
                if entered.operations.files is None:
                    raise EnvironmentInvocationError(
                        "File operation facet is unavailable.", code="environment_unsupported"
                    )
                selected = self._select_scoped_file(selection.logical_path, entered, mount_path).require_resolved_path()
                yield _PreparedFile(
                    selected=selected,
                    backend=entered.operations.files,
                    validate_result=lambda value: _validate_provider_artifacts(entered, value),
                    virtualize_path=lambda provider_path: self._virtualize_scoped_file_path(
                        entered,
                        mount_path,
                        selected,
                        provider_path,
                    ),
                )
        except TimeoutError as exc:
            raise EnvironmentInvocationError(
                "Environment operation timed out.",
                code="environment_timeout",
                details={"timeout_seconds": DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS},
                retry_hint="dependency_change",
            ) from exc

    @staticmethod
    def _virtualize_scoped_file_path(
        entered: _EnteredMount,
        mount_path: str,
        selected: EnvironmentPath,
        provider_path: str,
    ) -> str:
        if selected.mount_id != entered.mount_id:
            raise EnvironmentInvocationError(
                "Provider returned a path for another scoped mount incarnation.",
                code="environment_provider_failure",
            )
        try:
            return mount_path_from_provider_path(mount_path, provider_path, _require_provider_root(entered))
        except ValueError as exc:
            raise EnvironmentInvocationError(
                "Provider returned an invalid file path.",
                code="environment_provider_failure",
            ) from exc

    @asynccontextmanager
    async def _prepare_file(
        self,
        selection: FileScopeSelection,
        action: EnvironmentAction,
    ) -> AsyncGenerator[_PreparedFile]:
        selected = selection.resolved_path
        entered = self._routes_by_id.get(selected.mount_id)
        if entered is None or selection.observed_generation not in {"unprepared", entered.public.descriptor.generation}:
            raise EnvironmentInvocationError(
                "Environment mount incarnation is unavailable.",
                code="environment_stale_mount",
            )
        async with self._operation_lease(entered, action, "files") as entered:
            if entered.operations.files is None:
                raise EnvironmentInvocationError("File operation facet is unavailable.", code="environment_unsupported")
            assert selection.mount_path is not None
            selected = self._select_scoped_file(
                selection.logical_path, entered, selection.mount_path
            ).require_resolved_path()
            default = self.snapshot.default_mount
            root = _preferred_mount_path(entered.public, default)
            provider_root = _require_provider_root(entered)
            logical_root = parse_mount_path(_virtualize_path(root, selected.path, provider_root))
            single_scope = not any(
                parse_mount_path(child).suffix_below(logical_root)
                for mount in self._owner._entered.values()
                for child in _mount_paths(mount.public, default)
            )
            yield _PreparedFile(
                selected=selected,
                backend=entered.operations.files,
                discovery_single_scope=single_scope,
                validate_result=lambda value: _validate_provider_artifacts(entered, value),
                virtualize_path=lambda provider_path: _virtualize_path(root, provider_path, provider_root),
            )

    def _assert_open(self) -> None:
        if self._owner._closed:
            raise EnvironmentInvocationError("The Environment is closed.", code="environment_closed")

    def _validate_live_observation(
        self,
        entered: _EnteredMount,
        availability: object,
        requested: frozenset[EnvironmentOperationFamily] = frozenset(),
    ) -> None:
        if not isinstance(availability, EnvironmentAvailability):
            raise EnvironmentInvocationError(
                "Provider returned an invalid availability observation.",
                code="environment_provider_failure",
                details={"mount_id": entered.mount_id},
            )
        if not availability.ready_families <= entered.public.descriptor.operation_families:
            raise EnvironmentInvocationError(
                "Provider readiness drifted beyond its published descriptor.",
                code="environment_provider_failure",
                details={"mount_id": entered.mount_id},
            )
        if requested and availability.status == "unavailable":
            raise EnvironmentInvocationError(
                "Provider is unavailable for the requested operation.",
                code="environment_unavailable",
                details={"mount_id": entered.mount_id, "reason_code": availability.reason_code},
                retry_hint="dependency_change",
            )
        _validate_operation_facets(entered.public.descriptor, availability, entered.operations)
        if not requested <= availability.ready_families:
            raise EnvironmentInvocationError(
                "Provider returned before the requested families became ready.",
                code="environment_unavailable",
                details={"mount_id": entered.mount_id},
                retry_hint="dependency_change",
            )

    async def describe(self, name: str) -> EnvironmentMountObservation:
        self._assert_open()
        entered = self._routes.get(name)
        if entered is None:
            raise EnvironmentInvocationError(
                f"Unknown Environment mount: {name!r}.",
                code="environment_selection_invalid",
                details={"name": name},
            )
        availability = entered.provider.availability
        self._validate_live_observation(entered, availability)
        return EnvironmentMountObservation(mount=entered.public, availability=availability)

    async def ensure_ready(self, requirement: EnvironmentReadinessRequirement) -> None:
        async with self._operation_slot():
            await self._ensure_ready(requirement)

    async def _ensure_ready(self, requirement: EnvironmentReadinessRequirement) -> None:
        requested = requirement.operations
        if requirement.mounts is None:
            selected = [
                entered for entered in self._routes.values() if entered.public.descriptor.operation_families & requested
            ]
        else:
            selected = []
            for name in requirement.mounts:
                entered = self._routes.get(name)
                if entered is None:
                    raise EnvironmentInvocationError(
                        f"Unknown Environment mount: {name!r}.",
                        code="environment_selection_invalid",
                        details={"name": name},
                    )
                if not entered.public.descriptor.operation_families & requested:
                    raise EnvironmentInvocationError(
                        "An explicitly selected mount advertises none of the requested families.",
                        code="environment_readiness_invalid",
                        details={"name": name},
                    )
                selected.append(entered)

        covered = frozenset().union(*(entered.public.descriptor.operation_families & requested for entered in selected))
        if not selected or covered != requested:
            raise EnvironmentInvocationError(
                "The selected mount set does not cover every requested operation family.",
                code="environment_unavailable",
                details={"missing": [str(item) for item in sorted(requested - covered)]},
                retry_hint="dependency_change",
            )

        async def wait_one(entered: _EnteredMount) -> None:
            async with self._mount_slot(entered):
                families = frozenset(entered.public.descriptor.operation_families & requested)
                await asyncio.gather(*(self._ensure_provider_family(entered, family) for family in families))
                entered = self._current_publication(entered)
                self._validate_live_observation(entered, entered.provider.availability, families)

        timeout = requirement.timeout_seconds or DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS
        try:
            async with asyncio.timeout(timeout):
                await asyncio.gather(*(wait_one(entered) for entered in selected))
        except TimeoutError as exc:
            raise EnvironmentInvocationError(
                "Environment readiness timed out.",
                code="environment_timeout",
                details={"timeout_seconds": timeout},
                retry_hint="dependency_change",
            ) from exc
        except asyncio.CancelledError:
            raise
        except (EnvironmentError, EnvironmentActivationError):
            raise
        except Exception as exc:
            raise EnvironmentInvocationError(
                "Environment provider readiness failed.",
                code="environment_provider_failure",
                retry_hint="dependency_change",
            ) from exc

    @asynccontextmanager
    async def _operation_slot(self) -> AsyncGenerator[None]:
        if self._owner is not self:
            async with self._owner._operation_slot():
                yield
            return
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Environment operations require an asyncio task")
        async with self._operation_lock:
            if self._closed:
                raise EnvironmentInvocationError("The Environment is closed.", code="environment_closed")
            self._operation_tasks[task] = self._operation_tasks.get(task, 0) + 1
        try:
            yield
        finally:
            async with self._operation_lock:
                remaining = self._operation_tasks.get(task, 0) - 1
                if remaining > 0:
                    self._operation_tasks[task] = remaining
                else:
                    self._operation_tasks.pop(task, None)

    @asynccontextmanager
    async def _mount_slot(
        self,
        entered: _EnteredMount,
        *,
        allow_retired: bool = False,
    ) -> AsyncGenerator[None]:
        if self._owner is not self:
            async with self._owner._mount_slot(entered, allow_retired=allow_retired):
                yield
            return
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Environment operations require an asyncio task")
        key = self._mount_key(entered)
        async with self._operation_lock:
            if self._closed:
                raise EnvironmentInvocationError("The Environment is closed.", code="environment_closed")
            current = self._current_publication(entered)
            if current.public.descriptor.generation != entered.public.descriptor.generation or (
                not allow_retired and self._entered.get(entered.public.name) is not current
            ):
                raise EnvironmentInvocationError("Environment mount is stale.", code="environment_stale_mount")
            self._operation_tasks[task] = self._operation_tasks.get(task, 0) + 1
            self._register_mount_task_locked(key, task)
        try:
            yield
        finally:
            async with self._operation_lock:
                self._release_task_count(self._operation_tasks, task)
                self._release_mount_task_locked(key, task)

    def _register_mount_task_locked(self, key: _MountKey, task: asyncio.Task[Any]) -> None:
        task_counts = self._mount_tasks.setdefault(key, {})
        task_counts[task] = task_counts.get(task, 0) + 1
        self._refresh_mount_drained(key)

    def _release_mount_task_locked(self, key: _MountKey, task: asyncio.Task[Any]) -> None:
        task_counts = self._mount_tasks.get(key)
        if task_counts is None:
            return
        self._release_task_count(task_counts, task)
        if not task_counts:
            self._mount_tasks.pop(key, None)
        self._refresh_mount_drained(key)

    def _mount_retirement_ready(self, key: _MountKey) -> bool:
        return not self._mount_tasks.get(key) and (self._closed or not self._active_process_handles.get(key))

    def _refresh_mount_drained(self, key: _MountKey) -> None:
        drained = self._mount_drained.setdefault(key, asyncio.Event())
        if self._mount_retirement_ready(key):
            drained.set()
        else:
            drained.clear()

    @staticmethod
    def _release_task_count(tasks: dict[asyncio.Task[Any], int], task: asyncio.Task[Any]) -> None:
        remaining = tasks.get(task, 0) - 1
        if remaining > 0:
            tasks[task] = remaining
        else:
            tasks.pop(task, None)

    @asynccontextmanager
    async def _operation_lease(
        self,
        entered: _EnteredMount,
        action: EnvironmentAction,
        family: EnvironmentOperationFamily,
        *,
        timeout_seconds: float | None = None,
        timeout_code: str = "environment_timeout",
        allow_retired: bool = False,
    ) -> AsyncGenerator[_EnteredMount]:
        if action not in entered.public.permission_ceiling.operations:
            raise _action_denied(entered, action)
        async with self._operation_scope(
            entered,
            family,
            timeout_seconds=timeout_seconds,
            timeout_code=timeout_code,
            allow_retired=allow_retired,
        ) as current:
            self.require_action(current.mount_id, action)
            async with current.provider.admit(action):
                yield current

    @asynccontextmanager
    async def _operation_scope(
        self,
        entered: _EnteredMount,
        family: EnvironmentOperationFamily,
        *,
        timeout_seconds: float | None = None,
        timeout_code: str = "environment_timeout",
        allow_retired: bool = False,
    ) -> AsyncGenerator[_EnteredMount]:
        """Pin and prepare a mount before action guards admit native dispatch."""
        timeout = (
            DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS
            if timeout_seconds is None
            else max(
                DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS,
                timeout_seconds + DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS,
            )
        )
        async with self._mount_slot(entered, allow_retired=allow_retired):
            try:
                async with asyncio.timeout(timeout):
                    previous_generation = entered.public.descriptor.generation
                    await self._ensure_provider_family(entered, family)
                    entered = self._current_publication(entered)
                    if previous_generation not in {"unprepared", entered.public.descriptor.generation}:
                        raise EnvironmentInvocationError(
                            "Environment changed before dispatch", code="environment_stale_mount"
                        )
                    self._validate_live_observation(
                        entered,
                        entered.provider.availability,
                        frozenset({family}),
                    )
                    yield entered
            except EnvironmentError as exc:
                exc.details.setdefault("mount", entered.public.name)
                raise
            except TimeoutError as exc:
                raise EnvironmentInvocationError(
                    "Environment operation timed out.",
                    code=timeout_code,
                    details={"timeout_seconds": timeout},
                    retry_hint="dependency_change",
                ) from exc

    def _current_publication(self, entered: _EnteredMount) -> _EnteredMount:
        current = self._routes_by_id.get(entered.mount_id)
        if current is None or current.provider is not entered.provider:
            raise EnvironmentInvocationError("Environment mount is stale.", code="environment_stale_mount")
        return current

    async def _prepare_provider(self, entered: _EnteredMount, family: EnvironmentOperationFamily) -> None:
        try:
            await entered.provider.check_ready(frozenset({family}))
        finally:
            # Readiness can narrow capabilities, but cannot replace this execution
            # or its backing target. Reopening uses explicit mount replacement.
            async with self._operation_lock:
                current = self._current_publication(entered)
                refreshed = _EnteredMount(
                    current.mount_id, current.configured, current.provider, current.provider.environment_id
                )
                previous_descriptor = current.public.descriptor
                descriptor = refreshed.public.descriptor
                if previous_descriptor.generation != "unprepared" and (
                    descriptor.generation != previous_descriptor.generation
                    or descriptor.backing_identity != previous_descriptor.backing_identity
                ):
                    raise EnvironmentInvocationError(
                        "Environment target changed within an execution.", code="environment_stale_mount"
                    )
                self._validate_live_observation(refreshed, refreshed.provider.availability)
                self._entered_by_id[current.mount_id] = refreshed
                if self._entered.get(current.public.name) is current:
                    self._entered[current.public.name] = refreshed
                    self._snapshot = EnvironmentSnapshot(
                        mounts=tuple(item.public for item in self._entered.values()),
                        default_mount=self._snapshot.default_mount,
                    )
                    if current.public != refreshed.public:
                        self._journal.publish(
                            EnvironmentChange(
                                sequence=self._journal.current_sequence + 1,
                                kind="replaced",
                                name=current.public.name,
                                previous_default=self._snapshot.default_mount,
                                current_default=self._snapshot.default_mount,
                            )
                        )
                    if (status := refreshed.provider.take_remote_status()) is not None:
                        self._journal.publish(
                            EnvironmentChange(
                                sequence=self._journal.current_sequence + 1,
                                kind="availability_changed",
                                name=current.public.name,
                                previous_default=self._snapshot.default_mount,
                                current_default=self._snapshot.default_mount,
                                status=status,
                            )
                        )

    async def _ensure_provider_family(
        self,
        entered: _EnteredMount,
        family: EnvironmentOperationFamily,
    ) -> None:
        if self._owner is not self:
            return await self._owner._ensure_provider_family(entered, family)
        key = (entered.mount_id, entered.public.descriptor.generation, family)
        mount_key = self._mount_key(entered)
        async with self._readiness_lock:
            if self._closed:
                raise EnvironmentInvocationError("The Environment is closed.", code="environment_closed")
            task = self._readiness_tasks.get(key)
            if task is None:
                async with self._operation_lock:
                    if self._closed:
                        raise EnvironmentInvocationError("The Environment is closed.", code="environment_closed")
                    self._current_publication(entered)
                    task = asyncio.create_task(self._prepare_provider(entered, family))
                    self._register_mount_task_locked(mount_key, task)
                    task.add_done_callback(
                        lambda completed, captured=mount_key: self._readiness_worker_finished(captured, completed)
                    )
                self._readiness_tasks[key] = task
            self._readiness_waiters[task] = self._readiness_waiters.get(task, 0) + 1
        try:
            await asyncio.shield(task)
        finally:
            async with self._readiness_lock:
                remaining = self._readiness_waiters.get(task, 0) - 1
                if remaining > 0:
                    self._readiness_waiters[task] = remaining
                else:
                    self._readiness_waiters.pop(task, None)

                if self._readiness_tasks.get(key) is task:
                    if task.done():
                        self._readiness_tasks.pop(key, None)
                        if not task.cancelled():
                            task.exception()
                    elif remaining <= 0:
                        self._readiness_tasks.pop(key, None)
                        task.cancel()

    def _readiness_worker_finished(self, key: _MountKey, task: asyncio.Task[Any]) -> None:
        release = asyncio.create_task(self._release_readiness_mount(key, task))
        _supervise_cleanup_task(release)

    async def _release_readiness_mount(self, key: _MountKey, task: asyncio.Task[Any]) -> None:
        async with self._operation_lock:
            self._release_mount_task_locked(key, task)

    async def _close(self) -> None:
        current = asyncio.current_task()
        failures: list[BaseException] = []
        self._runtime._begin_close()
        async with self._mutation_lock:
            self._activation_state = "closing"
            extension_scopes = tuple(self._extension_scopes)
            self._extension_scopes.clear()
        try:
            await _close_extension_scopes(extension_scopes)
        except BaseException as exc:
            failures.append(exc)
        async with self._mutation_lock:
            async with self._operation_lock:
                self._closed = True
                for key in tuple(self._mount_drained):
                    self._refresh_mount_drained(key)
                operation_tasks = tuple(task for task in self._operation_tasks if task is not current)
        async with self._readiness_lock:
            readiness_tasks = tuple(self._readiness_tasks.values())
            self._readiness_tasks.clear()
            self._readiness_waiters.clear()
        tasks = tuple(dict.fromkeys((*operation_tasks, *readiness_tasks)))
        for task in tasks:
            if not task.done():
                task.cancel()
        pending: set[asyncio.Task[Any]] = set()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=DEFAULT_ENVIRONMENT_CLEANUP_TIMEOUT_SECONDS)
            for task in done:
                if not task.cancelled():
                    task.exception()
            if pending:
                failures.append(
                    EnvironmentError(
                        "Environment operations did not stop before cleanup deadline.",
                        code="environment_cleanup_timeout",
                        details={"pending_operations": len(pending)},
                    )
                )

        active_scopes = [
            owned.scope
            for owned in sorted(self._owned_scopes.values(), key=lambda owned: owned.entered.provider.opened_order)
        ]
        self._owned_scopes.clear()
        if pending:
            continuation = asyncio.create_task(_close_provider_scopes_after_tasks(tuple(pending), active_scopes))
            _supervise_cleanup_task(continuation)
        else:
            retirement = tuple(self._retirement_tasks)
            if retirement:
                await asyncio.gather(*retirement, return_exceptions=True)
            try:
                await _close_provider_scopes(active_scopes)
            except BaseException as exc:
                failures.append(exc)
        failures.extend(self._retirement_failures)
        if failures:
            raise BaseExceptionGroup("Environment aggregate cleanup failed", failures)

    def dump_states(self) -> Mapping[str, EnvironmentState]:
        """Read each entered adapter's last validated portable state without I/O."""
        states: dict[str, EnvironmentState] = {}
        for entered in self._routes.values():
            state = entered.provider.state
            if state is None:
                continue
            if entered.public.provider_type != "unprepared" and state.provider_key != entered.public.provider_type:
                raise EnvironmentInvocationError(
                    "Provider state has an incompatible provider key.",
                    code="state_invalid",
                    details={"name": entered.public.name},
                )
            states[entered.public.name] = state
        return states


class _MountView(CompositeBoundEnvironment):
    """Routing only. Readiness, task leases and process lifetimes stay with the Run."""

    def __init__(self, parent: CompositeBoundEnvironment, names: frozenset[str], default: str | None) -> None:
        self._owner = parent._owner
        self._mutation_lock = self._owner._mutation_lock
        self._runtime = parent._runtime
        self._journal = parent._journal
        self._ids = frozenset(parent._routes[name].mount_id for name in names)
        self._default = default
        self._bind_facades()

    def _assert_mutable(self) -> None:
        raise EnvironmentInvocationError("Environment mount views are read-only.", code="environment_request_invalid")

    @property
    def _routes(self) -> Mapping[str, _EnteredMount]:
        return {name: item for name, item in self._owner._entered.items() if item.mount_id in self._ids}

    @property
    def _routes_by_id(self) -> Mapping[str, _EnteredMount]:
        return {key: item for key, item in self._owner._entered_by_id.items() if key in self._ids}

    @property
    def snapshot(self) -> EnvironmentSnapshot:
        routes = self._routes
        return EnvironmentSnapshot(
            mounts=tuple(item.public for item in routes.values()),
            default_mount=self._default if self._default in routes else None,
        )


class NoopBoundEnvironment(CompositeBoundEnvironment):
    """The complete aggregate facade with an empty initial mount set."""


@dataclass(slots=True)
class ManagedEnvironmentRuntime(EnvironmentRuntime):
    """Single-use Host authority over one run's Environment mount set."""

    _initial_mounts: tuple[_MountRequest, ...]
    _default_mount: str | None
    _extensions: tuple[tuple[str, EnvironmentRunExtension], ...] = ()
    _command_environment: Mapping[str, str] = field(default_factory=dict)
    _noop: bool = False
    _used: bool = field(default=False, init=False, repr=False)
    _bound: CompositeBoundEnvironment | None = field(default=None, init=False, repr=False)
    _activation_changed: asyncio.Event = field(default_factory=asyncio.Event, init=False, repr=False)
    _activation_error: BaseException | None = field(default=None, init=False, repr=False)
    _accepting_mutations: bool = field(default=False, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)

    async def wait_until_active(self) -> None:
        await self._activation_changed.wait()
        if self._activation_error is not None:
            raise EnvironmentInvocationError(
                "The Environment failed before activation.",
                code="environment_activation_failed",
            ) from self._activation_error
        if not self._accepting_mutations:
            raise EnvironmentInvocationError("The Environment run is not active.", code="run_not_active")

    async def mount(
        self,
        name: str,
        mount: EnvironmentEntry,
        *,
        make_default: bool = False,
    ) -> EnvironmentChange:
        return await self._require_active_bound()._mount(name, _normalize_entry(mount), make_default=make_default)

    async def replace(self, name: str, mount: EnvironmentEntry) -> EnvironmentChange:
        return await self._require_active_bound()._replace(name, _normalize_entry(mount))

    async def unmount(self, name: str) -> EnvironmentChange:
        return await self._require_active_bound()._unmount(name)

    async def set_default(self, name: str | None) -> EnvironmentChange:
        return await self._require_active_bound()._set_default(name)

    def _require_active_bound(self) -> CompositeBoundEnvironment:
        bound = self._bound
        if bound is None or not self._accepting_mutations:
            raise EnvironmentInvocationError("The Environment run is not active.", code="run_not_active")
        return bound

    async def _activate(self) -> None:
        bound = self._bound
        if bound is None:
            raise EnvironmentInvocationError("The Environment is not entered.", code="run_not_active")
        await bound._activate()

    def _activated(self, bound: CompositeBoundEnvironment) -> None:
        if self._bound is not bound or self._closed:
            raise EnvironmentInvocationError("The Environment is closing.", code="environment_closed")
        self._accepting_mutations = True
        self._activation_changed.set()

    def _activation_failed(self) -> None:
        self._activation_error = EnvironmentError(
            "Environment activation failed.",
            code="environment_activation_failed",
        )
        self._activation_changed.set()

    def _begin_close(self) -> None:
        self._accepting_mutations = False
        if self._bound is not None:
            for entered in self._bound._entered_by_id.values():
                entered.provider.fence_activation()
        self._activation_changed.set()

    @asynccontextmanager
    async def bind(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance: AgentInstanceContext,
        host_refs: Mapping[str, str],
    ) -> AsyncGenerator[BoundEnvironment]:
        if (
            not isinstance(thread_id, str)
            or not thread_id.strip()
            or not isinstance(run_id, str)
            or not run_id.strip()
            or not isinstance(instance, AgentInstanceContext)
            or not isinstance(host_refs, Mapping)
        ):
            raise EnvironmentInvocationError("Environment run identity is invalid.", code="environment_request_invalid")
        if self._used:
            raise EnvironmentInvocationError(
                "EnvironmentRuntime instances are single-use.",
                code="environment_runtime_reused",
            )
        self._used = True
        scopes: list[AbstractAsyncContextManager[_MountExecution]] = []
        entered: dict[str, _EnteredMount] = {}
        journal = EnvironmentChangeJournal()
        try:
            for requested in self._initial_mounts:
                mount_id = _new_mount_id()
                scope = _mount_scope(
                    requested, EnvironmentScope(thread_id, run_id, instance.agent_instance_id, mount_id)
                )
                provider = await scope.__aenter__()
                scopes.append(scope)
                entered[requested.name] = _validate_entered(requested, mount_id, provider)

            snapshot = EnvironmentSnapshot(
                mounts=tuple(item.public for item in entered.values()),
                default_mount=self._default_mount,
            )
            owned_scopes = {
                CompositeBoundEnvironment._mount_key(item): _OwnedProviderScope(entered=item, scope=scope)
                for item, scope in zip(entered.values(), scopes, strict=True)
            }
            bound_type = NoopBoundEnvironment if self._noop else CompositeBoundEnvironment
            bound = bound_type(
                thread_id=thread_id,
                run_id=run_id,
                instance=instance,
                host_refs=host_refs,
                snapshot=snapshot,
                entered=entered,
                owned_scopes=owned_scopes,
                journal=journal,
                runtime=self,
                extensions=self._extensions,
            )
            self._bound = bound
            scopes.clear()
            try:
                yield bound
            finally:
                self._begin_close()
                active_error = sys.exception()
                try:
                    await _await_cleanup_shielded(_teardown_entered_environment(bound=bound, journal=journal))
                except BaseException as cleanup_error:
                    if active_error is not None and active_error is not cleanup_error:
                        raise BaseExceptionGroup(
                            "Environment operation and aggregate cleanup failed",
                            [active_error, cleanup_error],
                        ) from None
                    raise
        except BaseException as primary:
            self._activation_error = primary
            self._activation_changed.set()
            raise
        finally:
            self._accepting_mutations = False
            self._closed = True
            self._activation_changed.set()
            active_error = sys.exception()
            try:
                await _await_cleanup_shielded(_close_provider_scopes(scopes))
            except BaseException as cleanup_error:
                if active_error is not None and active_error is not cleanup_error:
                    raise BaseExceptionGroup(
                        "Environment operation and provider scope cleanup failed",
                        [active_error, cleanup_error],
                    ) from None
                raise


class EmptyEnvironmentRuntime(ManagedEnvironmentRuntime):
    """Empty aggregate that can receive mounts after activation."""

    def __init__(self) -> None:
        super().__init__(
            _initial_mounts=(),
            _default_mount=None,
            _extensions=(),
            _noop=True,
        )


def _validate_initial_mounts(
    mounts: tuple[_MountRequest, ...],
    default_mount: str | None,
) -> None:
    names = [item.name for item in mounts]
    if len(names) != len(set(names)):
        raise EnvironmentInvocationError("Environment mount names must be unique.", code="environment_request_invalid")
    for name in names:
        _validate_mount_name(name)
    if default_mount is not None and default_mount not in names:
        raise EnvironmentInvocationError(
            "default_mount is not present in mounts.",
            code="environment_request_invalid",
        )
    _validate_route_paths(tuple((item.name, item.mount_path) for item in mounts), default_mount)


def _validate_route_paths(
    mounts: Sequence[tuple[str, str | None]],
    default_mount: str | None,
) -> None:
    owners: dict[tuple[str, ...], str] = {}
    for name, mount_path in mounts:
        for path in _mount_paths_for_values(name, mount_path, default_mount):
            try:
                key = parse_mount_path(path).comparison_key
            except ValueError as exc:
                raise EnvironmentInvocationError(
                    "Environment mount path is invalid.",
                    code="environment_request_invalid",
                    details={"name": name},
                ) from exc
            previous = owners.setdefault(key, name)
            if previous != name:
                raise EnvironmentInvocationError(
                    "Environment mount paths must be unique.",
                    code="environment_request_invalid",
                    details={"name": name, "conflict": previous},
                )


def _mount_paths(info: EnvironmentMountInfo, default_mount: str | None) -> tuple[str, ...]:
    return _mount_paths_for_values(info.name, info.mount_path, default_mount)


def _mount_paths_for_values(
    name: str,
    mount_path: str | None,
    default_mount: str | None,
) -> tuple[str, ...]:
    if mount_path is not None:
        return (mount_path,)
    named = f"/environment/{name}"
    return ("/workspace", named) if name == default_mount else (named,)


def _preferred_mount_path(info: EnvironmentMountInfo, default_mount: str | None) -> str:
    if info.mount_path is not None:
        return info.mount_path
    return "/workspace" if info.name == default_mount else f"/environment/{info.name}"


def _file_selection(
    path: str, entered: _EnteredMount, mount_path: str, provider_path: str | None
) -> FileScopeSelection:
    mount_id, execution_id = entered.mount_id, entered.provider.execution_id
    selected: EnvironmentPath | DeferredFilePath
    if provider_path is None:
        normalized = _normalize_operation_path(path)
        mount_relative_path = None
        if _is_absolute_path(normalized):
            mount_relative_path = "/".join(_scoped_suffix(normalized, mount_path))
        elif entered.public.provider_root is None:
            mount_relative_path = "" if normalized == "." else normalized
        selected = DeferredFilePath(mount_id, execution_id, mount_relative_path)
    else:
        selected = EnvironmentPath(mount_id=mount_id, execution_id=execution_id, path=provider_path)
    return FileScopeSelection(
        path, selected, entered.public.descriptor.generation, mount_path, entered.public.descriptor.backing_identity
    )


def _append_mount_suffix(root: str, suffix: tuple[str, ...]) -> str:
    return root if not suffix else f"{root.rstrip('/')}/{'/'.join(suffix)}"


def _absolute_provider_path(suffix: tuple[str, ...], entered: _EnteredMount) -> str | None:
    root = entered.public.provider_root
    return None if root is None else provider_path_from_suffix(suffix, root)


def _relative_provider_path(path: str, entered: _EnteredMount) -> str | None:
    base = entered.public.default_working_directory
    if base is None:
        return None
    return base if path == "." else normalize_operation_path(f"{base.rstrip('/')}/{path}")


def _require_provider_root(entered: _EnteredMount) -> str:
    root = entered.public.provider_root
    if root is None:
        raise EnvironmentInvocationError("The mount provider root is missing.", code="environment_provider_failure")
    return root


def _scoped_provider_path[Directory: str | None](
    path: str, mount_path: str, root: Directory, cwd: Directory
) -> Directory | str:
    normalized = _normalize_operation_path(path)
    if _is_absolute_path(normalized):
        suffix = _scoped_suffix(normalized, mount_path)
        return root if root is None else provider_path_from_suffix(suffix, root)
    return cwd if cwd is None or normalized == "." else normalize_operation_path(f"{cwd.rstrip('/')}/{normalized}")


def _scoped_suffix(path: str, mount_path: str) -> tuple[str, ...]:
    try:
        suffix = parse_mount_path(path).suffix_below(parse_mount_path(mount_path))
    except ValueError as exc:
        raise _invalid_operation_path(
            "Use an absolute POSIX, Windows drive, or UNC path with forward-slash separators."
        ) from exc
    if suffix is None:
        raise EnvironmentInvocationError(
            "The scoped file path selects another mount.", code="environment_selection_invalid"
        )
    return suffix


def _invalid_operation_path(hint: str) -> EnvironmentError:
    return EnvironmentInvocationError(
        "Environment path is invalid.",
        code="environment_request_invalid",
        details={"field": "path", "reason": "invalid_path", "hint": hint},
        retry_hint="request_change",
    )


def _normalize_operation_path(path: str) -> str:
    try:
        return normalize_operation_path(path)
    except ValueError as exc:
        raise _invalid_operation_path(str(exc)) from exc


def _is_absolute_path(path: str) -> bool:
    return path.startswith("/") or (len(path) >= 3 and path[0].isalpha() and path[1:3] == ":/")


def _validate_mount_name(name: str) -> None:
    try:
        EnvironmentSnapshot(mounts=(), default_mount=name)
    except (TypeError, ValueError) as exc:
        raise EnvironmentInvocationError(
            "Environment mount name is invalid.", code="environment_request_invalid"
        ) from exc


def _new_mount_id() -> str:
    return f"mount-{secrets.token_urlsafe(9)}"


@asynccontextmanager
async def _mount_scope(
    requested: _MountRequest,
    scope: EnvironmentScope,
) -> AsyncGenerator[_MountExecution]:
    provider = _MountExecution(
        requested.mount.source,
        scope,
        requested.mount.observer,
        requested.mount.operation_guard,
        requested.mount.computer_guard,
    )
    try:
        yield provider
    finally:
        await provider.close()


def _validate_entered(
    requested: _MountRequest,
    mount_id: str,
    provider: _MountExecution,
) -> _EnteredMount:
    descriptor = provider.descriptor
    availability = provider.availability
    operations = provider.operations
    if not isinstance(descriptor, EnvironmentDescriptor):
        raise EnvironmentInvocationError(
            "Provider returned an invalid descriptor.", code="environment_provider_failure"
        )
    if not isinstance(availability, EnvironmentAvailability):
        raise EnvironmentInvocationError("Provider returned invalid availability.", code="environment_provider_failure")
    if not isinstance(operations, EnvironmentProviderOperations):
        raise EnvironmentInvocationError("Provider returned invalid operations.", code="environment_provider_failure")
    if not availability.ready_families <= descriptor.operation_families:
        raise EnvironmentInvocationError(
            "Provider readiness advertises an absent family.", code="environment_provider_failure"
        )
    if not callable(getattr(provider, "check_ready", None)):
        raise EnvironmentInvocationError("Provider has no readiness path.", code="environment_provider_failure")

    if availability.status not in {"available", "degraded", "preparing"}:
        raise EnvironmentInvocationError("Provider did not return a ready execution.", code="environment_unavailable")
    if not isinstance(provider.execution_id, str) or not provider.execution_id or len(provider.execution_id) > 128:
        raise EnvironmentInvocationError(
            "Provider returned an invalid execution identity.", code="environment_provider_failure"
        )
    _validate_operation_facets(descriptor, availability, operations)

    effective = EnvironmentPermissionSet(
        operations=requested.permission_ceiling.operations & descriptor.permissions.operations
    )
    public = EnvironmentMountInfo(
        name=requested.name,
        provider_type=provider.provider_key,
        descriptor=descriptor,
        permission_ceiling=effective,
        default_working_directory=requested.default_working_directory
        if requested.default_working_directory is not None
        else descriptor.working_directory,
        mount_path=requested.mount_path,
        provider_root=requested.provider_root,
    )
    return _EnteredMount(
        mount_id=mount_id,
        configured=public,
        provider=provider,
        environment_id=provider.environment_id,
    )


async def _teardown_entered_environment(
    *,
    bound: CompositeBoundEnvironment,
    journal: EnvironmentChangeJournal,
) -> None:
    failures: list[BaseException] = []
    try:
        await bound._close()
    except BaseException as exc:
        failures.append(exc)
    try:
        await journal.close()
    except BaseException as exc:
        failures.append(exc)
    if failures:
        raise BaseExceptionGroup("Environment entered-resource cleanup failed", failures)


async def _close_extension_scopes(
    scopes: tuple[tuple[str, AbstractAsyncContextManager[None]], ...],
) -> None:
    failures: list[BaseException] = []
    for extension_id, scope in reversed(scopes):
        try:
            await scope.__aexit__(None, None, None)
        except BaseException:
            failures.append(
                EnvironmentError(
                    "Environment run extension cleanup failed.",
                    code="environment_extension_cleanup_failed",
                    details={"extension_id": extension_id},
                )
            )
    if failures:
        raise BaseExceptionGroup("Environment run extension cleanup failed", failures)


async def _close_provider_scopes_after_tasks(
    tasks: tuple[asyncio.Task[Any], ...],
    scopes: list[AbstractAsyncContextManager[_MountExecution]],
) -> None:
    await asyncio.gather(*tasks, return_exceptions=True)
    await _close_provider_scopes(scopes)


async def _raise_with_provider_cleanup(
    primary: BaseException,
    scope: AbstractAsyncContextManager[_MountExecution],
) -> NoReturn:
    try:
        await _await_cleanup_shielded(_close_provider_scopes([scope]))
    except BaseException as cleanup:
        if cleanup is not primary:
            raise BaseExceptionGroup(
                "Environment mutation and prepared provider cleanup failed",
                [primary, cleanup],
            ) from None
    raise primary.with_traceback(primary.__traceback__)


async def _close_provider_scopes(
    scopes: list[AbstractAsyncContextManager[_MountExecution]],
) -> None:
    failures: list[BaseException] = []
    for scope in reversed(scopes):
        task = asyncio.create_task(scope.__aexit__(None, None, None))
        done, _ = await asyncio.wait(
            (task,),
            timeout=DEFAULT_ENVIRONMENT_CLEANUP_TIMEOUT_SECONDS,
        )
        if task not in done:
            task.cancel()
            _supervise_cleanup_task(task)
            failures.append(
                EnvironmentError(
                    "Environment provider scope cleanup timed out.",
                    code="environment_cleanup_timeout",
                )
            )
            continue
        try:
            task.result()
        except BaseException as exc:
            failures.append(exc)
    if failures:
        raise BaseExceptionGroup("Environment provider scope cleanup failed", failures)


def _normalize_environment_run_extensions(
    extensions: Sequence[EnvironmentRunExtension],
) -> tuple[tuple[str, EnvironmentRunExtension], ...]:
    try:
        supplied = tuple(extensions)
    except TypeError:
        raise EnvironmentInvocationError(
            "Environment run extensions must be a finite sequence.",
            code="environment_extension_id_invalid",
        ) from None
    seen: set[str] = set()
    captured: list[tuple[str, EnvironmentRunExtension]] = []
    for extension in supplied:
        if not isinstance(extension, EnvironmentRunExtension):
            raise EnvironmentInvocationError(
                "Environment run extensions must implement EnvironmentRunExtension.",
                code="environment_extension_id_invalid",
            )
        try:
            extension_id = extension.extension_id
        except Exception:
            raise EnvironmentInvocationError(
                "Environment run extension ID could not be read.",
                code="environment_extension_id_invalid",
            ) from None
        if (
            not isinstance(extension_id, str)
            or not extension_id
            or extension_id != extension_id.strip()
            or len(extension_id) > _MAX_ENVIRONMENT_EXTENSION_ID_LENGTH
        ):
            raise EnvironmentInvocationError(
                "Environment run extension IDs must be bounded non-blank strings without surrounding whitespace.",
                code="environment_extension_id_invalid",
            )
        if extension_id in seen:
            raise EnvironmentInvocationError(
                "Environment run extension IDs must be unique.",
                code="environment_extension_duplicate",
                details={"extension_id": extension_id},
            )
        seen.add(extension_id)
        captured.append((extension_id, extension))
    return tuple(captured)


def _virtualize_path(root: str, provider_path: str, provider_root: str) -> str:
    try:
        return mount_path_from_provider_path(root, provider_path, provider_root)
    except ValueError as exc:
        raise EnvironmentInvocationError(
            "Provider returned an invalid file path.",
            code="environment_provider_failure",
        ) from exc


def create_environment_runtime(
    *,
    mounts: Mapping[str, EnvironmentEntry],
    default_mount: str | None = None,
    extensions: Sequence[EnvironmentRunExtension] = (),
    command_environment: Mapping[str, str] | None = None,
) -> EnvironmentRuntime:
    """Capture one atomic initial mount set in a fresh single-use runtime."""
    try:
        normalized = {name: _normalize_entry(entry) for name, entry in dict(mounts).items()}
        captured = tuple(
            _MountRequest(
                name=name,
                permission_ceiling=mount.permission_ceiling.model_copy(deep=True),
                default_working_directory=mount.working_directory,
                mount_path=mount.mount_path,
                provider_root=mount.provider_root,
                mount=mount,
            )
            for name, mount in normalized.items()
        )
    except (AttributeError, TypeError, ValueError) as exc:
        raise EnvironmentInvocationError("Environment mounts are invalid.", code="environment_request_invalid") from exc
    defaults = MappingProxyType(validate_variables(dict(command_environment or {})))
    captured_extensions = _normalize_environment_run_extensions(extensions)
    _validate_initial_mounts(captured, default_mount)
    return ManagedEnvironmentRuntime(
        _initial_mounts=captured,
        _default_mount=default_mount,
        _extensions=captured_extensions,
        _command_environment=defaults,
    )


def create_empty_environment_runtime() -> EnvironmentRuntime:
    """Create the empty runtime used by embedded runs without initial mounts."""
    return EmptyEnvironmentRuntime()
