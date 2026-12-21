from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from a13n_harness import ExternalExecutionState
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import HarnessUiError, StoreConflictError, ThreadError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage.database import short_session, transaction
from a13n_harness_ui.storage.models import ChildExecutionRecord, DeletedThreadRecord, ShareGrantRecord
from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus, ThreadMetadataMutation, ThreadMetadataPatch
from a13n_harness_ui.thread_files import AttachmentUpload, ThreadFiles
from anyio import Event, create_task_group, fail_after, sleep, wait_all_tasks_blocked
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from sqlalchemy import select

from .app_test_support import child_configuration
from .test_app import _settings, _write_configuration
from .test_builtin_subagents import _source
from .test_sharing_webui import create_link, shared_server
from .test_tool_executions import install_slow_tool

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_delete_removes_archived_chat_files_and_shares_but_preserves_fork(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)

    async def resolve(self, context, model_id):
        async def model(messages, info):
            yield "A saved response"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data")
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        thread = await app.create_thread(title="Delete me")
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Saved question")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        attachment = await app._thread_files.stage(thread.thread_id, AttachmentUpload("note.txt", b"keep in fork"))
        directory = app._thread_files.directory(thread.thread_id)
        outside = tmp_path / "outside.txt"
        outside.write_text("keep outside")
        (directory / "external").symlink_to(outside)
        copied = await app.fork_thread(thread.thread_id)
        draft = await app.shared_draft(thread.thread_id)
        thread = await app.update_thread_metadata(
            thread_id=thread.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=thread.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        assert await app.delete_thread(thread_id=thread.thread_id, expected_version=thread.metadata_version) == (
            thread.thread_id,
        )
        assert not directory.exists() and outside.read_text() == "keep outside"
        assert draft.closed
        with pytest.raises(ThreadError, match=r"not found|does not exist"):
            await app.get_thread(thread.thread_id)
        history = json.dumps((await app.get_thread_transcript(thread_id=copied.thread_id)).model_dump(mode="json"))
        assert "Saved question" in history and "A saved response" in history
        assert (await app._thread_files.read(copied.thread_id, attachment.attachment_id))[1] == b"keep in fork"
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        assert await app._store.threads.get(thread.thread_id) is None
        assert (await app.get_thread(copied.thread_id)).thread.thread_id == copied.thread_id


async def test_delete_family_handles_resumed_segments_and_checks_active_descendants(tmp_path):
    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = await app.create_thread()
        saved = await app._threads.get(root.thread_id)
        store = app._store
        now = datetime.now(UTC)
        parent = root.thread_id
        for child in ("thread-child", "thread-grandchild"):
            await store.threads.create(
                thread_id=child,
                parent_thread_id=parent,
                configuration=await child_configuration(app, saved),
                initial_state=saved.initial_state,
            )
            async with transaction(store.database.sessions) as session:
                for segment in range(3):
                    session.add(
                        ChildExecutionRecord(
                            execution_id=f"{child}-{segment}",
                            parent_thread_id=parent,
                            child_thread_id=child,
                            child_run_id=f"run-{child}-{segment}",
                            segment_index=segment,
                            run_composition_schema_version="1",
                            run_composition_digest="a" * 64,
                            status="succeeded",
                            resumed_from=f"{child}-{segment - 1}" if segment else None,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                    await session.flush()
            parent = child
        async with transaction(store.database.sessions) as session:
            session.add(
                ShareGrantRecord(
                    share_id="share-delete",
                    scope="thread",
                    target_id=root.thread_id,
                    permission="view",
                    token_digest="b" * 64,
                    created_at=now,
                    expires_at=now,
                )
            )
        with pytest.raises(StoreConflictError, match="subagents"):
            await store.threads.delete(
                root.thread_id,
                expected_version=1,
                active_execution_ids=frozenset({"thread-grandchild-2"}),
                busy_thread_ids=frozenset(),
            )
        with pytest.raises(StoreConflictError, match="subagents"):
            await store.threads.delete(
                root.thread_id,
                expected_version=1,
                active_execution_ids=frozenset(),
                busy_thread_ids=frozenset({"thread-child"}),
            )
        async with short_session(store.database.sessions) as session:
            assert not list(await session.scalars(select(DeletedThreadRecord)))
        deleted = await app.delete_thread(thread_id=root.thread_id, expected_version=1)
        assert set(deleted) == {root.thread_id, "thread-child", "thread-grandchild"}
        async with short_session(store.database.sessions) as session:
            assert not list(await session.scalars(select(ChildExecutionRecord)))
            assert not list(await session.scalars(select(ShareGrantRecord)))
            assert set(await session.scalars(select(DeletedThreadRecord.thread_id))) == set(deleted)
        assert all([await store.threads.get(identity) is None for identity in deleted])


async def test_delete_rejects_stale_versions_and_coordinator_with_workers(tmp_path):
    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        coordinator = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=coordinator.thread_id)
        with pytest.raises(StoreConflictError, match="worker chats first"):
            await app.delete_thread(thread_id=coordinator.thread_id, expected_version=1)
        with pytest.raises(StoreConflictError, match="changed"):
            await app.delete_thread(thread_id=worker.thread_id, expected_version=9)
        assert await app._store.threads.get(worker.thread_id) is not None
        await app.delete_thread(thread_id=worker.thread_id, expected_version=1)
        await app.delete_thread(thread_id=coordinator.thread_id, expected_version=1)
        assert not await app._store.threads.coordinators()


async def test_coordinator_deletion_previews_archived_active_items_and_guards_races(tmp_path, monkeypatch):
    started, release = Event(), Event()

    async def resolve(self, context, model_id):
        async def model(messages, info):
            started.set()
            await release.wait()
            yield "Worker finished"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with shared_server(tmp_path) as (_, app, client):
        owner = {"Authorization": "Bearer owner-test-key"}
        coordinator = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), title="Lead", coordinator=True
        )
        coordinator = await app.set_auto_followup(coordinator.thread_id, False)
        other_coordinator = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), title="Other Lead", coordinator=True
        )
        other_worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Other Worker",
            coordinator_thread_id=other_coordinator.thread_id,
        )
        independent = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), title="Independent"
        )
        worker_one = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Worker 1",
            coordinator_thread_id=coordinator.thread_id,
        )
        worker_two = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Worker 2",
            coordinator_thread_id=coordinator.thread_id,
        )
        worker_two = await app.update_thread_metadata(
            thread_id=worker_two.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=worker_two.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        saved_worker = await app._threads.get(worker_one.thread_id)
        worker_child = await app._store.threads.create(
            thread_id="thread-worker-child",
            parent_thread_id=worker_one.thread_id,
            configuration=await child_configuration(app, saved_worker),
            initial_state=saved_worker.initial_state,
        )
        await app._thread_files.stage(worker_one.thread_id, AttachmentUpload("worker.txt", b"worker file"))
        worker_dir = app._thread_files.directory(worker_one.thread_id)
        worker_draft = await app.shared_draft(worker_one.thread_id)
        worker_share, guest = await create_link(client, "thread", worker_one.thread_id, "view")

        preview_url = f"/api/threads/{coordinator.thread_id}/deletion"
        assert (await client.get(preview_url, headers=guest)).status_code == 401

        preview = (await client.get(preview_url, headers=owner)).json()
        assert preview["role"] == "coordinator"
        assert preview["expected_version"] == coordinator.metadata_version
        assert preview["worker_count"] == 2
        assert preview["archived_worker_count"] == 1
        assert preview["active_count"] == 0
        assert preview["active_worker_count"] == 0
        assert preview["active_items"] == []
        initial_digest = preview["workers_digest"]

        unconfirmed = await client.delete(
            f"/api/threads/{coordinator.thread_id}?expected_version={coordinator.metadata_version}",
            headers=owner,
        )
        assert unconfirmed.status_code == 409
        assert unconfirmed.json()["error"]["code"] == "thread_workers_conflict"

        missing_digest = await client.delete(
            f"/api/threads/{coordinator.thread_id}?expected_version={coordinator.metadata_version}&delete_workers=true",
            headers=owner,
        )
        assert missing_digest.status_code == 409
        assert missing_digest.json()["error"]["code"] == "thread_workers_conflict"

        receipt = await app.submit_thread(thread_id=worker_one.thread_id, prompt="Run")
        try:
            with fail_after(10):
                await started.wait()
            busy_preview = (await client.get(preview_url, headers=owner)).json()
            assert busy_preview["worker_count"] == 2
            assert busy_preview["archived_worker_count"] == 1
            assert busy_preview["active_count"] == 1
            assert busy_preview["active_worker_count"] == 1
            assert busy_preview["active_items"] == [
                {
                    "thread_id": worker_one.thread_id,
                    "title": "Worker 1",
                    "role": "worker",
                    "archived": False,
                    "active_root": True,
                    "active_subagents": 0,
                    "active_tools": 0,
                }
            ]
            # Default stop_active=false never stops running workers.
            blocked = await client.delete(
                f"/api/threads/{coordinator.thread_id}?expected_version={coordinator.metadata_version}"
                f"&delete_workers=true&workers_digest={initial_digest}",
                headers=owner,
            )
            assert blocked.status_code == 409
            assert blocked.json()["error"]["code"] == "thread_run_active"
            assert "worker" in blocked.json()["error"]["message"].lower()
            # Stale digest with stop_active=true must reject before cancelling the worker.
            stale_stop = await client.delete(
                f"/api/threads/{coordinator.thread_id}?expected_version={coordinator.metadata_version}"
                f"&delete_workers=true&workers_digest={'0' * 64}&stop_active=true",
                headers=owner,
            )
            assert stale_stop.status_code == 409
            assert stale_stop.json()["error"]["code"] == "thread_workers_conflict"
            assert await app._store.threads.get(worker_one.thread_id) is not None
        finally:
            release.set()
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed

        busy_child_preview = await app._threads.preview_deletion(
            coordinator.thread_id,
            active_root_ids=lambda _: frozenset(),
            active_execution_ids=frozenset(),
            busy_thread_ids=frozenset({worker_child.thread_id}),
        )
        assert busy_child_preview.active_count == 1
        assert busy_child_preview.active_worker_count == 1
        assert busy_child_preview.active_items[0].active_tools == 1

        # Replacing one worker with another (same count=2, different identity) invalidates workers_digest.
        await app.delete_thread(thread_id=worker_two.thread_id, expected_version=worker_two.metadata_version)
        worker_three = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Worker 3",
            coordinator_thread_id=coordinator.thread_id,
        )
        stale_digest = await client.delete(
            f"/api/threads/{coordinator.thread_id}?expected_version={coordinator.metadata_version}"
            f"&delete_workers=true&workers_digest={initial_digest}",
            headers=owner,
        )
        assert stale_digest.status_code == 409
        assert stale_digest.json()["error"]["code"] == "thread_workers_conflict"
        assert await app._store.threads.get(worker_three.thread_id) is not None

        refreshed = (await client.get(preview_url, headers=owner)).json()
        assert refreshed["worker_count"] == 2 and refreshed["active_count"] == 0
        deleted_response = await client.delete(
            f"/api/threads/{coordinator.thread_id}?expected_version={refreshed['expected_version']}"
            f"&delete_workers=true&workers_digest={refreshed['workers_digest']}",
            headers=owner,
        )
        assert deleted_response.status_code == 200, deleted_response.text
        deleted_ids = set(deleted_response.json())
        assert deleted_ids == {
            coordinator.thread_id,
            worker_one.thread_id,
            worker_three.thread_id,
            worker_child.thread_id,
        }
        assert not worker_dir.exists()
        assert worker_draft.closed
        assert (await client.get(worker_share + "/access", headers=guest)).status_code == 401
        for removed_id in deleted_ids:
            assert await app._store.threads.get(removed_id) is None
        for retained_id in (independent.thread_id, other_coordinator.thread_id, other_worker.thread_id):
            assert (await app.get_thread(retained_id)).thread.thread_id == retained_id


async def test_coordinator_stop_and_delete_stops_workers_without_auto_followup_wakeup(tmp_path, monkeypatch):
    worker_started = Event()
    coordinator_started = Event()
    release = Event()
    coordinator_calls = 0

    async def resolve(self, context, model_id):
        async def model(messages, info):
            nonlocal coordinator_calls
            prompt_text = str(messages)
            if "Worker run" in prompt_text:
                worker_started.set()
                await release.wait()
                yield "Worker finished"
                return
            coordinator_calls += 1
            coordinator_started.set()
            await release.wait()
            yield "Coordinator finished"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with shared_server(tmp_path) as (_, app, client):
        owner = {"Authorization": "Bearer owner-test-key"}
        # auto_followup defaults to True: stopping a worker manually would wake the Coordinator.
        coordinator = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), title="Lead", coordinator=True
        )
        assert coordinator.auto_followup is True
        worker_active = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Running Worker",
            coordinator_thread_id=coordinator.thread_id,
        )
        worker_archived = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Archived Worker",
            coordinator_thread_id=coordinator.thread_id,
        )
        await app.update_thread_metadata(
            thread_id=worker_archived.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=worker_archived.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        independent = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"), title="Keep Me")
        # Start the worker while auto_followup is paused so the Coordinator stays idle,
        # then re-enable auto_followup=True before stop-and-delete. Manual worker stop
        # would wake the idle Coordinator; stop_active=true must suppress that wakeup.
        await app.set_auto_followup(coordinator.thread_id, False)
        receipt = await app.submit_thread(thread_id=worker_active.thread_id, prompt="Worker run")
        with fail_after(10):
            await worker_started.wait()
        await app.set_auto_followup(coordinator.thread_id, True)
        preview = (await client.get(f"/api/threads/{coordinator.thread_id}/deletion", headers=owner)).json()
        assert preview["worker_count"] == 2
        assert preview["archived_worker_count"] == 1
        assert preview["active_count"] == 1
        assert preview["active_worker_count"] == 1
        assert preview["active_items"][0]["thread_id"] == worker_active.thread_id

        response = await client.delete(
            f"/api/threads/{coordinator.thread_id}?expected_version={preview['expected_version']}"
            f"&delete_workers=true&workers_digest={preview['workers_digest']}&stop_active=true",
            headers=owner,
        )
        assert response.status_code == 200, response.text
        assert set(response.json()) == {
            coordinator.thread_id,
            worker_active.thread_id,
            worker_archived.thread_id,
        }
        assert coordinator_calls == 0
        assert not coordinator_started.is_set()
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.cancelled
        assert await app._store.threads.get(coordinator.thread_id) is None
        assert await app._store.threads.get(worker_active.thread_id) is None
        assert (await app.get_thread(independent.thread_id)).thread.thread_id == independent.thread_id

        # Also verify stopping when BOTH Coordinator and worker are running simultaneously.
        coordinator_two = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), title="Lead 2", coordinator=True
        )
        worker_two = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"),
            title="Worker 2",
            coordinator_thread_id=coordinator_two.thread_id,
        )
        worker_started = Event()
        coordinator_started = Event()
        receipt_two = await app.submit_thread(thread_id=worker_two.thread_id, prompt="Worker run")
        with fail_after(10):
            await worker_started.wait()
            await coordinator_started.wait()
        preview_two = (await client.get(f"/api/threads/{coordinator_two.thread_id}/deletion", headers=owner)).json()
        assert preview_two["active_count"] == 2
        assert [item["thread_id"] for item in preview_two["active_items"]] == [
            coordinator_two.thread_id,
            worker_two.thread_id,
        ]
        response_two = await client.delete(
            f"/api/threads/{coordinator_two.thread_id}?expected_version={preview_two['expected_version']}"
            f"&delete_workers=true&workers_digest={preview_two['workers_digest']}&stop_active=true",
            headers=owner,
        )
        assert response_two.status_code == 200, response_two.text
        assert set(response_two.json()) == {coordinator_two.thread_id, worker_two.thread_id}
        assert coordinator_calls == 1
        assert (await app.wait_root_operation(receipt_two.receipt_id)).status is RootOperationStatus.cancelled


async def test_stop_and_delete_handles_active_ordinary_chat_and_timeout(tmp_path, monkeypatch):
    started, release = Event(), Event()

    async def resolve(self, context, model_id):
        async def model(messages, info):
            started.set()
            await release.wait()
            yield "Done"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with shared_server(tmp_path) as (_, app, client):
        owner = {"Authorization": "Bearer owner-test-key"}
        thread = await app.create_thread(title="Running Chat")
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Work")
        with fail_after(10):
            await started.wait()

        preview = (await client.get(f"/api/threads/{thread.thread_id}/deletion", headers=owner)).json()
        assert preview["role"] == "ordinary"
        assert preview["active_count"] == 1
        assert preview["active_items"][0]["thread_id"] == thread.thread_id
        assert preview["active_items"][0]["active_root"] is True

        # Timeout path: stubborn cancellation leaves the thread untouched and returns 409.
        original_cancel = app._root_runs.cancel_threads

        async def ignored_cancel(thread_ids):
            return ()

        app._delete_stop_seconds = 0.08
        monkeypatch.setattr(app._root_runs, "cancel_threads", ignored_cancel)
        timed_out = await client.delete(
            f"/api/threads/{thread.thread_id}?expected_version={preview['expected_version']}&stop_active=true",
            headers=owner,
        )
        assert timed_out.status_code == 409
        assert timed_out.json()["error"]["code"] == "thread_delete_stop_timeout"
        assert await app._store.threads.get(thread.thread_id) is not None

        # Restoring cancellation lets stop_active=true stop and delete cleanly.
        monkeypatch.setattr(app._root_runs, "cancel_threads", original_cancel)
        app._delete_stop_seconds = 10.0
        deleted = await client.delete(
            f"/api/threads/{thread.thread_id}?expected_version={preview['expected_version']}&stop_active=true",
            headers=owner,
        )
        assert deleted.status_code == 200, deleted.text
        assert deleted.json() == [thread.thread_id]
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.cancelled
        assert await app._store.threads.get(thread.thread_id) is None


async def test_stop_and_delete_cancels_active_subagent_and_retained_tool(tmp_path, monkeypatch):
    path = _source(tmp_path, ("explorer",))
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    tool_started = Event()
    release_tool = Event()
    stages = {"parent": 0, "child": 0}

    async def slow() -> int:
        tool_started.set()
        await release_tool.wait()
        return 42

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        lane = "parent" if "delegate" in {tool.name for tool in info.function_tools} else "child"
        stage = stages[lane]
        stages[lane] += 1
        if lane == "parent":
            if stage == 0:
                yield {
                    0: DeltaToolCall(
                        name="delegate",
                        json_args='{"subagent_name":"explorer","prompt":"Work"}',
                        tool_call_id="delegate",
                    )
                }
            else:
                yield "Parent finished"
        elif stage == 0:
            yield {0: DeltaToolCall(name="run_code", json_args='{"code":"await slow()"}', tool_call_id="runner")}
        else:
            yield "Child finished"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(agent_id="agent-main"), title="With Tool")
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Delegate")
        with fail_after(15):
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            await tool_started.wait()
            child_id = (
                (await app.query_child_executions(parent_thread_id=thread.thread_id)).executions[0].child_thread_id
            )
            preview = await app.preview_thread_deletion(thread.thread_id)
            assert preview.active_count == 1
            assert preview.active_items[0].thread_id == thread.thread_id
            assert preview.active_items[0].active_tools >= 1

            # Default stop_active=false still rejects.
            with pytest.raises(HarnessUiError) as blocked:
                await app.delete_thread(thread_id=thread.thread_id, expected_version=thread.metadata_version)
            assert blocked.value.code == "thread_run_active"

            # Confirmed stop_active=true cancels the retained tool and deletes the whole family.
            deleted = await app.delete_thread(
                thread_id=thread.thread_id, expected_version=thread.metadata_version, stop_active=True
            )
            assert set(deleted) == {thread.thread_id, child_id}
            assert await app._store.threads.get(thread.thread_id) is None
            assert await app._store.threads.get(child_id) is None


async def test_delete_rejects_active_root(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    started, release = Event(), Event()

    async def resolve(self, context, model_id):
        async def model(messages, info):
            started.set()
            await release.wait()
            yield "Finished"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Wait")
        try:
            with fail_after(10):
                await started.wait()
            with pytest.raises(HarnessUiError) as failure:
                await app.delete_thread(thread_id=thread.thread_id, expected_version=1)
            assert failure.value.code == "thread_run_active"
            assert await app._store.threads.get(thread.thread_id) is not None
        finally:
            release.set()
            await app.wait_root_operation(receipt.receipt_id)


async def test_delete_waits_for_child_completion_delivery_and_resumed_run(tmp_path, monkeypatch):
    path = _source(tmp_path, ("explorer",))
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    finish, delivery_entered, delivery_allowed, resumed, release = (Event() for _ in range(5))
    stages = {"parent": 0, "child": 0}

    async def slow() -> int:
        await finish.wait()
        return 42

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        lane = "parent" if "delegate" in {tool.name for tool in info.function_tools} else "child"
        stage = stages[lane]
        stages[lane] += 1
        if lane == "parent":
            if stage == 0:
                yield {
                    0: DeltaToolCall(
                        name="delegate",
                        json_args='{"subagent_name":"explorer","prompt":"Work"}',
                        tool_call_id="delegate",
                    )
                }
            elif stage == 1:
                yield {0: DeltaToolCall(name="wait_subagent", json_args='{"timeout_seconds":10}', tool_call_id="wait")}
            else:
                yield "Parent finished"
        elif stage == 0:
            yield {0: DeltaToolCall(name="run_code", json_args='{"code":"await slow()"}', tool_call_id="runner")}
        elif stage == 1:
            yield "Child waiting"
        else:
            resumed.set()
            await release.wait()
            yield "Child resumed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        original_delivery = app._tool_executions.deliver

        async def gated_delivery(thread_id, prompt, execution_ids):
            delivery_entered.set()
            await delivery_allowed.wait()
            return await original_delivery(thread_id, prompt, execution_ids)

        app._tool_executions.deliver = gated_delivery
        # The parent waits explicitly; an automatic result copy may arrive after
        # wait_subagent and wake it while deletion is checked.
        app._tool_executions.deliver_subagent = None
        thread = await app.create_thread(defaults=NewThreadDefaults(agent_id="agent-main"))
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Delegate")
        with fail_after(15):
            try:
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                (child,) = (await app.query_child_executions(parent_thread_id=thread.thread_id)).executions
                child_id = child.child_thread_id
                # A saved child result can be visible before its local Run finishes cleanup.
                # Release the retained tool only after the original segment retires so this
                # assertion isolates deletion fencing on delivery, not the old Run.
                segment = app._subagent_operator._active.get(child.execution_id)
                if segment is not None:
                    await segment.done.wait()
                finish.set()
                await delivery_entered.wait()
                while app._tool_executions.runtime.active:
                    await sleep(0)
                # The tool has finished, but its in-flight hint can still resume the child.
                assert not await app._subagent_operator.active_execution_ids()
                assert child_id not in app._tool_executions._pending
                assert child_id in app._tool_executions.busy_thread_ids()
                with pytest.raises(StoreConflictError) as failure:
                    await app.delete_thread(
                        thread_id=thread.thread_id, expected_version=thread.metadata_version, stop_active=False
                    )
                assert failure.value.code == "thread_run_active"
                assert await app._store.threads.get(thread.thread_id) is not None
                assert await app._store.threads.get(child_id) is not None
                # Rejection releases admission so the completion can resume normally.
                delivery_allowed.set()
                await resumed.wait()
                with pytest.raises(StoreConflictError) as failure:
                    await app.delete_thread(thread_id=thread.thread_id, expected_version=thread.metadata_version)
                assert failure.value.code == "thread_run_active"
            finally:
                finish.set()
                delivery_allowed.set()
                release.set()
            while await app._subagent_operator.active_execution_ids() or app._tool_executions.busy_thread_ids():
                await sleep(0)
            deleted = await app.delete_thread(thread_id=thread.thread_id, expected_version=thread.metadata_version)
            assert set(deleted) == {thread.thread_id, child_id}


async def test_delete_http_requires_owner_and_revokes_shared_access(tmp_path):
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread()
        prefix, guest = await create_link(client, "thread", thread.thread_id, "prompt")
        url = f"/api/threads/{thread.thread_id}?expected_version=1"
        assert (await client.delete(url, headers=guest)).status_code == 401
        owner = {"Authorization": "Bearer owner-test-key"}
        assert (await client.delete(url.replace("version=1", "version=2"), headers=owner)).status_code == 409
        response = await client.delete(url, headers=owner)
        assert response.status_code == 200, response.text
        assert response.json() == [thread.thread_id]
        missing = await client.get(f"/api/threads/{thread.thread_id}", headers=owner)
        assert missing.status_code == 400
        assert missing.json()["error"]["code"] == "thread_missing"
        assert (await client.get(prefix + "/access", headers=guest)).status_code == 401


async def test_delete_rejects_reserved_threads_and_independent_child(tmp_path):
    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = await app.create_thread()
        saved = await app._threads.get(root.thread_id)
        child = await app._store.threads.create(
            thread_id="thread-child",
            parent_thread_id=root.thread_id,
            configuration=await child_configuration(app, saved),
            initial_state=saved.initial_state,
        )
        live = await app._threads.live_thread(configuration_root=path.parent)
        memory = await app._threads.memory_thread(scope="global", project_id=None, model_id="model-test")
        for thread, code in (
            (child, "child_thread_scoped"),
            (live, "live_thread_reserved"),
            (memory, "memory_thread_read_only"),
        ):
            with pytest.raises(ThreadError) as failure:
                await app.delete_thread(thread_id=thread.thread_id, expected_version=1)
            assert failure.value.code == code
            assert await app._store.threads.get(thread.thread_id) is not None


async def test_file_removal_waits_for_local_fork_and_preserves_symlink_targets(tmp_path):
    first = ThreadFiles(tmp_path)
    second = ThreadFiles(tmp_path)
    directory = await first.touch("thread-shared")
    with fail_after(5):
        async with create_task_group() as tasks:
            async with second.fork("thread-shared", "thread-fork"):
                tasks.start_soon(first.remove, "thread-shared")
                await wait_all_tasks_blocked()
                assert directory.is_dir()
    assert not directory.exists()
    assert second.directory("thread-fork").is_dir()

    outside = tmp_path / "outside"
    outside.mkdir()
    marker = outside / "keep.txt"
    marker.write_text("keep me")
    directory.symlink_to(outside, target_is_directory=True)
    await first.remove("thread-shared")
    assert not directory.is_symlink()
    assert marker.read_text() == "keep me"


async def test_stop_and_delete_failed_after_cancelling_delivery_releases_lock_and_resumes_delivery(
    tmp_path, monkeypatch
):
    path = _write_configuration(tmp_path)
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    finish, first_entered, release_first, second_delivered = (Event() for _ in range(4))
    calls = 0

    async def slow() -> int:
        await finish.wait()
        return 7

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            yield {0: DeltaToolCall(name="run_code", json_args='{"code":"await slow()"}', tool_call_id="runner")}
        else:
            yield "Done"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        original_deliver = app._tool_executions.deliver
        deliver_attempts = 0

        async def gated_deliver(thread_id, prompt, execution_ids):
            nonlocal deliver_attempts
            deliver_attempts += 1
            if deliver_attempts == 1:
                first_entered.set()
                await release_first.wait()
            result = await original_deliver(thread_id, prompt, execution_ids)
            if deliver_attempts >= 2:
                second_delivered.set()
            return result

        app._tool_executions.deliver = gated_deliver
        thread = await app.create_thread(title="Delivery cancel recovery")
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Run background tool")
        with fail_after(15):
            try:
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                finish.set()
                await first_entered.wait()
                # Trigger stop_active=True with a valid initial version, then fail DB deletion
                # after cancelling the in-flight delivery (simulating a concurrent metadata edit).
                # The cancelled delivery must release completion_owners and restore pending/offered
                # state so suppress_delivery retries cleanly on failure.
                original_delete = app._threads.delete
                failed_once = False

                async def conflict_once(*args, **kwargs):
                    nonlocal failed_once
                    if not failed_once:
                        failed_once = True
                        raise StoreConflictError("The chat changed.", code="thread_metadata_conflict")
                    return await original_delete(*args, **kwargs)

                monkeypatch.setattr(app._threads, "delete", conflict_once)
                with pytest.raises(StoreConflictError) as conflict:
                    await app.delete_thread(
                        thread_id=thread.thread_id, expected_version=thread.metadata_version, stop_active=True
                    )
                assert conflict.value.code == "thread_metadata_conflict"
                await second_delivered.wait()
            finally:
                finish.set()
                release_first.set()
            while app._tool_executions.busy_thread_ids() or app._root_runs.busy_thread_ids((thread.thread_id,)):
                await sleep(0.01)
            refreshed = await app._store.threads.get(thread.thread_id)
            assert refreshed is not None
            deleted = await app.delete_thread(
                thread_id=thread.thread_id, expected_version=refreshed.metadata_version, stop_active=True
            )
            assert deleted == (thread.thread_id,)


async def test_stop_and_delete_ignores_concurrent_external_tool_settlement(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        thread = await app.create_thread(title="External race")
        execution = await app._tool_executions.runtime.admit_external(
            ExternalExecutionState(
                kind="ask_user_question",
                tool_identity="interaction.ask_user_question_async",
                arguments={
                    "questions": [
                        {
                            "header": "Mode",
                            "question": "Pick one?",
                            "options": [
                                {"label": "A", "description": "Option A"},
                                {"label": "B", "description": "Option B"},
                            ],
                        }
                    ]
                },
            ),
            thread_id=thread.thread_id,
            run_id="run-ext",
            tool_call_id="ext-1",
            tool_name="ask_user_question_async",
            tool_call_id_verified=True,
        )
        original_settle = app._store.tool_executions.settle_external
        raced = False

        async def racing_settle(thread_id, execution_id, *, status, value=None, error=None):
            nonlocal raced
            if not raced:
                raced = True
                await original_settle(
                    thread_id,
                    execution_id,
                    status="succeeded",
                    value={"answers": {"Pick one?": "A"}},
                )
                raise ThreadError("Already answered concurrently.", code="external_execution_conflict")
            return await original_settle(thread_id, execution_id, status=status, value=value, error=error)

        monkeypatch.setattr(app._store.tool_executions, "settle_external", racing_settle)
        preview = await app.preview_thread_deletion(thread.thread_id)
        assert preview.active_count == 1
        assert preview.active_items[0].active_tools == 1

        deleted = await app.delete_thread(
            thread_id=thread.thread_id, expected_version=preview.expected_version, stop_active=True
        )
        assert raced is True
        assert execution.execution_id
        assert deleted == (thread.thread_id,)
        assert await app._store.threads.get(thread.thread_id) is None
