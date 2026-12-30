from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4
from weakref import ref

import a13n_harness.environment.coordinator as environment_coordinator
import pytest
from a13n_envd_client.eip import v1 as eip
from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
)
from a13n_harness._timeouts import context_free_timeout
from a13n_harness.environment import (
    EnvironmentAction,
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentError,
    EnvironmentMount,
    EnvironmentPermissionSet,
    EnvironmentReadinessRequirement,
    EnvironmentRunCallbacks,
    EnvironmentRunExtensionContext,
    FileEntriesResult,
    FileMetadata,
    FileWriteResult,
)
from a13n_harness.environment.advanced import (
    NoopBoundEnvironment,
    create_empty_environment_runtime,
    create_environment_runtime,
)
from a13n_harness.environment.archives import FileArchive
from a13n_harness.environment.commands import (
    ArgvCommand,
    BoundProcessHandle,
    CommandRequest,
    ProcessIdentity,
    ProcessInfo,
    ProcessOutputSnapshot,
    ProcessStartResult,
    ProcessStatus,
)
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.files import FileMkdirOperation, FileMutationResult, FileStatOperation
from a13n_harness.environment.models import EnvironmentOperationReceipt, EnvironmentState
from a13n_harness.environment.operations import EnvironmentOperations as EnvironmentProviderOperations
from a13n_harness.environment.retention import EnvironmentOutputCapture, EnvironmentOutputPolicy, OpaqueProcessHandle
from a13n_harness.providers.environment.eip.files import EIPFileOperator

pytestmark = pytest.mark.anyio


class _Files:
    async def stat(self, path: str) -> FileMetadata:
        return FileMetadata(path=path, kind="file", size=0, writable=True)


@dataclass
class _BoundProvider:
    provider_key: str
    environment_id: str
    descriptor: EnvironmentDescriptor
    operations: EnvironmentProviderOperations
    availability: EnvironmentAvailability
    execution_id: str = field(default_factory=lambda: "exec-" + uuid4().hex)
    ready_calls: list[frozenset[str]] = field(default_factory=list)
    cached_state: EnvironmentState | None = None

    async def check_ready(self, operations: frozenset[str]) -> None:
        self.ready_calls.append(operations)
        self.availability = EnvironmentAvailability(
            status="available",
            ready_families=self.availability.ready_families | operations,
        )

    @property
    def state(self) -> EnvironmentState | None:
        return self.cached_state


class _Binding(EnvironmentConnector):
    def __init__(
        self,
        name: str,
        *,
        families: frozenset[str] = frozenset({"files"}),
        operations: EnvironmentProviderOperations | None = None,
        fail_entry: bool = False,
        fail_discard: bool = False,
        permissions: frozenset[EnvironmentAction] | None = None,
    ) -> None:
        self.name = name
        self._families = families
        self._operations = operations if operations is not None else EnvironmentProviderOperations(files=_Files())
        self._fail_entry = fail_entry
        self._fail_discard = fail_discard
        self.entered = 0
        self.exited = 0
        self.mount_id: str | None = None
        self.exit_event = asyncio.Event()
        self.discarded = 0
        selected_permissions = permissions
        if selected_permissions is None:
            selected_permissions = frozenset({EnvironmentAction.FILE_STAT}) if "files" in families else frozenset()
        self.bound = _BoundProvider(
            provider_key="test_provider",
            environment_id=f"environment:{name}",
            descriptor=EnvironmentDescriptor(
                generation=f"generation-{name}",
                working_directory="/",
                operation_families=families,
                permissions=EnvironmentPermissionSet(operations=selected_permissions),
                limits={"nested": {"items": [1, 2]}},
            ),
            operations=self._operations,
            availability=EnvironmentAvailability(status="available", ready_families=families),
        )

    @property
    def provider_key(self) -> str:
        return self.provider_type

    @property
    def descriptor(self):
        return self.bound.descriptor

    @property
    def state(self):
        return self.bound.state

    async def ensure_ready(self):
        return self

    async def open(self):
        scope = self.bind(mount_id=self.bound.execution_id)
        execution = await scope.__aenter__()

        async def close():
            await scope.__aexit__(None, None, None)

        execution.close = close
        return execution

    @property
    def provider_type(self) -> str:
        return "test_provider"

    @property
    def environment_id(self) -> str:
        return f"environment:{self.name}"

    @asynccontextmanager
    async def bind(self, **kwargs: Any) -> AsyncGenerator[Any]:
        self.mount_id = kwargs["mount_id"]
        self.entered += 1
        if self._fail_entry:
            raise RuntimeError("entry failed")
        try:
            yield self.bound
        finally:
            self.exited += 1
            self.exit_event.set()

    async def discard(self) -> None:
        self.discarded += 1
        if self._fail_discard:
            raise RuntimeError("discard failed")


class _RunExtension:
    def __init__(
        self,
        extension_id: str,
        events: list[str],
        *,
        fail_entry: bool = False,
        fail_exit: bool = False,
        provider: _Binding | None = None,
    ) -> None:
        self._extension_id = extension_id
        self._events = events
        self._fail_entry = fail_entry
        self._fail_exit = fail_exit
        self._provider = provider

    @property
    def extension_id(self) -> str:
        return self._extension_id

    @asynccontextmanager
    async def bind(self, *, context: EnvironmentRunExtensionContext) -> AsyncGenerator[None]:
        self._events.append(f"enter:{self.extension_id}")
        if self._fail_entry:
            raise RuntimeError("secret extension entry failure")
        try:
            yield
        finally:
            if self._provider is not None:
                observation = await _stat(context.environment, "/workspace/extension.txt")
                self._events.append(f"open:{observation.path}:{self._provider.exited}")
            self._events.append(f"exit:{self.extension_id}")
            if self._fail_exit:
                raise RuntimeError("secret extension exit failure")


async def _stat(env, path: str, *, alias: str | None = None):
    async with env.open_files(env.select_files(path, alias=alias)) as files:
        return await files.stat(path)


def _instance() -> AgentInstanceContext:
    return AgentInstanceContext(
        identity=AgentIdentityRef(issuer="test", subject="agent"),
        agent_instance_id="agent-1",
    )


def _runtime_mount(
    provider: _Binding,
    *,
    working_directory: str | None = "/",
    permissions: frozenset[EnvironmentAction] = frozenset({EnvironmentAction.FILE_STAT}),
) -> EnvironmentMount:
    return EnvironmentMount(
        source=provider,
        permission_ceiling=EnvironmentPermissionSet(operations=permissions),
        working_directory=working_directory,
    )


def _request(*bindings: _Binding) -> dict[str, EnvironmentMount]:
    return {f"workspace-{index}": _runtime_mount(binding) for index, binding in enumerate(bindings, start=1)}


async def test_noop_uses_complete_aggregate_and_is_single_use() -> None:
    binding = create_empty_environment_runtime()
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        assert isinstance(environment, NoopBoundEnvironment)
        assert environment.snapshot.mounts == ()
        assert environment.dump_states() == {}
        await binding._activate()
        await binding.wait_until_active()
        with pytest.raises(EnvironmentError) as unavailable:
            await _stat(environment, "/workspace/missing")
        assert unavailable.value.code == "environment_selection_invalid"
    with pytest.raises(EnvironmentError) as reused:
        async with binding.bind(thread_id="thread-1", run_id="run-2", instance=_instance(), host_refs={}):
            pass
    assert reused.value.code == "environment_runtime_reused"


async def test_static_aggregate_intersects_permissions_and_scopes_readiness() -> None:
    first = _Binding("first")
    second = _Binding("second")
    binding = create_environment_runtime(
        mounts=_request(first, second),
        default_mount="workspace-1",
    )
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        assert [item.name for item in environment.snapshot.mounts] == ["workspace-1", "workspace-2"]
        await environment.ensure_ready(
            EnvironmentReadinessRequirement(
                operations=frozenset({"files"}),
                mounts=frozenset({"workspace-2"}),
            )
        )
        assert first.bound.ready_calls == []
        assert second.bound.ready_calls == [frozenset({"files"})]
        assert (await environment.describe("workspace-2")).availability.status == "available"
    assert first.exited == 0
    assert second.exited == 1
    assert first.discarded == second.discarded == 0


async def test_environment_run_extensions_follow_aggregate_lifecycle_and_remain_open_on_exit() -> None:
    events: list[str] = []
    provider = _Binding("extensions")
    first = _RunExtension("first", events, provider=provider)
    second = _RunExtension("second", events)
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
        extensions=(first, second),
    )

    added = _Binding("added")
    async with binding.bind(
        thread_id="thread-1", run_id="run-extensions", instance=_instance(), host_refs={}
    ) as environment:
        await binding._activate()
        assert events == ["enter:first", "enter:second"]
        await _stat(environment, "/workspace/prepare.txt")
        change = await binding.mount("added", _runtime_mount(added))
        assert change.kind == "mounted"
        assert [item.name for item in environment.snapshot.mounts] == ["workspace-1", "added"]
        assert events == ["enter:first", "enter:second"]

    assert events == [
        "enter:first",
        "enter:second",
        "exit:second",
        "open:/workspace/extension.txt:0",
        "exit:first",
    ]
    assert provider.exited == 1


async def test_environment_run_callbacks_follow_the_extension_lifecycle() -> None:
    events: list[str] = []
    provider = _Binding("callbacks")

    async def enter_first(context: EnvironmentRunExtensionContext) -> None:
        events.append(f"enter:first:{context.run_id}")

    async def exit_first(context: EnvironmentRunExtensionContext) -> None:
        observation = await _stat(context.environment, "/workspace/callback.txt")
        events.append(f"exit:first:{observation.path}:{provider.exited}")

    async def enter_second(context: EnvironmentRunExtensionContext) -> None:
        events.append(f"enter:second:{context.run_id}")

    async def exit_second(context: EnvironmentRunExtensionContext) -> None:
        events.append(f"exit:second:{context.run_id}")

    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
        extensions=(
            EnvironmentRunCallbacks(
                extension_id="first",
                on_enter=enter_first,
                on_exit=exit_first,
            ),
            EnvironmentRunCallbacks(
                extension_id="second",
                on_enter=enter_second,
                on_exit=exit_second,
            ),
        ),
    )

    async with binding.bind(
        thread_id="thread-1", run_id="run-callbacks", instance=_instance(), host_refs={}
    ) as environment:
        await binding._activate()
        await _stat(environment, "/workspace/prepare.txt")
        assert events == [
            "enter:first:run-callbacks",
            "enter:second:run-callbacks",
        ]

    assert events == [
        "enter:first:run-callbacks",
        "enter:second:run-callbacks",
        "exit:second:run-callbacks",
        "exit:first:/workspace/callback.txt:0",
    ]
    assert provider.exited == 1


async def test_environment_run_callback_entry_failure_only_unwinds_admitted_callbacks() -> None:
    events: list[str] = []

    async def enter_first(context: EnvironmentRunExtensionContext) -> None:
        del context
        events.append("enter:first")

    async def exit_first(context: EnvironmentRunExtensionContext) -> None:
        del context
        events.append("exit:first")

    async def enter_failing(context: EnvironmentRunExtensionContext) -> None:
        del context
        events.append("enter:failing")
        raise RuntimeError("secret callback entry failure")

    async def exit_failing(context: EnvironmentRunExtensionContext) -> None:
        del context
        events.append("exit:failing")

    binding = create_environment_runtime(
        mounts=_request(),
        extensions=(
            EnvironmentRunCallbacks(
                extension_id="first",
                on_enter=enter_first,
                on_exit=exit_first,
            ),
            EnvironmentRunCallbacks(
                extension_id="failing",
                on_enter=enter_failing,
                on_exit=exit_failing,
            ),
        ),
    )

    async with binding.bind(
        thread_id="thread-1", run_id="run-callback-entry-failure", instance=_instance(), host_refs={}
    ):
        with pytest.raises(EnvironmentError) as exc_info:
            await binding._activate()

    assert exc_info.value.code == "environment_extension_bind_failed"
    assert events == ["enter:first", "enter:failing", "exit:first"]


async def test_cleanup_failure_preserves_caller_cancellation() -> None:
    from a13n_harness.environment._cleanup import _await_cleanup_shielded

    entered, finish = asyncio.Event(), asyncio.Event()
    failure = ValueError("cleanup failed")

    async def cleanup() -> None:
        entered.set()
        await finish.wait()
        raise failure

    async with asyncio.timeout(2):
        parent = asyncio.create_task(_await_cleanup_shielded(cleanup()))
        await entered.wait()
        parent.cancel("caller cancelled")
        finish.set()
        with pytest.raises(BaseExceptionGroup, match="Environment cancellation and cleanup failed") as exc_info:
            await parent
    cancellation, error = exc_info.value.exceptions
    assert isinstance(cancellation, asyncio.CancelledError)
    assert str(cancellation) == "caller cancelled"
    assert error is failure


async def test_cleanup_failure_is_raised_when_caller_is_not_cancelled() -> None:
    from a13n_harness.environment._cleanup import _await_cleanup_shielded

    async def cleanup() -> None:
        raise ValueError("cleanup failed")

    with pytest.raises(ValueError, match="cleanup failed"):
        await _await_cleanup_shielded(cleanup())


async def test_environment_run_callback_cleanup_continues_after_failure() -> None:
    events: list[str] = []

    async def exit_first(context: EnvironmentRunExtensionContext) -> None:
        del context
        events.append("exit:first")

    async def exit_failing(context: EnvironmentRunExtensionContext) -> None:
        del context
        events.append("exit:failing")
        raise RuntimeError("secret callback exit failure")

    binding = create_environment_runtime(
        mounts=_request(),
        extensions=(
            EnvironmentRunCallbacks(extension_id="first", on_exit=exit_first),
            EnvironmentRunCallbacks(extension_id="failing", on_exit=exit_failing),
        ),
    )

    with pytest.raises(BaseExceptionGroup) as exc_info:
        async with binding.bind(
            thread_id="thread-1", run_id="run-callback-exit-failure", instance=_instance(), host_refs={}
        ):
            await binding._activate()

    assert "Environment entered-resource cleanup failed" in str(exc_info.value)
    assert events == ["exit:failing", "exit:first"]


def test_environment_run_callbacks_require_at_least_one_callback() -> None:
    with pytest.raises(ValueError, match="requires on_enter or on_exit"):
        EnvironmentRunCallbacks(extension_id="empty")


@pytest.mark.parametrize("fail_cleanup", [False, True])
async def test_environment_run_extension_entry_failure_unwinds_and_keeps_runtime_inactive(fail_cleanup: bool) -> None:
    events: list[str] = []
    provider = _Binding("extension-entry-failure")
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
        extensions=(
            _RunExtension("first", events, fail_exit=fail_cleanup),
            _RunExtension("failing", events, fail_entry=True),
        ),
    )

    async with binding.bind(thread_id="thread-1", run_id="run-extension-failure", instance=_instance(), host_refs={}):
        with pytest.raises(BaseExceptionGroup if fail_cleanup else EnvironmentError) as exc_info:
            await binding._activate()
        error = exc_info.value.exceptions[0] if isinstance(exc_info.value, BaseExceptionGroup) else exc_info.value
        assert isinstance(error, EnvironmentError)
        assert error.code == "environment_extension_bind_failed"
        assert events == ["enter:first", "enter:failing", "exit:first"]
        with pytest.raises(EnvironmentError) as repeated:
            await binding._activate()
        assert repeated.value.code == "environment_extension_bind_failed"
        with pytest.raises(EnvironmentError) as inactive:
            await asyncio.wait_for(binding.wait_until_active(), timeout=1)
        assert inactive.value.code == "environment_activation_failed"

    assert provider.exited == 0


async def test_environment_run_extension_cleanup_continues_after_failure() -> None:
    events: list[str] = []
    provider = _Binding("extension-exit-failure")
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
        extensions=(
            _RunExtension("first", events),
            _RunExtension("failing", events, fail_exit=True),
        ),
    )

    with pytest.raises(BaseExceptionGroup) as exc_info:
        async with binding.bind(
            thread_id="thread-1", run_id="run-extension-cleanup", instance=_instance(), host_refs={}
        ):
            await binding._activate()

    assert "Environment entered-resource cleanup failed" in str(exc_info.value)
    assert events == [
        "enter:first",
        "enter:failing",
        "exit:failing",
        "exit:first",
    ]
    assert provider.exited == 0


def test_environment_run_extension_ids_are_validated_and_unique() -> None:
    for extension_id in ("", " spaced", "x" * 201):
        with pytest.raises(EnvironmentError) as exc_info:
            create_environment_runtime(
                mounts=_request(),
                extensions=(_RunExtension(extension_id, []),),
            )
        assert exc_info.value.code == "environment_extension_id_invalid"

    with pytest.raises(EnvironmentError) as duplicate_exc:
        create_environment_runtime(
            mounts=_request(),
            extensions=(_RunExtension("same", []), _RunExtension("same", [])),
        )
    assert duplicate_exc.value.code == "environment_extension_duplicate"


async def test_readiness_is_reacquired_after_live_availability_regresses() -> None:
    provider = _Binding("readiness-regression")
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    requirement = EnvironmentReadinessRequirement(operations=frozenset({"files"}))
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await environment.ensure_ready(requirement)
        provider.bound.availability = EnvironmentAvailability(status="preparing")
        await environment.ensure_ready(requirement)

    assert provider.bound.ready_calls == [frozenset({"files"}), frozenset({"files"})]


async def test_descriptor_values_are_recursively_detached_and_immutable() -> None:
    source = {"nested": {"items": [1, 2]}}
    descriptor = EnvironmentDescriptor(
        generation="generation-1",
        operation_families=frozenset(),
        permissions=EnvironmentPermissionSet(),
        limits=source,
    )
    source["nested"]["items"].append(3)
    nested = descriptor.limits["nested"]
    assert nested["items"] == (1, 2)
    with pytest.raises(TypeError):
        descriptor.limits["other"] = 1


async def test_descriptor_facet_mismatch_fails_and_all_candidates_are_owned() -> None:
    invalid = _Binding("invalid", operations=EnvironmentProviderOperations())
    invalid.bound.availability = EnvironmentAvailability(status="available", ready_families=frozenset({"files"}))
    never_entered = _Binding("later")
    binding = create_environment_runtime(
        mounts=_request(invalid, never_entered),
        default_mount="workspace-1",
    )
    with pytest.raises(EnvironmentError) as failure:
        async with binding.bind(
            thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}
        ) as environment:
            await _stat(environment, "/workspace/bad.txt")
    assert failure.value.code == "environment_provider_failure"
    assert invalid.entered == invalid.exited == 1
    assert never_entered.entered == 0
    assert never_entered.discarded == 0


async def test_mount_validates_materialized_operations_before_publication() -> None:
    for prepared_facets in ("valid", "missing_facet"):
        operations = (
            EnvironmentProviderOperations(files=_Files())
            if prepared_facets == "valid"
            else EnvironmentProviderOperations()
        )
        provider = _Binding("ready", operations=operations)
        runtime = create_environment_runtime(mounts=_request(provider), default_mount="workspace-1")
        if prepared_facets == "valid":
            async with runtime.bind(
                thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}
            ) as environment:
                assert (await _stat(environment, "note.txt")).kind == "file"
        else:
            with pytest.raises(EnvironmentError) as failure:
                async with runtime.bind(
                    thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}
                ) as environment:
                    await _stat(environment, "note.txt")
            assert failure.value.code == "environment_provider_failure"
        assert provider.entered == provider.exited == 1


async def test_partial_entry_failure_closes_entered_and_discards_remaining_candidates() -> None:
    entered = _Binding("entered")
    failed = _Binding("failed", fail_entry=True)
    later = _Binding("later")
    binding = create_environment_runtime(
        mounts=_request(entered, failed, later),
        default_mount="workspace-1",
    )
    with pytest.raises(RuntimeError, match="entry failed"):
        async with binding.bind(
            thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}
        ) as environment:
            await _stat(environment, "/workspace/value")
            await _stat(environment, "/value", alias="workspace-2")
    assert entered.exited == 1
    assert failed.discarded == later.discarded == later.entered == 0


async def test_alias_is_the_only_selector_for_relative_and_absolute_paths() -> None:
    first, second = _Binding("first"), _Binding("second")
    runtime = create_environment_runtime(
        mounts={
            "one": _runtime_mount(first, working_directory="/project"),
            "two": _runtime_mount(second, working_directory="/project"),
        },
        default_mount="one",
    )
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as env:
        initial = env.select_files("./nested//x")
        assert initial.alias == "one"
        assert initial.resolved_path.path == "/project/nested/x"
        other = env.select_files("/project/nested/x", alias="two")
        assert initial.resolved_path.mount_id != other.resolved_path.mount_id
        assert other.resolved_path.path == initial.resolved_path.path
        for path in ("/workspace/a", "/environment/two/a", "/mnt/two/a", "/platform-skills/a"):
            assert env.select_files(path).alias == "one"
            assert env.resolve_path(path).path == path
        view = env.select_mounts(frozenset({"two"}), default_mount=None)
        for alias in (None, "one", "unknown", ""):
            with pytest.raises(EnvironmentError) as denied:
                view.select_files("/project/x", alias=alias)
            assert denied.value.code == "environment_selection_invalid"
        assert first.entered == second.entered == 0
        await runtime._activate()
        await runtime.set_default("two")
        async with env.open_files(initial) as files:
            assert (await files.stat("x")).path == "/project/x"
        assert env.select_files("x").alias == "two"
        assert first.entered == 1 and second.entered == 0


async def test_windows_paths_are_normalized_for_the_selected_mount_only() -> None:
    windows, linux = _Binding("windows"), _Binding("linux")
    windows.bound.descriptor = windows.descriptor.model_copy(
        update={"working_directory": "C:/repo", "path_style": "windows"}
    )
    runtime = create_environment_runtime(
        mounts={"win": EnvironmentMount(source=windows), "linux": EnvironmentMount(source=linux)}, default_mount="win"
    )
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as env:
        assert env.resolve_path(r"D:\code\x").path == "D:/code/x"
        assert env.resolve_path(r"dir\file").path == "C:/repo/dir/file"
        assert env.resolve_path(r"\\server\share\f").path == "//server/share/f"
        assert env.resolve_path("/C:/file", alias="linux").path == "/C:/file"
        with pytest.raises(EnvironmentError):
            env.resolve_path(r"dir\..\file")
        assert (await _stat(env, r"C:\repo\x")).path == "C:/repo/x"


async def test_deferred_directory_keeps_path_and_permission_rejection_inert() -> None:
    class Unprepared(_Binding):
        @property
        def descriptor(self) -> EnvironmentDescriptor:
            return self.bound.descriptor.model_copy(update={"working_directory": None})

    provider = Unprepared("lazy")
    provider.bound.descriptor = provider.bound.descriptor.model_copy(update={"working_directory": "/projects/demo"})
    runtime = create_environment_runtime(
        mounts={"workspace": EnvironmentMount(source=provider)}, default_mount="workspace"
    )
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        selected = environment.select_files("marker.txt")
        assert selected.resolved_path.path is None
        assert environment.snapshot.mounts[0].default_working_directory is None
        with pytest.raises(EnvironmentError) as invalid:
            await _stat(environment, "/workspace/../marker.txt")
        assert invalid.value.code == "environment_request_invalid"
        with pytest.raises(EnvironmentError) as denied:
            async with environment.open_files(selected) as files:
                await files.read_text("marker.txt")
        assert denied.value.code == "environment_denied"
        assert provider.entered == 0
        assert (await _stat(environment, "marker.txt")).path == "/projects/demo/marker.txt"
        assert environment.resolve_path("marker.txt").path == "/projects/demo/marker.txt"


async def test_live_execution_must_report_its_working_directory() -> None:
    provider = _Binding("missing-cwd")
    provider.bound.descriptor = provider.bound.descriptor.model_copy(update={"working_directory": None})
    runtime = create_environment_runtime(mounts=_request(provider), default_mount="workspace-1")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        with pytest.raises(EnvironmentError) as error:
            await _stat(environment, "marker.txt")
        assert error.value.code == "environment_provider_failure"
        assert environment.snapshot.mounts[0].descriptor.generation == "unprepared"
        assert provider.entered == provider.exited == 1


async def test_invalid_operation_paths_have_actionable_errors() -> None:
    provider = _Binding("project")
    runtime = create_environment_runtime(mounts={"project": _runtime_mount(provider)}, default_mount="project")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        for path in ("", "bad\x00path", "../src", "/workspace/src/../other", "/workspace/./../other"):
            with pytest.raises(EnvironmentError) as invalid:
                environment.resolve_path(path)
            assert invalid.value.code == "environment_request_invalid"
            assert invalid.value.retry_hint == "request_change"
            assert invalid.value.details["field"] == "path"
            assert invalid.value.details["reason"] == "invalid_path"
            assert invalid.value.details["hint"]


async def test_closed_environment_rejects_new_provider_work() -> None:
    provider = _Binding("closed")
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await environment.ensure_ready(EnvironmentReadinessRequirement(operations=frozenset({"files"})))
    calls = len(provider.bound.ready_calls)
    with pytest.raises(EnvironmentError) as closed:
        await environment.ensure_ready(EnvironmentReadinessRequirement(operations=frozenset({"files"})))
    assert closed.value.code == "environment_closed"
    assert len(provider.bound.ready_calls) == calls


async def test_readiness_requires_live_ready_observation() -> None:
    provider = _Binding("not-ready")

    async def no_progress(operations: frozenset[str]) -> None:
        provider.bound.ready_calls.append(operations)

    provider.bound.check_ready = no_progress  # type: ignore[method-assign]
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        provider.bound.availability = EnvironmentAvailability(status="unavailable")
        with pytest.raises(EnvironmentError) as unavailable:
            await environment.ensure_ready(EnvironmentReadinessRequirement(operations=frozenset({"files"})))
        assert unavailable.value.code == "environment_unavailable"


async def test_unavailable_status_rejects_residual_ready_family() -> None:
    provider = _Binding("unavailable")

    async def become_unavailable(operations: frozenset[str]) -> None:
        provider.bound.ready_calls.append(operations)
        provider.bound.availability = EnvironmentAvailability(
            status="unavailable",
            ready_families=operations,
            reason_code="gone",
        )

    provider.bound.check_ready = become_unavailable  # type: ignore[method-assign]
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        with pytest.raises(EnvironmentError) as unavailable:
            await _stat(environment, "/workspace/value")
        assert unavailable.value.code == "environment_unavailable"


async def test_accepted_operation_is_cancelled_before_provider_exit() -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    class BlockingFiles:
        async def stat(self, path: str) -> dict[str, str]:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
            return {"path": path}

    provider = _Binding("leased", operations=EnvironmentProviderOperations(files=BlockingFiles()))
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    task: asyncio.Task[Any]
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        task = asyncio.create_task(_stat(environment, "/workspace/value"))
        await started.wait()
    assert cancelled.is_set()
    assert task.cancelled()
    assert provider.exited == 1


async def test_completed_file_operation_timer_does_not_retain_run_context() -> None:
    class Marker:
        pass

    current = ContextVar("current-run-context")

    class Files(_Files):
        async def stat(self, path: str) -> FileMetadata:
            if path == "/workspace/value":
                assert isinstance(current.get(), Marker)
            return await super().stat(path)

    provider = _Binding("files", operations=EnvironmentProviderOperations(files=Files()))
    runtime = create_environment_runtime(mounts=_request(provider), default_mount="workspace-1")
    # Keep the cancelled 600s handle behind a live timer in the heap.
    earlier = asyncio.get_running_loop().call_later(60, lambda: None)
    try:
        async with runtime.bind(
            thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}
        ) as environment:
            await runtime._activate()
            await _stat(environment, "/workspace/prime")
            marker = Marker()
            marker_ref = ref(marker)
            token = current.set(marker)
            try:
                assert (await _stat(environment, "/workspace/value")).path == "/workspace/value"
            finally:
                current.reset(token)
            del marker, token
        gc.collect()
        assert marker_ref() is None
    finally:
        earlier.cancel()


@pytest.mark.parametrize("delay", [0, -1])
async def test_context_free_timeout_converts_only_its_own_cancellation(delay: float) -> None:
    task = asyncio.current_task()
    assert task is not None
    before = task.cancelling()
    with pytest.raises(TimeoutError):
        async with context_free_timeout(delay):
            await asyncio.Future()
    assert task.cancelling() == before

    async def also_cancelled_externally() -> None:
        child = asyncio.current_task()
        assert child is not None
        async with context_free_timeout(delay):
            asyncio.get_running_loop().call_soon(child.cancel, "external")
            await asyncio.Future()

    child = asyncio.create_task(also_cancelled_externally())
    with pytest.raises(asyncio.CancelledError):
        await child
    assert child.cancelling() == 1


async def test_file_operation_fallback_covers_readiness_and_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(environment_coordinator, "DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS", 0.01)

    class BlockingFiles:
        async def stat(self, path: str) -> dict[str, str]:
            del path
            await asyncio.Event().wait()
            return {}

    provider = _Binding("timeout", operations=EnvironmentProviderOperations(files=BlockingFiles()))
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        with pytest.raises(EnvironmentError) as timed_out:
            await _stat(environment, "/workspace/value")
        assert timed_out.value.code == "environment_timeout"


async def test_each_provider_exit_has_an_independent_cleanup_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(environment_coordinator, "DEFAULT_ENVIRONMENT_CLEANUP_TIMEOUT_SECONDS", 0.01)
    reached: list[str] = []

    class HangingBinding(_Binding):
        @asynccontextmanager
        async def bind(self, **kwargs: Any) -> AsyncGenerator[Any]:
            del kwargs
            self.entered += 1
            try:
                yield self.bound
            finally:
                reached.append(self.name)
                await asyncio.Event().wait()

    first = HangingBinding("first-exit")
    second = HangingBinding("second-exit")
    binding = create_environment_runtime(
        mounts=_request(first, second),
        default_mount="workspace-1",
    )
    with pytest.raises(BaseExceptionGroup):
        async with binding.bind(
            thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}
        ) as environment:
            await _stat(environment, "/workspace/value")
            await _stat(environment, "/value", alias="workspace-2")
    assert reached == ["second-exit", "first-exit"]


async def test_invalid_identity_does_not_transfer_or_consume_binding() -> None:
    provider = _Binding("identity")
    binding = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    with pytest.raises(EnvironmentError):
        async with binding.bind(thread_id="thread-1", run_id="", instance=_instance(), host_refs={}):
            pass
    assert provider.entered == provider.discarded == 0
    async with binding.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await _stat(environment, "/workspace/value")
    assert provider.entered == 1


async def test_dump_states_returns_provider_cached_state_by_mount_name() -> None:
    provider = _Binding("stateful")
    state = EnvironmentState(
        provider_key="test_provider",
        state_version="state-1",
        state={"target": "environment:stateful"},
    )
    provider.bound.cached_state = state
    runtime = create_environment_runtime(
        mounts={"workspace": _runtime_mount(provider)},
        default_mount="workspace",
    )

    async with runtime.bind(
        thread_id="thread-1",
        run_id="run-1",
        instance=_instance(),
        host_refs={},
    ) as environment:
        assert environment.dump_states() == {"workspace": state}


async def test_dump_states_rejects_incompatible_provider_state() -> None:
    provider = _Binding("incompatible-state")
    provider.bound.cached_state = EnvironmentState(
        provider_key="other_provider",
        state_version="state-1",
        state={},
    )
    runtime = create_environment_runtime(
        mounts={"workspace": _runtime_mount(provider)},
        default_mount="workspace",
    )

    async with runtime.bind(
        thread_id="thread-1",
        run_id="run-1",
        instance=_instance(),
        host_refs={},
    ) as environment:
        with pytest.raises(EnvironmentError) as invalid:
            environment.dump_states()

    assert invalid.value.code == "state_invalid"


async def test_mount_and_default_change_are_atomic_and_sequenced() -> None:
    aggregate = create_empty_environment_runtime()
    provider = _Binding("dynamic")
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        waiter = asyncio.create_task(environment._read_changes(after_sequence=0, wait=True))

        change = await aggregate.mount(
            "dynamic",
            _runtime_mount(provider),
            make_default=True,
        )

        assert change.sequence == 1
        assert change.kind == "mounted"
        assert change.name == "dynamic"
        assert change.previous_default is None
        assert change.current_default == "dynamic"
        assert environment.snapshot.default_mount == "dynamic"
        assert [item.name for item in environment.snapshot.mounts] == ["dynamic"]
        assert await waiter == (change,)

        cleared = await aggregate.set_default(None)
        assert cleared.sequence == 2
        assert cleared.kind == "default_changed"
        assert cleared.previous_default == "dynamic"
        assert cleared.current_default is None
        assert environment.snapshot.default_mount is None


async def test_replace_preserves_default_and_changes_mount_incarnation() -> None:
    initial = _Binding("initial")
    aggregate = create_environment_runtime(
        mounts={"workspace": _runtime_mount(initial)},
        default_mount="workspace",
    )
    replacement = _Binding("replacement")
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        before = environment.resolve_path("/workspace/value")

        change = await aggregate.replace("workspace", _runtime_mount(replacement))
        after = environment.resolve_path("/workspace/value")

        assert change.sequence == 1
        assert change.kind == "replaced"
        assert change.previous_default == change.current_default == "workspace"
        assert environment.snapshot.default_mount == "workspace"
        assert before.mount_id != after.mount_id
        assert environment.snapshot.mounts[0].descriptor.generation == "unprepared"
        assert initial.entered == replacement.entered == 0
        await _stat(environment, "/workspace/value")
        (refresh,) = await environment._read_changes(after_sequence=change.sequence, wait=False)
        assert refresh.kind == "refreshed" and refresh.name == "workspace"
        assert environment.snapshot.mounts[0].descriptor.generation == "generation-replacement"


async def test_unmounting_the_default_clears_it_atomically() -> None:
    first = _Binding("first")
    second = _Binding("second")
    aggregate = create_environment_runtime(
        mounts={
            "first": _runtime_mount(first),
            "second": _runtime_mount(second),
        },
        default_mount="first",
    )
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()

        change = await aggregate.unmount("first")

        assert change.sequence == 1
        assert change.kind == "unmounted"
        assert change.name == "first"
        assert change.previous_default == "first"
        assert change.current_default is None
        assert environment.snapshot.default_mount is None
        assert [item.name for item in environment.snapshot.mounts] == ["second"]
        assert first.entered == first.exited == 0


async def test_dynamic_activation_failure_closes_execution_and_keeps_other_mounts_usable() -> None:
    initial = _Binding("initial")
    aggregate = create_environment_runtime(mounts={"initial": _runtime_mount(initial)}, default_mount="initial")
    invalid = _Binding("invalid", operations=EnvironmentProviderOperations())
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        await aggregate.mount("invalid", _runtime_mount(invalid))
        assert invalid.entered == 0
        with pytest.raises(EnvironmentError) as failed:
            await _stat(environment, "/value", alias="invalid")
        assert failed.value.code == "environment_provider_failure"
        assert invalid.entered == invalid.exited == 1
        assert (await _stat(environment, "/workspace/value")).kind == "file"


async def test_unmounted_scope_retires_after_accepted_operation_drains() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingFiles:
        async def stat(self, path: str) -> FileMetadata:
            started.set()
            await release.wait()
            return FileMetadata(path=path, kind="file", size=1, writable=True)

    provider = _Binding("retire", operations=EnvironmentProviderOperations(files=BlockingFiles()))
    aggregate = create_environment_runtime(
        mounts={"retire": _runtime_mount(provider)},
        default_mount="retire",
    )
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        operation_done = asyncio.Event()
        finish_caller = asyncio.Event()

        async def operation_caller() -> FileMetadata:
            result = await _stat(environment, "/workspace/value")
            operation_done.set()
            await finish_caller.wait()
            return result

        operation = asyncio.create_task(operation_caller())
        await started.wait()
        change = await aggregate.unmount("retire")
        assert change.kind == "unmounted"
        assert provider.exited == 0

        release.set()
        await operation_done.wait()
        await asyncio.wait_for(provider.exit_event.wait(), timeout=0.5)
        assert not operation.done()
        finish_caller.set()
        assert (await operation).path == "/workspace/value"


async def test_dynamic_mount_registration_does_not_wait_for_another_mount_activation() -> None:
    started, release = asyncio.Event(), asyncio.Event()

    class SlowSource(_Binding):
        async def ensure_ready(self):
            started.set()
            await release.wait()
            return self

    runtime = create_empty_environment_runtime()
    slow, other = SlowSource("slow"), _Binding("other")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await runtime._activate()
        await runtime.mount("slow", _runtime_mount(slow))
        operation = asyncio.create_task(_stat(environment, "/value", alias="slow"))
        await started.wait()
        await asyncio.wait_for(runtime.mount("other", _runtime_mount(other)), timeout=1)
        assert other.entered == 0
        release.set()
        await operation


async def test_terminal_fence_rejects_new_activation() -> None:
    runtime = create_empty_environment_runtime()
    source = _Binding("terminal")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await runtime._activate()
        await runtime.mount("terminal", _runtime_mount(source), make_default=True)
        runtime._begin_close()
        with pytest.raises(EnvironmentError) as closed:
            await _stat(environment, "/workspace/value")
        assert closed.value.code == "environment_closed"
        assert source.entered == source.exited == 0


async def test_cleanup_timeout_supervises_provider_exit_after_operation_drains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(environment_coordinator, "DEFAULT_ENVIRONMENT_CLEANUP_TIMEOUT_SECONDS", 0.01)
    started = asyncio.Event()
    release = asyncio.Event()

    class StubbornFiles:
        async def stat(self, path: str) -> FileMetadata:
            started.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    continue
            return FileMetadata(path=path, kind="file", size=1, writable=True)

    provider = _Binding("stubborn", operations=EnvironmentProviderOperations(files=StubbornFiles()))
    aggregate = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    scope = aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={})
    environment = await scope.__aenter__()
    await aggregate._activate()
    operation = asyncio.create_task(_stat(environment, "/workspace/value"))
    await started.wait()

    with pytest.raises(BaseExceptionGroup):
        await asyncio.wait_for(scope.__aexit__(None, None, None), timeout=0.2)
    assert provider.exited == 0

    release.set()
    assert (await operation).path == "/workspace/value"
    await asyncio.wait_for(provider.exit_event.wait(), timeout=0.2)
    assert provider.exited == 1


async def test_readiness_timeout_cancels_an_unowned_worker_and_releases_its_mount() -> None:
    readiness_started = asyncio.Event()
    readiness_cancelled = asyncio.Event()

    async def ensure_ready(operations: frozenset[str]) -> None:
        del operations
        readiness_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            readiness_cancelled.set()
            raise

    provider = _Binding("readiness-timeout")
    provider.bound.check_ready = ensure_ready  # type: ignore[method-assign]
    aggregate = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        operation = asyncio.create_task(
            environment.ensure_ready(
                EnvironmentReadinessRequirement(
                    operations=frozenset({"files"}),
                    timeout_seconds=0.05,
                )
            )
        )
        await readiness_started.wait()
        await aggregate.unmount("workspace-1")

        with pytest.raises(EnvironmentError) as timed_out:
            await operation
        assert timed_out.value.code == "environment_timeout"
        await asyncio.wait_for(readiness_cancelled.wait(), timeout=0.5)
        await asyncio.wait_for(provider.exit_event.wait(), timeout=0.5)
        assert provider.exited == 1


async def test_readiness_timeout_preserves_a_worker_owned_by_another_waiter() -> None:
    readiness_started = asyncio.Event()
    release_readiness = asyncio.Event()

    provider = _Binding("shared-readiness")

    async def ensure_ready(operations: frozenset[str]) -> None:
        readiness_started.set()
        await release_readiness.wait()
        provider.bound.availability = EnvironmentAvailability(
            status="available",
            ready_families=operations,
        )

    provider.bound.check_ready = ensure_ready  # type: ignore[method-assign]
    aggregate = create_environment_runtime(
        mounts=_request(provider),
        default_mount="workspace-1",
    )
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        short_waiter = asyncio.create_task(
            environment.ensure_ready(
                EnvironmentReadinessRequirement(
                    operations=frozenset({"files"}),
                    timeout_seconds=0.1,
                )
            )
        )
        await readiness_started.wait()
        long_waiter = asyncio.create_task(
            environment.ensure_ready(
                EnvironmentReadinessRequirement(
                    operations=frozenset({"files"}),
                    timeout_seconds=1,
                )
            )
        )
        for _ in range(20):
            if sum(environment._readiness_waiters.values()) == 2:
                break
            await asyncio.sleep(0)
        assert sum(environment._readiness_waiters.values()) == 2

        await aggregate.unmount("workspace-1")
        with pytest.raises(EnvironmentError) as timed_out:
            await short_waiter
        assert timed_out.value.code == "environment_timeout"
        assert not long_waiter.done()
        assert provider.exited == 0

        release_readiness.set()
        await long_waiter
        await asyncio.wait_for(provider.exit_event.wait(), timeout=0.5)
        assert provider.exited == 1


async def test_provider_bound_artifacts_must_match_selected_mount() -> None:
    class WrongReceiptFiles:
        async def write_text(self, path: str, text: str, **kwargs: Any) -> FileWriteResult:
            del text, kwargs
            return FileWriteResult(
                path=path,
                bytes_written=1,
                receipt=EnvironmentOperationReceipt(
                    execution_id="another-execution",
                    observed_generation="another-generation",
                    operation_id="operation-1",
                    stage="completed",
                    outcome="succeeded",
                ),
            )

    provider = _Binding(
        "wrong-artifact",
        operations=EnvironmentProviderOperations(files=WrongReceiptFiles()),
        permissions=frozenset({EnvironmentAction.FILE_WRITE_TEXT}),
    )
    aggregate = create_environment_runtime(
        mounts={
            "workspace": _runtime_mount(
                provider,
                permissions=frozenset({EnvironmentAction.FILE_WRITE_TEXT}),
            )
        },
        default_mount="workspace",
    )
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        with pytest.raises(EnvironmentError) as invalid:
            async with environment.open_files(environment.select_files("value")) as files:
                await files.write_text("value", "x", mode="upsert")
        assert invalid.value.code == "environment_provider_failure"


async def test_dynamic_validation_and_scope_cleanup_errors_are_both_preserved() -> None:
    class CleanupFailureBinding(_Binding):
        @asynccontextmanager
        async def bind(self, **kwargs: Any) -> AsyncGenerator[Any]:
            del kwargs
            self.entered += 1
            try:
                yield self.bound
            finally:
                self.exited += 1
                self.exit_event.set()
                raise RuntimeError("scope cleanup failed")

    candidate = CleanupFailureBinding("invalid", operations=EnvironmentProviderOperations())
    candidate.bound.availability = EnvironmentAvailability(status="available", ready_families=frozenset({"files"}))
    aggregate = create_empty_environment_runtime()
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        await aggregate.mount("invalid", _runtime_mount(candidate))
        with pytest.raises(BaseExceptionGroup) as raised:
            await _stat(environment, "/value", alias="invalid")

    def flatten(error: BaseException) -> list[BaseException]:
        if isinstance(error, BaseExceptionGroup):
            return [nested for child in error.exceptions for nested in flatten(child)]
        return [error]

    failures = flatten(raised.value)
    assert any(isinstance(error, EnvironmentError) for error in failures)
    assert any(isinstance(error, RuntimeError) and str(error) == "scope cleanup failed" for error in failures)


class _IdempotentProcessOperations:
    def __init__(self) -> None:
        self._handles: tuple[BoundProcessHandle, ...] = ()
        self._next = 0
        self.inspect_result: BoundProcessHandle | None = None
        self.inspect_error: str | None = None
        self._execution_id: str | None = None

    @property
    def handles(self) -> tuple[BoundProcessHandle, ...]:
        return self._handles

    def configure_execution(self, execution_id: str) -> None:
        self._execution_id = execution_id
        self._handles = tuple(
            BoundProcessHandle(
                execution_id=execution_id,
                identity=ProcessIdentity(
                    provider_type="test_provider",
                    environment_id="environment:processes",
                    generation="generation-processes",
                    process_id=f"provider-process-{index}",
                ),
                observed_generation="generation-processes",
                handle=OpaqueProcessHandle._from_payload(f"process-{index}"),
            )
            for index in (1, 2)
        )
        self.inspect_result = self._handles[0]

    def _receipt(self) -> EnvironmentOperationReceipt:
        assert self._execution_id is not None
        return EnvironmentOperationReceipt(
            execution_id=self._execution_id,
            observed_generation="generation-processes",
            operation_id="operation-1",
            stage="completed",
            outcome="succeeded",
        )

    @staticmethod
    def _info(handle: BoundProcessHandle) -> ProcessInfo:
        empty = EnvironmentOutputCapture(
            kind="empty",
            producer_complete=True,
            content_complete=True,
            produced_bytes=0,
            captured_bytes=0,
            dropped_bytes=0,
        )
        return ProcessInfo(
            handle=handle,
            status=ProcessStatus(phase="running"),
            stdin_open=False,
            output=ProcessOutputSnapshot(stdout=empty, stderr=empty),
        )

    async def start(self, request: CommandRequest) -> ProcessStartResult:
        del request
        handle = self._handles[self._next]
        self._next += 1
        return ProcessStartResult(process=self._info(handle), receipt=self._receipt())

    async def inspect(self, handle: BoundProcessHandle) -> ProcessInfo:
        del handle
        if self.inspect_error is not None:
            raise EnvironmentError("process is unavailable", code=self.inspect_error)
        assert self.inspect_result is not None
        return self._info(self.inspect_result)

    async def release(self, handle: BoundProcessHandle) -> EnvironmentOperationReceipt:
        del handle
        return self._receipt()


def _process_permissions() -> frozenset[EnvironmentAction]:
    return frozenset(
        {
            EnvironmentAction.PROCESS_START,
            EnvironmentAction.PROCESS_INSPECT,
            EnvironmentAction.PROCESS_RELEASE,
        }
    )


def _process_test_binding() -> tuple[Any, _IdempotentProcessOperations]:
    operations = _IdempotentProcessOperations()
    provider = _Binding(
        "processes",
        families=frozenset({"processes"}),
        operations=EnvironmentProviderOperations(processes=operations),
        permissions=_process_permissions(),
    )
    aggregate = create_environment_runtime(
        mounts={
            "processes": _runtime_mount(
                provider,
                permissions=_process_permissions(),
            )
        },
        default_mount="processes",
    )
    operations.configure_execution(provider.bound.execution_id)
    return aggregate, operations


def _process_request() -> CommandRequest:
    return CommandRequest(
        command=ArgvCommand(executable="fake-process"),
        output_policy=EnvironmentOutputPolicy(
            max_inline_bytes=64,
            max_output_bytes=64,
            overflow="truncate",
        ),
    )


async def test_process_rebind_selects_environment_instance_identity_instead_of_default_mount() -> None:
    identity = ProcessIdentity(
        provider_type="test_provider",
        environment_id="environment:a",
        generation="generation-a",
        process_id="provider-process-a",
    )

    class RebindOperations:
        def __init__(self) -> None:
            self.result_handle: BoundProcessHandle | None = None
            self.identities: list[ProcessIdentity] = []

        async def rebind(
            self,
            selected: ProcessIdentity,
            *,
            output_policy: EnvironmentOutputPolicy,
        ) -> ProcessInfo:
            del output_policy
            self.identities.append(selected)
            assert self.result_handle is not None
            return _IdempotentProcessOperations._info(self.result_handle)

        async def inspect(self, selected: BoundProcessHandle) -> ProcessInfo:
            del selected
            assert self.result_handle is not None
            return _IdempotentProcessOperations._info(self.result_handle)

    selected_operations = RebindOperations()
    retarget_operations = RebindOperations()
    permissions = frozenset({EnvironmentAction.PROCESS_INSPECT})
    provider_a = _Binding(
        "a",
        families=frozenset({"processes"}),
        operations=EnvironmentProviderOperations(processes=selected_operations),
        permissions=permissions,
    )
    provider_b = _Binding(
        "b",
        families=frozenset({"processes"}),
        operations=EnvironmentProviderOperations(processes=retarget_operations),
        permissions=permissions,
    )
    aggregate = create_environment_runtime(
        mounts={
            "original": _runtime_mount(provider_a, permissions=permissions),
            "target": _runtime_mount(provider_b, permissions=permissions),
        },
        default_mount="target",
    )

    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        assert provider_a.entered == provider_b.entered == 0
        selected_operations.result_handle = BoundProcessHandle(
            execution_id=provider_a.bound.execution_id,
            identity=identity,
            observed_generation="generation-a",
            handle=OpaqueProcessHandle._from_payload("bound-process-a"),
        )
        retarget_operations.result_handle = BoundProcessHandle(
            execution_id=provider_b.bound.execution_id,
            identity=ProcessIdentity(
                provider_type="test_provider",
                environment_id="environment:b",
                generation="generation-b",
                process_id="provider-process-b",
            ),
            observed_generation="generation-b",
            handle=OpaqueProcessHandle._from_payload("bound-process-b"),
        )
        await aggregate._activate()
        rebound = await environment.processes.rebind(
            identity,
            output_policy=EnvironmentOutputPolicy(
                max_inline_bytes=64,
                max_output_bytes=64,
                overflow="retain",
            ),
        )

    assert rebound.handle.identity == identity
    assert selected_operations.identities == [identity]
    assert retarget_operations.identities == []


async def test_process_rebind_keeps_unattached_and_changed_generation_failures_distinct() -> None:
    class ProcessOperations:
        async def inspect(self, handle: BoundProcessHandle) -> ProcessInfo:
            del handle
            raise AssertionError("identity validation must happen before provider dispatch")

    permissions = frozenset({EnvironmentAction.PROCESS_INSPECT})
    provider = _Binding(
        "current",
        families=frozenset({"processes"}),
        operations=EnvironmentProviderOperations(processes=ProcessOperations()),
        permissions=permissions,
    )
    aggregate = create_environment_runtime(
        mounts={"current": _runtime_mount(provider, permissions=permissions)},
        default_mount="current",
    )
    policy = EnvironmentOutputPolicy(max_inline_bytes=64, max_output_bytes=64, overflow="retain")

    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        with pytest.raises(EnvironmentError) as unattached:
            await environment.processes.rebind(
                ProcessIdentity(
                    provider_type="test_provider",
                    environment_id="environment:missing",
                    generation="generation-missing",
                    process_id="provider-process",
                ),
                output_policy=policy,
            )
        with pytest.raises(EnvironmentError) as changed_generation:
            await environment.processes.rebind(
                ProcessIdentity(
                    provider_type="test_provider",
                    environment_id="environment:current",
                    generation="generation-old",
                    process_id="provider-process",
                ),
                output_policy=policy,
            )

    assert unattached.value.code == "environment_selection_invalid"
    assert changed_generation.value.code == "environment_process_generation_mismatch"


async def test_resolved_file_routes_cannot_acquire_a_new_lease_after_unmount() -> None:
    provider = _Binding("stale-route")
    runtime = create_environment_runtime(
        mounts={"workspace": _runtime_mount(provider)},
        default_mount="workspace",
    )

    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await runtime._activate()
        selected = environment.select_files("/workspace/file.txt")
        scoped = environment.select_files("/workspace")
        assert (await runtime.unmount("workspace")).kind == "unmounted"

        with pytest.raises(EnvironmentError) as stale_route:
            async with environment.open_files(selected):
                pass
        with pytest.raises(EnvironmentError) as stale_scope:
            async with environment.open_files(scoped):
                pass

    assert stale_route.value.code == "environment_stale_mount"
    assert stale_scope.value.code == "environment_stale_mount"
    assert provider.bound.ready_calls == []


async def test_file_list_keeps_captured_scope_during_unmount() -> None:
    class BlockingFiles:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def list(self, path: str, **kwargs: Any) -> FileEntriesResult:
            del kwargs
            self.started.set()
            await self.release.wait()
            return FileEntriesResult(
                entries=(FileMetadata(path=f"{path.rstrip('/')}/child.txt", kind="file", size=1, writable=True),),
                offset=0,
                has_more=False,
            )

    files = BlockingFiles()
    permissions = frozenset({EnvironmentAction.FILE_LIST})
    provider = _Binding(
        "blocking-list",
        operations=EnvironmentProviderOperations(files=files),
        permissions=permissions,
    )
    runtime = create_environment_runtime(
        mounts={"workspace": _runtime_mount(provider, permissions=permissions)},
        default_mount="workspace",
    )

    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await runtime._activate()

        async def list_files():
            async with environment.open_files(environment.select_files("/workspace")) as scoped:
                return await scoped.list("/workspace")

        listing = asyncio.create_task(list_files())
        await files.started.wait()
        assert (await runtime.unmount("workspace")).kind == "unmounted"
        assert provider.exited == 0
        files.release.set()
        result = await listing
        assert result.entries[0].path == "/workspace/child.txt"
        await provider.exit_event.wait()


async def test_process_handle_from_another_runtime_is_stale() -> None:
    aggregate, _operations = _process_test_binding()
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        started = await environment.processes.start(_process_request())
        stale_handle = started.process.handle.model_copy(update={"execution_id": "exec-stale"})

        with pytest.raises(EnvironmentError) as stale:
            await environment.processes.inspect(stale_handle)

    assert stale.value.code == "environment_stale_mount"


async def test_authoritative_process_loss_releases_the_mount_handle_fence() -> None:
    aggregate, operations = _process_test_binding()
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        started = await environment.processes.start(_process_request())
        operations.inspect_error = "environment_not_found"

        with pytest.raises(EnvironmentError) as missing:
            await environment.processes.inspect(started.process.handle)
        assert missing.value.code == "environment_not_found"
        assert (await aggregate.unmount("processes")).kind == "unmounted"


async def test_unmount_retires_mount_after_active_process_handles_are_released() -> None:
    aggregate, operations = _process_test_binding()
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        first = await environment.processes.start(_process_request())
        second = await environment.processes.start(_process_request())
        await environment.processes.release(first.process.handle)
        await environment.processes.release(first.process.handle)

        assert (await aggregate.unmount("processes")).kind == "unmounted"
        assert environment.snapshot.mounts == ()
        operations.inspect_result = second.process.handle
        assert (await environment.processes.inspect(second.process.handle)).handle == second.process.handle
        await environment.processes.release(second.process.handle)


async def test_replace_retires_old_mount_after_active_process_handles_are_released() -> None:
    aggregate, _operations = _process_test_binding()
    replacement_operations = _IdempotentProcessOperations()
    replacement = _Binding(
        "replacement-processes",
        families=frozenset({"processes"}),
        operations=EnvironmentProviderOperations(processes=replacement_operations),
        permissions=_process_permissions(),
    )
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        started = await environment.processes.start(_process_request())

        assert (
            await aggregate.replace(
                "processes",
                _runtime_mount(replacement, permissions=_process_permissions()),
            )
        ).kind == "replaced"
        assert replacement.entered == 0
        assert replacement.exited == 0
        assert environment.snapshot.mounts[0].descriptor.generation == "unprepared"
        assert (await environment.processes.inspect(started.process.handle)).handle == started.process.handle

        await environment.processes.release(started.process.handle)


async def test_process_result_cannot_substitute_another_same_mount_handle() -> None:
    aggregate, operations = _process_test_binding()
    async with aggregate.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        await aggregate._activate()
        first = await environment.processes.start(_process_request())
        await environment.processes.start(_process_request())
        operations.inspect_result = operations.handles[1]

        with pytest.raises(EnvironmentError) as retargeted:
            await environment.processes.inspect(first.process.handle)
        assert retargeted.value.code == "environment_provider_failure"


async def test_readiness_publishes_permissions_before_operation_dispatch() -> None:
    binding = _Binding("narrow")

    async def ready(operations):
        binding.bound.descriptor = binding.bound.descriptor.model_copy(
            update={"permissions": EnvironmentPermissionSet()}
        )
        binding.bound.availability = EnvironmentAvailability(status="available", ready_families=frozenset({"files"}))

    binding.bound.check_ready = ready
    runtime = create_environment_runtime(mounts=_request(binding), default_mount="workspace-1")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        before = environment.snapshot
        with pytest.raises(EnvironmentError, match="denied"):
            await _stat(environment, "/workspace/file")
        assert not environment.snapshot.mounts[0].permission_ceiling.operations
        assert before.mounts[0].permission_ceiling.operations


@pytest.mark.parametrize("update", [{"generation": "generation-new"}, {"working_directory": "/other"}])
async def test_readiness_rejects_target_replacement_without_publishing_it(update) -> None:
    binding = _Binding("rebuild")

    async def ready(operations):
        binding.bound.descriptor = binding.bound.descriptor.model_copy(update=update)
        binding.bound.availability = EnvironmentAvailability(status="available", ready_families=frozenset({"files"}))
        raise EnvironmentError("Rebuilt", code="environment_rebuilt")

    runtime = create_environment_runtime(mounts=_request(binding), default_mount="workspace-1")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        selection = environment.select_files("/workspace/file")
        binding.bound.check_ready = ready
        with pytest.raises(EnvironmentError) as caught:
            await _stat(environment, "/workspace/file")
        assert caught.value.code == "environment_stale_mount"
        assert environment.snapshot.mounts[0].descriptor.generation == "generation-rebuild"
        assert (await environment.describe("workspace-1")).mount == environment.snapshot.mounts[0]
        with pytest.raises(EnvironmentError, match="changed within an execution"):
            async with environment.open_files(selection):
                pass


async def test_process_start_rechecks_compound_actions_after_readiness() -> None:
    operations = _IdempotentProcessOperations()
    provider = _Binding(
        "processes",
        families=frozenset({"processes"}),
        operations=EnvironmentProviderOperations(processes=operations),
        permissions=_process_permissions(),
    )

    async def narrow(operations):
        provider.bound.descriptor = provider.bound.descriptor.model_copy(
            update={"permissions": EnvironmentPermissionSet(operations=frozenset({EnvironmentAction.PROCESS_START}))}
        )
        provider.bound.availability = EnvironmentAvailability(status="available", ready_families=operations)

    provider.bound.check_ready = narrow
    runtime = create_environment_runtime(
        mounts={"processes": _runtime_mount(provider, permissions=_process_permissions())},
        default_mount="processes",
    )
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as env:
        assert provider.entered == 0
        operations.configure_execution(provider.bound.execution_id)
        with pytest.raises(EnvironmentError) as error:
            await env.processes.start(_process_request(), required_actions=_process_permissions())
        assert error.value.code == "environment_denied"
        assert operations._next == 0


@pytest.mark.parametrize("captured_entry", [False, True])
@pytest.mark.parametrize("retained", [False, True])
async def test_foreground_entry_points_share_dispatch_and_reject_retained_output(captured_entry, retained):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from a13n_harness.environment.commands import ShellExecResult
    from a13n_harness.environment.retention import BoundOutputReference, OpaqueOutputReference

    async def execute(request):
        assert request.cwd == "/"
        empty = EnvironmentOutputCapture(kind="empty", producer_complete=True, content_complete=True, captured_bytes=0)
        output = EnvironmentOutputCapture(
            kind="retained" if retained else "inline",
            producer_complete=True,
            content_complete=True,
            captured_bytes=4,
            inline=None if retained else b"done",
            reference=BoundOutputReference(
                execution_id=provider.bound.execution_id,
                observed_generation=provider.bound.descriptor.generation,
                reference=OpaqueOutputReference._from_payload("native-output"),
            )
            if retained
            else None,
        )
        return ShellExecResult(
            status=ProcessStatus(phase="exited", exit_code=0, termination_reason="exit", cleanup="complete"),
            output=ProcessOutputSnapshot(stdout=output, stderr=empty),
            receipt=EnvironmentOperationReceipt(
                execution_id=provider.bound.execution_id,
                observed_generation=provider.bound.descriptor.generation,
                operation_id="shell-1",
                stage="completed",
                outcome="succeeded",
            ),
        )

    dispatch = AsyncMock(side_effect=execute)
    provider = _Binding(
        "shell-only",
        families=frozenset({"shell"}),
        operations=EnvironmentProviderOperations(shell=SimpleNamespace(exec=dispatch)),
        permissions=frozenset({EnvironmentAction.SHELL_EXEC}),
    )
    runtime = create_environment_runtime(
        mounts={"workspace": _runtime_mount(provider, permissions=frozenset({EnvironmentAction.SHELL_EXEC}))},
        default_mount="workspace",
    )
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as env:
        with pytest.raises(EnvironmentError) as stale:
            await env.shell.exec_captured(_process_request(), expected_mount_id="stale")
        assert stale.value.code == "environment_stale_mount"
        dispatch.assert_not_awaited()
        operation = (
            env.shell.exec_captured(_process_request(), expected_mount_id=provider.mount_id)
            if captured_entry
            else env.shell.exec(_process_request())
        )
        if retained:
            with pytest.raises(EnvironmentError) as failure:
                await operation
            assert failure.value.code == "environment_provider_failure"
        else:
            result = await operation
            assert result.status.exit_code == 0
            assert result.output.stdout.inline == b"done"
        dispatch.assert_awaited_once()
        assert provider.bound.ready_calls == [frozenset({"shell"})]


class _CopyFiles(_Files):
    async def copy(self, source: str, destination: str, *, replace: bool):
        raise AssertionError("Cross-mount copy must stream")


async def test_cross_mount_copy_closes_source_when_destination_stops_early() -> None:
    reader = MagicMock()
    reader.__aiter__.return_value = [b"payload", b"unread"]
    session = SimpleNamespace(
        descriptor=SimpleNamespace(
            path_style=eip.PathStyle.POSIX, working_directory="/", available_methods=("file.open_reader",)
        ),
        open_reader=lambda path: reader,
    )
    source = EIPFileOperator(session=session, environment_id="env", execution_id="workspace", generation="1")

    class DestinationFiles(_CopyFiles):
        async def write_bytes_stream(self, path: str, stream, *, mode: str) -> FileWriteResult:
            assert await anext(stream) == b"payload"
            raise EnvironmentError("Destination full", code="environment_too_large")

    mounts = {}
    for name, files, action in (
        ("source", source, EnvironmentAction.FILE_COPY_SOURCE),
        ("destination", DestinationFiles(), EnvironmentAction.FILE_COPY_DESTINATION),
    ):
        permissions = frozenset({action})
        binding = _Binding(name, operations=EnvironmentProviderOperations(files=files), permissions=permissions)
        mounts[name] = _runtime_mount(binding, permissions=permissions)
    runtime = create_environment_runtime(mounts=mounts, default_mount="source")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        with pytest.raises(EnvironmentError) as caught:
            await environment.copy_files(
                environment.select_files("/input"), environment.select_files("/output", alias="destination")
            )
        assert caught.value.code == "environment_too_large"
        reader.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("rebuild", [False, True])
async def test_copy_keeps_destination_generation_while_source_prepares(rebuild: bool) -> None:

    source_started = asyncio.Event()
    release_source = asyncio.Event()
    writes: list[bytes] = []

    class SourceFiles(_CopyFiles):
        async def read_bytes_stream(self, path: str):
            yield b"payload"

    class DestinationFiles(_CopyFiles):
        async def write_bytes_stream(self, path: str, stream, *, mode: str) -> FileWriteResult:
            writes.append(b"".join([chunk async for chunk in stream]))
            assert destination.mount_id is not None
            return FileWriteResult(
                path=path,
                bytes_written=len(writes[-1]),
                receipt=EnvironmentOperationReceipt(
                    execution_id=destination.bound.execution_id,
                    observed_generation=destination.bound.descriptor.generation,
                    operation_id="copy-1",
                    stage="completed",
                    outcome="succeeded",
                ),
            )

    source_actions = frozenset({EnvironmentAction.FILE_COPY_SOURCE})
    destination_actions = frozenset({EnvironmentAction.FILE_COPY_DESTINATION})
    source = _Binding(
        "source", operations=EnvironmentProviderOperations(files=SourceFiles()), permissions=source_actions
    )
    destination = _Binding(
        "destination",
        operations=EnvironmentProviderOperations(files=DestinationFiles()),
        permissions=destination_actions,
    )
    source_ready = source.bound.check_ready
    destination_ready = destination.bound.check_ready

    async def prepare_source(operations):
        source_started.set()
        await release_source.wait()
        await source_ready(operations)

    async def prepare_destination(operations):
        if rebuild:
            destination.bound.descriptor = destination.bound.descriptor.model_copy(update={"generation": "replacement"})
        await destination_ready(operations)

    source.bound.check_ready = prepare_source
    destination.bound.check_ready = prepare_destination
    runtime = create_environment_runtime(
        mounts={
            "source": _runtime_mount(source, permissions=source_actions),
            "destination": _runtime_mount(destination, permissions=destination_actions),
        },
        default_mount="source",
    )
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        copying = asyncio.create_task(
            environment.copy_files(
                environment.select_files("/input"), environment.select_files("/output", alias="destination")
            )
        )
        try:
            await asyncio.wait_for(source_started.wait(), timeout=2)
            requirement = EnvironmentReadinessRequirement(mounts=("destination",), operations=frozenset({"files"}))
            if rebuild:
                with pytest.raises(EnvironmentError) as changed:
                    await environment.ensure_ready(requirement)
                assert changed.value.code == "environment_stale_mount"
            else:
                await environment.ensure_ready(requirement)
        finally:
            release_source.set()
        if rebuild:
            with pytest.raises(EnvironmentError) as caught:
                await copying
            assert caught.value.code == "environment_stale_mount"
            assert writes == []
        else:
            assert (await copying).bytes_copied == 7
            assert writes == [b"payload"]


@pytest.mark.anyio
@pytest.mark.parametrize("missing", [None, EnvironmentAction.FILE_MKDIR, EnvironmentAction.FILE_WRITE_BYTES])
async def test_archive_requires_both_file_permissions_without_shell_authority(missing):
    writes = []

    class ArchiveFiles(_Files):
        async def mkdir(self, *args, **kwargs):
            raise AssertionError("Archive dispatch must stay one operation")

        async def write_bytes_stream(self, *args, **kwargs):
            raise AssertionError("Archive dispatch must stay one operation")

        async def write_archive(self, path, archive):
            writes.append((path, archive))
            return FileMutationResult(
                path=path,
                receipt=EnvironmentOperationReceipt(
                    execution_id=provider.bound.execution_id,
                    observed_generation=provider.bound.descriptor.generation,
                    operation_id="archive-1",
                    stage="completed",
                    outcome="succeeded",
                ),
            )

    actions = frozenset({EnvironmentAction.FILE_MKDIR, EnvironmentAction.FILE_WRITE_BYTES} - {missing})
    provider = _Binding("archive", operations=EnvironmentProviderOperations(files=ArchiveFiles()), permissions=actions)
    runtime = create_environment_runtime(
        mounts={"workspace": _runtime_mount(provider, permissions=actions)}, default_mount="workspace"
    )
    archive = FileArchive(b"provider validates ZIP", (("nested/SKILL.md", 1),))
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        async with environment.open_files(environment.select_files("/workspace/candidate")) as files:
            if missing is None:
                result = await files.write_archive("/workspace/candidate", archive)
                assert result.path == "/workspace/candidate"
                assert writes == [("/workspace/candidate", archive)]
            else:
                with pytest.raises(EnvironmentError) as error:
                    await files.write_archive("/workspace/candidate", archive)
                assert error.value.code == "environment_denied"
                assert not writes


async def test_batch_authorizes_every_operation_before_dispatch():
    calls = []

    class BatchFiles(_Files):
        async def batch(self, operations):
            calls.append(operations)
            return ()

    provider = _Binding("parent", operations=EnvironmentProviderOperations(files=BatchFiles()))
    runtime = create_environment_runtime(mounts={"workspace": _runtime_mount(provider)}, default_mount="workspace")
    async with runtime.bind(thread_id="thread-1", run_id="run-1", instance=_instance(), host_refs={}) as environment:
        async with environment.open_files(environment.select_files(".")) as files:
            with pytest.raises(EnvironmentError) as error:
                await files.batch([FileStatOperation(path="/cache"), FileMkdirOperation(path="/new")])
            assert error.value.code == "environment_denied"
            assert calls == []


async def test_command_defaults_follow_each_selected_mount_case_rules() -> None:
    from a13n_harness.environment.commands import CommandEnvironment

    class RecordingProcesses(_IdempotentProcessOperations):
        def __init__(self):
            super().__init__()
            self.requests = []

        async def start(self, request):
            self.requests.append(request)
            return await super().start(request)

    mounts = {}
    recorders = {}
    for alias, sensitive in (("posix", True), ("windows", False)):
        operations = RecordingProcesses()
        provider = _Binding(
            "processes",
            families=frozenset({"processes"}),
            operations=EnvironmentProviderOperations(processes=operations),
            permissions=_process_permissions(),
        )
        provider.bound.descriptor = provider.bound.descriptor.model_copy(
            update={"environment_case_sensitive": sensitive}
        )
        operations.configure_execution(provider.bound.execution_id)
        mounts[alias] = _runtime_mount(provider, permissions=_process_permissions())
        recorders[alias] = operations
    runtime = create_environment_runtime(mounts=mounts, command_environment={"PATH": "run", "REMOVE": "run"})
    original = _process_request().model_copy(
        update={"environment": CommandEnvironment(set={"Path": "command"}, unset=("remove",))}
    )
    async with runtime.bind(thread_id="thread", run_id="run", instance=_instance(), host_refs={}) as environment:
        await runtime._activate()
        for alias in mounts:
            result = await environment.processes.start(original, alias=alias)
            await environment.processes.release(result.process.handle)
    assert dict(recorders["posix"].requests[0].environment.set) == {"PATH": "run", "Path": "command", "REMOVE": "run"}
    assert dict(recorders["windows"].requests[0].environment.set) == {"PATH": "command"}
    assert dict(original.environment.set) == {"Path": "command"}
