"""Real pre-touch SQLite writers coexist with the additive navigation migration."""

from a13n_harness_ui.storage.migration import DatabaseMigrator
from alembic import command
from sqlalchemy import create_engine, text


def test_navigation_migration_preserves_order_old_writers_and_incoming_references(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "20e4b84abfd1"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    insert = text(
        "INSERT INTO thread (thread_id, parent_thread_id, metadata_version, archived, created_at, updated_at, "
        "initial_state_schema_version, initial_state_digest) "
        "VALUES (:id, :parent, 1, 0, '2026-01-01 00:00:00.000000', :updated, '1', :digest)"
    )
    try:
        with engine.begin() as connection:
            connection.execute(
                insert, {"id": "root", "parent": None, "updated": "2026-01-03 00:00:00.000000", "digest": "1" * 64}
            )
            connection.execute(
                insert, {"id": "child", "parent": "root", "updated": "2026-01-02 00:00:00.000000", "digest": "2" * 64}
            )
        # Keep the old writer connection alive while the newer package upgrades.
        with engine.connect() as legacy:
            migrator.upgrade()
            migrator.verify_current()
            assert legacy.execute(text("SELECT thread_id FROM thread ORDER BY touched_at DESC")).scalars().all() == [
                "root",
                "child",
            ]
            before = legacy.execute(text("SELECT touched_at FROM thread WHERE thread_id = 'root'")).scalar_one()
            legacy.execute(text("UPDATE thread SET updated_at = '2026-02-01 00:00:00.000000' WHERE thread_id = 'root'"))
            legacy.execute(
                insert,
                {"id": "older-writer", "parent": None, "updated": "2026-02-02 00:00:00.000000", "digest": "3" * 64},
            )
            legacy.commit()
            assert legacy.execute(text("SELECT touched_at FROM thread WHERE thread_id = 'root'")).scalar_one() == before
            assert (
                legacy.execute(text("SELECT touched_at FROM thread WHERE thread_id = 'older-writer'")).scalar_one()
                is None
            )
            assert (
                legacy.execute(
                    text(
                        "SELECT coalesce(touched_at, created_at) = created_at FROM thread WHERE thread_id = 'older-writer'"
                    )
                ).scalar_one()
                == 1
            )
            legacy.commit()
            assert legacy.execute(text("SELECT starred FROM thread")).scalars().all() == [False, False, False]
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT name FROM sqlite_schema WHERE type = 'index' AND name = 'ix_thread_touched_at'")
                )
                == "ix_thread_touched_at"
            )
            assert connection.execute(
                text("SELECT parent_thread_id, initial_state_digest FROM thread WHERE thread_id = 'child'")
            ).one() == ("root", "2" * 64)
            assert connection.execute(text("SELECT count(*) FROM thread")).scalar_one() == 3
        migrator.upgrade()
        migrator.verify_current()
    finally:
        engine.dispose()


def test_app_migration_refreshes_partial_navigation_plans(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator.upgrade()
    migrator.verify_current()
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        rows = connection.execute(
            text("SELECT name, sql FROM sqlite_master WHERE tbl_name = 'thread' AND type = 'index'")
        )
        indexes = {name: ddl for name, ddl in rows}
        common = "+memory_scope IS NULL AND +parent_thread_id IS NULL AND hidden IS 0"
        cases = {
            "ix_thread_root_touched": (
                f"WHERE {common} ORDER BY coalesce(touched_at, created_at) DESC, thread_id DESC LIMIT 20"
            ),
            "ix_thread_pinned": (
                f"WHERE {common} AND pinned_at IS NOT NULL AND archived IS 0 ORDER BY pinned_at DESC, thread_id DESC LIMIT 20"
            ),
            "ix_thread_unread": (
                "WHERE memory_scope IS NULL AND unread = 1 AND parent_thread_id IS NULL AND archived IS 0 "
                "AND hidden IS 0 ORDER BY updated_at DESC, thread_id DESC LIMIT 20"
            ),
            "uq_thread_app_key": "WHERE app_id = 'companion' AND app_key = 'room'",
        }
        for index, suffix in cases.items():
            plan = [
                row.detail
                for row in connection.execute(text(f"EXPLAIN QUERY PLAN SELECT thread_id FROM thread {suffix}"))
            ]
            assert any(index in detail for detail in plan), (index, plan)
            expected = "app_id IS NOT NULL AND app_key IS NOT NULL" if index == "uq_thread_app_key" else "hidden IS 0"
            assert expected in indexes[index]
    engine.dispose()
