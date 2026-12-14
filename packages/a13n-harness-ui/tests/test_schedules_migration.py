"""Schedule migration preserves existing chat references and Bot inbox delivery sources."""

from pathlib import Path

import pytest
from a13n_harness_ui.storage.migration import DatabaseMigrator
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError


def test_schedule_upgrade_preserves_existing_thread_tree_and_inbox(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "6b783ce987b9"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    insert_inbox = (
        "INSERT INTO bot_inbox (input_id, source, connector_id, source_thread_id, event_type, source_event_id, text, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, 'Existing input', '2026-12-14')"
    )
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            original_rootpage = connection.exec_driver_sql(
                "SELECT rootpage FROM sqlite_master WHERE type = 'table' AND name = 'thread'"
            ).scalar_one()
            connection.exec_driver_sql(
                "INSERT INTO thread (thread_id, parent_thread_id, metadata_version, archived, created_at, updated_at, "
                "initial_state_schema_version, initial_state_digest) "
                "VALUES (?, ?, 1, 0, '2026-12-14', '2026-12-14', 'initial', 'fixture')",
                [("parent", None), ("child", "parent"), ("grandchild", "child")],
            )
            connection.exec_driver_sql(
                "INSERT INTO connector_configuration (connector_id, kind, enabled, deliver_to_bot, selected_events, "
                "settings, credentials, group_name) VALUES ('connector', 'fixture', 1, 1, '[]', '{}', '{}', 'test')"
            )
            connection.exec_driver_sql(
                insert_inbox,
                [
                    ("connector-item", "connector", "connector", None, "new-message", "event"),
                    ("heartbeat-item", "heartbeat", None, None, "heartbeat", "tick"),
                    ("thread-item", "thread", None, "parent", "report", "report"),
                ],
            )
        migrator.upgrade()
        migrator.verify_current()
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert (
                connection.exec_driver_sql(
                    "SELECT rootpage FROM sqlite_master WHERE type = 'table' AND name = 'thread'"
                ).scalar_one()
                == original_rootpage
            )
            assert connection.exec_driver_sql(
                "SELECT thread_id, parent_thread_id, schedule_id, schedule_occurrence_id FROM thread ORDER BY thread_id"
            ).all() == [
                ("child", "parent", None, None),
                ("grandchild", "child", None, None),
                ("parent", None, None, None),
            ]
            assert connection.exec_driver_sql("SELECT source FROM bot_inbox ORDER BY source").scalars().all() == [
                "connector",
                "heartbeat",
                "thread",
            ]
            connection.exec_driver_sql(insert_inbox, ("one", "schedule", None, None, "schedule", "occ_first"))
            with pytest.raises(IntegrityError, match="UNIQUE"):
                connection.exec_driver_sql(insert_inbox, ("two", "schedule", None, None, "schedule", "occ_first"))
            with pytest.raises(IntegrityError, match="CHECK"):
                connection.exec_driver_sql(insert_inbox, ("two", "schedule", None, "child", "schedule", "occ_other"))
            connection.exec_driver_sql("DELETE FROM connector_configuration WHERE connector_id = 'connector'")
            assert connection.exec_driver_sql("SELECT source FROM bot_inbox ORDER BY source").scalars().all() == [
                "heartbeat",
                "schedule",
                "thread",
            ]
    finally:
        engine.dispose()
