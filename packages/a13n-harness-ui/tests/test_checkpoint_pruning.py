"""Checkpoint collection after deletion does not weaken Thread identity or roots."""

import os
from time import time

import pytest
from a13n_harness_ui.errors import StoreConflictError, StoreIntegrityError
from a13n_harness_ui.restart_models import RestartBatch, RestartItem
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.continuations import publish_continuation, read_continuation
from a13n_harness_ui.storage.contracts import StoredThreadInitialState
from a13n_harness_ui.storage.database import short_session
from a13n_harness_ui.storage.models import DeletedThreadRecord
from a13n_harness_ui.storage.object_gc import CheckpointPruner
from a13n_harness_ui.storage.objects import OBJECT_GRACE_SECONDS, ObjectKind
from sqlalchemy import select

from .test_continuation_objects import checkpoint
from .test_thread_repository import _configuration, _initial

pytestmark = pytest.mark.anyio


def age_objects(store, refs):
    old = time() - 2 * OBJECT_GRACE_SECONDS
    for ref in refs:
        os.utime(store.objects._path_for(ref), (old, old))


async def create_owner(store, value):
    initial = await store.objects.publish_model(
        object_kind=ObjectKind.thread_initial_state,
        value=StoredThreadInitialState(harness_state=value.harness_state, created_at=value.created_at),
    )
    return await store.threads.create(
        thread_id=value.harness_state.thread_id, configuration=_configuration(), initial_state=initial.ref
    )


async def delete_owner(store, value):
    return await store.threads.delete(
        value.harness_state.thread_id,
        expected_version=1,
        active_execution_ids=frozenset(),
        busy_thread_ids=frozenset(),
    )


async def test_failed_deletion_has_no_marker_and_deleted_identity_cannot_be_reused(tmp_path):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        value = checkpoint()
        await create_owner(store, value)
        ref = await publish_continuation(store.objects, value)
        with pytest.raises(StoreConflictError):
            await store.threads.delete(
                value.harness_state.thread_id,
                expected_version=2,
                active_execution_ids=frozenset(),
                busy_thread_ids=frozenset(),
            )
        async with short_session(store.database.sessions) as session:
            assert not list(await session.scalars(select(DeletedThreadRecord)))
        assert await store.checkpoints.prune() == 0
        assert await read_continuation(store.objects, ref)
        await delete_owner(store, value)
        with pytest.raises(StoreIntegrityError) as failure:
            await create_owner(store, value)
        assert failure.value.code == "thread_deleted"
        source = await store.threads.create(
            thread_id="thread-source", configuration=_configuration(), initial_state=_initial()
        )
        with pytest.raises(StoreIntegrityError) as failure:
            await store.threads.fork(
                source=source,
                excerpt=source.excerpt,
                thread_id=value.harness_state.thread_id,
                initial_state=_initial(),
                continuation=None,
                read_model=None,
            )
        assert failure.value.code == "thread_deleted"


@pytest.mark.parametrize("state", ["ready", "consumed"])
async def test_restart_reference_protects_deleted_threads_checkpoint(tmp_path, state):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        value = checkpoint()
        await create_owner(store, value)
        composition = await store.objects.publish(
            object_kind=ObjectKind.run_composition, object_schema_version="1", payload={"fixture": "leaf"}
        )
        value = value.model_copy(update={"run_composition": composition.ref})
        ref = await publish_continuation(store.objects, value)
        await store.restarts.publish(
            RestartBatch(
                batch_id="restart-test",
                state=state,
                items=(
                    RestartItem(
                        thread_id=value.harness_state.thread_id,
                        root_thread_id=value.harness_state.thread_id,
                        run_id="run-test",
                        composition=value.run_composition,
                        checkpoint=ref,
                    ),
                ),
            )
        )
        await delete_owner(store, value)
        age_objects(store, [ref])
        pruner = CheckpointPruner(store.database.sessions, store.objects, tmp_path, unreferenced_grace_seconds=0)
        result = await pruner.sweep()
        assert result.status == "complete" and result.candidates == 0
        assert await pruner.prune() == 0
        assert await read_continuation(store.objects, ref, include_display=True) == value
