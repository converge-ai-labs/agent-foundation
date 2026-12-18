"""Exercise transaction and cancellation boundaries with the real SQLite writer."""

import asyncio
import sqlite3
from pathlib import Path
from threading import Event, get_ident

import pytest
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.database import open_database, short_session, write_transaction
from anyio import CancelScope, fail_after, wait_all_tasks_blocked
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, OperationalError

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("abort_batch", [None, "constraint", "full"])
async def test_group_write_acknowledges_only_committed_rows(tmp_path: Path, abort_batch: str | None) -> None:
    loop_thread = get_ident()
    threads = set()
    commits = 0
    before_commit, release_commit = Event(), Event()
    occupied, release_writer = Event(), Event()
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        writer = database.sessions._writer
        await write_transaction(
            database.sessions, lambda db: db.execute(text("CREATE TABLE sample (value INTEGER UNIQUE)"))
        )

        def before_transaction_commit(connection):
            nonlocal commits
            commits += 1
            if commits == 2:
                before_commit.set()
                assert release_commit.wait(5)

        def hold(db):
            threads.add(get_ident())
            if abort_batch == "full":
                pages = db.scalar(text("PRAGMA page_count"))
                assert db.scalar(text(f"PRAGMA max_page_count = {pages + 2}")) == pages + 2
            occupied.set()
            assert release_writer.wait(5)

        def fail(db):
            db.execute(text("INSERT INTO sample VALUES (2)"))
            if abort_batch == "constraint":
                db.execute(text("INSERT OR ROLLBACK INTO sample VALUES (1)"))
            if abort_batch == "full":
                db.execute(text("INSERT INTO sample VALUES (zeroblob(1048576))"))
            raise ValueError("failed item")

        def insert(db, value):
            threads.add(get_ident())
            db.execute(text("INSERT INTO sample VALUES (:value)"), {"value": value})
            return value

        event.listen(database.writer_engine, "commit", before_transaction_commit)
        try:
            blocker = writer.submit(hold, group=False)
            assert await asyncio.to_thread(occupied.wait, 5)
            first = writer.submit(lambda db: insert(db, 1), group=True)
            failed = writer.submit(fail, group=True)
            last = writer.submit(lambda db: insert(db, 3), group=True)
            release_writer.set()
            await asyncio.wrap_future(blocker)
            if not abort_batch:
                assert await asyncio.to_thread(before_commit.wait, 5)
                assert not any(future.done() for future in (first, failed, last))
                async with short_session(database.sessions) as db:
                    assert await db.scalar(text("SELECT count(*) FROM sample")) == 0
                release_commit.set()
            with fail_after(5):
                results = await asyncio.gather(
                    *(asyncio.wrap_future(future) for future in (first, failed, last)), return_exceptions=True
                )
            async with short_session(database.sessions) as db:
                rows = list(await db.scalars(text("SELECT value FROM sample ORDER BY value")))
            assert len(threads) == 1 and loop_thread not in threads
            if abort_batch:
                expected = OperationalError if abort_batch == "full" else IntegrityError
                for result in results:
                    assert isinstance(result, expected)
                    if abort_batch == "full":
                        assert result.orig.sqlite_errorcode == sqlite3.SQLITE_FULL
                assert commits == 1 and rows == []
                release_commit.set()
                assert await write_transaction(database.sessions, lambda db: insert(db, 4)) == 4
            else:
                assert results[0] == 1 and results[2] == 3 and isinstance(results[1], ValueError)
                assert commits == 2 and rows == [1, 3]
        finally:
            release_writer.set()
            release_commit.set()
            event.remove(database.writer_engine, "commit", before_transaction_commit)


@pytest.mark.parametrize("native_cancel", [False, True])
async def test_cancellation_waits_for_admitted_write_and_skips_queued_write(
    tmp_path: Path, native_cancel: bool
) -> None:
    occupied, release_writer = Event(), Event()
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        await write_transaction(database.sessions, lambda db: db.execute(text("CREATE TABLE sample (value INTEGER)")))

        def hold(db):
            db.execute(text("INSERT INTO sample VALUES (1)"))
            occupied.set()
            assert release_writer.wait(5)

        # A sibling cancels the scope/task below without cancelling the test's own wait.
        async def active_write():
            with write_scope:
                await write_transaction(database.sessions, hold)

        write_scope = CancelScope()
        admitted = asyncio.create_task(active_write())
        try:
            assert await asyncio.to_thread(occupied.wait, 5)
            queued = asyncio.create_task(
                write_transaction(database.sessions, lambda db: db.execute(text("INSERT INTO sample VALUES (2)")))
            )
            await wait_all_tasks_blocked()
            queued.cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued
            if native_cancel:
                admitted.cancel()
            else:
                write_scope.cancel()
            await wait_all_tasks_blocked()
            assert not admitted.done()
        finally:
            release_writer.set()
        with fail_after(5):
            results = await asyncio.gather(admitted, return_exceptions=True)
        if native_cancel:
            assert isinstance(results[0], asyncio.CancelledError)
        else:
            assert write_scope.cancelled_caught
        async with short_session(database.sessions) as db:
            assert list(await db.scalars(text("SELECT value FROM sample"))) == [1]


async def test_unchanged_envd_selection_and_recent_push_do_not_enter_writer(tmp_path: Path) -> None:
    from a13n_harness_ui.errors import StoreConflictError
    from a13n_harness_ui.storage.envd_sessions import EnvdSessionRepository, SessionBindingHead
    from a13n_harness_ui.storage.push import PushRepository

    from .test_thread_usage import _thread
    from .test_web_push import subscription

    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        await write_transaction(database.sessions, lambda db: db.add(_thread("thr_root")))
        sessions = EnvdSessionRepository(database.sessions)
        push = PushRepository(database.sessions)
        _, device = subscription()
        head = SessionBindingHead(version=1, configuration_digest="a" * 64)
        await sessions.select("thr_root", "local", expected=None, replacement=head)
        await push.save(device)
        assert await push.mark_active(device.subscription_id)

        def forbid_write(*args):
            pytest.fail("Read-only preflight entered the SQLite writer")

        event.listen(database.writer_engine, "before_cursor_execute", forbid_write)
        try:
            await sessions.select_many("thr_root", {})
            await sessions.select_many("thr_root", {"local": (head, head)}, complete=True)
            with pytest.raises(StoreConflictError):
                await sessions.select_many("thr_root", {}, complete=True)
            stale = head.model_copy(update={"version": 2})
            with pytest.raises(StoreConflictError):
                await sessions.select_many("thr_root", {"local": (stale, stale)})
            assert await push.mark_active(device.subscription_id)
            assert not await push.mark_active("absent")
        finally:
            event.remove(database.writer_engine, "before_cursor_execute", forbid_write)
