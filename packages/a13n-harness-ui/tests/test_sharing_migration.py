"""Adding grants preserves existing Thread data and supports an empty downgrade."""

from a13n_harness_ui.storage.migration import DatabaseMigrator
from alembic import command
from sqlalchemy import create_engine, inspect, text


def test_sharing_upgrade_preserves_existing_threads(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "cb56f9a0a4df"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO thread (thread_id, metadata_version, title, archived, created_at, updated_at, "
                    "initial_state_schema_version, initial_state_digest) "
                    "VALUES ('existing', 1, 'Retained history', 0, '2026-01-01', '2026-01-01', '1', :digest)"
                ),
                {"digest": "a" * 64},
            )
            before = dict(connection.execute(text("SELECT * FROM thread")).mappings().one())
        migrator._run(lambda config: command.upgrade(config, "c3960e3bebe4"), write=True)
        migrator._run(lambda config: command.upgrade(config, "c3960e3bebe4"), write=True)
        with engine.connect() as connection:
            assert dict(connection.execute(text("SELECT * FROM thread")).mappings().one()) == {
                **before,
                "external_context_json": None,
                "unread": 0,
                "read_state_version": 0,
                "acp_state_json": None,
            }
            assert connection.execute(text("SELECT count(*) FROM share_grant")).scalar_one() == 0
        migrator._run(lambda config: command.downgrade(config, "cb56f9a0a4df"), write=True)
        assert "share_grant" not in inspect(engine).get_table_names()
        migrator.upgrade()
        migrator.verify_current()
    finally:
        engine.dispose()


def test_nullable_expiry_upgrade_preserves_legacy_grants(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "8f7d888a029b"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    read_grants = text("SELECT * FROM share_grant ORDER BY share_id")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO share_grant (share_id, scope, target_id, permission, token_digest, "
                    "created_at, expires_at, revoked_at) VALUES "
                    "('share_active', 'thread', 'thread_demo', 'view', :digest, '2026-12-01', '2026-12-08', NULL), "
                    "('share_revoked', 'project', 'project_demo', 'prompt', :digest, '2026-12-01', "
                    "'2026-12-02', '2026-12-01')"
                ),
                {"digest": "a" * 64},
            )
            before = connection.execute(read_grants).all()
        migrator.upgrade()
        migrator.upgrade()
        migrator.verify_current()
        with engine.connect() as connection:
            assert connection.execute(read_grants).all() == before
            indexes = inspect(connection).get_indexes("share_grant")
            assert any(index["column_names"] == ["target_id"] for index in indexes)
    finally:
        engine.dispose()
