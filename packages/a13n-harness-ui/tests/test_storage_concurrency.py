from __future__ import annotations

from pathlib import Path

import pytest
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import database as database_module
from a13n_harness_ui.storage.database import open_database, short_session, transaction
from a13n_harness_ui.storage.repositories import ProjectModelPreferenceRepository
from anyio import CancelScope, Event, create_task_group, fail_after, move_on_after, wait_all_tasks_blocked
from sqlalchemy import event, text

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_child_resume_has_one_successor_across_database_connections(tmp_path: Path) -> None:
    from a13n_harness_ui.errors import StoreConflictError
    from a13n_harness_ui.storage import ObjectKind, ObjectRef, open_local_store
    from a13n_harness_ui.storage.repositories import ChildExecutionRepository

    from .test_thread_repository import _configuration, _initial

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        await store.threads.create(thread_id="parent", configuration=_configuration(), initial_state=_initial())
        await store.threads.create(
            thread_id="child", parent_thread_id="parent", configuration=_configuration(), initial_state=_initial()
        )
        composition = ObjectRef(
            object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="2" * 64
        )
        checkpoint = ObjectRef(
            object_kind=ObjectKind.child_checkpoint, object_schema_version="1", logical_digest="3" * 64
        )
        await store.child_executions.create(
            execution_id="original",
            parent_thread_id="parent",
            child_thread_id="child",
            child_run_id="run-original",
            run_composition=composition,
        )
        previous = await store.child_executions.finish(
            execution_id="original", status="succeeded", expected_checkpoint=None, checkpoint=checkpoint
        )
        accepted, rejected = [], []

        async def resume(repository, execution_id):
            try:
                accepted.append(
                    await repository.resume(
                        previous_execution_id="original",
                        execution_id=execution_id,
                        child_run_id=f"run-{execution_id}",
                        run_composition=composition,
                    )
                )
            except StoreConflictError as error:
                rejected.append(error)

        async with open_database(store.layout.database, store.settings) as other:
            async with create_task_group() as tasks:
                tasks.start_soon(resume, store.child_executions, "first")
                tasks.start_soon(resume, ChildExecutionRepository(other.sessions), "second")
        assert len(accepted) == len(rejected) == 1
        winner = accepted[0]
        assert winner.resumed_from == "original" and winner.segment_index == 1
        assert rejected[0].code == "child_execution_already_resumed"
        assert winner.execution_id in str(rejected[0])
        assert await store.child_executions.get("original") == previous
        assert await store.child_executions.get("second" if winner.execution_id == "first" else "first") is None
        await resume(store.child_executions, "retry")
        assert len(accepted) == 1 and len(rejected) == 2
        assert rejected[1].code == "child_execution_already_resumed"
        assert await store.child_executions.get("retry") is None


async def test_pending_writers_leave_connections_available_for_reads(tmp_path: Path) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        repository = ProjectModelPreferenceRepository(database.sessions)
        read_done = Event()

        async def read_pending_write() -> None:
            assert await repository.get("project-0") is None
            read_done.set()

        with fail_after(10):
            async with create_task_group() as tasks:
                async with transaction(database.sessions):
                    for index in range(32):
                        tasks.start_soon(repository.set, f"project-{index}", "model")
                    await wait_all_tasks_blocked()
                    tasks.start_soon(read_pending_write)
                    await read_done.wait()  # The read must finish before the writers are released.
        for index in range(32):
            assert await repository.get(f"project-{index}") == "model"


async def test_cancelled_writer_exits_before_write_lock_is_released(tmp_path: Path) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        entered, finished = Event(), Event()
        cancelled = CancelScope()
        body_ran = False

        async def waiter() -> None:
            nonlocal body_ran
            with cancelled:
                entered.set()
                async with transaction(database.sessions) as session:
                    body_ran = True
                    await session.execute(text("INSERT INTO project_model_preference VALUES ('cancelled', 'model')"))
            finished.set()

        async with create_task_group() as tasks:
            async with transaction(database.sessions):
                tasks.start_soon(waiter)
                await entered.wait()
                await wait_all_tasks_blocked()
                cancelled.cancel()
                with move_on_after(5) as deadline:
                    await finished.wait()
                exited_while_blocked = not deadline.cancel_called
        assert exited_while_blocked
        assert not body_ran
        repository = ProjectModelPreferenceRepository(database.sessions)
        assert await repository.get("cancelled") is None
        await repository.set("after-cancellation", "model")
        assert await repository.get("after-cancellation") == "model"


@pytest.mark.parametrize("scope_kind", ["read", "write"])
async def test_pool_checkout_can_be_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope_kind: str) -> None:
    monkeypatch.setattr(database_module, "_POOL_SIZE", 1)
    monkeypatch.setattr(database_module, "_MAX_OVERFLOW", 0)
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        entered, finished = Event(), Event()
        cancelled = CancelScope()
        query_ran = False

        async def waiter() -> None:
            nonlocal query_ran
            with cancelled:
                entered.set()
                scope = transaction if scope_kind == "write" else short_session
                async with scope(database.sessions) as session:
                    await session.execute(text("SELECT 1"))
                    query_ran = True
            finished.set()

        async with create_task_group() as tasks:
            async with short_session(database.sessions) as held:
                await held.execute(text("SELECT 1"))
                tasks.start_soon(waiter)
                await entered.wait()
                await wait_all_tasks_blocked()
                cancelled.cancel()
                with move_on_after(5) as deadline:
                    await finished.wait()
                exited_while_blocked = not deadline.cancel_called
        assert exited_while_blocked
        assert not query_ran
        # A cancelled checkout must release writer admission as well as the session.
        repository = ProjectModelPreferenceRepository(database.sessions)
        with fail_after(5):
            await repository.set("after-cancellation", "model")
            assert await repository.get("after-cancellation") == "model"


@pytest.mark.parametrize("scope_kind", ["read", "write"])
async def test_admitted_database_work_returns_connection_before_cancellation(tmp_path: Path, scope_kind: str) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        returned = Event()
        event.listen(database.engine.sync_engine, "checkin", lambda *_: returned.set())
        completed = False
        with CancelScope() as cancelled:
            scope = transaction if scope_kind == "write" else short_session
            async with scope(database.sessions) as session:
                await session.execute(text("SELECT 1"))
                cancelled.cancel()
                # Even repeated SQL awaits finish before an outer cancellation
                # can interrupt aiosqlite's connection invalidation or rollback.
                for _ in range(3):
                    assert (await session.execute(text("SELECT 1"))).scalar_one() == 1
                completed = True
        assert completed and returned.is_set()
        repository = ProjectModelPreferenceRepository(database.sessions)
        await repository.set("after-cancellation", "model")
        assert await repository.get("after-cancellation") == "model"


async def test_read_burst_waits_outside_pool_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Reserve 1 slot for the serialized writer so 2 read slots stay saturated below.
    monkeypatch.setattr(database_module, "_POOL_SIZE", 3)
    monkeypatch.setattr(database_module, "_MAX_OVERFLOW", 0)
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        repository = ProjectModelPreferenceRepository(database.sessions)
        completed = set()

        async def read(index: int) -> None:
            assert await repository.get(f"project-{index}") is None
            completed.add(index)

        with fail_after(10):
            async with create_task_group() as tasks:
                async with short_session(database.sessions) as first, short_session(database.sessions) as second:
                    await first.execute(text("SELECT 1"))
                    await second.execute(text("SELECT 1"))
                    pool = database.engine.pool
                    connect = pool.connect
                    attempted_checkout = Event()

                    def observe_checkout():
                        attempted_checkout.set()
                        return connect()

                    monkeypatch.setattr(pool, "connect", observe_checkout)
                    for index in range(32):
                        tasks.start_soon(read, index)
                    await wait_all_tasks_blocked()
                    # Queued readers must not enter the driver's timed checkout while no slots are free.
                    assert not attempted_checkout.is_set()
        assert completed == set(range(32))
        await repository.set("after-burst", "model")
        assert await repository.get("after-burst") == "model"


async def test_deletion_preview_reads_thread_roles_from_one_sqlite_snapshot(tmp_path, monkeypatch):
    from a13n_harness_ui.storage import open_local_store
    from a13n_harness_ui.storage.models import ThreadRecord
    from a13n_harness_ui.storage.repositories import ThreadRepository
    from sqlalchemy.ext.asyncio import AsyncSession

    from .test_thread_repository import _configuration, _initial

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        root = await store.threads.create(thread_id="parent", configuration=_configuration(), initial_state=_initial())
        async with open_database(store.layout.database, store.settings) as other:
            remote = ThreadRepository(other.sessions)
            get = AsyncSession.get
            promoted = False

            async def get_and_promote(self, entity, ident, **kwargs):
                nonlocal promoted
                record = await get(self, entity, ident, **kwargs)
                if entity is ThreadRecord and ident == root.thread_id and not promoted:
                    promoted = True
                    assert await remote.promote_coordinator(root.thread_id)
                return record

            monkeypatch.setattr(AsyncSession, "get", get_and_promote)
            preview_options = dict(
                active_root_ids=lambda _: frozenset(), active_execution_ids=frozenset(), busy_thread_ids=frozenset()
            )
            snapshot = await store.threads.deletion_preview(root.thread_id, **preview_options)
            assert promoted
            assert snapshot.role == "ordinary"
            assert (await store.threads.deletion_preview(root.thread_id, **preview_options)).role == "coordinator"
