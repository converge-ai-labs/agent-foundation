from __future__ import annotations

import asyncio
import sqlite3
import sys
import warnings
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from a13n_harness_ui.errors import StoreIntegrityError
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import ObjectKind, ObjectRef
from a13n_harness_ui.storage import database as database_module
from a13n_harness_ui.storage.database import check_database, open_database, short_session, transaction
from a13n_harness_ui.storage.metadata import harness_ui_metadata
from a13n_harness_ui.storage.migration import DatabaseMigrator, DatabaseSchemaError
from a13n_harness_ui.storage.models import AcceptedConfigurationRecord
from a13n_harness_ui.storage.repositories import ChildExecutionRepository, ThreadRepository
from a13n_harness_ui.thread_link_models import LinkArtifactView, UrlLink
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from anyio import Event, create_task_group, fail_after, sleep_forever, wait_all_tasks_blocked
from sqlalchemy import Connection, DateTime, Engine, bindparam, create_engine, event, inspect, select, text
from sqlalchemy.exc import OperationalError, SAWarning
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.schema import CreateIndex

from .test_thread_repository import _configuration, _initial

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("timeout_seconds", [None, 1.25])
def test_migrator_configures_busy_timeout(tmp_path: Path, timeout_seconds: float | None) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = (
        DatabaseMigrator(path)
        if timeout_seconds is None
        else DatabaseMigrator(path, busy_timeout_seconds=timeout_seconds)
    )
    expected_timeout_ms = 30000 if timeout_seconds is None else 1250

    def check_timeout(config: Config) -> None:
        connection = DatabaseMigrator._connection(config)
        assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == expected_timeout_ms

    migrator._run(check_timeout)


async def test_database_waits_for_external_writer(tmp_path: Path, migrated_database_template: bytes) -> None:
    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    async with open_database(path, settings) as database:
        # A separate interpreter exercises OS-level locking on Windows as well
        # as POSIX, without sharing the App's process-local writer queue.
        writer = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import sqlite3, sys\n"
            "with sqlite3.connect(sys.argv[1]) as connection:\n"
            "    connection.execute('BEGIN IMMEDIATE')\n"
            "    print('locked', flush=True)\n"
            "    sys.stdin.readline()\n",
            str(path),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        attempting = Event()
        loop = asyncio.get_running_loop()

        def entering(connection, cursor, statement, parameters, context, executemany):
            if statement == "BEGIN IMMEDIATE":
                loop.call_soon_threadsafe(attempting.set)

        async def write() -> None:
            async with transaction(database.sessions) as session:
                await session.execute(text("INSERT INTO planned_restart (singleton_id, payload) VALUES (1, '{}')"))

        # One process owns the lock until this App actually attempts its write.
        engine = database.engine.sync_engine
        event.listen(engine, "before_cursor_execute", entering)
        attempt = None
        try:
            assert writer.stdout is not None
            assert (await asyncio.wait_for(writer.stdout.readline(), timeout=10)).strip() == b"locked"
            attempt = asyncio.create_task(write())
            with fail_after(10):
                await attempting.wait()
        finally:
            event.remove(engine, "before_cursor_execute", entering)
            try:
                _, stderr = await asyncio.wait_for(writer.communicate(b"release\n"), timeout=15)
            except TimeoutError:
                writer.kill()
                await writer.wait()
                raise
            finally:
                if attempt is not None:
                    with fail_after(10):
                        await attempt
        assert writer.returncode == 0, stderr.decode()
        async with short_session(database.sessions) as session:
            count = (await session.execute(text("SELECT count(*) FROM planned_restart"))).scalar_one()
            assert count == 1


async def test_short_busy_timeout_does_not_leak_writer(tmp_path: Path, migrated_database_template: bytes) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    settings = StorageSettings(data_root=tmp_path, busy_timeout_seconds=0.05)
    async with open_database(path, settings) as database:
        # A separate SQLite connection bypasses the process-local SQLAlchemy writer queue.
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with pytest.raises(OperationalError, match="database is locked"):
                async with transaction(database.sessions) as session:
                    await session.execute(text("INSERT INTO planned_restart (singleton_id, payload) VALUES (1, '{}')"))
        async with transaction(database.sessions) as session:
            await session.execute(text("INSERT INTO planned_restart (singleton_id, payload) VALUES (1, '{}')"))


async def test_writer_can_commit_while_read_connections_are_saturated(
    tmp_path: Path, migrated_database_template: bytes
) -> None:
    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    async with open_database(path, settings) as database:
        release_readers = Event()
        started = [Event() for _ in range(database_module._POOL_SIZE + database_module._MAX_OVERFLOW - 1)]

        async def read(ready: Event) -> None:
            async with short_session(database.sessions) as session:
                await session.execute(text("SELECT 1"))
                ready.set()
                await release_readers.wait()

        async with create_task_group() as group:
            queued_reader = Event()
            try:
                with fail_after(5):
                    for ready in started:
                        group.start_soon(read, ready)
                    for ready in started:
                        await ready.wait()
                    group.start_soon(read, queued_reader)
                    await wait_all_tasks_blocked()
                    async with transaction(database.sessions) as session:
                        await session.execute(text("CREATE TABLE writer_slot_probe (value INTEGER)"))
                    assert not queued_reader.is_set()
            finally:
                release_readers.set()
            with fail_after(5):
                await queued_reader.wait()


async def test_url_link_snapshot_reads_legacy_github_json_and_tolerates_corrupt_data(
    tmp_path: Path, migrated_database_template: bytes
) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    url = "https://enterprise-test.ghe.com/team/project/pull/4/files?plain=1#diff"
    unknown_url = "https://gitlab.com/team/project/-/merge_requests/4"
    legacy = '{"kind": "pr", "number": 4, "status": "draft", "title": "Legacy"}'
    async with open_database(path, StorageSettings(data_root=tmp_path)) as database:
        repository = ThreadRepository(database.sessions)
        await repository.create(thread_id="thread-0", configuration=_configuration(), initial_state=_initial())
        corrupt = "https://github.com/team/project/issues/5"
        for target in (url, unknown_url, corrupt):
            await repository.link("thread-0", "url", target, None)
        async with transaction(database.sessions) as session:
            for target, raw in ((url, legacy), (unknown_url, legacy), (corrupt, "[broken")):
                await session.execute(
                    text("UPDATE thread_link SET status_snapshot_json = :raw WHERE target = :target"),
                    {"raw": raw, "target": target},
                )

        links = {link.url: link for link in await repository.links("thread-0") if isinstance(link, UrlLink)}
        original = links[url]
        assert original.status_snapshot == LinkArtifactView(
            provider="github", project_label="team/project", kind="pr", number=4, status="draft", title="Legacy"
        )
        assert "status_snapshot" not in original.model_dump() and "status_snapshot_json" not in original.model_dump()
        assert links[unknown_url].status_snapshot is None and links[corrupt].status_snapshot is None
        updated = original.status_snapshot.model_copy(update={"status": "merged"})
        assert await repository.save_url_link_statuses(
            "thread-0", [(original, updated, "github:enterprise-test.ghe.com")]
        )
        assert not await repository.save_url_link_statuses("thread-0", [(original, None, None)])
        saved = (await repository.url_links_for_threads(("thread-0",)))["thread-0"]
        assert next(link.status_snapshot for link in saved if link.url == url) == updated


@pytest.mark.parametrize("include_children", [False, True])
async def test_thread_id_lookup_uses_primary_key(
    tmp_path: Path, include_children: bool, migrated_database_template: bytes
) -> None:
    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    async with open_database(path, settings) as database:
        repository = ThreadRepository(database.sessions)
        await repository.create(thread_id="thread-0", configuration=_configuration(), initial_state=_initial())
        await repository.create(
            thread_id="thread-1", parent_thread_id="thread-0", configuration=_configuration(), initial_state=_initial()
        )
        await repository.create(
            thread_id="thread-2", memory_scope="memory", configuration=_configuration(), initial_state=_initial()
        )
        plans: list[str] = []

        @event.listens_for(database.engine.sync_engine, "before_cursor_execute")
        def explain(conn: Connection, _cursor, statement: str, parameters, _context, _executemany) -> None:
            if statement.startswith("SELECT thread."):
                plans.extend(row[3] for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters))

        threads, _ = await repository.list(
            thread_ids=tuple(f"thread-{index}" for index in range(100)),
            include_children=include_children,
            count="none",
            limit=100,
        )
        assert {thread.thread_id for thread in threads} == (
            {"thread-0", "thread-1"} if include_children else {"thread-0"}
        )
        assert any("SEARCH thread USING INDEX sqlite_autoindex_thread_1 (thread_id=?)" in plan for plan in plans), plans


async def test_waiting_roots_use_partial_index_and_follow_checkpoint_changes(
    tmp_path: Path, migrated_database_template: bytes
) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    async with open_database(path, StorageSettings(data_root=tmp_path)) as database:
        repository = ThreadRepository(database.sessions)
        await repository.create(thread_id="root", configuration=_configuration(), initial_state=_initial())
        plans: list[str] = []

        @event.listens_for(database.engine.sync_engine, "before_cursor_execute")
        def explain(conn: Connection, _cursor, statement: str, parameters, _context, _executemany) -> None:
            if statement.startswith("SELECT thread.thread_id"):
                plans.extend(row[3] for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters))

        async with transaction(database.sessions) as session:
            await session.execute(
                text(
                    "UPDATE thread SET continuation_digest = 'a', read_model_digest = 'a', "
                    "continuation_schema_version = '1', read_model_schema_version = '1', read_model_json = :data"
                ),
                {"data": '{"deferred_requests":{}}'},
            )
        assert await repository.waiting_root_ids() == ("root",)
        assert any("ix_thread_waiting_root" in plan for plan in plans), plans
        async with transaction(database.sessions) as session:
            await session.execute(text("UPDATE thread SET continuation_digest = 'b'"))
        assert not await repository.waiting_root_ids()
        async with transaction(database.sessions) as session:
            await session.execute(text("UPDATE thread SET read_model_digest = 'b', read_model_json = 'broken'"))
        assert not await repository.waiting_root_ids()


async def test_child_activity_seeks_roots_and_uses_covering_index(
    tmp_path: Path, migrated_database_template: bytes
) -> None:
    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    async with open_database(path, settings) as database:
        threads = ThreadRepository(database.sessions)
        executions = ChildExecutionRepository(database.sessions)
        for identity, parent in (
            ("thread-0", None),
            ("thread-1", None),
            ("thread-child", "thread-0"),
            ("thread-grandchild", "thread-child"),
            ("thread-other-child", "thread-0"),
        ):
            await threads.create(
                thread_id=identity, parent_thread_id=parent, configuration=_configuration(), initial_state=_initial()
            )
        composition = ObjectRef(
            object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="a" * 64
        )
        for execution, parent, child in (
            ("exec-z", "thread-0", "thread-child"),
            ("exec-a", "thread-child", "thread-grandchild"),
            ("exec-cancelled", "thread-0", "thread-other-child"),
        ):
            await executions.create(
                execution_id=execution,
                parent_thread_id=parent,
                child_thread_id=child,
                child_run_id=f"run-{child}",
                run_composition=composition,
            )
        await executions.finish(
            execution_id="exec-cancelled", status="cancelled", expected_checkpoint=None, checkpoint=None
        )
        plans: list[str] = []

        @event.listens_for(database.engine.sync_engine, "before_cursor_execute")
        def explain(conn: Connection, _cursor, statement: str, parameters, _context, _executemany) -> None:
            if statement.startswith("WITH RECURSIVE thread_lineage"):
                plans.extend(row[3] for row in conn.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters))

        root_ids = ("thread-0", "thread-child", *(f"thread-{index}" for index in range(1, 99)))
        counts, running = await executions.status_counts_for_roots(root_ids)
        assert counts == {root_id: {} for root_id in root_ids} | {"thread-0": {"running": 2, "cancelled": 1}}
        assert running == dict.fromkeys(root_ids, ()) | {"thread-0": ("exec-a", "exec-z")}
        assert any("SEARCH thread USING INDEX sqlite_autoindex_thread_1 (thread_id=?)" in plan for plan in plans), plans
        assert any(
            "SEARCH child_execution USING COVERING INDEX ix_child_execution_parent_status (parent_thread_id=?)" in plan
            for plan in plans
        ), plans
        assert not any(plan.startswith("SCAN child_execution") for plan in plans), plans


def test_migration_history_clean_upgrade_and_schema_parity(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)

    migrator.verify_history()
    migrator.upgrade()
    migrator.verify_current()

    engine = create_engine(f"sqlite:///{path}")
    try:
        assert set(inspect(engine).get_table_names()) == {
            "accepted_configuration",
            "alembic_version",
            "bot_state",
            "bot_input",
            "bot_message",
            "connector_configuration",
            "connector_state",
            "connector_setup_offer",
            "bot_inbox",
            "bot_note",
            "child_execution",
            "compaction",
            "configuration_source",
            "current_configuration",
            "deleted_thread",
            "display_index",
            "display_sidecar",
            "environment_binding",
            "envd_session_binding",
            "inbox_item",
            "live_transcript_head",
            "mcp_oauth",
            "project_model_preference",
            "coordinator",
            "coordinator_worker",
            "planned_restart",
            "resource_index",
            "share_grant",
            "schedule",
            "schedule_occurrence",
            "thread",
            "thread_configuration",
            "thread_pending_prompt",
            "thread_run",
            "thread_work",
            "tool_execution",
            "thread_usage",
            "thread_usage_entry",
            "usage_fact",
            "usage_model",
            "web_push_key",
            "web_push_subscription",
            "thread_link",
            "webui_draft",
            "webui_new_draft",
        }
        with engine.connect() as connection:
            context = MigrationContext.configure(
                connection,
                opts={"compare_type": True, "compare_server_default": True, "render_as_batch": True},
            )
            metadata = harness_ui_metadata()
            root_index = next(
                index for index in metadata.tables["thread"].indexes if index.name == "ix_thread_root_touched"
            )
            ddl = connection.execute(
                text("SELECT sql FROM sqlite_schema WHERE type = 'index' AND name = :name"),
                {"name": root_index.name},
            ).scalar_one()
            assert " ".join(ddl.split()) == " ".join(
                str(CreateIndex(root_index).compile(dialect=connection.dialect)).split()
            )
            # Alembic cannot compare this index on SQLite; the DDL assertion above covers it.
            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore",
                    message=r"^Skipped unsupported reflection of expression-based index ix_thread_root_touched$",
                    category=SAWarning,
                )
                warnings.filterwarnings(
                    "ignore",
                    message=r"^autogenerate skipping metadata-specified expression-based index 'ix_thread_root_touched'; dialect 'sqlite' under SQLAlchemy",
                    category=UserWarning,
                    module=r"^alembic\.ddl\.impl$",
                )
                assert compare_metadata(context, metadata) == []
    finally:
        engine.dispose()


def test_upgrade_preserves_planned_handoff(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "ba240ec65035"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO planned_restart (singleton_id, payload) VALUES (1, '{}')"))
        migrator.upgrade()
        migrator.verify_current()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT payload FROM planned_restart")).scalar_one() == "{}"
    finally:
        engine.dispose()


def test_deleted_thread_migration_starts_empty_and_downgrade_only_discards_evidence(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "62534972e2d6"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO planned_restart (singleton_id, payload) VALUES (1, '{}')"))
        migrator._run(lambda config: command.upgrade(config, "c3960e3bebe4"), write=True)
        with engine.begin() as connection:
            assert connection.execute(text("SELECT count(*) FROM deleted_thread")).scalar_one() == 0
            connection.execute(text("INSERT INTO deleted_thread (thread_id) VALUES ('thread-deleted')"))
        migrator._run(lambda config: command.downgrade(config, "62534972e2d6"), write=True)
        assert "deleted_thread" not in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT payload FROM planned_restart")).scalar_one() == "{}"
        migrator.upgrade()
        migrator.verify_current()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM deleted_thread")).scalar_one() == 0
    finally:
        engine.dispose()


def test_populated_session_store_upgrade_fails_before_schema_change(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(
        lambda config: command.upgrade(config, "41ec8abea31a"),
        write=True,
    )
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO accepted_configuration "
                    "(source_digest, yaml_digest, document_json, accepted_at) "
                    "VALUES (:source, :yaml, :document, :accepted_at)"
                ).bindparams(bindparam("accepted_at", type_=DateTime())),
                {
                    "source": "1" * 64,
                    "yaml": "2" * 64,
                    "document": "{}",
                    "accepted_at": datetime.now(UTC).replace(tzinfo=None),
                },
            )

        with pytest.raises(RuntimeError, match="cannot be safely converted"):
            migrator.upgrade()

        assert "local_session" in inspect(engine).get_table_names()
        assert "thread" not in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT source_digest FROM accepted_configuration")).scalar_one() == "1" * 64
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "41ec8abea31a"
    finally:
        engine.dispose()


def test_thread_metadata_migration_backfills_existing_rows(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(
        lambda config: command.upgrade(config, "f293cefc6ea1"),
        write=True,
    )
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO thread "
                    "(thread_id, parent_thread_id, title, archived, created_at, updated_at, "
                    "initial_state_schema_version, initial_state_digest, continuation_schema_version, "
                    "continuation_digest) VALUES "
                    "(:thread_id, NULL, :title, 0, :created_at, :updated_at, '1', :digest, NULL, NULL)"
                ).bindparams(
                    bindparam("created_at", type_=DateTime()),
                    bindparam("updated_at", type_=DateTime()),
                ),
                {
                    "thread_id": "thread-existing",
                    "title": "Existing",
                    "created_at": datetime.now(UTC).replace(tzinfo=None),
                    "updated_at": datetime.now(UTC).replace(tzinfo=None),
                    "digest": "1" * 64,
                },
            )
        migrator.upgrade()
        with engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT metadata_version FROM thread WHERE thread_id = 'thread-existing'")
                ).scalar_one()
                == 1
            )
            row = connection.execute(
                text(
                    "SELECT search_text, first_input, latest_reply, activity_at, initial_state_digest FROM thread WHERE thread_id = 'thread-existing'"
                )
            ).one()
            assert row.search_text == "thread-existing\nexisting"
            assert row.first_input == row.latest_reply == ""
            assert row.activity_at is None
            assert row.initial_state_digest == "1" * 64
        migrator.upgrade()
        migrator.verify_current()
    finally:
        engine.dispose()


def test_branch_snapshot_migration_preserves_thread_expression_indexes(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    previous = "7e7dff662336"
    migrator._run(lambda config: command.upgrade(config, previous), write=True)
    engine = create_engine(f"sqlite:///{path}")
    indexes = text(
        "SELECT name, sql FROM sqlite_schema WHERE type = 'index' AND tbl_name IN ('thread', 'thread_link') ORDER BY name"
    )
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE INDEX test_link_label ON thread_link (lower(label))"))
            before = connection.execute(indexes).all()
        assert {"ix_thread_root_touched", "test_link_label"} <= {row.name for row in before}

        snapshot_columns = (("thread", "git_branch_snapshot"), ("thread_link", "status_snapshot_json"))
        migrator._run(lambda config: command.upgrade(config, "e405208f7111"), write=True)
        with engine.connect() as connection:
            assert connection.execute(indexes).all() == before
            for table, column in snapshot_columns:
                assert column in {item["name"] for item in inspect(connection).get_columns(table)}

        migrator._run(lambda config: command.downgrade(config, previous), write=True)
        with engine.connect() as connection:
            assert connection.execute(indexes).all() == before
            for table, column in snapshot_columns:
                assert column not in {item["name"] for item in inspect(connection).get_columns(table)}
    finally:
        engine.dispose()


def test_thread_store_downgrade_is_rejected_before_schema_change(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator.upgrade()

    with pytest.raises(RuntimeError, match="restore a pre-upgrade backup"):
        migrator._run(
            lambda config: command.downgrade(config, "41ec8abea31a"),
            write=True,
        )

    migrator.verify_current()
    engine = create_engine(f"sqlite:///{path}")
    try:
        assert "thread" in inspect(engine).get_table_names()
        assert "local_session" not in inspect(engine).get_table_names()
    finally:
        engine.dispose()


@pytest.mark.parametrize("outcome_json", ["{}", None], ids=["retained-receipt", "no-receipt"])
def test_subagent_outcome_migration_downgrade(tmp_path: Path, outcome_json: str | None) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "3713a42381ef"), write=True)

    def downgrade(config: Config) -> None:
        connection = DatabaseMigrator._connection(config)
        if outcome_json is not None:

            @event.listens_for(connection, "before_cursor_execute")
            def reject_ddl(_conn, _cursor, statement, _parameters, _context, _executemany):
                assert statement.lstrip().split()[0].upper() not in {"ALTER", "CREATE", "DROP"}, statement

        command.downgrade(config, "3641e647c838")

    with closing(sqlite3.connect(path)) as connection:
        with connection:
            connection.executemany(
                "INSERT INTO thread (thread_id, metadata_version, archived, created_at, updated_at, "
                "initial_state_schema_version, initial_state_digest) VALUES (?, 1, 0, '2026-12-20', '2026-12-20', '1', ?)",
                [("parent", "a" * 64), ("child", "b" * 64)],
            )
            connection.execute(
                "INSERT INTO child_execution (execution_id, parent_thread_id, child_thread_id, child_run_id, "
                "segment_index, run_composition_schema_version, run_composition_digest, status, created_at, updated_at, "
                "outcome_json) VALUES ('exec', 'parent', 'child', 'run', 0, '1', ?, 'succeeded', "
                "'2026-12-20', '2026-12-20', ?)",
                ("c" * 64, outcome_json),
            )

        if outcome_json is not None:
            with pytest.raises(RuntimeError, match="restore a pre-upgrade backup"):
                migrator._run(downgrade, write=True)
            assert connection.execute("SELECT outcome_json FROM child_execution").fetchone() == (outcome_json,)
            assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("3713a42381ef",)
        else:
            migrator._run(downgrade, write=True)
            assert connection.execute("SELECT execution_id FROM child_execution").fetchone() == ("exec",)
            assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("3641e647c838",)
        assert ("outcome_json" in {row[1] for row in connection.execute("PRAGMA table_info(child_execution)")}) == (
            outcome_json is not None
        )
        assert (
            "ix_child_execution_detail_expiry"
            in {row[1] for row in connection.execute("PRAGMA index_list(child_execution)")}
        ) == (outcome_json is not None)


def test_migration_verification_rejects_an_unknown_database_revision(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(text("INSERT INTO alembic_version (version_num) VALUES ('unknown')"))
    finally:
        engine.dispose()

    with pytest.raises(DatabaseSchemaError, match="missing required table"):
        DatabaseMigrator(path).verify_current()


async def test_database_startup_uses_lightweight_probe_with_twenty_second_budget(
    tmp_path, monkeypatch, migrated_database_template: bytes
):
    statements = []
    timeouts = []

    def record_statement(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    def record_timeout(seconds):
        timeouts.append(seconds)
        return fail_after(seconds)

    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    monkeypatch.setattr(database_module, "fail_after", record_timeout)
    event.listen(Engine, "before_cursor_execute", record_statement)
    try:
        async with open_database(path, StorageSettings(data_root=tmp_path)):
            pass
    finally:
        event.remove(Engine, "before_cursor_execute", record_statement)

    assert timeouts == [20.0]
    assert "SELECT 1" in statements
    assert not any("quick_check" in statement or "integrity_check" in statement for statement in statements)


async def test_database_check_connection_wait_respects_timeout(
    tmp_path, monkeypatch, migrated_database_template: bytes
):
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    async with open_database(path, StorageSettings(data_root=tmp_path)) as database:

        @asynccontextmanager
        async def blocked_connect(self):
            await sleep_forever()
            yield

        with monkeypatch.context() as patch:
            patch.setattr(AsyncEngine, "connect", blocked_connect)
            with pytest.raises(TimeoutError):
                await check_database(database, timeout_seconds=0.01)

        await check_database(database)


async def test_database_startup_still_rejects_missing_required_schema(tmp_path, migrated_database_template: bytes):
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(path, settings) as database:
        async with database.engine.begin() as connection:
            await connection.execute(text("DROP TABLE project_model_preference"))

    with pytest.raises(StoreIntegrityError) as error:
        async with open_database(path, settings):
            pytest.fail("An incompatible database must not be exposed")

    assert error.value.code == "database_incompatible"
    assert isinstance(error.value.__cause__, DatabaseSchemaError)
    assert "missing required table project_model_preference" in str(error.value.__cause__)


@pytest.mark.parametrize("timeout_seconds", [None, 1.25])
async def test_database_configures_sqlite_and_short_transactions(
    tmp_path: Path, timeout_seconds: float | None, migrated_database_template: bytes
) -> None:
    settings = StorageSettings(data_root=tmp_path)
    if timeout_seconds is not None:
        settings = settings.model_copy(update={"busy_timeout_seconds": timeout_seconds})
    expected_timeout_ms = 30000 if timeout_seconds is None else 1250
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)

    async with open_database(path, settings) as database:
        async with database.engine.connect() as connection:
            assert (await connection.execute(text("PRAGMA journal_mode"))).scalar_one() == "wal"
            assert (await connection.execute(text("PRAGMA foreign_keys"))).scalar_one() == 1
            assert (await connection.execute(text("PRAGMA busy_timeout"))).scalar_one() == expected_timeout_ms
            assert (await connection.execute(text("PRAGMA synchronous"))).scalar_one() == 1

        now = datetime.now(UTC)
        async with transaction(database.sessions) as session:
            session.add(
                AcceptedConfigurationRecord(
                    generation_digest="1" * 64,
                    object_schema_version="1",
                    object_digest="2" * 64,
                    accepted_at=now,
                )
            )

        with pytest.raises(RuntimeError, match="rollback"):
            async with transaction(database.sessions) as session:
                session.add(
                    AcceptedConfigurationRecord(
                        generation_digest="3" * 64,
                        object_schema_version="1",
                        object_digest="4" * 64,
                        accepted_at=now,
                    )
                )
                raise RuntimeError("rollback")

        async with short_session(database.sessions) as session:
            records = tuple((await session.execute(select(AcceptedConfigurationRecord))).scalars())
            assert [record.generation_digest for record in records] == ["1" * 64]
            assert records[0].accepted_at.tzinfo is UTC


def test_mcp_bundle_index_upgrade_preserves_rows(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "11422c5bac45"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO accepted_configuration (generation_digest, object_schema_version, object_digest, accepted_at) "
                    "VALUES (:digest, '1', :digest, :created)"
                ),
                {"digest": "a" * 64, "created": datetime.now(UTC).isoformat()},
            )
            connection.execute(
                text(
                    "INSERT INTO resource_index "
                    "(generation_digest, relative_path, resource_kind, resource_id, name, source_digest, normalized_digest) "
                    "VALUES (:digest, 'mcp/servers.json', 'mcp_server', 'mcp-one', 'One', :digest, :digest)"
                ),
                {"digest": "a" * 64},
            )
        migrator.upgrade()
        migrator.upgrade()
        migrator.verify_current()
        assert inspect(engine).get_pk_constraint("resource_index")["constrained_columns"] == [
            "generation_digest",
            "resource_kind",
            "resource_id",
        ]
        with engine.begin() as connection:
            assert connection.execute(text("SELECT resource_id FROM resource_index")).scalar_one() == "mcp-one"
            connection.execute(
                text(
                    "INSERT INTO resource_index "
                    "(generation_digest, relative_path, resource_kind, resource_id, name, source_digest, normalized_digest) "
                    "VALUES (:digest, 'mcp/servers.json', 'mcp_server', 'mcp-two', 'Two', :digest, :digest)"
                ),
                {"digest": "a" * 64},
            )
        migrator.upgrade()
        migrator.verify_current()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM resource_index")).scalar_one() == 2
    finally:
        engine.dispose()


async def test_project_model_preferences_are_independent_and_last_write_wins(tmp_path: Path) -> None:
    from a13n_harness_ui.storage.repositories import ProjectModelPreferenceRepository

    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    async with open_database(path, settings) as first_db, open_database(path, settings) as second_db:
        first = ProjectModelPreferenceRepository(first_db.sessions)
        second = ProjectModelPreferenceRepository(second_db.sessions)
        await asyncio.gather(first.set("project-a", "model-a"), second.set("project-b", "model-b"))
        assert await first.get("project-b") == "model-b"
        assert await second.get("project-a") == "model-a"
        await second.set("project-a", "model-new")
        assert await first.get("project-a") == "model-new"
        await first.set("project-a", None)
        await first.set("project-a", None)
        assert await second.get("project-a") is None
        assert await second.get("project-b") == "model-b"
    async with open_database(path, settings) as database:
        repository = ProjectModelPreferenceRepository(database.sessions)
        assert await repository.get("project-a") is None
        assert await repository.get("project-b") == "model-b"


def test_project_model_preference_upgrade_preserves_selection(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "a65ad8a5330d"), write=True)
    migrator.upgrade()
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(text("INSERT INTO project_model_preference VALUES ('project-a', 'model-a')"))
        migrator.upgrade()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT model_id FROM project_model_preference")).scalar_one() == "model-a"
        migrator.verify_current()
    finally:
        engine.dispose()


def test_default_model_migration_preserves_populated_configuration(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "768a6a993a59"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO thread (thread_id, title, archived, metadata_version, created_at, updated_at, "
                    "initial_state_schema_version, initial_state_digest) "
                    "VALUES ('thread-existing', 'Existing', 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, '1', :digest)"
                ),
                {"digest": "1" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO thread_configuration (thread_id, version, project_id, agent_source_kind, "
                    "agent_source_id, environment_profile_id, harness_plugin_ids_json, "
                    "environment_run_extension_ids_json, mcp_server_ids_json) "
                    "VALUES ('thread-existing', 3, NULL, 'agent', 'agent-assistant', 'environment-native', '[]', '[]', '[]')"
                )
            )
            before = dict(connection.execute(text("SELECT * FROM thread_configuration")).mappings().one())
        migrator.upgrade()
        with engine.begin() as connection:
            after = dict(connection.execute(text("SELECT * FROM thread_configuration")).mappings().one())
            assert after.pop("default_model_id") is None
            assert after.pop("environment_bindings_json") == "[]"
            assert after.pop("local_roots_json") == "[]"
            assert after.pop("default_environment") is None
            assert after == {
                **before,
                "model_controls_json": "{}",
                "working_directory_mode": "legacy",
                "browser_bindings_json": '["host"]',
                "private_network_access": None,
            }
            assert connection.execute(text("SELECT initial_state_digest FROM thread")).scalar_one() == "1" * 64
            connection.execute(text("UPDATE thread_configuration SET default_model_id = 'model-secondary'"))
        migrator.upgrade()
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT default_model_id FROM thread_configuration")).scalar_one()
                == "model-secondary"
            )
        migrator.verify_current()
    finally:
        engine.dispose()


def test_dynamic_source_blocks_constraint_downgrade_until_removed(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "c3960e3bebe4"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO thread (thread_id, metadata_version, archived, created_at, updated_at, "
                    "initial_state_schema_version, initial_state_digest) "
                    "VALUES ('child', 1, 0, '2026-11-13', '2026-11-13', '1', :digest)"
                ),
                {"digest": "a" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO thread_configuration (thread_id, version, agent_source_kind, agent_source_id, "
                    "environment_profile_id, harness_plugin_ids_json, environment_run_extension_ids_json, mcp_server_ids_json) "
                    "VALUES ('child', 1, 'dynamic', 'dynamic-worker', 'environment-native', '[]', '[]', '[]')"
                )
            )
        with pytest.raises(RuntimeError, match="dynamic child Threads exist"):
            migrator._run(lambda config: command.downgrade(config, "60710c8b48e4"), write=True)
        with engine.begin() as connection:
            connection.execute(text("UPDATE thread_configuration SET agent_source_kind = 'agent'"))
        migrator._run(lambda config: command.downgrade(config, "60710c8b48e4"), write=True)
        migrator.upgrade()
        migrator.verify_current()
    finally:
        engine.dispose()


async def test_concurrent_database_open_serializes_upgrade(tmp_path, monkeypatch):
    from threading import Barrier

    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "c638efeca4ad"), write=True)
    barrier = Barrier(2)
    current_head = migrator._current_head

    def synchronize_probes(connection):
        current = current_head(connection)
        if connection.engine.url.query.get("mode") == "ro":
            barrier.wait(timeout=5)
            assert current == "c638efeca4ad"
        return current

    monkeypatch.setattr(DatabaseMigrator, "_current_head", staticmethod(synchronize_probes))

    async def open_one():
        async with open_database(path, StorageSettings(data_root=tmp_path)) as database:
            await check_database(database)
            async with short_session(database.sessions) as session:
                version = (await session.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
                assert [version] == migrator._heads()

    await asyncio.gather(open_one(), open_one())


def test_migration_rolls_back_stamp_on_foreign_key_violation(tmp_path):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "0d735ebadfef"), write=True)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE migration_parent (id INTEGER PRIMARY KEY)")
        connection.execute("CREATE TABLE migration_child (parent_id INTEGER REFERENCES migration_parent(id))")
        connection.execute("INSERT INTO migration_child VALUES (1)")

    with pytest.raises(DatabaseSchemaError, match="invalid foreign keys"):
        migrator.upgrade()
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == ("0d735ebadfef",)
        assert "ix_tool_execution_expiry" not in {
            row[1] for row in connection.execute("PRAGMA index_list(tool_execution)")
        }


async def test_current_database_opens_while_another_connection_owns_writer(tmp_path):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path, busy_timeout_seconds=0.05)
    DatabaseMigrator(path).upgrade()
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        async with open_database(path, settings):
            assert writer.in_transaction


def test_tool_retention_queries_use_composite_indexes(tmp_path):
    import sqlite3
    from contextlib import closing

    path = tmp_path / "metadata.sqlite3"
    DatabaseMigrator(path).upgrade()
    with closing(sqlite3.connect(path)) as connection:
        expiry = connection.execute(
            "EXPLAIN QUERY PLAN SELECT execution_id FROM tool_execution WHERE expires_at <= ?"
            " AND payload_digest IS NOT NULL ORDER BY expires_at, execution_id LIMIT 100",
            ("2026-01-01",),
        ).fetchall()
        pending = connection.execute(
            "EXPLAIN QUERY PLAN SELECT execution_id FROM tool_execution WHERE completion_state = ?"
            " AND thread_id = ? AND execution_id > ? AND expires_at > ? ORDER BY execution_id LIMIT 100",
            ("pending", "thread-a", "", "2026-01-01"),
        ).fetchall()
        assert any("ix_tool_execution_expiry" in row[3] for row in expiry)
        assert any("ix_tool_execution_pending" in row[3] for row in pending)
        assert "ix_tool_execution_completion_state" not in {
            row[1] for row in connection.execute("PRAGMA index_list(tool_execution)")
        }
