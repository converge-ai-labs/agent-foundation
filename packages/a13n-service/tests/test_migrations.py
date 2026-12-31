"""The generated revisions build exactly the schema the tests use: tables, rules and all."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from a13n_harness.pricing import ModelPricingEntry as HarnessModelPricingEntry
from a13n_service.distribution import OSS, Distribution
from a13n_service.migrations.runner import check, heads, migration_connection, upgrade
from a13n_service.resources.models.schemas import ModelPricingEntry
from a13n_service.settings import Database
from alembic import command
from sqlalchemy import MetaData, create_engine, text
from sqlalchemy.exc import DBAPIError

from .conftest import pause_sweeps

# SQLAlchemy 2.1 reflects PostgreSQL NOT VALID CHECK options as a dictionary
# that its generic CheckConstraint constructor cannot consume. This is an
# Alembic reflection warning, not schema drift; RULES compares CHECK SQL directly.
REFLECT_NOT_VALID_CHECK = pytest.mark.filterwarnings(
    "ignore:^Can't validate argument 'dialect_options'; can't locate any SQLAlchemy dialect named 'dialect'$"
    ":sqlalchemy.exc.SAWarning:env_py"
)
pytestmark = REFLECT_NOT_VALID_CHECK

RULES = """
SELECT 'function', p.proname, regexp_replace(pg_get_functiondef(p.oid), '\\s+', ' ', 'g')
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'
UNION ALL
SELECT 'trigger', t.tgname || ' ON ' || t.tgrelid::regclass::text, pg_get_triggerdef(t.oid)
FROM pg_trigger t WHERE NOT t.tgisinternal
UNION ALL
SELECT 'check', c.conname || ' ON ' || c.conrelid::regclass::text,
       regexp_replace(pg_get_constraintdef(c.oid), ' NOT VALID$', '')
FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace WHERE n.nspname = 'public' AND c.contype = 'c'
ORDER BY 1, 2
"""

# Everything a revision can leave in the schema besides its CHECKs, which go with their tables.
OBJECTS = """
SELECT 'relation', c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
UNION ALL
SELECT 'function', p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'
UNION ALL
SELECT 'trigger', t.tgname FROM pg_trigger t WHERE NOT t.tgisinternal
UNION ALL
SELECT 'type', t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
WHERE n.nspname = 'public' AND t.typtype IN ('e', 'd', 'r', 'm')
ORDER BY 1, 2
"""


def rows(database: Database, query: str) -> list[tuple[str, ...]]:
    engine = create_engine(database.url.get_secret_value())
    try:
        with engine.connect() as connection:
            return [tuple(row) for row in connection.execute(text(query))]
    finally:
        engine.dispose()


def test_migration_connection_assembles_schema_once(empty_database: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"metadata": 0, "rules": 0}
    metadata = Distribution.metadata
    table_rules = Distribution.table_rules

    def counted_metadata(distribution: Distribution) -> MetaData:
        calls["metadata"] += 1
        return metadata(distribution)

    def counted_rules(distribution: Distribution) -> dict[str, list[str]]:
        calls["rules"] += 1
        return table_rules(distribution)

    monkeypatch.setattr(Distribution, "metadata", counted_metadata)
    monkeypatch.setattr(Distribution, "table_rules", counted_rules)
    with migration_connection(empty_database, OSS) as config:
        assert config.attributes["connection"].scalar(text("SELECT 1")) == 1
        assert set(config.attributes["metadata"].tables) == {row.__table__.key for row in OSS.tables}
        assert config.attributes["rules"] == table_rules(OSS)
    assert calls == {"metadata": 1, "rules": 1}


def test_revisions_match_metadata_and_rules(empty_database: Database, database: Database) -> None:
    upgrade(empty_database, OSS)
    # Alembic compares tables, columns, indexes and keys; rules and CHECK expressions are compared directly.
    check(empty_database, OSS)
    migrated = rows(empty_database, RULES)
    assert migrated == rows(database, RULES)
    assert len(migrated) >= len(OSS.rules())
    # Preserve the migration's policy of adding the relaxed CHECK without scanning the table.
    assert rows(
        empty_database,
        "SELECT convalidated FROM pg_constraint "
        "WHERE conname = 'ck_inbox_entries_kind' AND conrelid = 'inbox_entries'::regclass",
    ) == [(False,)]


def test_revisions_downgrade_to_an_empty_schema_and_upgrade_again(database: Database) -> None:
    with migration_connection(database, OSS) as config:
        command.downgrade(config, "base")
    # Only Alembic's own version table survives.
    assert rows(database, OBJECTS) == [("relation", "alembic_version")]
    upgrade(database, OSS)
    check(database, OSS)


def test_invite_links_migration_leaves_email_invitations_in_place(database: Database) -> None:
    tables = "SELECT to_regclass('invite_links')::text, to_regclass('invitations')::text"
    with migration_connection(database, OSS) as config:
        command.downgrade(config, "e098f5597208")
    assert rows(database, tables) == [(None, "invitations")]
    upgrade(database, OSS)
    assert rows(database, tables) == [("invite_links", "invitations")]


@pytest.mark.anyio
async def test_environment_downgrade_preserves_instance_policy(service):
    from .environments_support import reserve, with_fake_providers

    await pause_sweeps(service)
    env = await with_fake_providers(service)
    instance = await reserve(env, env.template["id"], idle_policy={"delete_after_seconds": None})
    database = service.runtime.settings.database
    with (
        pytest.raises(DBAPIError, match="Cannot downgrade with inline environments, idle overrides"),
        migration_connection(database, OSS) as config,
    ):
        command.downgrade(config, "22283de0b1b6")
    check(database, OSS)
    current = await env.client.get(f"/api/v1/environments/{instance['id']}")
    assert current.status_code == 200, current.text
    assert current.json()["idle_policy"] == {"stop_after_seconds": 1800, "delete_after_seconds": None}


def test_run_usage_index_retries_after_invalid_concurrent_build(database: Database) -> None:
    with migration_connection(database, OSS) as config:
        command.downgrade(config, "48a66dd56558")
        # The build committed but the process stopped before stamping the revision.
        command.stamp(config, "a9a9c6399e27")
        connection = config.attributes["connection"]
        connection.execute(
            text("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'ix_runs_workspace_started'::regclass")
        )
        connection.commit()
    upgrade(database, OSS)
    check(database, OSS)
    assert rows(
        database, "SELECT indisvalid::text FROM pg_index WHERE indexrelid = 'ix_runs_workspace_started'::regclass"
    ) == [("true",)]


def test_child_message_upgrade_retries_after_conflicting_lock(database: Database) -> None:
    fast = database.model_copy(update={"migration_lock_timeout": 1})
    previous = "9d1cfd9c1a34"
    with migration_connection(fast, OSS) as config:
        command.downgrade(config, previous)
    before = rows(fast, RULES)
    engine = create_engine(fast.url.get_secret_value())
    try:
        with engine.begin() as writer:
            writer.execute(text("LOCK TABLE runs IN ROW EXCLUSIVE MODE"))
            with pytest.raises(DBAPIError) as busy:
                upgrade(fast, OSS)
            assert getattr(busy.value.orig, "sqlstate", None) == "55P03"
            assert rows(fast, "SELECT version_num FROM alembic_version") == [(previous,)]
            assert rows(fast, RULES) == before
    finally:
        engine.dispose()
    upgrade(fast, OSS)
    assert rows(fast, "SELECT version_num FROM alembic_version") == [(head,) for head in heads(OSS)]
    check(fast, OSS)


def test_external_execution_upgrade_retries_after_conflicting_lock(database: Database) -> None:
    fast = database.model_copy(update={"migration_lock_timeout": 1})
    previous = "7b456cc87182"
    with migration_connection(fast, OSS) as config:
        command.downgrade(config, previous)
    columns = (
        "SELECT column_name, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'tool_executions' AND column_name IN "
        "('external', 'lease_expires_at', 'lease_token_hash', 'worker_id') ORDER BY column_name"
    )
    worker_columns = ["lease_expires_at", "lease_token_hash", "worker_id"]
    engine = create_engine(fast.url.get_secret_value())
    try:
        with engine.begin() as writer:
            writer.execute(text("LOCK TABLE tool_executions IN ROW EXCLUSIVE MODE"))
            with pytest.raises(DBAPIError) as busy:
                upgrade(fast, OSS)
            assert getattr(busy.value.orig, "sqlstate", None) == "55P03"
            assert rows(fast, "SELECT version_num FROM alembic_version") == [(previous,)]
            assert rows(fast, columns) == [(name, "NO") for name in worker_columns]
    finally:
        engine.dispose()
    upgrade(fast, OSS)
    assert rows(fast, columns) == [(name, "YES") for name in ["external", *worker_columns]]
    assert rows(
        fast,
        "SELECT convalidated FROM pg_constraint WHERE conname = 'ck_tool_executions_authority'",
    ) == [(False,)]
    assert rows(fast, "SELECT version_num FROM alembic_version") == [(head,) for head in heads(OSS)]
    check(fast, OSS)


def test_run_usage_index_build_allows_run_writers(database: Database) -> None:
    with migration_connection(database, OSS) as config:
        command.downgrade(config, "a9a9c6399e27")
    engine = create_engine(database.url.get_secret_value())
    try:
        with ThreadPoolExecutor(max_workers=1) as pool, engine.connect() as writer:
            transaction = writer.begin()
            writer.execute(text("LOCK TABLE runs IN ROW EXCLUSIVE MODE"))
            future = pool.submit(upgrade, database, OSS)
            try:
                with engine.connect() as probe:
                    deadline = time.monotonic() + 10
                    while not probe.scalar(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity"
                            " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                            " AND query LIKE 'CREATE INDEX CONCURRENTLY%ix_runs_workspace_started%')"
                        )
                    ):
                        probe.rollback()
                        if future.done():
                            future.result()
                            pytest.fail("Index creation did not wait for the existing writer")
                        assert time.monotonic() < deadline, "Index build did not start"
                        time.sleep(0.01)
                    # The build waits for the old writer, but permits a new write lock.
                    probe.execute(text("SET LOCAL lock_timeout = '1s'"))
                    probe.execute(text("LOCK TABLE runs IN ROW EXCLUSIVE MODE"))
                    probe.rollback()
            finally:
                transaction.rollback()
            future.result(timeout=10)
    finally:
        engine.dispose()
    check(database, OSS)


@pytest.mark.anyio
async def test_session_binding_cutover_preserves_views_and_history(service, scripted_model, runs_kit):
    from .environments_support import reserve, with_fake_providers

    await pause_sweeps(service)
    env = await with_fake_providers(service)
    environment_id = (await reserve(env, env.template["id"]))["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.say("History survives the cutover.")
    submitted = await runs_kit.start_thread(
        service,
        agent,
        "Keep history",
        environments=[{"name": "workspace", "environment_id": environment_id}],
    )
    await (await runs_kit.attempt(service))
    initial = await runs_kit.get_run(service, submitted["run"]["id"])
    assert initial["status"] == "completed", str(initial)
    database = service.runtime.settings.database
    with migration_connection(database, OSS) as config:
        connection = config.attributes["connection"]
        # This fixture stands in for data written by the pre-snapshot build.
        connection.execute(text("UPDATE environments SET accepted_recipe = NULL"))
        connection.commit()
        command.downgrade(config, "f6f3e4930b08")
        connection.execute(
            text('UPDATE thread_execution_contexts SET sessions = \'{"old-view-hash": {"session_id": "old"}}\'::jsonb')
        )
        connection.commit()
    thread_id = submitted["thread"]["id"]
    history_query = f"SELECT message_history::text, version::text, updated_at::text FROM threads WHERE id='{thread_id}'"
    runs_query = f"SELECT (to_jsonb(runs) - ARRAY['app_activation', 'app_id', 'app_context', 'trigger_app_id', 'browser_bindings'])::text FROM runs WHERE thread_id='{thread_id}' ORDER BY id"
    mounts_query = "SELECT thread_id, environment_id, name, working_directory, permission_ceiling::text, created_at::text FROM thread_environments"
    before = [rows(database, query) for query in (history_query, runs_query, mounts_query)]
    upgrade(database, OSS)
    assert [rows(database, query) for query in (history_query, runs_query, mounts_query)] == before
    assert rows(database, "SELECT name, configuration::text, version::text, head FROM thread_session_bindings") == [
        ("default", "{}", "1", None)
    ]
    assert rows(database, "SELECT worker_id FROM thread_execution_contexts") == [(None,)]
    check(database, OSS)
    scripted_model.say("A fresh admission works.")
    response = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "Continue"))
    assert response.status_code == 201, response.text
    await (await runs_kit.attempt(service))
    assert (await runs_kit.get_run(service, response.json()["run"]["id"]))["status"] == "completed"


@pytest.mark.anyio
async def test_inbox_input_rename_preserves_data_replay_and_guards(service, scripted_model, runs_kit):
    import hashlib

    from a13n_service.runs.schemas import NewThread, canonical_json

    await pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    body = runs_kit.message(agent, "Keep the submitted input")
    key = runs_kit.fresh_key()
    uri = f"{service.api}/threads"
    created = await service.client.post(uri, json=body, headers=key)
    assert created.status_code == 201, created.text
    thread_id = created.json()["thread"]["id"]
    entry_id = created.json()["entry"]["id"]
    scripted_model.say("Done")
    await (await runs_kit.attempt(service))
    queued = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "Keep the assigned input"))
    assert queued.status_code == 201, queued.text
    assigned_id = queued.json()["entry"]["id"]

    database = service.runtime.settings.database
    rules_before = rows(database, RULES)

    def contents(column):
        return rows(
            database,
            f"SELECT id, {column}::text, status, request_key, request_digest "
            f"FROM inbox_entries WHERE thread_id = '{thread_id}' ORDER BY position",
        )

    def guards(connection, column):
        for identifier, status in ((entry_id, "settled"), (assigned_id, "assigned")):
            with pytest.raises(DBAPIError, match=f"{status} entries are immutable"), connection.begin_nested():
                connection.execute(
                    text(f"UPDATE inbox_entries SET {column} = '{{}}'::jsonb WHERE id = :id"),
                    {"id": identifier},
                )
        connection.commit()

    before = contents("input")
    assert [row[2] for row in before] == ["consumed", "assigned"]
    legacy = NewThread.model_validate(body).model_dump(mode="json")
    legacy["payload"] = legacy.pop("input")
    assert (
        before[0][-1]
        == hashlib.sha256(canonical_json(["thread", created.json()["thread"]["workspace_id"], legacy])).hexdigest()
    )
    with migration_connection(database, OSS) as config:
        command.downgrade(config, "73ac7d2678e2")
        assert contents("payload") == before
        guards(config.attributes["connection"], "payload")
    upgrade(database, OSS)
    assert contents("input") == before and rows(database, RULES) == rules_before
    with migration_connection(database, OSS) as config:
        guards(config.attributes["connection"], "input")
    replay = await service.client.post(uri, json=body, headers=key)
    assert replay.status_code == 200, replay.text
    assert replay.json()["entry"]["input"] == body["input"]
    assert replay.json()["entry"]["id"] == entry_id


@pytest.mark.anyio
async def test_catalog_pricing_revision_backfills_existing_models_and_validates_constraint(service):
    from .test_models import manual, post, price, provider

    await pause_sweeps(service)
    pg = service.runtime.settings.database
    metered = await provider(service)
    ollama = await post(
        service,
        "/model-providers",
        {"type": "ollama", "name": "Ollama", "config": {"base_url": "https://ollama.example/v1"}},
    )
    removed = await provider(service, name="Extension")
    custom = await post(service, "/models", {**manual(metered["id"], "fixed"), "pricing": price("source")})
    await post(service, "/models", manual(metered["id"], "metered"))
    await post(service, "/models", manual(ollama["id"], "local", model_api="ollama.chat_completions"))
    await post(service, "/models", manual(removed["id"], "extension"))
    engine = create_engine(pg.url.get_secret_value())
    try:
        # Model the pre-cutover schema and a provider type that the current distribution no longer has.
        with migration_connection(pg, OSS) as config:
            command.downgrade(config, "179040f25bf8")
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE model_providers SET type = 'old_extension' WHERE id = :id"), {"id": removed["id"]}
            )
        upgrade(pg, OSS)
        check(pg, OSS)
        with engine.connect() as connection:
            assert list(connection.execute(text("SELECT key, pricing_mode FROM models ORDER BY key"))) == [
                ("extension", "none"),
                ("fixed", "custom"),
                ("local", "none"),
                ("metered", "catalog"),
            ]
            stored = connection.scalar(text("SELECT pricing FROM models WHERE key = 'fixed'"))
            assert "context_window" in stored and "context_window_tokens" not in stored
            public = ModelPricingEntry.from_pricing(HarnessModelPricingEntry.model_validate(stored))
            assert public is not None and public.model_dump(mode="json") == custom["pricing"]
            assert connection.scalar(
                text("SELECT convalidated FROM pg_constraint WHERE conname = 'ck_models_pricing_mode'")
            )
            assert (
                connection.scalar(
                    text(
                        "SELECT column_default FROM information_schema.columns WHERE table_name = 'models' AND column_name = 'pricing_mode'"
                    )
                )
                is None
            )
        for change in ("pricing = NULL", "pricing_mode = 'none'", "pricing_mode = 'unknown'"):
            with pytest.raises(DBAPIError, match="ck_models_pricing_mode"), engine.begin() as connection:
                connection.execute(text(f"UPDATE models SET {change} WHERE key = 'fixed'"))
        with pytest.raises(DBAPIError, match="ck_models_pricing_mode"), engine.begin() as connection:
            connection.execute(text("UPDATE models SET pricing_mode = 'custom' WHERE key = 'metered'"))
    finally:
        engine.dispose()


@pytest.mark.anyio
async def test_ordered_browser_migration_retains_legacy_waiting_and_completed_runs(service, scripted_model, runs_kit):
    from .test_browsers import setup

    _, browser = await setup(service, runs_kit)
    model = await runs_kit.create_model(service, scripted_model)
    subjects = {}
    for waiting in (False, True):
        agent = await runs_kit.add_agent(service, f"legacy {waiting}", model, user_questions=waiting)
        submitted = await runs_kit.start_thread(service, agent, "Keep legacy browser")
        run_id = submitted["run"]["id"]
        thread_id = submitted["thread"]["id"]
        if waiting:
            scripted_model.call("ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="call_question")
        else:
            scripted_model.say("Done")
        await (await runs_kit.attempt(service))
        subjects["waiting" if waiting else "completed"] = (run_id, thread_id)
    database = service.runtime.settings.database
    with migration_connection(database, OSS) as config:
        command.downgrade(config, "b684f589e53b")
        connection = config.attributes["connection"]
        params = [
            {"workspace": browser["workspace_id"], "thread": thread_id, "browser": browser["id"], "run": run_id}
            for run_id, thread_id in subjects.values()
        ]
        connection.execute(
            text(
                "INSERT INTO thread_browsers (workspace_id, thread_id, browser_id, tab_access, preparation) "
                "VALUES (:workspace, :thread, :browser, 'global', 'first_use')"
            ),
            params,
        )
        # Set up a historical snapshot in a Run whose status is already waiting or sealed.
        connection.execute(text("ALTER TABLE runs DISABLE TRIGGER guard_run"))
        connection.execute(
            text(
                "UPDATE runs SET browser_binding = jsonb_build_object("
                "'browser_id', CAST(:browser AS text), 'tab_access', 'global', "
                "'preparation', 'first_use') WHERE id=:run"
            ),
            params,
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        connection.execute(text("ALTER TABLE runs ENABLE TRIGGER guard_run"))
        connection.commit()
    snapshots = {
        status: f"SELECT browser_binding::text, version::text, updated_at::text FROM runs WHERE id='{run_id}'"
        for status, (run_id, _) in subjects.items()
    }
    before = {status: rows(database, query) for status, query in snapshots.items()}
    upgrade(database, OSS)
    assert {status: rows(database, query) for status, query in snapshots.items()} == before
    expected = {"browser_id": browser["id"], "tab_access": "global", "preparation": "first_use"}
    for status, (run_id, thread_id) in subjects.items():
        assert rows(database, f"SELECT position::text FROM thread_browsers WHERE thread_id='{thread_id}'") == [("0",)]
        result = await runs_kit.get_run(service, run_id)
        assert result["status"] == status
        assert result["browser_bindings"] == [expected] and result["browser_binding"] == expected
        thread = await service.client.get(f"{service.api}/threads/{thread_id}/browsers")
        assert thread.json() == {"items": [expected]}


@pytest.mark.anyio
@pytest.mark.parametrize("source", ["schedule", "occurrence"])
async def test_ordered_browser_downgrade_rejects_plural_schedule_snapshots(service, scripted_model, runs_kit, source):
    from .test_browsers import setup
    from .test_schedule_dispatch import trigger

    _, browser = await setup(service, runs_kit)
    agent = await runs_kit.create_agent(service, scripted_model)
    response = await service.client.post(
        f"{service.api}/schedules",
        json={
            "name": "Ordered browser migration",
            "target": {"mode": "new_thread"},
            "schedule": {"expression": "0 9 * * *", "timezone": "UTC"},
            "invocation": {
                "agent_id": agent["id"],
                "agent_revision_id": None,
                "payload": {"content": [{"type": "text", "text": "Report today"}]},
                "browser_bindings": [{"browser_id": browser["id"], "tab_access": "thread"}],
            },
        },
        headers=runs_kit.fresh_key(),
    )
    assert response.status_code == 201, response.text
    schedule = response.json()
    database = service.runtime.settings.database
    if source == "occurrence":
        item = await trigger(service, schedule, runs_kit)
        with migration_connection(database, OSS) as config:
            connection = config.attributes["connection"]
            assert connection.scalar(
                text("SELECT snapshot->'invocation' ? 'browser_bindings' FROM schedule_occurrences WHERE id=:id"),
                {"id": item["id"]},
            )
            connection.execute(
                text("UPDATE schedules SET invocation = invocation - 'browser_bindings' WHERE id=:id"),
                {"id": schedule["id"]},
            )
            connection.commit()
    head_query = "SELECT version_num FROM alembic_version"
    before = rows(database, head_query)
    with migration_connection(database, OSS) as config:
        with pytest.raises(DBAPIError, match="Cannot downgrade with ordered browser bindings"):
            command.downgrade(config, "b684f589e53b")
        config.attributes["connection"].rollback()
    assert rows(database, head_query) == before
