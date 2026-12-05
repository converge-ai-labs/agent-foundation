"""The ordinary accelerated storage fixture still exercises integrity checks."""

import pytest
from a13n_harness_ui.errors import ObjectIntegrityError
from a13n_harness_ui.storage.objects import ObjectKind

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
