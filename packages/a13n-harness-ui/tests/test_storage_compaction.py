from __future__ import annotations

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from a13n_harness_ui.cli import cli
from a13n_harness_ui.errors import StoreConflictError, StoreError, StoreIntegrityError
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import database as database_module
from a13n_harness_ui.storage.database import compact_database, open_database
from a13n_harness_ui.storage.migration import DatabaseMigrator
from anyio import to_thread
from click.testing import CliRunner


@pytest.mark.parametrize("legacy", [False, True])
def test_storage_compact_reclaims_space_and_preserves_metadata(tmp_path: Path, legacy: bool) -> None:
    path = tmp_path / "metadata.sqlite3"
    if legacy:
        # An initialized pre-incremental SQLite database keeps its format on upgrade.
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version=1")
    DatabaseMigrator(path).upgrade()
    vacuum_mode = 0 if legacy else 2
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA auto_vacuum").fetchone() == (vacuum_mode,)
        assert (revision := db.execute("SELECT version_num FROM alembic_version").fetchone()) is not None
        db.execute("CREATE TABLE compaction_probe (id INTEGER PRIMARY KEY, payload BLOB)")
        db.executemany("INSERT INTO compaction_probe VALUES (?, zeroblob(65536))", ((n,) for n in range(64)))
        db.execute("DELETE FROM compaction_probe WHERE id != 1")
        db.commit()
        assert db.execute("PRAGMA freelist_count").fetchone()[0] > 100

    (tmp_path / "object-probe").write_bytes(b"untouched")
    before = path.stat()
    result = CliRunner().invoke(cli, ["--data-root", str(tmp_path), "storage", "compact"])
    assert result.exit_code == 0, result.output
    assert f"{before.st_size:,} bytes" in result.output
    assert path.stat().st_ino == before.st_ino
    assert path.stat().st_size < before.st_size // 2
    assert (tmp_path / "object-probe").read_bytes() == b"untouched"
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("PRAGMA auto_vacuum").fetchone() == (vacuum_mode,)
        assert db.execute("PRAGMA freelist_count").fetchone() == (0,)
        assert db.execute("SELECT id, length(payload) FROM compaction_probe").fetchall() == [(1, 65536)]
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == revision
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]


@pytest.mark.xdist_group("harness-ui-posix-zygote")
@pytest.mark.anyio
async def test_shared_app_gate_blocks_compact_in_another_process(
    tmp_path: Path, migrated_database_template: bytes, posix_zygote
) -> None:
    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "from a13n_harness_ui.storage.database import compact_database\n"
        "try:\n"
        "    compact_database(Path(sys.argv[1]), busy_timeout_seconds=0)\n"
        "except Exception as exc:\n"
        "    print(exc, file=sys.stderr)\n"
        "    raise SystemExit(1)\n"
    )

    def attempt() -> subprocess.CompletedProcess[str]:
        if posix_zygote is not None:
            completed = posix_zygote.run(code, argv=["-c", str(path)], timeout=20)
            return subprocess.CompletedProcess(
                completed.args,
                completed.returncode,
                completed.stdout.decode(errors="replace"),
                completed.stderr.decode(errors="replace"),
            )
        return subprocess.run(
            [sys.executable, "-c", code, str(path)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    # Two Apps can share the gate while an exclusive request fails immediately.
    async with open_database(path, settings), open_database(path, settings):
        result = await to_thread.run_sync(attempt)
        assert result.returncode == 1, result.stderr
        assert "Stop all Harness UI instances" in result.stderr
    compact_database(path, busy_timeout_seconds=0)


@pytest.mark.anyio
async def test_exclusive_gate_blocks_app_before_migration(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    with closing(database_module._acquire_lifecycle_gate(path, exclusive=True)):
        with pytest.raises(StoreConflictError, match="being compacted"):
            async with open_database(path, settings):
                pytest.fail("the App started during exclusive maintenance")
        assert not path.exists()
    async with open_database(path, settings):
        assert path.is_file()


def test_storage_compact_rejects_uncoordinated_wal_reader(tmp_path: Path, migrated_database_template: bytes) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    with closing(sqlite3.connect(path)) as external:
        external.execute("BEGIN")
        external.execute("SELECT version_num FROM alembic_version").fetchone()
        with pytest.raises(StoreConflictError, match="Stop all Harness UI instances and other SQLite clients"):
            compact_database(path, busy_timeout_seconds=0.01)
    compact_database(path, busy_timeout_seconds=0)


def test_storage_compact_recovers_committed_wal_before_rebuilding(
    tmp_path: Path, migrated_database_template: bytes
) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import os, sqlite3, sys\n"
            "db = sqlite3.connect(sys.argv[1])\n"
            "db.execute('PRAGMA wal_autocheckpoint=0')\n"
            "db.execute('CREATE TABLE wal_probe (value INTEGER)')\n"
            "db.execute('INSERT INTO wal_probe VALUES (42)')\n"
            "db.commit()\n"
            "os._exit(0)\n",
            str(path),
        ],
        timeout=10,
        check=True,
    )
    wal = path.with_name(f"{path.name}-wal")
    assert wal.stat().st_size > 0
    compact_database(path, busy_timeout_seconds=0)
    assert not wal.exists() or wal.stat().st_size == 0
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT value FROM wal_probe").fetchall() == [(42,)]


def test_storage_compact_refuses_to_rebuild_corrupt_database(tmp_path: Path, migrated_database_template: bytes) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE damage_probe (id INTEGER PRIMARY KEY, value TEXT)")
        db.execute("INSERT INTO damage_probe VALUES (1, 'evidence')")
        db.commit()
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        page_number = db.execute("SELECT rootpage FROM sqlite_schema WHERE name = 'damage_probe'").fetchone()[0]
    broken = bytearray(path.read_bytes())
    broken[(page_number - 1) * page_size] = 0  # Invalid table b-tree page type.
    path.write_bytes(broken)

    with pytest.raises(StoreIntegrityError, match="failed SQLite quick_check before VACUUM"):
        compact_database(path, busy_timeout_seconds=0)
    assert path.read_bytes() == broken


def test_storage_compact_preserves_database_when_free_space_is_insufficient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, migrated_database_template: bytes
) -> None:
    path = tmp_path / "metadata.sqlite3"
    path.write_bytes(migrated_database_template)
    before = path.read_bytes()
    monkeypatch.setattr(database_module.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))
    with pytest.raises(StoreError, match="Not enough free space"):
        compact_database(path, busy_timeout_seconds=0)
    assert path.read_bytes() == before


def test_storage_compact_missing_database_does_not_create_data_root(tmp_path: Path) -> None:
    root = tmp_path / "data"
    result = CliRunner().invoke(cli, ["--data-root", str(root), "storage", "compact"])
    assert result.exit_code == 1
    assert "Metadata database does not exist" in result.output
    assert not root.exists()
