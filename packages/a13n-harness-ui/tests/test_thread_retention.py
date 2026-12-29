"""Thread lifecycle retention against the real SQLite writer and App deletion boundary."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from sys import executable

import pytest
import yaml
from a13n_harness import DeferredToolRequests
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration.models import HarnessUiDocument
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.goal import GoalView
from a13n_harness_ui.restart_models import RestartBatch, RestartResult
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.side import SideRunner
from a13n_harness_ui.storage.contracts import ThreadExecution, ThreadReadModel
from a13n_harness_ui.storage.database import transaction
from a13n_harness_ui.storage.drafts import StoredDraft
from a13n_harness_ui.storage.migration import DatabaseMigrator
from a13n_harness_ui.storage.models import (
    InboxItemRecord,
    PlannedRestartRecord,
    ScheduleRecord,
    ShareGrantRecord,
    ThreadConfigurationRecord,
    ThreadRecord,
    ToolExecutionHeadRecord,
)
from a13n_harness_ui.surfaces import ThreadMetadataMutation, ThreadMetadataPatch
from alembic import command
from anyio import Event, fail_after, run_process
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select, text, update

from .app_test_support import _write_configuration

pytestmark = pytest.mark.usefixtures("migrated_databases")


def _settings(data: Path) -> HarnessUiSettings:
    return HarnessUiSettings(storage=StorageSettings(data_root=data), pricing_auto_update=False)


async def _age(app, identity: str, now: datetime, *, archived: bool = False, **values) -> None:
    old = now - timedelta(days=35)
    defaults = dict(
        created_at=old,
        activity_at=old,
        touched_at=old,
        updated_at=now,
        read_model_json=ThreadReadModel().model_dump_json(),
        archived=archived,
        archived_at=old if archived else None,
    )
    async with transaction(app._store.database.sessions) as session:
        await session.execute(update(ThreadRecord).where(ThreadRecord.thread_id == identity).values(defaults | values))


async def _patch(app, identity: str, **values):
    row = await app._store.threads.get(identity)
    return await app.update_thread_metadata(
        thread_id=identity,
        mutation=ThreadMetadataMutation(expected_version=row.metadata_version, patch=ThreadMetadataPatch(**values)),
    )


@pytest.mark.parametrize("value", [True, False, 0, -1, 1.5, "30", "Never", None])
def test_retention_rejects_non_positive_or_non_strict_values(value):
    for field in ("archive_after_days", "delete_after_archive_days"):
        with pytest.raises(ValidationError):
            HarnessUiDocument.model_validate({"thread_retention": {field: value}})


def test_retention_defaults_and_explicit_never_round_trip():
    assert HarnessUiDocument().thread_retention.model_dump() == {
        "archive_after_days": 30,
        "delete_after_archive_days": 7,
    }
    for field in ("archive_after_days", "delete_after_archive_days"):
        value = HarnessUiDocument.model_validate(yaml.safe_load(f"thread_retention:\n  {field}: never\n"))
        serialized = value.model_dump(mode="json")
        assert serialized["thread_retention"][field] == "never"
        assert HarnessUiDocument.model_validate(serialized) == value


@pytest.mark.anyio
async def test_archive_and_delete_are_two_distinct_boundaries(tmp_path):
    now = datetime.now(UTC)
    root = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root) as app:
        stale = (await app.create_thread(title="Old chat")).thread_id
        recent = (await app.create_thread(title="Recently touched chat")).thread_id
        await _age(app, stale, now)
        await _age(app, recent, now, touched_at=now - timedelta(days=29))
        await app._prune_thread_retention(now=now)
        archived = (await app.get_thread(stale)).thread
        assert archived.archived_at == now
        assert archived.auto_delete_at == now + timedelta(days=7)
        assert not (await app.get_thread(recent)).thread.archived
        archived = await _patch(app, stale, archived=True, title="Renamed in archive")
        assert archived.archived_at == now
        await app._prune_thread_retention(now=now + timedelta(days=6, hours=23))
        assert (await app._store.threads.get(stale)).archived
        await app._prune_thread_retention(now=now + timedelta(days=7))
        assert await app._store.threads.get(stale) is None
        previous = await _patch(app, recent, archived=True)
        restored = await _patch(app, recent, archived=False)
        assert restored.archived_at is None
        assert restored.touched_at == previous.touched_at == now - timedelta(days=29)
        assert restored.activity_at == previous.activity_at
        async with transaction(app._store.database.sessions) as session:
            restored_at = await session.scalar(select(ThreadRecord.restored_at).where(ThreadRecord.thread_id == recent))
        assert restored_at is not None
        await _patch(app, recent, archived=False)
        boundary = restored_at + timedelta(days=30)
        await app._prune_thread_retention(now=boundary - timedelta(seconds=1))
        assert not (await app._store.threads.get(recent)).archived
        await app._prune_thread_retention(now=boundary)
        assert (await app._store.threads.get(recent)).archived_at == boundary


@pytest.mark.anyio
async def test_upgrade_legacy_archive_has_full_grace_even_with_shorter_policy(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    path = data / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "3713a42381ef"), write=True)
    with create_engine(f"sqlite:///{path}").begin() as conn:
        conn.execute(
            text("""INSERT INTO thread (thread_id, metadata_version, archived, created_at, updated_at,
            initial_state_schema_version, initial_state_digest, read_model_json)
            VALUES ('old', 1, 1, '2000-01-01', '2000-01-01', '1', :digest, :model)"""),
            {"digest": "a" * 64, "model": ThreadReadModel().model_dump_json()},
        )
        conn.execute(
            text("""INSERT INTO thread_configuration (thread_id, version, working_directory_mode,
            agent_source_kind, agent_source_id, environment_profile_id, harness_plugin_ids_json,
            environment_run_extension_ids_json, mcp_server_ids_json)
            VALUES ('old', 1, 'custom', 'agent', 'agent-assistant', 'environment-native', '[]', '[]', '[]')""")
        )
    root = _write_configuration(tmp_path)
    with root.open("a") as stream:
        stream.write("thread_retention: {delete_after_archive_days: 1}\n")
    before = datetime.now(UTC).replace(microsecond=0)
    async with open_harness_ui_app(_settings(data), configuration_path=root) as app:
        summary = (await app.get_thread("old")).thread
        assert before <= summary.archived_at <= datetime.now(UTC)
        assert summary.auto_delete_at == summary.archived_at + timedelta(days=7)
        await app._prune_thread_retention(now=summary.archived_at + timedelta(days=6, hours=23))
        assert await app._store.threads.get("old") is not None
        await app._prune_thread_retention(now=summary.archived_at + timedelta(days=7))
        assert await app._store.threads.get("old") is None


@pytest.mark.anyio
@pytest.mark.parametrize("archived", [False, True], ids=["archive", "delete"])
async def test_operational_and_user_protections_apply_to_both_phases(tmp_path, archived):
    now = datetime.now(UTC)
    old = now - timedelta(days=45)
    protections = {
        "missing": {"read_model_json": None},
        "deferred": {"read_model_json": ThreadReadModel(deferred_requests=DeferredToolRequests()).model_dump_json()},
        "goal": {
            "read_model_json": ThreadReadModel(goal=GoalView(objective="Review", status="waiting")).model_dump_json()
        },
        "memory": {"memory_scope": "project:retained"},
        "schedule owned": {"schedule_id": "schedule-owned"},
        "app": {"app_id": "app-test"},
        "star": {"starred": True},
        "pin": {"pinned_at": now},
        "bot": {},
        "live": {},
        "draft": {},
        "inbox": {},
        "share": {},
        "schedule": {},
        "nonterminal": {},
        "undelivered": {},
    }
    configuration = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=configuration) as app:
        identities = {key: (await app.create_thread(title=key)).thread_id for key in (*protections, "control")}
        for key, identity in identities.items():
            await _age(app, identity, now, archived=archived, **protections.get(key, {}))
        await app._store.drafts.save(StoredDraft(identities["draft"], "draft-test", b"draft", b"", old, old))
        async with transaction(app._store.database.sessions) as session:
            for name in ("bot", "live"):
                await session.execute(
                    update(ThreadConfigurationRecord)
                    .where(ThreadConfigurationRecord.thread_id == identities[name])
                    .values(agent_source_kind=name, agent_source_id=name)
                )
            session.add(
                InboxItemRecord(
                    item_id="inbox_test",
                    thread_id=identities["inbox"],
                    tool_call_id="call-1",
                    kind="needs_human",
                    title="Review",
                    message="Wait",
                    created_at=old,
                )
            )
            for name, expiry in [("share", None), ("control", old)]:
                session.add(
                    ShareGrantRecord(
                        share_id=f"share_{name}",
                        scope="thread",
                        target_id=identities[name],
                        permission="view",
                        token_digest="a" * 64,
                        created_at=old,
                        expires_at=expiry,
                    )
                )
            session.add(
                ScheduleRecord(
                    schedule_id="schedule_test",
                    name="Paused",
                    prompt="Wait",
                    target_mode="thread",
                    target_thread_id=identities["schedule"],
                    created_via="webui",
                    rule_kind="once",
                    once_at=now,
                    max_lateness_seconds=60,
                    status="paused",
                    created_at=old,
                    updated_at=old,
                )
            )
            for name, terminal, state in [("nonterminal", False, "waiting"), ("undelivered", True, "pending")]:
                session.add(
                    ToolExecutionHeadRecord(
                        execution_id=f"exec-{name}",
                        thread_id=identities[name],
                        record_json="{}",
                        terminal=terminal,
                        completion_state=state,
                        created_at=old,
                    )
                )
        await app._prune_drafts()
        assert await app._store.drafts.get(identities["draft"]) is not None
        await app._prune_thread_retention(now=now)
        async with transaction(app._store.database.sessions) as session:
            states = dict((await session.execute(select(ThreadRecord.thread_id, ThreadRecord.archived))).all())
        for key in protections:
            assert states[identities[key]] is archived, key
        control = await app._store.threads.get(identities["control"])
        if archived:
            assert control is None
        else:
            assert control.archived_at == now


@pytest.mark.anyio
async def test_whole_family_and_rolling_worker_use_different_clocks(tmp_path):
    now = datetime.now(UTC)
    configuration = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=configuration) as app:
        owner = (await app.create_thread(title="Lead", coordinator=True)).thread_id
        worker = (await app.create_thread(title="Worker", coordinator_thread_id=owner)).thread_id
        await _age(app, owner, now, touched_at=now)
        await _age(app, worker, now)
        async with app._root_runs.reserve_message_edit(owner):
            await app._prune_thread_retention(now=now)
            assert not (await app._store.threads.get(worker)).archived
        await app._prune_thread_retention(now=now)
        assert (await app._store.threads.get(worker)).archived
        await app._prune_thread_retention(now=now + timedelta(days=7))
        assert await app._store.threads.get(worker) is None
        assert await app._store.threads.coordinator_worker_ids(owner) == ()
        assert not (await app._store.threads.get(owner)).archived

        a = (await app.create_thread(coordinator_thread_id=owner)).thread_id
        b = (await app.create_thread(coordinator_thread_id=owner)).thread_id
        for identity in (owner, a, b):
            await _age(app, identity, now)
        await app._store.drafts.save(StoredDraft(b, "draft-test", b"unsent", b"", now, now))
        await app._prune_thread_retention(now=now)
        assert not (await app._store.threads.get(owner)).archived
        assert (await app._store.threads.get(a)).archived
        await app._store.drafts.save(StoredDraft(b, "draft-test", b"", b"", None, now))
        later = now + timedelta(days=1)
        await app._prune_thread_retention(now=later)
        assert (await app._store.threads.get(owner)).archived_at == later
        assert (await app._store.threads.get(b)).archived_at == later
        assert (await app._store.threads.get(a)).archived_at == now
        await app._prune_thread_retention(now=now + timedelta(days=7))
        for identity in (owner, a, b):
            assert await app._store.threads.get(identity) is not None
        await app._prune_thread_retention(now=later + timedelta(days=7))
        for identity in (owner, a, b):
            assert await app._store.threads.get(identity) is None


@pytest.mark.anyio
@pytest.mark.parametrize("archived", [False, True], ids=["archive", "delete"])
async def test_rolling_worker_retention_rechecks_coordinator_execution_saved_by_peer(tmp_path, archived):
    now = datetime.now(UTC)
    configuration = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with (
        open_harness_ui_app(settings, configuration_path=configuration) as app,
        open_harness_ui_app(settings, configuration_path=configuration) as peer,
    ):
        owner = (await app.create_thread(coordinator=True)).thread_id
        worker = (await app.create_thread(coordinator_thread_id=owner)).thread_id
        await _age(app, owner, now, touched_at=now)
        await _age(app, worker, now, archived=archived)
        source = await app._configurations.current()
        repository = app._store.retention
        sweep = await repository.sweep(source.source_digest, source.document.thread_retention, now)
        (plan,) = await repository.plans(sweep, (worker,))
        execution = ThreadExecution(execution_id="peer-activity", status="preparing", submitted_at=now)
        for status in ("preparing", "running"):
            assert await peer._store.threads.save_execution(owner, execution.model_copy(update={"status": status}))
            assert not await app._root_runs.active_thread_ids()
            assert await repository.plans(sweep, (worker,)) == ()
            with pytest.raises(StoreConflictError, match="eligibility changed"):
                if archived:
                    await app.delete_thread(
                        thread_id=worker, expected_version=plan.versions[0][1], retention=(sweep, plan)
                    )
                else:
                    await app._archive_for_retention(sweep, plan)
            assert (await app._store.threads.get(worker)).archived is archived

        assert await peer._store.threads.save_execution(
            owner, execution.model_copy(update={"status": "completed", "completed_at": now})
        )
        await app._prune_thread_retention(now=now)
        result = await app._store.threads.get(worker)
        if archived:
            assert result is None
        else:
            assert result is not None and result.archived_at == now
        assert not (await app._store.threads.get(owner)).archived


@pytest.mark.anyio
async def test_accepted_generation_and_protections_rechecked_in_writer(tmp_path):
    now = datetime.now(UTC)
    root = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with (
        open_harness_ui_app(settings, configuration_path=root) as app,
        open_harness_ui_app(settings, configuration_path=root) as peer,
    ):
        identity = (await app.create_thread()).thread_id
        await _age(app, identity, now)
        source = await app._configurations.current()
        stale = await app._store.retention.sweep(source.source_digest, source.document.thread_retention, now)
        (plan,) = await app._store.retention.plans(stale, (identity,))
        with root.open("a") as stream:
            stream.write("thread_retention: {archive_after_days: never}\n")
        await peer.reload_configuration()
        with pytest.raises(StoreConflictError, match="eligibility changed"):
            await app._archive_for_retention(stale, plan)
        await app._prune_thread_retention(now=now)
        assert not (await app._store.threads.get(identity)).archived

        await _age(app, identity, now, archived=True)
        source = await app._configurations.current()
        sweep = await app._store.retention.sweep(source.source_digest, source.document.thread_retention, now)
        (plan,) = await app._store.retention.plans(sweep, (identity,))
        await peer._store.drafts.save(StoredDraft(identity, "draft-test", b"unsent", b"", now, now))
        with pytest.raises(StoreConflictError, match="eligibility changed"):
            await app.delete_thread(thread_id=identity, expected_version=plan.versions[0][1], retention=(sweep, plan))
        assert (await app._store.threads.get(identity)).archived


@pytest.mark.anyio
async def test_cross_process_touch_invalidates_archive_plan_without_metadata_change(tmp_path):
    data = tmp_path / "data"
    configuration = _write_configuration(tmp_path)
    now = datetime.now(UTC)
    async with open_harness_ui_app(_settings(data), configuration_path=configuration) as app:
        identity = (await app.create_thread()).thread_id
        await _age(app, identity, now)
        source = await app._configurations.current()
        sweep = await app._store.retention.sweep(source.source_digest, source.document.thread_retention, now)
        (plan,) = await app._store.retention.plans(sweep, (identity,))
        script = """
import sqlite3
import sys
with sqlite3.connect(sys.argv[1]) as connection:
    connection.execute("UPDATE thread SET touched_at = ? WHERE thread_id = ?", (sys.argv[3], sys.argv[2]))
"""
        with fail_after(10):
            await run_process(
                [
                    executable,
                    "-c",
                    script,
                    str(data / "metadata.sqlite3"),
                    identity,
                    now.replace(tzinfo=None).isoformat(" ", timespec="microseconds"),
                ]
            )
        with pytest.raises(StoreConflictError, match="eligibility changed"):
            await app._archive_for_retention(sweep, plan)
        thread = await app._store.threads.get(identity)
        assert not thread.archived and thread.metadata_version == plan.versions[0][1]


@pytest.mark.anyio
async def test_retention_prefilters_recent_and_protected_rows_and_batches_eligibility(tmp_path):
    now = datetime.now(UTC)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        eligible = tuple([(await app.create_thread()).thread_id for _ in range(8)])
        for identity in eligible:
            await _age(app, identity, now)
        pinned = (await app.create_thread()).thread_id
        recent = (await app.create_thread()).thread_id
        await _age(app, pinned, now, pinned_at=now)
        await _age(app, recent, now, touched_at=now)

        source = await app._configurations.current()
        retention = app._store.retention
        sweep = await retention.sweep(source.source_digest, source.document.thread_retention, now)
        small = await retention.candidates(sweep, after="", limit=3)
        rest = await retention.candidates(sweep, after=small[-1][0])
        assert len(small) == 3 and {identity for _, identity in (*small, *rest)} == set(eligible)

        statements: list[str] = []
        engine = app._store.database.engine.sync_engine

        def record(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            single = await retention.plans(sweep, eligible[:1])
            queries_per_page = len(statements)
            statements.clear()
            all_plans = await retention.plans(sweep, eligible)
            assert len(single) == 1 and len(all_plans) == len(eligible)
            assert 0 < len(statements) == queries_per_page
        finally:
            event.remove(engine, "before_cursor_execute", record)


@pytest.mark.anyio
async def test_archive_batches_family_update_without_refreshing_existing_archive(tmp_path):
    now = datetime.now(UTC)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        solo = (await app.create_thread()).thread_id
        owner = (await app.create_thread(coordinator=True)).thread_id
        workers = [(await app.create_thread(coordinator_thread_id=owner)).thread_id for _ in range(16)]
        already_archived, *open_workers = workers
        for identity in (solo, owner, *open_workers):
            await _age(app, identity, now)
        await _age(app, already_archived, now, archived=True)
        source = await app._configurations.current()
        repository = app._store.retention
        sweep = await repository.sweep(source.source_digest, source.document.thread_retention, now)
        single, family = await repository.plans(sweep, (solo, owner))
        statements: list[str] = []
        engine = app._store.database.writer_engine

        def record(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", record)
        try:
            assert await repository.archive(sweep, single, busy=frozenset(), active_children=frozenset()) == (solo,)
            queries_for_one = len(statements)
            statements.clear()
            affected = await repository.archive(sweep, family, busy=frozenset(), active_children=frozenset())
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert set(affected) == {owner, *open_workers}
        assert 0 < len(statements) == queries_for_one
        assert sum(statement.startswith("UPDATE thread SET") for statement in statements) == 1
        untouched = await app._store.threads.get(already_archived)
        assert untouched.archived_at == now - timedelta(days=35)
        assert untouched.metadata_version == dict(family.versions)[already_archived]


@pytest.mark.anyio
async def test_changed_restart_snapshot_is_rechecked_and_protects_the_next_sweep(tmp_path):
    now = datetime.now(UTC)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        identity = (await app.create_thread()).thread_id
        await _age(app, identity, now)
        source = await app._configurations.current()
        sweep = await app._store.retention.sweep(source.source_digest, source.document.thread_retention, now)
        (plan,) = await app._store.retention.plans(sweep, (identity,))
        batch = RestartBatch(
            batch_id="restart-test", state="consumed", results=(RestartResult(thread_id=identity, state="restoring"),)
        )
        async with transaction(app._store.database.sessions) as session:
            session.add(PlannedRestartRecord(singleton_id=1, payload=batch.model_dump_json()))
        with pytest.raises(StoreConflictError, match="eligibility changed"):
            await app._archive_for_retention(sweep, plan)
        await app._prune_thread_retention(now=now)
        assert not (await app._store.threads.get(identity)).archived


@pytest.mark.anyio
async def test_active_side_turn_blocks_archive_until_it_settles(tmp_path, monkeypatch):
    now = datetime.now(UTC)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        identity = (await app.create_thread()).thread_id
        await _age(app, identity, now)
        entered, release = Event(), Event()

        async def side_factory(_thread, _idle_acp_source):
            async def prepare(_side):
                async def send(_question, _emit):
                    entered.set()
                    await release.wait()

                return SideRunner(send=send)

            return prepare

        monkeypatch.setattr(app._root_executor, "side_runner_factory", side_factory)
        with fail_after(10):
            side = await app.open_side(identity, "A temporary question")
            await entered.wait()
            await app._prune_thread_retention(now=now)
            assert not (await app._store.threads.get(identity)).archived
            release.set()
            async with app._sides.subscribe(identity) as (initial, events):
                if initial.side.turn_id is not None:
                    assert (await events.get()).side.turn_id is None
        assert side.side.side_id == initial.side.side_id
        await app._prune_thread_retention(now=now)
        assert (await app._store.threads.get(identity)).archived


@pytest.mark.anyio
async def test_deleted_files_retry_leaves_forks_and_symlink_targets(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    now = datetime.now(UTC)
    project_file = tmp_path / "workspace" / "keep.txt"
    project_file.write_text("keep")
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=configuration) as app:
        identity = (await app.create_thread()).thread_id
        fork = (await app.create_thread()).thread_id
        folder = await app._thread_files.touch(identity)
        fork_folder = await app._thread_files.touch(fork)
        (fork_folder / "keep.txt").write_text("independent")
        (folder / "project").symlink_to(project_file.parent, target_is_directory=True)
        await _age(app, identity, now, archived=True)
        with monkeypatch.context() as patch:

            async def unavailable(_):
                return False

            patch.setattr(app._thread_files, "remove", unavailable)
            await app._prune_thread_retention(now=now)
        assert await app._store.threads.get(identity) is None
        assert folder.exists()
        assert await app._store.retention.pending_file_cleanup(after="") == (identity,)
        await app._retry_deleted_thread_files()
        await app._retry_deleted_thread_files()
        assert not folder.exists()
        assert await app._store.retention.pending_file_cleanup(after="") == ()
        assert project_file.read_text() == "keep"
        assert (fork_folder / "keep.txt").read_text() == "independent"
