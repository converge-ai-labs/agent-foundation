import os
from datetime import UTC, datetime, timedelta

import pytest
from a13n_harness.tool_execution import StoredToolExecution, ToolExecutionRecord
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import tool_executions
from a13n_harness_ui.storage.database import short_session, transaction
from a13n_harness_ui.storage.models import ThreadRecord, ToolExecutionHeadRecord
from a13n_harness_ui.storage.objects import ObjectKind
from a13n_harness_ui.storage.runtime import open_local_store
from anyio import Event, create_task_group, fail_after, wait_all_tasks_blocked

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def seed_thread(store, thread_id="thread-a"):
    async with transaction(store.database.sessions) as session:
        session.add(
            ThreadRecord(
                thread_id=thread_id,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
                initial_state_schema_version="1",
                initial_state_digest="a" * 64,
            )
        )


def execution(identity="exec-a", thread_id="thread-a", *, terminal=True):
    return StoredToolExecution(
        ToolExecutionRecord(
            execution_id=identity,
            thread_id=thread_id,
            run_id="run-a",
            tool_call_id="call-a",
            tool_name="shell_exec",
            status="succeeded" if terminal else "running",
            completed_at=datetime.now(UTC) if terminal else None,
            result_available=terminal,
            foreground_released=True,
        ),
        "same result" if terminal else None,
    )


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        current = datetime.now(UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(tool_executions, "datetime", Clock)
    return Clock


@pytest.mark.parametrize("consume", ["checkpoint", "result", "never"])
async def test_retention_starts_at_consumption_and_keeps_independent_maximum(tmp_path, clock, consume):
    settings = StorageSettings(data_root=tmp_path)
    original = execution()
    clock.current = original.record.completed_at
    async with open_local_store(settings) as store:
        repo = store.tool_executions
        await repo.save(original)
        clock.current += timedelta(hours=12)
        assert len(await repo.pending("thread-a")) == 1
        assert (await repo.get("thread-a", "exec-a")).result == "same result"
        async with short_session(store.database.sessions) as session:
            row = await session.get(ToolExecutionHeadRecord, "exec-a")
            assert row.consumed_at is None
            assert row.expires_at == original.record.completed_at + timedelta(days=1)
        if consume == "checkpoint":
            async with transaction(store.database.sessions) as session:
                await session.run_sync(tool_executions.consume_completions, "thread-a", ("exec-a",))
        elif consume == "result":
            await repo.acknowledge_delivery("thread-a", "exec-a")
        clock.current += timedelta(minutes=30)
        if consume != "never":
            # A repeated acknowledgement must not renew the first reread window.
            await repo.acknowledge_delivery("thread-a", "exec-a")
        assert await repo.prune() == 0
    async with open_local_store(settings) as store:
        repo = store.tool_executions
        clock.current += timedelta(minutes=31)
        retained = await repo.get("thread-a", "exec-a")
        if consume == "never":
            assert retained.record.result_available
            assert retained.result == "same result"
            clock.current = original.record.completed_at + timedelta(days=1)
        else:
            assert not retained.record.result_available and retained.result is None
        assert await repo.prune() == 1
        assert not (await repo.get("thread-a", "exec-a")).record.result_available
        assert not (await repo.list("thread-a", offset=0, limit=10))[0].result_available
        assert not [ref for ref in await store.objects.references() if ref.object_kind == ObjectKind.tool_execution]
        assert await repo.pending("thread-a") == ()
        assert await repo.pending_threads() == ()
        # Stale saves must not recreate a result or reset expiration.
        await repo.save(original)
        assert not (await repo.get("thread-a", "exec-a")).record.result_available
        assert not [ref for ref in await store.objects.references() if ref.object_kind == ObjectKind.tool_execution]
        clock.current += timedelta(days=1)
        await repo.prune()
        assert await repo.get("thread-a", "exec-a") is None
        assert await repo.list("thread-a", offset=0, limit=10) == ()
        await repo.save(original)
        assert await repo.get("thread-a", "exec-a") is None


async def test_pruning_collects_superseded_and_unselected_publications_without_sharing_results(tmp_path, monkeypatch):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        repo = store.tool_executions
        running = execution(terminal=False)
        await repo.save(running)
        (superseded,) = await store.objects.references(ObjectKind.tool_execution)
        publish = store.objects.publish_model

        published = []
        terminal = execution()

        async def interrupted(**kwargs):
            published.append((await publish(**kwargs)).ref)
            raise RuntimeError("crash before head selection")

        monkeypatch.setattr(store.objects, "publish_model", interrupted)
        with pytest.raises(RuntimeError, match="crash"):
            await repo.save(terminal)
        monkeypatch.setattr(store.objects, "publish_model", publish)
        assert await repo.prune() == 0  # The old head does not make a fresh publication collectible.
        (unselected,) = published
        orphan = store.objects._path_for(unselected)
        os.utime(orphan, (1, 1))
        remove = store.objects.remove

        async def retry_before_unlink(reference, **kwargs):
            if reference == unselected:
                # A different App can publish after the collector's SQLite recheck.
                assert await repo._save(terminal)
            return await remove(reference, **kwargs)

        monkeypatch.setattr(store.objects, "remove", retry_before_unlink)
        assert await repo.prune() == 1
        assert not orphan.exists()
        assert (await repo.get("thread-a", "exec-a")).result == "same result"
        await repo.save(execution("exec-b", "thread-b"))
        os.utime(store.objects._path_for(superseded), (1, 1))
        assert await repo.prune() == 1
        async with transaction(store.database.sessions) as session:
            row = await session.get(ToolExecutionHeadRecord, "exec-a")
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert await repo.prune() == 1
        assert (await repo.get("thread-b", "exec-b")).result == "same result"
        assert (
            len([ref for ref in await store.objects.references() if ref.object_kind == ObjectKind.tool_execution]) == 1
        )


@pytest.mark.parametrize("large_shard", [False, True], ids=["small-shard", "streaming-shard"])
async def test_paused_payload_scan_releases_prefetched_directories(tmp_path, large_shard):
    import os
    from pathlib import Path

    descriptors = Path("/proc/self/fd")
    if not descriptors.is_dir():
        pytest.skip("requires Linux descriptor inspection")
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        repo = store.tool_executions
        await repo.save(execution())
        root = (tmp_path / "objects" / ObjectKind.tool_execution.value).resolve()
        shard = next(root.glob("*/*/*.json.zst")).parent
        if large_shard:
            for index in range(300):
                (shard / f"other-{index}").touch()
        assert await repo.prune(limit=3) == 0
        assert repo._prune_scan is not None  # Paused within the shard.
        directories = []
        for fd in descriptors.iterdir():
            try:
                target = Path(os.readlink(fd))
            except FileNotFoundError:
                continue  # The descriptor for listing /proc/self/fd may already be closed.
            if target.is_relative_to(root):
                directories.append(target)
        # Oversized shards continue streaming without pinning any ancestor directories.
        assert directories == ([shard] if large_shard else [])
        assert (await repo.get("thread-a", "exec-a")).result == "same result"


async def test_collection_waits_for_in_flight_result_read_across_stores(tmp_path, monkeypatch):
    settings = StorageSettings(data_root=tmp_path)
    async with open_local_store(settings) as reader, open_local_store(settings) as collector:
        await reader.tool_executions.save(execution())
        started, release, collected = (Event() for _ in range(3))
        read = reader.objects.read_model
        results = []

        async def paused(reference, model):
            started.set()
            await release.wait()
            return await read(reference, model)

        monkeypatch.setattr(reader.objects, "read_model", paused)

        async def get():
            results.append(await reader.tool_executions.get("thread-a", "exec-a"))

        async def prune():
            assert await collector.tool_executions.prune() == 1
            collected.set()

        with fail_after(5):
            async with create_task_group() as group:
                group.start_soon(get)
                await started.wait()
                async with transaction(collector.database.sessions) as session:
                    row = await session.get(ToolExecutionHeadRecord, "exec-a")
                    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
                group.start_soon(prune)
                await wait_all_tasks_blocked()
                assert not collected.is_set()
                release.set()
        assert results[0].result == "same result"
        assert not (await collector.tool_executions.get("thread-a", "exec-a")).record.result_available


@pytest.mark.parametrize("checkpointed", [False, True])
async def test_completion_offer_has_one_app_owner_until_settlement_or_owner_exit(tmp_path, checkpointed):
    from a13n_harness_ui.tool_executions import ToolExecutions

    settings = StorageSettings(data_root=tmp_path)
    async with open_local_store(settings) as first, open_local_store(settings) as second:
        await first.tool_executions.save(execution())
        owners = [ToolExecutions(first.tool_executions), ToolExecutions(second.tool_executions)]
        offers = []

        async def deliver(thread_id, prompt, identities):
            offers.append(identities)
            return True

        for owner in owners:
            owner.deliver = deliver
        await owners[0]._deliver("thread-a")
        await owners[1]._deliver("thread-a")
        await owners[0]._deliver("thread-a")
        assert offers == [("exec-a",)]
        if checkpointed:
            async with transaction(first.database.sessions) as session:
                await session.run_sync(tool_executions.consume_completions, "thread-a", ("exec-a",))
            owners[0].run_settled("thread-a")
            await owners[0]._deliver("thread-a")
            assert await second.tool_executions.completion_owners.acquire("thread-a")
            await second.tool_executions.completion_owners.release("thread-a")
        else:
            # Loss of the offer owner must not consume an uncheckpointed hint.
            owners[0].stop()
            await first.tool_executions.completion_owners.close()
        await owners[1]._deliver("thread-a")
        assert offers == [("exec-a",)] * (1 if checkpointed else 2)


@pytest.mark.parametrize("delete_during_probe", [False, True])
async def test_idle_thread_completion_refresh_does_not_acquire_ownership(tmp_path, monkeypatch, delete_during_probe):
    from a13n_harness_ui.app import open_harness_ui_app

    from .test_app import _settings, _write_configuration

    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        thread = await app.create_thread()
        owner = app._tool_executions
        repo = app._store.tool_executions
        pending = repo.pending
        entered, resume, drained = Event(), Event(), Event()

        async def pause_probe(thread_id, **kwargs):
            if thread_id == thread.thread_id:
                entered.set()
                await resume.wait()
            return await pending(thread_id, **kwargs)

        settled = owner.settled

        def on_settled(thread_id):
            if settled is not None:
                settled(thread_id)
            if thread_id == thread.thread_id and not owner.has_active_work(frozenset({thread_id})):
                drained.set()

        monkeypatch.setattr(repo, "pending", pause_probe)
        monkeypatch.setattr(owner, "settled", on_settled)
        owner.run_settled(thread.thread_id)
        with fail_after(5):
            await entered.wait()
            assert thread.thread_id not in owner.busy_thread_ids()
            if delete_during_probe:
                assert await app.delete_thread(
                    thread_id=thread.thread_id, expected_version=thread.metadata_version
                ) == (thread.thread_id,)
                assert await app._store.threads.get(thread.thread_id) is None
            else:
                resume.set()
            await drained.wait()
        assert not list(repo.completion_owners.directory.glob("*.lock"))


async def test_completion_refresh_rechecks_pending_when_deletion_wins(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.storage.ownership import OwnershipLocks

    from .test_app import _settings, _write_configuration

    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        thread = await app.create_thread()
        thread_id = thread.thread_id
        repo = app._store.tool_executions
        owner = app._tool_executions
        await repo.save(execution(thread_id=thread_id))
        pending, delete = repo.pending, app._threads.delete
        owned_read, deleted, refreshed, offered = Event(), Event(), Event(), Event()
        contender = OwnershipLocks(repo.completion_owners.directory)

        async def read_pending(candidate, **kwargs):
            if candidate == thread_id and kwargs.get("limit") != 1:
                owned_read.set()
                await deleted.wait()
            return await pending(candidate, **kwargs)

        async def refresh():
            await owner._deliver(thread_id)
            refreshed.set()

        async def offer(*args):
            offered.set()
            return True

        async def delete_after_snapshot(*args, **kwargs):
            assert thread_id not in kwargs["busy_thread_ids"]
            group.start_soon(refresh)
            await owned_read.wait()
            assert thread_id in owner.busy_thread_ids()
            assert not await contender.acquire(thread_id)
            result = await delete(*args, **kwargs)
            deleted.set()
            await refreshed.wait()
            # Check the refresh's cleanup before the App also releases ownership.
            assert await contender.acquire(thread_id)
            await contender.release(thread_id)
            return result

        monkeypatch.setattr(repo, "pending", read_pending)
        monkeypatch.setattr(app._threads, "delete", delete_after_snapshot)
        monkeypatch.setattr(owner, "deliver", offer)
        with fail_after(5):
            async with create_task_group() as group:
                assert await app.delete_thread(thread_id=thread_id, expected_version=thread.metadata_version) == (
                    thread_id,
                )
        assert not offered.is_set()
        assert thread_id not in owner.busy_thread_ids()


async def test_deletion_blocks_retained_work_and_collects_only_deleted_family(tmp_path):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.errors import StoreConflictError

    from .app_test_support import child_configuration
    from .test_app import _settings, _write_configuration

    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        app._tool_executions.stop()
        root = await app.create_thread()
        saved = await app._store.threads.get(root.thread_id)
        child = await app._store.threads.create(
            thread_id="thread-child",
            parent_thread_id=root.thread_id,
            configuration=await child_configuration(app, saved),
            initial_state=saved.initial_state,
        )
        repo = app._store.tool_executions
        await repo.save(execution(thread_id=child.thread_id, terminal=False))
        with pytest.raises(StoreConflictError, match="tools to finish"):
            await app._store.threads.delete(
                root.thread_id,
                expected_version=1,
                active_execution_ids=frozenset(),
                busy_thread_ids=frozenset(),
            )
        await repo.save(execution(thread_id=child.thread_id))
        await repo.save(execution("exec-b", "unrelated-thread"))
        await app._store.threads.delete(
            root.thread_id,
            expected_version=1,
            active_execution_ids=frozenset(),
            busy_thread_ids=frozenset(),
        )
        assert await repo.get(child.thread_id, "exec-a") is None
        async with short_session(app._store.database.sessions) as session:
            assert await session.get(ThreadRecord, child.thread_id) is None
        app._tool_executions.forget(child.thread_id)
        for reference in await app._store.objects.references(ObjectKind.tool_execution):
            os.utime(app._store.objects._path_for(reference), (1, 1))
        assert await repo.prune() == 2
        assert (await repo.get("unrelated-thread", "exec-b")).result == "same result"


async def test_successor_discovers_results_published_by_another_app(tmp_path):
    from a13n_harness_ui.tool_executions import ToolExecutions

    settings = StorageSettings(data_root=tmp_path)
    async with open_local_store(settings) as first, open_local_store(settings) as second:
        await seed_thread(first)
        owners = [ToolExecutions(first.tool_executions), ToolExecutions(second.tool_executions)]
        await owners[1].restore()
        await first.tool_executions.save(execution())
        owners[0].stop()
        delivered = Event()
        offers = []

        async def deliver(thread_id, prompt, identities):
            offers.append(identities)
            delivered.set()
            return True

        owners[1].deliver = deliver
        with fail_after(5):
            async with create_task_group() as group:
                owners[1].start(group)
                group.start_soon(owners[1].maintain)
                await delivered.wait()
                owners[1].stop()
        assert offers == [("exec-a",)]


async def test_completion_retries_publish_change_only_for_new_completion(tmp_path):
    from a13n_harness_ui.tool_executions import ToolExecutions

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        owner = ToolExecutions(store.tool_executions)
        original = execution()
        await store.tool_executions.save(original)
        changes, offers = [], []

        async def changed(thread_id):
            changes.append(thread_id)

        async def blocked(thread_id, prompt, identities):
            offers.append(identities)
            return False

        owner.changed, owner.deliver = changed, blocked
        owner._completed(original.record)
        for _ in range(3):
            await owner._deliver("thread-a")
        assert changes == ["thread-a"]
        assert offers == [("exec-a",)] * 3
        await owner.close(timeout_seconds=0)


async def test_retained_listing_matches_harness_priority_before_pagination(tmp_path):
    from dataclasses import replace

    from a13n_harness.tool_execution import MemoryToolExecutionStore

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        memory = MemoryToolExecutionStore()
        for index, (status, available, acknowledged) in enumerate(
            [
                ("failed", False, False),
                ("succeeded", True, True),
                ("succeeded", False, False),
                ("succeeded", True, False),
                ("running", False, False),
                ("cancelled", False, True),
            ]
        ):
            item = execution(f"exec-{index}", terminal=status != "running")
            item = replace(
                item,
                record=item.record.model_copy(
                    update={
                        "status": status,
                        "result_available": available,
                        "delivery_acknowledged": acknowledged,
                    }
                ),
            )
            await store.tool_executions.save(item)
            await memory.save(item)
        for offset in range(6):
            expected = await memory.list("thread-a", offset=offset, limit=1)
            actual = await store.tool_executions.list("thread-a", offset=offset, limit=1)
            assert [record.execution_id for record in actual] == [record.execution_id for record in expected]


async def test_head_collection_is_bounded_and_preserves_active_calls(tmp_path, clock):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        repo = store.tool_executions
        originals = [execution(f"exec-{index}") for index in range(3)]
        for item in originals:
            await repo.save(item)
        active = execution("exec-active", terminal=False)
        await repo.save(active)
        clock.current += timedelta(days=3)
        assert await repo.pending_threads() == ()
        for remaining in (2, 1, 0):
            await repo.prune(limit=1)
            assert len(await repo.list("thread-a", offset=0, limit=10)) == remaining + 1
        assert (await repo.get("thread-a", "exec-active")).record.status == "running"
        for item in originals:
            await repo.save(item)
        assert len(await repo.list("thread-a", offset=0, limit=10)) == 1


async def test_mcp_handle_recovers_from_sqlite_without_replaying_tool(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from a13n_harness.mcp_task_state import McpTaskExecutionState
    from a13n_harness_ui.storage import ObjectRef
    from a13n_harness_ui.storage.tool_executions import execution_composition
    from a13n_harness_ui.tool_executions import ToolExecutions

    settings = StorageSettings(data_root=tmp_path)
    record = execution(terminal=False).record
    state = McpTaskExecutionState(
        connection_id="example",
        server_id="binding",
        mcp_task_id="task-42",
        tool_name="slow",
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
    )
    ref = ObjectRef(object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="a" * 64)
    async with open_local_store(settings) as first:
        await seed_thread(first)
        with execution_composition(ref):
            await first.tool_executions.save(StoredToolExecution(record, mcp_task=state))
    async with open_local_store(settings) as second:
        read_model = second.objects.read_model
        composition = object()

        async def read(reference, model):
            return composition if reference == ref else await read_model(reference, model)

        async def recover(captured, saved):
            assert captured is composition
            assert saved.mcp_task == state
            return "server result"

        monkeypatch.setattr(second.objects, "read_model", read)
        owner = ToolExecutions(second.tool_executions, environments=SimpleNamespace(), recover_mcp=recover)
        await owner.recover()
        await owner.runtime.join()
        saved = await second.tool_executions.get(record.thread_id, record.execution_id)
        assert saved.record.status == "succeeded" and saved.result == "server result"
        assert await second.tool_executions.pending(record.thread_id)


@pytest.mark.parametrize("exhausted", [False, True])
async def test_terminal_busy_retry_never_repeats_tool_and_releases_owner(tmp_path, monkeypatch, exhausted):
    import sqlite3
    from contextlib import closing

    from a13n_harness.tool_execution import ToolExecutionRuntime
    from a13n_harness_ui.storage.database import is_sqlite_busy
    from sqlalchemy.exc import OperationalError

    settings = StorageSettings(data_root=tmp_path, busy_timeout_seconds=0.05)
    async with open_local_store(settings) as store, open_local_store(settings) as observer:
        repo = store.tool_executions
        runtime = ToolExecutionRuntime(store=repo)
        first_id = None
        terminal_attempts = effects = 0
        save = repo._save

        async def busy_terminal(item):
            nonlocal terminal_attempts
            if item.record.execution_id != first_id or not item.record.terminal:
                return await save(item)
            terminal_attempts += 1
            if terminal_attempts == 2 and not exhausted:
                return await save(item)
            with closing(sqlite3.connect(store.layout.database)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                try:
                    return await save(item)
                except OperationalError as exc:
                    assert is_sqlite_busy(exc)
                    raise

        async def effect():
            nonlocal effects
            effects += 1
            return "first result"

        def admit(thread_id):
            return runtime.admit(effect, thread_id=thread_id, run_id="run-a", tool_call_id="call-a", tool_name="tool")

        monkeypatch.setattr(repo, "_save", busy_terminal)
        first_id = admit("thread-a").execution_id
        first = await runtime.wait("thread-a", first_id, timeout_seconds=5)
        assert terminal_attempts == 2 and effects == 1
        assert first.record.status == ("lost" if exhausted else "succeeded")
        assert await observer.tool_executions.owners.acquire(first_id)
        if exhausted:
            assert (await observer.tool_executions.get("thread-a", first_id)).record.status == "running"
            # The next owner can settle the existing durable identity; its result
            # then supersedes the first runtime's process-local uncertainty.
            await observer.tool_executions.save(execution(first_id))
            assert (await runtime.result("thread-a", first_id)).record.status == "succeeded"
        else:
            await observer.tool_executions.owners.release(first_id)
        sibling = admit("thread-b")
        assert (await runtime.wait("thread-b", sibling.execution_id, timeout_seconds=5)).record.status == "succeeded"
        assert effects == 2
        await runtime.close()
