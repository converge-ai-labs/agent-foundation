"""Harness owns opened scopes while library identities stay independent of mounts."""

import asyncio
from pathlib import Path

import pytest
from a13n_harness import AgentIdentityRef, AgentInstanceContext
from a13n_harness.environment import EnvironmentError, EnvironmentReadinessRequirement
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.execution import EnvironmentConnector, EnvironmentExecution
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL

from .environment_helpers import Source

pytestmark = pytest.mark.anyio
INSTANCE = AgentInstanceContext(
    identity=AgentIdentityRef(issuer="test", subject="agent"), agent_instance_id="agent-test"
)


class Connector(EnvironmentConnector):
    def __init__(self, root: Path, *, failure: bool = False, reuse: bool = False):
        self.delegate = DIRECT_LOCAL.execution_connector({"root": {"path": str(root)}})
        self.failure = failure
        self.reuse = reuse
        self.opened: list[EnvironmentExecution] = []
        self.closed: list[str] = []

    @property
    def provider_key(self):
        return self.delegate.provider_key

    @property
    def environment_id(self):
        return self.delegate.environment_id

    @property
    def descriptor(self):
        return self.delegate.descriptor

    @property
    def state(self):
        return self.delegate.state

    async def open(self):
        if self.failure:
            raise RuntimeError("opening failed")
        if self.reuse and self.opened:
            return self.opened[0]
        execution = await self.delegate.open()
        self.opened.append(execution)
        original_close = execution.close

        async def close():
            self.closed.append(execution.execution_id)
            await original_close()

        execution.close = close
        return execution


def bind(runtime, run="run-test"):
    return runtime.bind(thread_id="thread-test", run_id=run, instance=INSTANCE, host_refs={})


async def _write(env, path, content, *, alias=None):
    async with env.open_files(env.select_files(path, alias=alias)) as files:
        return await files.write_text(path, content, mode="create")


async def _read(env, path):
    async with env.open_files(env.select_files(path)) as files:
        return await files.read_text(path)


async def _stat(env, path, *, alias=None):
    async with env.open_files(env.select_files(path, alias=alias)) as files:
        return await files.stat(path)


async def test_same_source_opens_only_used_mounts_and_keeps_execution_identity(tmp_path: Path) -> None:
    connector = Connector(tmp_path)
    source = Source(connector)
    runtime = create_environment_runtime(mounts={"first": source, "second": source}, default_mount="first")
    async with bind(runtime) as environment:
        await runtime._activate()
        assert not connector.opened
        assert source.ready_calls == 0
        await _write(environment, "file.txt", "content")
        first = environment.resolve_path("file.txt", alias="first")
        assert len(connector.opened) == source.ready_calls == 1
        await environment.ensure_ready(
            EnvironmentReadinessRequirement(operations=frozenset({"files"}), mounts=frozenset({"second"}))
        )
        second = environment.resolve_path("file.txt", alias="second")
        assert len(connector.opened) == source.ready_calls == 2
        assert first.mount_id != second.mount_id
        assert first.execution_id != second.execution_id
        assert first.execution_id != first.mount_id
        result = await _read(environment, "file.txt")
        assert result.text == "content"
    assert set(connector.closed) == {first.execution_id, second.execution_id}
    assert len(connector.closed) == 2


async def test_failed_open_is_deferred_and_does_not_affect_another_mount(tmp_path: Path) -> None:
    first = Connector(tmp_path)
    second = Connector(tmp_path, failure=True)
    runtime = create_environment_runtime(mounts={"first": Source(first), "second": Source(second)})
    async with bind(runtime) as environment:
        await runtime._activate()
        assert not first.opened and not second.opened
        with pytest.raises(RuntimeError, match="opening failed"):
            await _stat(environment, "file.txt", alias="second")
        await _write(environment, "file.txt", "ok", alias="first")
        assert not first.closed
    assert first.closed == [first.opened[0].execution_id]


async def test_reused_execution_rejection_does_not_close_the_existing_owner(tmp_path: Path) -> None:
    connector = Connector(tmp_path, reuse=True)
    source = Source(connector)
    first = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    second = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    async with bind(first, "run-first") as environment:
        await first._activate()
        await _write(environment, "file.txt", "ok")
        async with bind(second, "run-second") as other:
            await second._activate()
            with pytest.raises(EnvironmentError) as failure:
                await _stat(other, "file.txt")
            assert failure.value.code == "environment_execution_reused"
        assert not connector.closed
        await _write(environment, "still-open.txt", "ok")
    assert connector.closed == [connector.opened[0].execution_id]


async def test_replacement_is_inert_until_used_and_retires_old_scope(tmp_path: Path) -> None:
    connector = Connector(tmp_path)
    source = Source(connector)
    runtime = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    async with bind(runtime) as environment:
        await runtime._activate()
        await _write(environment, "file.txt", "ok")
        before = environment.resolve_path(".")
        await runtime.replace("workspace", source)
        assert len(connector.opened) == 1
        await _stat(environment, "file.txt")
        after = environment.resolve_path(".")
        assert before.mount_id != after.mount_id
        assert before.execution_id != after.execution_id
    assert len(connector.closed) == 2


async def test_unused_source_is_not_activated_by_context_or_state_export(tmp_path: Path) -> None:
    from a13n_harness.model_context import ModelContextProjectionRequest, ModelContextRequestKind

    source = Source(Connector(tmp_path))
    runtime = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    async with bind(runtime) as environment:
        await runtime._activate()
        assert (await environment.describe("workspace")).availability.status == "preparing"
        await environment.project_model_context(ModelContextProjectionRequest(kind=ModelContextRequestKind.INPUT))
        assert environment.dump_states() == {}
        assert source.ready_calls == 0
    assert not source.connector.opened and not source.connector.closed


async def test_concurrent_first_use_shares_activation_and_cancelled_waiter_does_not_interrupt_it(
    tmp_path: Path,
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    class WaitingSource(Source):
        async def ensure_ready(self):
            self.ready_calls += 1
            started.set()
            await release.wait()
            return self.connector

    source = WaitingSource(Connector(tmp_path))
    runtime = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    (tmp_path / "file.txt").write_text("ok")
    async with bind(runtime) as environment:
        await runtime._activate()
        one = asyncio.create_task(_read(environment, "file.txt"))
        await started.wait()
        two = asyncio.create_task(_read(environment, "file.txt"))
        one.cancel()
        with pytest.raises(asyncio.CancelledError):
            await one
        release.set()
        assert (await two).text == "ok"
        assert source.ready_calls == len(source.connector.opened) == 1
    assert len(source.connector.closed) == 1


async def test_source_failure_is_cached_until_replacement(tmp_path: Path) -> None:
    from a13n_harness.errors import EnvironmentActivationError

    class FailedSource(Source):
        async def ensure_ready(self):
            self.ready_calls += 1
            raise RuntimeError("Host could not prepare target")

    source = FailedSource(Connector(tmp_path))
    runtime = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    async with bind(runtime) as environment:
        await runtime._activate()
        for _ in range(2):
            with pytest.raises(EnvironmentActivationError) as failure:
                await _stat(environment, "file.txt")
            assert isinstance(failure.value.__cause__, RuntimeError)
        assert source.ready_calls == 1
        assert not source.connector.opened
        await runtime.replace("workspace", Source(source.connector))
        await _write(environment, "file.txt", "recovered")


async def test_bare_connector_is_rejected_by_every_public_mount_entry(tmp_path: Path) -> None:
    connector = Connector(tmp_path)
    with pytest.raises(EnvironmentError, match="EnvironmentSource"):
        create_environment_runtime(mounts={"workspace": connector})
    runtime = create_environment_runtime(mounts={})
    async with bind(runtime):
        await runtime._activate()
        with pytest.raises(EnvironmentError, match="EnvironmentSource"):
            await runtime.mount("workspace", connector)
    assert not connector.opened


async def test_late_open_after_replacement_is_closed_without_dispatch(tmp_path: Path) -> None:
    started = asyncio.Event()

    class LateConnector(Connector):
        async def open(self):
            execution = await super().open()
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                # A provider may finish acquisition while cancellation is delivered.
                return execution

    connector = LateConnector(tmp_path)
    runtime = create_environment_runtime(mounts={"workspace": Source(connector)}, default_mount="workspace")
    async with bind(runtime) as environment:
        await runtime._activate()
        write = asyncio.create_task(_write(environment, "old.txt", "must not dispatch"))
        await started.wait()
        await runtime.replace("workspace", Source(Connector(tmp_path)))
        with pytest.raises(EnvironmentError) as failure:
            await write
        assert failure.value.code == "environment_closed"
        assert connector.closed == [connector.opened[0].execution_id]
        assert not (tmp_path / "old.txt").exists()
        await _write(environment, "new.txt", "ok")
    assert len(connector.closed) == 1


async def test_run_exit_settles_activation_after_its_only_waiter_cancels(tmp_path: Path) -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()

    class WaitingSource(Source):
        async def ensure_ready(self):
            self.ready_calls += 1
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
            return self.connector

    source = WaitingSource(Connector(tmp_path))
    runtime = create_environment_runtime(mounts={"workspace": source}, default_mount="workspace")
    async with bind(runtime) as environment:
        await runtime._activate()
        use = asyncio.create_task(_stat(environment, "file.txt"))
        await started.wait()
        use.cancel()
        with pytest.raises(asyncio.CancelledError):
            await use
        assert not cancelled.is_set()
    assert cancelled.is_set()
    assert source.ready_calls == 1
    assert source.connector.opened == source.connector.closed == []


async def test_mount_view_shares_readiness_and_pins_routes(tmp_path: Path) -> None:
    from a13n_harness.environment import EnvironmentMount

    source = Source(Connector(tmp_path))
    runtime = create_environment_runtime(
        mounts={
            "local": EnvironmentMount(source=source),
            "device": EnvironmentMount(source=source),
        },
        default_mount="device",
    )
    async with bind(runtime) as environment:
        await runtime._activate()
        local = environment.select_mounts(frozenset({"local"}), default_mount="local")
        with pytest.raises(EnvironmentError) as error:
            await local._set_default(None)
        assert error.value.code == "environment_request_invalid"
        assert local.select_files((tmp_path / "device/file.txt").as_posix()).alias == "local"
        with pytest.raises(EnvironmentError):
            local.resolve_path(".", alias="device")
        await _write(local, "file.txt", "ok")
        await _stat(environment, "file.txt", alias="local")
        assert len(source.connector.opened) == 1
        await runtime.replace("local", source)
        assert local.snapshot.mounts == () and local.snapshot.default_mount is None
        with pytest.raises(EnvironmentError):
            local.resolve_path(".")


async def test_unknown_target_selects_only_portable_relative_bootstrap_offsets(tmp_path: Path) -> None:
    from a13n_harness.environment import EnvironmentMount

    class LazySource(Source):
        defer_bootstrap = True
        bootstrap_snapshot = None

        @property
        def descriptor(self):
            return super().descriptor.model_copy(update={"path_style": None, "working_directory": None})

        def observe_bootstrap(self, key, capture):
            pytest.fail("Selection must not register a reader")

    source = LazySource(Connector(tmp_path))
    runtime = create_environment_runtime(mounts={"device": EnvironmentMount(source=source)}, default_mount="device")
    async with bind(runtime) as env:
        root = env.select_files(".").resolved_path
        child = env.select_files("./a//b").resolved_path
        assert root.relative_path == "" and root.is_within(root)
        assert child.relative_path == "a/b" and child.is_within(root)
        assert child.is_within(env.select_files("a").resolved_path)
        assert env.bootstrap_context(r".\a\b", frozenset()).path == "a/b"
        for path in ("/file", "C:/file", "C:relative", r"C:\file", r"\file", r"\\host\share\file"):
            assert env.select_files(path).resolved_path.relative_path is None
            assert env.bootstrap_context(path, frozenset()) is None
        for path in ("a/../secret", r"..\secret", r"a/..\secret"):
            with pytest.raises(EnvironmentError) as exc:
                env.select_files(path)
            assert exc.value.code == "environment_request_invalid"
        assert source.ready_calls == 0
