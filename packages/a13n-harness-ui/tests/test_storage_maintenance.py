"""Storage maintenance is automatic and cannot tear down the App on failure."""

import asyncio
import sqlite3
from concurrent.futures import Future
from contextlib import closing
from threading import Event

import pytest
from a13n_harness_ui.app import AppState, open_harness_ui_app
from a13n_harness_ui.compaction import BackgroundCompaction
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage import database as database_module
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.continuations import publish_continuation
from a13n_harness_ui.storage.database import short_session, write_transaction
from a13n_harness_ui.storage.object_gc import CheckpointPruner
from a13n_harness_ui.storage.objects import ObjectKind
from a13n_harness_ui.surfaces import RootOperationStatus
from a13n_harness_ui.thread_files import ThreadFiles
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import text

from .test_app import _settings, _write_configuration
from .test_checkpoint_pruning import age_objects, create_owner, delete_owner
from .test_continuation_objects import checkpoint

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def _resolve(self, context, model_id):
    async def model(messages, info):
        yield "Saved response"

    return FunctionModel(stream_function=model)


@pytest.mark.parametrize("failed", ["scratch", "draft_scratch", "compaction", "checkpoint"])
async def test_failure_is_isolated_and_next_pass_and_app_lifecycle_work(tmp_path, monkeypatch, failed, caplog):
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", _resolve)
    seen, finished = [], asyncio.Event()
    fail = True

    def pruner(kind):
        async def prune(self, *args, **kwargs):
            actual = "draft_scratch" if kind == "scratch" and self.root.name == "drafts" else kind
            seen.append(actual)
            if actual == "checkpoint":
                finished.set()
            if actual == failed and fail:
                raise OSError("private storage path must not be logged")

        return prune

    monkeypatch.setattr(ThreadFiles, "prune", pruner("scratch"))
    monkeypatch.setattr(BackgroundCompaction, "prune", pruner("compaction"))
    monkeypatch.setattr(CheckpointPruner, "prune", pruner("checkpoint"))
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        await asyncio.wait_for(finished.wait(), 5)
        assert seen == ["scratch", "draft_scratch", "compaction", "checkpoint"]
        assert app.state is AppState.ready
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="still works")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        fail = False
        await app._prune_storage()
        assert seen == ["scratch", "draft_scratch", "compaction", "checkpoint"] * 2
    assert app.state is AppState.closed
    assert "Storage pruning failed" in caplog.text
    assert "private storage path" not in caplog.text


async def test_checkpoint_cleanup_runs_automatically_on_startup(tmp_path, monkeypatch):
    settings = _settings(tmp_path / "state")
    async with open_local_store(settings.storage) as store:
        value = checkpoint()
        await create_owner(store, value)
        orphan = await publish_continuation(store.objects, value)
        await delete_owner(store, value)
        age_objects(store, [orphan])
        assert await store.checkpoints.prune() == 0
    done = asyncio.Event()
    prune = CheckpointPruner.prune

    async def observe(self, **kwargs):
        self._grace = 0
        result = await prune(self, **kwargs)
        done.set()
        return result

    monkeypatch.setattr(CheckpointPruner, "prune", observe)
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        await asyncio.wait_for(done.wait(), 5)
        assert orphan not in await app._store.objects.references()
        assert await app.create_thread()


async def test_slow_maintenance_does_not_block_startup_or_shutdown(tmp_path, monkeypatch):
    entered, cancelled = asyncio.Event(), asyncio.Event()

    async def paused(self, **kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(CheckpointPruner, "prune", paused)
    async with asyncio.timeout(5):
        async with open_harness_ui_app(
            _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
        ) as app:
            await entered.wait()
            assert app.state is AppState.ready
            assert await app.create_thread()
    assert cancelled.is_set()
    assert app.state is AppState.closed


@pytest.mark.parametrize("operation", ["fork", "clear", "run"])
async def test_cleanup_of_deleted_thread_does_not_touch_in_progress_sql_selection(tmp_path, monkeypatch, operation):
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", _resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="first")
        await app.wait_root_operation(receipt.receipt_id)
        selected = await app._store.threads.get(thread.thread_id)
        before_garbage = set(await app._store.objects.references())
        deleted = checkpoint()
        await create_owner(app._store, deleted)
        deleted_continuation = await publish_continuation(app._store.objects, deleted)
        await delete_owner(app._store, deleted)
        garbage = set(await app._store.objects.references()) - before_garbage
        garbage = {ref for ref in garbage if ref.object_kind is not ObjectKind.thread_initial_state}
        assert deleted_continuation in garbage
        age_objects(app._store, garbage)
        app._store.checkpoints._grace = 0
        assert await app._store.checkpoints.prune() == 0
        entered, release = asyncio.Event(), asyncio.Event()
        repository = app._store.threads
        name = "fork" if operation == "fork" else "select_continuation"
        original = getattr(repository, name)

        async def paused(*args, **kwargs):
            entered.set()
            await release.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(repository, name, paused)

        async def perform():
            if operation == "fork":
                return await app.fork_thread(thread.thread_id)
            if operation == "clear":
                return await app._threads.clear_context(
                    thread_id=thread.thread_id, expected_continuation_id=selected.continuation.logical_digest
                )
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="second")
            return await app.wait_root_operation(receipt.receipt_id)

        pending = asyncio.create_task(perform())
        await asyncio.wait_for(entered.wait(), 10)
        try:
            before = set(await app._store.objects.references())
            assert await app._store.checkpoints.prune() == len(garbage)
            assert set(await app._store.objects.references()) == before - garbage
        finally:
            release.set()
        await asyncio.wait_for(pending, 10)
        assert await app._store.checkpoints.prune() == 0


async def test_advisory_writer_is_available_when_the_previous_commit_is_observable(tmp_path, monkeypatch):
    settings = _settings(tmp_path / "state")
    async with open_local_store(settings.storage) as store:
        writer = store.database.sessions._writer
        release_worker = Event()

        class PauseAfterResult(Future):
            def set_result(self, value):
                super().set_result(value)
                assert release_worker.wait(10)

        try:
            with monkeypatch.context() as patch:
                patch.setattr(database_module, "Future", PauseAfterResult)
                await write_transaction(
                    store.database.sessions,
                    lambda session: session.execute(text("CREATE TABLE writer_probe (value INTEGER)")).close(),
                )
            # The prior commit is visible even if its worker has not returned.
            admitted = writer.try_submit(lambda _: None)
        finally:
            release_worker.set()
        assert admitted is not None
        await asyncio.wrap_future(admitted)


@pytest.mark.parametrize("mode", [0, 2], ids=["none", "incremental"])
async def test_idle_vacuum_reclaims_only_a_bounded_number_of_freelist_pages(tmp_path, mode):
    settings = _settings(tmp_path / "state")
    if mode == 0:
        settings.storage.data_root.mkdir(parents=True)
        with closing(sqlite3.connect(settings.storage.data_root / "metadata.sqlite3")) as db:
            db.execute("PRAGMA auto_vacuum=NONE")
            db.execute("CREATE TABLE vacuum_fixture (value BLOB)")
            db.commit()

    async with open_local_store(settings.storage) as store:

        def make_freelist(session):
            session.execute(text("CREATE TABLE IF NOT EXISTS vacuum_fixture (value BLOB)"))
            session.execute(text("INSERT INTO vacuum_fixture VALUES (zeroblob(2097152))"))
            session.execute(text("DROP TABLE vacuum_fixture"))

        async def free_pages():
            async with short_session(store.database.sessions) as session:
                assert await session.scalar(text("PRAGMA auto_vacuum")) == mode
                return await session.scalar(text("PRAGMA freelist_count"))

        await write_transaction(store.database.sessions, make_freelist)
        before = await free_pages()
        assert before > 256
        if mode == 2:
            with closing(sqlite3.connect(store.layout.database)) as competing_writer:
                competing_writer.execute("BEGIN IMMEDIATE")
                await store.vacuum_metadata()
                assert await free_pages() == before
        await store.vacuum_metadata()
        after = await free_pages()
        assert before - after == (256 if mode == 2 else 0)
        await store.vacuum_metadata()
        assert (await free_pages()) < after if mode == 2 else (await free_pages()) == after
