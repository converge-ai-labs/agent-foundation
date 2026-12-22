"""Child detail expiry uses real metadata, display objects and the normal collector."""

import json
from datetime import UTC, datetime, timedelta
from time import time
from typing import Any, cast

import pytest
from a13n_harness import HarnessState
from a13n_harness.capabilities.subagents import AsyncResumeRequest
from a13n_harness.tools.deferred import DeferredToolRequests
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration.models import ProcessConfiguration
from a13n_harness_ui.display_reader import DisplayAccess
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.saved_outputs import SavedOutputs
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.settings_loader import load_harness_ui_settings
from a13n_harness_ui.storage import LocalStore, ObjectKind, open_local_store
from a13n_harness_ui.storage.child_display import child_history
from a13n_harness_ui.storage.child_expiry import _ELIGIBLE, _parameters
from a13n_harness_ui.storage.continuations import write_display_payload
from a13n_harness_ui.storage.contracts import (
    AppReference,
    ChildExecutionHead,
    CompactChildActivity,
    CompactChildDisplay,
    SafeFailure,
    StoredChildCheckpoint,
    StoredThreadInitialState,
)
from a13n_harness_ui.storage.database import open_database, short_session, write_transaction
from a13n_harness_ui.storage.display import DisplayArchive
from a13n_harness_ui.storage.models import (
    PlannedRestartRecord,
    ThreadRecord,
    ThreadUsageRecord,
    ToolExecutionHeadRecord,
)
from a13n_harness_ui.storage.object_gc import CheckpointPruner
from a13n_harness_ui.storage.objects import OBJECT_GRACE_SECONDS, ObjectRef
from a13n_harness_ui.storage.repositories import ChildExecutionRepository
from a13n_harness_ui.storage.utc_datetime import UtcDateTime
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from pydantic import ValidationError
from pydantic_ai.exceptions import ToolFailed
from sqlalchemy import bindparam, select, text

from .app_test_support import _settings, _write_configuration
from .test_checkpoint_pruning import age_objects
from .test_thread_repository import _configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]
NOW = datetime(2026, 12, 20, tzinfo=UTC)
OLD = NOW - timedelta(days=8)


async def _thread(store: LocalStore, name: str, parent: str | None = None) -> None:
    initial = await store.objects.publish_model(
        object_kind=ObjectKind.thread_initial_state,
        value=StoredThreadInitialState(harness_state=HarnessState(schema_version="1", thread_id=name), created_at=OLD),
    )
    await store.threads.create(
        thread_id=name, configuration=_configuration(), initial_state=initial.ref, parent_thread_id=parent
    )


async def _root_and_child(store: LocalStore) -> ObjectRef:
    await _thread(store, "thread_root")
    await _thread(store, "thread_child", "thread_root")
    return (
        await store.objects.publish(
            object_kind=ObjectKind.run_composition, object_schema_version="1", payload={"fixture": "expiry"}
        )
    ).ref


async def _running(store, composition, execution="first", *, parent="thread_root", child="thread_child"):
    return await store.child_executions.create(
        execution_id=execution,
        parent_thread_id=parent,
        child_thread_id=child,
        child_run_id=f"run-{execution}",
        run_composition=composition,
        created_at=OLD,
    )


async def _finish(
    store, head, *, answer="answer", at=OLD, wait=False, apps=(), status="succeeded", failure=None
) -> tuple[ChildExecutionHead, ObjectRef]:
    compact = CompactChildDisplay(
        activities=(CompactChildActivity(kind="tool", tool_name="fixture", result="discard-me"),),
        final_answer=answer,
        mcp_apps=apps,
    )
    display, _ = await write_display_payload(
        store.objects,
        DisplayArchive(tail=child_history(compact, head.child_run_id, at)),
        checkpoint_id=head.execution_id,
    )
    checkpoint = await store.objects.publish_model(
        object_kind=ObjectKind.child_checkpoint,
        value=StoredChildCheckpoint(
            harness_release="test",
            execution_id=head.execution_id,
            child_thread_id=head.child_thread_id,
            child_run_id=head.child_run_id,
            segment_index=head.segment_index,
            run_composition=head.run_composition,
            harness_state=HarnessState(schema_version="1", thread_id=head.child_thread_id),
            display=compact,
            display_ref=display,
            display_checkpoint_id=head.execution_id,
            terminal=True,
            created_at=at,
            deferred_requests=DeferredToolRequests() if wait else None,
        ),
    )
    return await store.child_executions.finish(
        execution_id=head.execution_id,
        status=status,
        expected_checkpoint=None,
        checkpoint=checkpoint.ref,
        completed_at=at,
        failure=failure,
    ), display


async def test_config_yaml_loads_retention_and_validates_type(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text('process:\n  subagent_detail_retention_days: "never"\n')
    source = await load_harness_ui_settings(path)
    assert source.settings.storage.subagent_detail_retention_days == "never"
    assert StorageSettings().subagent_detail_retention_days == 7
    for invalid in [0, -1, True, "7", 1.2, None]:
        with pytest.raises(ValidationError):
            ProcessConfiguration(subagent_detail_retention_days=invalid)


async def test_expiry_eligibility_looks_up_candidates_by_id(tmp_path):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        async with short_session(store.database.sessions) as session:
            explain = text("EXPLAIN QUERY PLAN " + _ELIGIBLE.text).bindparams(bindparam("cutoff", type_=UtcDateTime()))
            result = await session.execute(explain, _parameters(["first"], NOW - timedelta(days=7)))
            plan = [row[3] for row in result]
            assert any(detail.startswith("SEARCH c USING ") and "(execution_id=?)" in detail for detail in plan), plan
            assert not any("ix_child_execution_detail_expiry" in detail for detail in plan), plan


async def test_strict_seven_day_cutoff_and_never(tmp_path):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        ref = await _root_and_child(store)
        boundary = NOW - timedelta(days=7)
        await _finish(store, await _running(store, ref), at=boundary)
        expiry = store.child_detail_expiry
        assert not (await expiry.prepare(7, now=NOW))[1]
        assert not (await expiry.prepare("never", now=NOW + timedelta(days=100)))[1]
        cutoff, candidates = await expiry.prepare(7, now=NOW + timedelta(microseconds=1))
        assert await expiry.commit(cutoff, candidates) == 1


@pytest.mark.parametrize(
    "blocker",
    [
        "thread_root",
        "root-decision",
        "stale-projection",
        "running",
        "descendant",
        "settling",
        "delivery",
        "tool",
        "decision",
        "restart",
        "restart-settled",
    ],
)
async def test_protected_work_does_not_expire(tmp_path, blocker):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        ref = await _root_and_child(store)
        head = await _running(store, ref)
        if blocker != "running":
            head, _ = await _finish(store, head, wait=blocker == "decision")
        if blocker == "descendant":
            await _thread(store, "thread_grandchild", "thread_child")
            await _running(store, ref, "nested", parent="thread_child", child="thread_grandchild")
        if blocker in {"thread_root", "root-decision", "stale-projection", "tool", "restart", "restart-settled"}:

            def persist(session):
                if blocker == "thread_root":
                    session.get(ThreadRecord, "thread_root").last_execution_json = '{"status":"preparing"}'
                elif blocker == "root-decision":
                    session.get(ThreadRecord, "thread_root").read_model_json = '{"deferred_requests":{}}'
                elif blocker == "stale-projection":
                    root = session.get(ThreadRecord, "thread_root")
                    root.continuation_digest = "a" * 64
                    root.continuation_schema_version = "1"
                    root.read_model_digest = "b" * 64
                    root.read_model_schema_version = "1"
                    root.read_model_json = "{}"
                elif blocker == "tool":
                    session.add(
                        ToolExecutionHeadRecord(
                            execution_id="tool",
                            thread_id="thread_child",
                            record_json="{}",
                            terminal=True,
                            completion_state="pending",
                            created_at=OLD,
                        )
                    )
                else:
                    session.add(
                        PlannedRestartRecord(
                            singleton_id=1,
                            payload=json.dumps(
                                {
                                    "state": "consumed",
                                    "items": [{"thread_id": "thread_child"}],
                                    "results": [{"thread_id": "thread_child", "state": "blocked"}]
                                    if blocker == "restart-settled"
                                    else [],
                                }
                            ),
                        )
                    )

            await write_transaction(store.database.sessions, persist)
        cutoff, candidates = await store.child_detail_expiry.prepare(7, now=NOW)
        if blocker == "restart-settled":
            assert await store.child_detail_expiry.commit(cutoff, candidates) == 1
            return
        assert bool(candidates) == (blocker in {"settling", "delivery"})
        assert (
            await store.child_detail_expiry.commit(
                cutoff,
                candidates,
                active=frozenset({head.execution_id}) if blocker == "settling" else frozenset(),
                busy=frozenset({"thread_root"}) if blocker == "delivery" else frozenset(),
            )
            == 0
        )
        assert await store.child_executions.get(head.execution_id) == head


async def test_expiry_cas_yields_to_concurrent_resume_and_never_falls_back(tmp_path):
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        ref = await _root_and_child(store)
        first, _ = await _finish(store, await _running(store, ref))
        expiry = store.child_detail_expiry
        cutoff, candidates = await expiry.prepare(7, now=NOW)
        async with open_database(store.layout.database, store.settings) as second_process:
            second = await ChildExecutionRepository(second_process.sessions).resume(
                previous_execution_id=first.execution_id,
                execution_id="second",
                child_run_id="run-second",
                run_composition=ref,
                created_at=OLD,
            )
        await _finish(store, second)
        # Even a successor that settled before the expiry writer runs invalidates its old CAS.
        assert await expiry.commit(cutoff, candidates) == 0
        assert (await store.child_executions.get(first.execution_id)) == first
        cutoff, candidates = await expiry.prepare(7, now=NOW)
        assert (
            await expiry.commit(cutoff, tuple(item for item in candidates if item.head.execution_id == "second")) == 1
        )
        current = await store.child_executions.latest_checkpoint_for_child("thread_child")
        assert current is not None and current.execution_id == "second" and current.detail_expired
        assert current.selected_checkpoint is None and not current.resumable
        assert current.resumed_from == "first"
        assert await store.child_executions.get("first") == first
        with pytest.raises(StoreConflictError, match="expired") as error:
            await store.child_executions.resume(
                previous_execution_id="second",
                execution_id="third",
                child_run_id="run-third",
                run_composition=ref,
            )
        assert error.value.code == "subagent_detail_expired"


@pytest.mark.parametrize("writer_busy", [False, True])
async def test_maintenance_skips_protected_pages_but_yields_to_a_busy_writer(tmp_path, monkeypatch, writer_busy):
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        store = app._store
        ref = await _root_and_child(store)
        await _finish(store, await _running(store, ref), wait=not writer_busy)
        await _thread(store, "thread_second", "thread_root")
        await _finish(store, await _running(store, ref, "second", child="thread_second"))
        expiry = store.child_detail_expiry
        prepare = expiry.prepare
        pages = []

        async def one_at_a_time(days):
            cutoff, candidates = await prepare(days, now=NOW, limit=1)
            pages.append([item.head.execution_id for item in candidates])
            return cutoff, candidates

        monkeypatch.setattr(expiry, "prepare", one_at_a_time)
        if writer_busy:
            with monkeypatch.context() as patch:
                patch.setattr(store.database.sessions._writer, "try_submit", lambda _apply: None)
                await app._prune_subagent_detail()
            assert pages == [["first"]]
            assert not (await store.child_executions.get("first")).detail_expired
            pages.clear()
        await app._prune_subagent_detail()
        assert pages == [["first"] if writer_busy else [], ["second"], []]
        assert (await store.child_executions.get("first")).detail_expired is writer_busy
        assert (await store.child_executions.get("second")).detail_expired


async def test_periodic_expiry_through_gc_preserves_answer_identity_and_usage(tmp_path):
    answer = "完整答案\n" * 16000
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
        store = app._store
        composition = await _root_and_child(store)
        mcp_app = AppReference(
            app_id="app",
            thread_id="thread_child",
            run_id="run-first",
            tool_call_id="call",
            server_id="server",
            tool_name="tool",
            unavailable="fixture",
        )
        head, old_display = await _finish(store, await _running(store, composition), answer=answer, apps=(mcp_app,))
        checkpoint = head.selected_checkpoint
        assert checkpoint is not None
        usage = ThreadUsageRecord(
            root_thread_id="thread_root",
            origin_thread_id="thread_child",
            record_id="usage-1",
            run_id=head.child_run_id,
            descendant=True,
            observed_at=OLD,
        )
        await write_transaction(store.database.sessions, lambda session: session.add(usage))
        outputs = SavedOutputs(store)
        original = await outputs.child_outputs("thread_root", head.execution_id)
        target = original.outputs[0].target

        async def authorize(thread_id):
            assert thread_id == "thread_child"

        access = DisplayAccess(authorize)
        before = await store.display_reader.read_window(access, "thread_child", checkpoint.logical_digest)
        before_final = next(item for item in before.items if item.content.get("child_final"))
        await app._prune_storage()
        saved = await store.child_executions.get(head.execution_id)
        assert saved is not None and saved.outcome is not None and saved.detail_expired and not saved.resumable
        assert saved.outcome.root_thread_id == "thread_root" and saved.outcome.mcp_apps == (mcp_app,)
        assert (await store.objects.read(checkpoint)).ref == checkpoint  # Normal grace; no direct deletion.

        age_objects(store, await store.objects.references())
        gc_time = time()
        gc = CheckpointPruner(store.database.sessions, store.objects, store.layout.root, clock=lambda: gc_time)
        assert await gc.prune() == 0
        gc_time += OBJECT_GRACE_SECONDS + 1
        assert await gc.prune() >= 2
        refs = await store.objects.references()
        assert checkpoint not in refs and old_display not in refs and saved.outcome.display in refs
        assert await store.threads.get("thread_child") is not None
        async with short_session(store.database.sessions) as session:
            assert list(
                await session.execute(select(ThreadUsageRecord.root_thread_id, ThreadUsageRecord.origin_thread_id))
            ) == [("thread_root", "thread_child")]
            assert not list(await session.execute(text("PRAGMA foreign_key_check")))

        page = await outputs.child_outputs("thread_root", head.execution_id)
        assert page.detail_expired and page.total == 1 and page.outputs[0].target == target
        first = page.outputs[0]
        second = await outputs.output("thread_root", target, offset=first.next_offset)
        assert first.text + second.text == answer
        assert saved.display_source_id is not None
        window = await store.display_reader.read_window(access, "thread_child", saved.display_source_id)
        final = next(item for item in window.items if item.content.get("child_final"))
        content = final.content_refs["text"]
        assert content.id == before_final.content_refs["text"].id
        result = await store.display_reader.read_field_content(
            access,
            "thread_child",
            saved.display_source_id,
            final.id,
            final.ordinal,
            "text",
            content.id,
        )
        assert result.value == answer
        transcript = await app.get_thread_transcript(thread_id="thread_child")
        assert transcript.continuation_id == saved.display_source_id
        assert any(
            part.text and part.text.startswith("完整答案") for entry in transcript.entries for part in entry.parts
        )


@pytest.mark.parametrize("failed", [False, True])
async def test_expired_operator_info_wait_and_resume_surface(tmp_path, monkeypatch, failed):
    from a13n_harness_ui import subagent_operator as module

    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        composition = await _root_and_child(store)
        failure = SafeFailure(code="child_failed", message="kept failure summary") if failed else None
        head, _ = await _finish(
            store,
            await _running(store, composition),
            answer=None if failed else "kept final answer",
            status="failed" if failed else "succeeded",
            failure=failure,
        )
        cutoff, candidates = await store.child_detail_expiry.prepare(7, now=NOW)
        assert await store.child_detail_expiry.commit(cutoff, candidates) == 1
        unavailable = cast(Any, None)
        operator = HarnessUiSubagentOperator(
            store=store,
            configurations=unavailable,
            compositions=unavailable,
            agent_reconstructor=unavailable,
            environment_service=unavailable,
        )

        async def identity(_head):
            return module._ChildIdentity(name="worker", definition_id="worker", source="host", model=None)

        async def parent(_context):
            return unavailable

        async def execution(_scope, execution_id):
            return await store.child_executions.get(execution_id)

        monkeypatch.setattr(operator, "_execution_identity", identity)
        monkeypatch.setattr(operator, "_require_parent", parent)
        monkeypatch.setattr(operator, "_require_execution", execution)
        listed = await operator.inspect_executions(parent_thread_id="thread_root", execution_id=head.execution_id)
        waited = await operator.wait_executions(parent_thread_id="thread_root", execution_id=head.execution_id)
        detail = await operator.query_child_executions(parent_thread_id="thread_root", execution_id=head.execution_id)
        assert listed.executions == waited.executions
        item = waited.executions[0]
        assert item.status == head.status and not item.resumable
        assert item.failure == (failure.model_dump(mode="json") if failure else None)
        assert isinstance(item.output, dict) and item.output["detail_expired"] is True
        assert item.activity is not None
        assert item.activity.output_preview == ("kept failure summary" if failed else "kept final answer")
        assert detail.executions[0].detail_expired
        with pytest.raises(ToolFailed, match="subagent_detail_expired"):
            await operator.resume_host(
                unavailable, AsyncResumeRequest(execution_id=head.execution_id, prompt="continue")
            )
