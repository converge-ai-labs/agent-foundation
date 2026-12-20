"""Thread deletion drops roots but never bypasses checkpoint collection rules."""

import os
from time import time

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import StoreConflictError, StoreIntegrityError
from a13n_harness_ui.restart_models import RestartBatch, RestartItem
from a13n_harness_ui.storage.continuations import publish_continuation, read_continuation
from a13n_harness_ui.storage.contracts import ThreadReadModel
from a13n_harness_ui.storage.database import short_session
from a13n_harness_ui.storage.models import DeletedThreadRecord
from a13n_harness_ui.storage.objects import ObjectKind
from sqlalchemy import select

from .app_test_support import _settings, _write_configuration
from .test_object_inventory import prepare
from .test_thread_repository import _configuration, _initial

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def age_objects(store, references, *, timestamp=None):
    old = time() - 2 * 86400 if timestamp is None else timestamp
    for ref in references:
        os.utime(store.objects._path_for(ref), (old, old))


async def delete_owner(store, thread_id):
    return await store.threads.delete(
        thread_id,
        expected_version=1,
        active_execution_ids=frozenset(),
        busy_thread_ids=frozenset(),
    )


async def test_deleted_thread_uses_same_grace_and_preserves_shared_display(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, prefix, value = await prepare(app)
        orphan = await publish_continuation(store.objects, value)
        other = await app.create_thread()
        fork = value.model_copy(update={"harness_state": value.harness_state.fork(thread_id=other.thread_id)})
        selected = await publish_continuation(store.objects, fork)
        await store.threads.select_continuation(
            thread_id=other.thread_id, expected=None, replacement=selected, read_model=ThreadReadModel()
        )
        unrelated = await store.objects.publish(
            object_kind=ObjectKind.mcp_app_resource, object_schema_version="1", payload={"keep": True}
        )
        await delete_owner(store, thread_id)
        assert await store.checkpoints.prune() == 0
        assert orphan in await store.objects.references()
        age_objects(store, await store.objects.references())
        assert await store.checkpoints.prune() == 3
        refs = await store.objects.references()
        assert orphan not in refs
        assert prefix in refs and unrelated.ref in refs
        assert await read_continuation(store.objects, selected, include_display=True) == fork
        assert await store.checkpoints.prune() == 0


async def test_failed_deletion_has_no_marker_and_deleted_identity_cannot_be_reused(tmp_path):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, _, _ = await prepare(app)
        with pytest.raises(StoreConflictError):
            await store.threads.delete(
                thread_id,
                expected_version=2,
                active_execution_ids=frozenset(),
                busy_thread_ids=frozenset(),
            )
        async with short_session(store.database.sessions) as session:
            assert not list(await session.scalars(select(DeletedThreadRecord)))
        await delete_owner(store, thread_id)
        with pytest.raises(StoreIntegrityError) as failure:
            await store.threads.create(thread_id=thread_id, configuration=_configuration(), initial_state=_initial())
        assert failure.value.code == "thread_deleted"
        source = await store.threads.create(
            thread_id="thread-source", configuration=_configuration(), initial_state=_initial()
        )
        with pytest.raises(StoreIntegrityError) as failure:
            await store.threads.fork(
                source=source,
                excerpt=source.excerpt,
                thread_id=thread_id,
                initial_state=_initial(),
                continuation=None,
                read_model=None,
            )
        assert failure.value.code == "thread_deleted"


@pytest.mark.parametrize("state", ["ready", "consumed"])
async def test_restart_reference_protects_deleted_threads_checkpoint(tmp_path, state):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, thread_id, _, value = await prepare(app)
        ref = await publish_continuation(store.objects, value)
        batch = RestartBatch(
            batch_id="restart-test",
            state=state,
            items=(
                RestartItem(
                    thread_id=thread_id,
                    root_thread_id=thread_id,
                    run_id="run-test",
                    composition=value.run_composition,
                    checkpoint=ref,
                ),
            ),
        )
        await store.restarts.publish(batch)
        await delete_owner(store, thread_id)
        age_objects(store, await store.objects.references())
        assert await store.checkpoints.prune() == 0
        assert await read_continuation(store.objects, ref, include_display=True) == value
        await store.restarts.replace(batch, batch.model_copy(update={"items": ()}))
        assert await store.checkpoints.prune() == 4


@pytest.mark.parametrize("kind", [ObjectKind.continuation_display, ObjectKind.continuation])
async def test_interrupted_publication_payloads_are_reclaimed_after_grace(tmp_path, monkeypatch, kind):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        store, _, prefix, value = await prepare(app)
        publish = store.objects.publish_model

        async def fail(**kwargs):
            if kwargs["object_kind"] == kind:
                raise OSError("publication unavailable")
            return await publish(**kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(store.objects, "publish_model", fail)
            with pytest.raises(OSError, match="publication unavailable"):
                await publish_continuation(store.objects, value)
        before = set(await store.objects.references())
        assert await store.checkpoints.prune() == (1 if kind == ObjectKind.continuation_display else 0)
        if kind == ObjectKind.continuation_display:
            before.remove(prefix)
        age_objects(store, before)
        assert await store.checkpoints.prune() == (1 if kind == ObjectKind.continuation_display else 3)
        refs = await store.objects.references()
        assert not any(
            ref.object_kind in {ObjectKind.continuation_state, ObjectKind.continuation_display} for ref in refs
        )
