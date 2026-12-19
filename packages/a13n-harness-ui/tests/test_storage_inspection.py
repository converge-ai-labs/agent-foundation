"""Atomic inspection replacement without rewriting an unchanged transcript prefix."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import zstandard
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.database import open_database, short_session, transaction, write_transaction
from a13n_harness_ui.storage.inspection import InspectionData, InspectionRepository, InspectionTurn
from a13n_harness_ui.storage.models import ThreadInspectionRecord, ThreadRecord, TranscriptEntryRecord
from anyio import create_task_group
from sqlalchemy import event, select, text, update

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]
_THREAD = "thr_inspection"
_INITIAL = "initial:" + "a" * 64
_NEXT = "b" * 64


@pytest.fixture
async def database(tmp_path):
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        now = datetime.now(UTC)
        async with transaction(database.sessions) as session:
            session.add(
                ThreadRecord(
                    thread_id=_THREAD,
                    created_at=now,
                    updated_at=now,
                    initial_state_schema_version="1",
                    initial_state_digest="a" * 64,
                )
            )
        yield database


async def select_source(database, source_id):
    async with transaction(database.sessions) as session:
        row = await session.get(ThreadRecord, _THREAD)
        row.continuation_digest = source_id
        row.continuation_schema_version = "1"


async def changes(database):
    return await write_transaction(database.sessions, lambda session: session.scalar(text("SELECT total_changes()")))


async def test_compressed_tool_lookup_and_lru_keep_the_most_recent_inspection(database):
    repository = InspectionRepository(database.sessions)
    cold = "thr_cold"
    now = datetime.now(UTC)
    async with transaction(database.sessions) as session:
        session.add(
            ThreadRecord(
                thread_id=cold,
                created_at=now,
                updated_at=now,
                initial_state_schema_version="1",
                initial_state_digest="a" * 64,
            )
        )
    large = json.dumps({"parts": [{"kind": "tool_call", "tool_call_id": "call_review", "value": "edit\n" * 20_000}]})
    near_match = json.dumps({"parts": [{"kind": "tool_call", "tool_call_id": "call_review_other"}]})
    for thread_id in (_THREAD, cold):
        assert await repository.publish(thread_id, _INITIAL, InspectionData("{}", (large, near_match), ()))
    async with transaction(database.sessions) as session:
        table = ThreadInspectionRecord
        # Writes on read are advisory. Use recorded times to isolate the eviction policy.
        await session.execute(update(table).values(accessed_at=now - timedelta(days=1)))
        await session.execute(
            update(table).where(table.thread_id == _THREAD).values(accessed_at=now - timedelta(hours=2))
        )
        blob = await session.scalar(
            select(TranscriptEntryRecord.value_zstd).where(
                TranscriptEntryRecord.thread_id == _THREAD, TranscriptEntryRecord.position == 0
            )
        )
        assert len(blob) < len(large) // 10
        assert zstandard.ZstdDecompressor().decompress(blob).decode() == large
    assert await repository.matching_entries(_THREAD, _INITIAL, "call_review") == (large,)
    assert await repository.prune(max_bytes=0, keep_recent=1) == 1
    assert await repository.header(_THREAD, _INITIAL) is not None
    assert await repository.header(cold, _INITIAL) is None
    async with short_session(database.sessions) as session:
        assert await session.get(ThreadRecord, cold) is not None
        assert await session.get(TranscriptEntryRecord, (cold, 0)) is None


async def test_inspection_replacement_writes_only_changes_and_repeated_publication_is_noop(database):
    repository = InspectionRepository(database.sessions)
    first = InspectionData("{}", ("first", "second"), (InspectionTurn("turn-1", 0, 2, "old turn"),))
    assert await repository.publish(_THREAD, _INITIAL, first)
    await select_source(database, _NEXT)
    latest = InspectionData("{}", (*first.entries, "third"), (InspectionTurn("turn-1", 0, 3, "new turn"),))
    before = await changes(database)
    assert await repository.publish(_THREAD, _NEXT, latest)
    assert await changes(database) - before == 3  # Header (including payload bytes), message, and turn.
    assert await repository.entries(_THREAD, _NEXT, (0, 1, 2)) == latest.entries
    assert await repository.turns(_THREAD, _NEXT) == ("new turn",)
    before = await changes(database)
    assert await repository.publish(_THREAD, _NEXT, latest)
    assert await changes(database) == before
    assert not await repository.publish(_THREAD, _INITIAL, first)
    assert await changes(database) == before


async def test_inspection_replacement_handles_edits_truncation_and_version_rebuild(database, monkeypatch):
    from a13n_harness_ui.storage import inspection

    repository = InspectionRepository(database.sessions)
    first = InspectionData(
        "{}",
        ("first", "second", "third"),
        (InspectionTurn("turn-1", 0, 1, "old one"), InspectionTurn("turn-2", 1, 3, "old two")),
    )
    assert await repository.publish(_THREAD, _INITIAL, first)
    await select_source(database, _NEXT)
    latest = InspectionData("{}", ("replacement",), (InspectionTurn("turn-new", 0, 1, "new"),))
    assert await repository.publish(_THREAD, _NEXT, latest)
    async with short_session(database.sessions) as session:
        assert (await session.execute(text("SELECT position FROM transcript_entry"))).all() == [(0,)]
        assert (await session.execute(text("SELECT position, turn_id FROM transcript_turn"))).all() == [(0, "turn-new")]
    assert await repository.entries(_THREAD, _NEXT, (0,)) == ("replacement",)
    monkeypatch.setattr(inspection, "INSPECTION_VERSION", inspection.INSPECTION_VERSION + 1)
    assert await repository.header(_THREAD, _NEXT) is None
    unchanged_json = json.dumps(
        {"parts": [{"kind": "assistant", "text": "Title text"}, {"kind": "tool_call", "tool_call_id": "call_v"}]}
    )
    rebuilt = InspectionData('{"rebuilt":true}', (unchanged_json,), ())
    assert await repository.publish(_THREAD, _NEXT, rebuilt)
    async with transaction(database.sessions) as session:
        await session.execute(update(TranscriptEntryRecord).values(has_title_context=False))
        await session.execute(text("DELETE FROM transcript_tool_call"))
    monkeypatch.setattr(inspection, "INSPECTION_VERSION", inspection.INSPECTION_VERSION + 1)
    assert await repository.publish(_THREAD, _NEXT, rebuilt)
    assert (await repository.header(_THREAD, _NEXT)).metadata_json == rebuilt.metadata_json
    assert await repository.entries(_THREAD, _NEXT, (0,)) == rebuilt.entries
    assert await repository.title_entries(_THREAD, _NEXT) == rebuilt.entries
    assert await repository.matching_entries(_THREAD, _NEXT, "call_v") == rebuilt.entries
    assert await repository.turns(_THREAD, _NEXT) == ()

    async with short_session(database.sessions) as session:
        header = await session.get(ThreadInspectionRecord, _THREAD)
        blob = await session.scalar(
            select(TranscriptEntryRecord.value_zstd).where(TranscriptEntryRecord.thread_id == _THREAD)
        )
        assert header.payload_bytes == len(blob)


async def test_turn_window_reads_only_the_intersecting_predecessor_and_range(database):
    repository = InspectionRepository(database.sessions)
    turns = tuple(
        InspectionTurn(str(i), start, end, str(i)) for i, (start, end) in enumerate([(0, 3), (3, 7), (7, 14)])
    )
    assert await repository.publish(_THREAD, _INITIAL, InspectionData("{}", tuple(str(i) for i in range(14)), turns))
    assert await repository.turns(_THREAD, _INITIAL, lower=5, upper=12) == ("1", "2")
    assert await repository.turns(_THREAD, _INITIAL, lower=7, upper=12) == ("2",)
    assert await repository.turns(_THREAD, _INITIAL, lower=5, upper=12, limit=1) == ("1",)
    assert await repository.turns(_THREAD, _INITIAL, lower=14, upper=15) == ()


async def test_inspection_partial_replacement_rolls_back_header_and_rows(database):
    repository = InspectionRepository(database.sessions)
    first = InspectionData("{}", ("first",), (InspectionTurn("turn-1", 0, 1, "old"),))
    assert await repository.publish(_THREAD, _INITIAL, first)
    await select_source(database, _NEXT)
    batches = 0

    def fail_second_batch(conn, cursor, statement, parameters, context, executemany):
        nonlocal batches
        if statement.startswith("INSERT INTO transcript_entry"):
            batches += 1
            if batches == 2:
                raise RuntimeError("injected write failure")

    event.listen(database.writer_engine, "before_cursor_execute", fail_second_batch)
    try:
        with pytest.raises(RuntimeError, match="injected write failure"):
            await repository.publish(_THREAD, _NEXT, InspectionData("{}", ("new",) * 101, ()))
    finally:
        event.remove(database.writer_engine, "before_cursor_execute", fail_second_batch)
    assert await repository.header(_THREAD, _NEXT) is None
    assert await repository.entries(_THREAD, _INITIAL, (0,)) == first.entries
    assert await repository.turns(_THREAD, _INITIAL) == ("old",)
    assert await repository.publish(_THREAD, _NEXT, InspectionData("{}", ("recovered",), ()))


async def test_independent_publishers_recheck_index_under_the_writer_lock(database, tmp_path):
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as other:
        statements = []

        def observe(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("INSERT INTO transcript_entry"):
                statements.append(statement)

        event.listen(database.writer_engine, "before_cursor_execute", observe)
        event.listen(other.writer_engine, "before_cursor_execute", observe)
        first, second = InspectionRepository(database.sessions), InspectionRepository(other.sessions)
        data = InspectionData("{}", ("entry",) * 101, ())
        async with create_task_group() as tasks:
            tasks.start_soon(first.publish, _THREAD, _INITIAL, data)
            tasks.start_soon(second.publish, _THREAD, _INITIAL, data)
        assert len(statements) == 2  # Two bounded batches, not two full publications.
        assert (await first.header(_THREAD, _INITIAL)).message_count == 101
        assert (await second.header(_THREAD, _INITIAL)).message_count == 101


async def test_long_prefix_is_not_submitted_to_the_writer_again(database):
    repository = InspectionRepository(database.sessions)
    first = InspectionData("{}", tuple(f"message-{index}" for index in range(2000)), ())
    assert await repository.publish(_THREAD, _INITIAL, first)
    await select_source(database, _NEXT)
    submitted = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO transcript_entry"):
            submitted.extend(parameters if executemany else [parameters])

    event.listen(database.writer_engine, "before_cursor_execute", observe)
    try:
        latest = InspectionData("{}", (*first.entries, "appended"), ())
        assert await repository.publish(_THREAD, _NEXT, latest)
    finally:
        event.remove(database.writer_engine, "before_cursor_execute", observe)
    assert len(submitted) == 1
    assert await repository.entries(_THREAD, _NEXT, (0, 1999, 2000)) == ("message-0", "message-1999", "appended")


@pytest.mark.parametrize("intervening", ["star", "new_source", "same_source"])
async def test_prepared_inspection_rechecks_the_source_after_an_independent_write(
    database, tmp_path, monkeypatch, intervening
):
    import threading

    from a13n_harness_ui.storage import inspection
    from anyio import Event, fail_after, from_thread

    repository = InspectionRepository(database.sessions)
    first = InspectionData("{}", ("first",), ())
    assert await repository.publish(_THREAD, _INITIAL, first)
    await select_source(database, _NEXT)
    entered = Event()
    release = threading.Event()
    original = inspection._changed_rows
    loop_thread = threading.get_ident()
    latest = InspectionData("{}", ("first", "prepared"), ())
    outcomes = []

    def prepare(thread_id, data, entries, turns):
        assert threading.get_ident() != loop_thread
        if data is latest:
            from_thread.run_sync(entered.set)
            assert release.wait(5)
        return original(thread_id, data, entries, turns)

    async def publish():
        outcomes.append(await repository.publish(_THREAD, _NEXT, latest))

    monkeypatch.setattr(inspection, "_changed_rows", prepare)
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as other:
        async with create_task_group() as tasks:
            tasks.start_soon(publish)
            try:
                with fail_after(2):
                    await entered.wait()
                    assert not database.sessions.write_lock.locked()
                    async with transaction(other.sessions) as session:
                        row = await session.get(ThreadRecord, _THREAD)
                        row.starred = True
                        if intervening == "new_source":
                            row.continuation_digest = "c" * 64
                    if intervening == "same_source":
                        assert await InspectionRepository(other.sessions).publish(
                            _THREAD, _NEXT, InspectionData("{}", ("independent winner",), ())
                        )
            finally:
                release.set()
    assert outcomes == [intervening != "new_source"]
    async with short_session(database.sessions) as session:
        assert (await session.get(ThreadRecord, _THREAD)).starred
    if intervening == "new_source":
        assert await repository.header(_THREAD, _NEXT) is None
        assert await repository.entries(_THREAD, _INITIAL, (0,)) == ("first",)
    elif intervening == "same_source":
        assert await repository.entries(_THREAD, _NEXT, (0,)) == ("independent winner",)
        assert (await repository.header(_THREAD, _NEXT)).message_count == 1
    else:
        assert await repository.entries(_THREAD, _NEXT, (0, 1)) == latest.entries


async def test_suffix_publication_reads_only_suffix_and_requires_exact_base(database):
    repository = InspectionRepository(database.sessions)
    first = InspectionData("{}", tuple(f"message-{index}" for index in range(5000)), ())
    assert await repository.publish(_THREAD, _INITIAL, first)
    await select_source(database, _NEXT)
    reads = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT transcript_entry.position"):
            reads.append((statement, parameters))

    event.listen(database.engine.sync_engine, "before_cursor_execute", observe)
    latest = InspectionData("{}", ("corrected", "appended"), (), entry_offset=4999)
    try:
        assert not await repository.publish(_THREAD, _NEXT, latest, expected_source="wrong")
        assert not reads
        assert await repository.publish(_THREAD, _NEXT, latest, expected_source=_INITIAL)
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", observe)
    assert len(reads) == 1
    assert "transcript_entry.position >=" in reads[0][0]
    assert reads[0][1][-1] == 4999
    assert await repository.entries(_THREAD, _NEXT, (0, 4998, 4999, 5000)) == (
        "message-0",
        "message-4998",
        "corrected",
        "appended",
    )


async def test_drain_inspection_propagates_cancellation_and_dropped_checkpoint_preserves_base_source(tmp_path):
    import asyncio
    from unittest.mock import MagicMock

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.root_execution import RootRunExecutor
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.models.function import FunctionModel

    from .test_app import _settings
    from .test_thread_collaboration import configuration

    executor = RootRunExecutor(
        store=MagicMock(),
        threads=MagicMock(),
        configurations=MagicMock(),
        compositions=MagicMock(),
        agent_reconstructor=MagicMock(),
        environment_service=MagicMock(),
    )
    blocker = asyncio.Event()
    bg_task = asyncio.create_task(blocker.wait())
    executor._inspection_tasks["thread-cancel"] = bg_task
    drain_task = asyncio.create_task(executor._drain_inspection("thread-cancel"))
    await asyncio.sleep(0)
    drain_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await drain_task
    assert not bg_task.done()
    blocker.set()
    await bg_task

    # End-to-end Turn 1 -> Turn 2 where Turn 2's request-boundary inspection is skipped:
    # Turn 2 seals Turn 1's prefix (None -> S1) and terminal settlement must still index Turn 2.
    async def resolve(self, context, model_id):
        async def stream(messages, info):
            yield f"reply-{len(messages)}"

        return FunctionModel(stream_function=stream)

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    path = configuration(cfg_dir)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    orig_schedule = RootRunExecutor._schedule_inspection
    skip_background = False

    def drop_background(self, *args, **kwargs):
        if skip_background:
            return
        orig_schedule(self, *args, **kwargs)

    mp = pytest.MonkeyPatch()
    mp.setattr(HarnessUiModelResolver, "__call__", resolve)
    mp.setattr(RootRunExecutor, "_schedule_inspection", drop_background)
    try:
        async with open_harness_ui_app(settings, configuration_path=path, instrumentation=None) as app:
            root = await app.create_thread()
            r1 = await app.submit_thread(thread_id=root.thread_id, prompt="Turn one")
            assert (await app.wait_root_operation(r1.receipt_id)).status is RootOperationStatus.completed

            skip_background = True
            r2 = await app.submit_thread(thread_id=root.thread_id, prompt="Turn two")
            assert (await app.wait_root_operation(r2.receipt_id)).status is RootOperationStatus.completed

            detail = await app.get_thread(root.thread_id)
            assert detail.continuation_id is not None
            header = await app._store.inspections.header(root.thread_id, detail.continuation_id)
            assert header is not None
            assert header.turn_count == 2
    finally:
        mp.undo()
