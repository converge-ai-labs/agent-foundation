"""The ordinary accelerated storage fixture still exercises integrity checks."""

import pytest
from a13n_harness_ui.errors import ObjectIntegrityError, StoreIntegrityError
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import database
from a13n_harness_ui.storage.objects import ObjectKind
from sqlalchemy import text

from .test_object_store import _object_store


@pytest.mark.anyio
async def test_accelerated_storage_rejects_a_corrupted_stage(tmp_path, monkeypatch):
    store, layout = _object_store(tmp_path)
    write = store._write_stage_stream

    def corrupt(path, *args, **kwargs):
        digests = write(path, *args, **kwargs)
        path.write_bytes(path.read_bytes()[:-1])
        return digests

    monkeypatch.setattr(store, "_write_stage_stream", corrupt)
    with pytest.raises(ObjectIntegrityError) as failure:
        await store.publish(
            object_kind=ObjectKind.configuration_generation,
            object_schema_version="1",
            payload={"data": "must not publish"},
        )
    assert failure.value.code == "object_staging_mismatch"
    assert not list(layout.objects.rglob("*.json.zst"))
    assert not list(layout.staging.iterdir())


@pytest.mark.anyio
async def test_reopening_an_accelerated_database_checks_current_schema(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    async with database.open_database(path, settings) as opened:
        async with opened.engine.begin() as connection:
            # Leave the current revision intact: reopening must verify the
            # actual schema even when the real migrator has nothing to upgrade.
            await connection.execute(text("DROP TABLE project_model_preference"))
    with pytest.raises(StoreIntegrityError) as failure:
        async with database.open_database(path, settings):
            pytest.fail("Opening a damaged database must not use the fresh template checks")
    assert failure.value.code == "database_incompatible"
