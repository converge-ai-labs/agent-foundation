import pytest
from a13n_harness_ui.storage.migration import DatabaseMigrator
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError


def test_model_controls_forward_upgrade_preserves_saved_configuration_and_capture(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "b14da6c7d442"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO thread (thread_id, metadata_version, archived, created_at, updated_at, "
                    "initial_state_schema_version, initial_state_digest, continuation_schema_version, continuation_digest) "
                    "VALUES ('saved', 2, 0, '2026-01-01', '2026-01-01', '1', :initial, '1', :continuation)"
                ),
                {"initial": "a" * 64, "continuation": "b" * 64},
            )
            connection.execute(
                text(
                    "INSERT INTO thread_configuration (thread_id, version, agent_source_kind, agent_source_id, "
                    "environment_profile_id, default_model_id, working_directory_mode, local_roots_json, "
                    "default_environment, harness_plugin_ids_json, environment_run_extension_ids_json, mcp_server_ids_json) "
                    "VALUES ('saved', 7, 'agent', 'agent-default', 'environment-native', 'model-existing', "
                    "'custom', '[\"/old\",\"/chosen\"]', 'workspace-2', '[]', '[]', '[]')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO thread_run (thread_id, run_id, execution_json) VALUES ('saved', 'run-old', :capture)"
                ),
                {"capture": '{"model_overrides":{"thinking":"high","fast":false,"carry_forward":true}}'},
            )
            before_thread = connection.execute(text("SELECT * FROM thread")).mappings().one()
            before_config = connection.execute(text("SELECT * FROM thread_configuration")).mappings().one()
            before_run = connection.execute(text("SELECT * FROM thread_run")).mappings().one()
        migrator.upgrade()
        migrator.upgrade()
        migrator.verify_current()
        with engine.connect() as connection:
            assert connection.execute(text("SELECT * FROM thread")).mappings().one() == {
                **before_thread,
                "git_branch_snapshot": None,
                "schedule_id": None,
                "schedule_occurrence_id": None,
                "archived_at": None,
                "archive_grace_until": None,
                "restored_at": None,
                "history_revision": 0,
            }
            assert connection.execute(text("SELECT * FROM thread_run")).mappings().one() == {
                **before_run,
                "schedule_origin_json": None,
            }
            assert connection.execute(text("SELECT * FROM thread_configuration")).mappings().one() == {
                **before_config,
                "model_controls_json": "{}",
                "browser_bindings_json": '["host"]',
                "private_network_access": None,
            }
        with engine.begin() as connection, pytest.raises(IntegrityError, match="private_network_access"):
            connection.execute(text("UPDATE thread_configuration SET private_network_access = 'unknown'"))
        controls = next(
            c for c in inspect(engine).get_columns("thread_configuration") if c["name"] == "model_controls_json"
        )
        assert not controls["nullable"]
        assert controls["default"] == "'{}'"
    finally:
        engine.dispose()
