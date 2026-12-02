"""Shared pins stay global, ordered by pin time, and independent of recency and execution."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import ObjectKind, ObjectRef, open_local_store
from a13n_harness_ui.storage.contracts import ThreadReadModel
from anyio import Event, fail_after
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import event

from .protocol_test_support import listener
from .test_app import _write_configuration
from .test_configuration_protocol import HEADERS, settled
from .test_thread_repository import _configuration, _initial

pytestmark = pytest.mark.anyio


async def test_pin_metadata_preserves_recency_checkpoint_and_version_boundaries(tmp_path):
    settings = StorageSettings(data_root=tmp_path)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with open_local_store(settings) as store:
        original = await store.threads.create(
            thread_id="thread-pin", configuration=_configuration(), initial_state=_initial(), created_at=start
        )
        assert original.pinned is False and original.pinned_at is None
        pin_time = start + timedelta(seconds=10)
        pinned = await store.threads.update_metadata(
            thread_id=original.thread_id,
            expected_version=1,
            title=None,
            archived=False,
            pinned=True,
            updated_at=pin_time,
        )
        assert pinned.pinned and pinned.pinned_at == pin_time and pinned.metadata_version == 2
        assert pinned.updated_at == pin_time
        assert pinned.touched_at == original.touched_at
        assert pinned.activity_at == original.activity_at
        # Re-pinning is a no-op and preserves pinned_at and metadata_version.
        unchanged = await store.threads.update_metadata(
            thread_id=original.thread_id,
            expected_version=2,
            title=None,
            archived=False,
            pinned=True,
            updated_at=start + timedelta(seconds=20),
        )
        assert unchanged == pinned
        with pytest.raises(StoreConflictError):
            await store.threads.update_metadata(
                thread_id=original.thread_id, expected_version=1, title=None, archived=False, pinned=False
            )
        # Unrelated metadata edits and checkpoints preserve pinned_at.
        renamed = await store.threads.update_metadata(
            thread_id=original.thread_id,
            expected_version=2,
            title="Pinned spec",
            archived=False,
            updated_at=start + timedelta(seconds=30),
        )
        assert renamed.pinned_at == pin_time and renamed.metadata_version == 3
        await store.threads.select_continuation(
            thread_id=original.thread_id,
            expected=None,
            replacement=ObjectRef(
                object_kind=ObjectKind.continuation, object_schema_version="1", logical_digest="2" * 64
            ),
            read_model=ThreadReadModel(),
        )
    async with open_local_store(settings) as store:
        saved = await store.threads.get(original.thread_id)
        assert saved is not None and saved.pinned and saved.pinned_at == pin_time and saved.metadata_version == 3
        assert saved.title == "Pinned spec" and saved.touched_at == original.touched_at
        assert (await store.threads.list(pinned=True, sort="pinned"))[1] == 1
        assert (await store.threads.list(pinned=False))[1] == 0
        unpinned = await store.threads.update_metadata(
            thread_id=original.thread_id,
            expected_version=3,
            title="Pinned spec",
            archived=False,
            pinned=False,
            updated_at=start + timedelta(seconds=50),
        )
        assert unpinned.pinned is False and unpinned.pinned_at is None and unpinned.metadata_version == 4
        assert unpinned.touched_at == original.touched_at


async def test_http_pins_are_global_ordered_and_excluded_from_unpinned_lists(tmp_path):
    configuration = _write_configuration(tmp_path)
    async with listener(tmp_path, configuration_path=configuration) as (http, _):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            first_pin = (await api.post("/api/threads", json={"title": "First pinned"})).json()
            second_pin = (
                await api.post("/api/threads", json={"defaults": {"project_id": None}, "title": "Projectless pin"})
            ).json()
            recent = [
                (await api.post("/api/threads", json={"title": f"Recent {i}"})).json()["thread_id"] for i in range(6)
            ]
            for thread in (first_pin, second_pin):
                response = await api.patch(
                    f"/api/threads/{thread['thread_id']}/metadata",
                    json={"expected_version": 1, "patch": {"pinned": True}},
                )
                assert response.status_code == 200
                body = response.json()
                assert body["pinned"] is True and body["pinned_at"] is not None
                assert body["touched_at"] == thread["touched_at"]

            # Global pinned query returns all unarchived pinned threads newest-pinned first.
            pinned_page = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert [row["thread"]["thread_id"] for row in pinned_page["rows"]] == [
                second_pin["thread_id"],
                first_pin["thread_id"],
            ]
            assert pinned_page["total"] == 2

            # Unpinned project query excludes pinned rows without consuming the 5-row quota.
            project_params = {
                "project_id": "project-main",
                "include_active": "true",
                "include_starred": "true",
                "pinned": "false",
                "limit": 5,
            }
            project_page = (await api.get("/api/threads/activity", params=project_params)).json()
            assert [row["thread"]["thread_id"] for row in project_page["rows"]] == recent[::-1][:5]
            assert project_page["total"] == 6
            assert project_page["next_cursor"] is not None

            # Cursor enforces matching pinned filter.
            mismatch = await api.get(
                "/api/threads/activity",
                params={**project_params, "pinned": "true", "cursor": project_page["next_cursor"]},
            )
            assert mismatch.status_code >= 400

            # Search omits pinned filter and still finds pinned threads.
            search = (await api.get("/api/threads/activity", params={"query": "First pinned"})).json()
            assert len(search["rows"]) == 1 and search["rows"][0]["thread"]["pinned"] is True

            # Null pin and stale version fail explicitly.
            endpoint = f"/api/threads/{first_pin['thread_id']}/metadata"
            assert (
                await api.patch(endpoint, json={"expected_version": 2, "patch": {"pinned": None}})
            ).status_code >= 400
            assert (
                await api.patch(endpoint, json={"expected_version": 1, "patch": {"pinned": False}})
            ).status_code == 409

            # Archiving hides a pinned thread from global pinned navigation while retaining pin state on restore.
            archived = (await api.patch(endpoint, json={"expected_version": 2, "patch": {"archived": True}})).json()
            assert archived["pinned"] is True
            after_archive = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert [row["thread"]["thread_id"] for row in after_archive["rows"]] == [second_pin["thread_id"]]
            assert (
                await api.patch(endpoint, json={"expected_version": 3, "patch": {"archived": False}})
            ).status_code == 200
            after_restore = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert [row["thread"]["thread_id"] for row in after_restore["rows"]] == [
                second_pin["thread_id"],
                first_pin["thread_id"],
            ]

            # Unpinning returns the thread to unpinned lists without altering touched_at.
            unpinned = (await api.patch(endpoint, json={"expected_version": 4, "patch": {"pinned": False}})).json()
            assert unpinned["pinned"] is False and unpinned["pinned_at"] is None
            assert unpinned["touched_at"] == first_pin["touched_at"]
            after_unpin = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert [row["thread"]["thread_id"] for row in after_unpin["rows"]] == [second_pin["thread_id"]]
            project_after = (await api.get("/api/threads/activity", params=project_params)).json()
            assert project_after["total"] == 7

            # Forking a pinned thread creates an unpinned copy.
            forked = (await api.post(f"/api/threads/{second_pin['thread_id']}/fork")).json()
            assert forked["pinned"] is False and forked["pinned_at"] is None

            # Coordinators can be pinned; workers and Bot cannot.
            coordinator = (await api.post("/api/threads", json={"title": "Coord", "coordinator": True})).json()
            worker = (
                await api.post(
                    "/api/threads",
                    json={"title": "Worker", "coordinator_thread_id": coordinator["thread_id"]},
                )
            ).json()
            coord_pin = await api.patch(
                f"/api/threads/{coordinator['thread_id']}/metadata",
                json={"expected_version": 1, "patch": {"pinned": True}},
            )
            assert coord_pin.status_code == 200 and coord_pin.json()["pinned"] is True
            worker_pin = await api.patch(
                f"/api/threads/{worker['thread_id']}/metadata",
                json={"expected_version": 1, "patch": {"pinned": True}},
            )
            assert worker_pin.status_code >= 400 and worker_pin.json()["error"]["code"] == "worker_pin_unsupported"
            bot_pin = await api.patch(
                f"/api/threads/{BOT_THREAD_ID}/metadata",
                json={"expected_version": 1, "patch": {"pinned": True}},
            )
            assert bot_pin.status_code >= 400

    # Pinned threads and order survive restart.
    async with listener(tmp_path, configuration_path=configuration) as (http, _):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            pinned_page = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert [row["thread"]["thread_id"] for row in pinned_page["rows"]] == [
                coordinator["thread_id"],
                second_pin["thread_id"],
            ]


async def test_pin_during_run_survives_completion_and_stays_in_pinned_list(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    started, release = Event(), Event()

    async def stream(messages, info):
        started.set()
        await release.wait()
        yield "Finished"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with listener(tmp_path, configuration_path=configuration) as (http, _):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            thread = (await api.post("/api/threads", json={})).json()
            thread_id = thread["thread_id"]
            receipt = (await api.post(f"/api/threads/{thread_id}/submit", json={"parts": ["Work"]})).json()
            with fail_after(10):
                await started.wait()
            updated = await api.patch(
                f"/api/threads/{thread_id}/metadata", json={"expected_version": 1, "patch": {"pinned": True}}
            )
            assert updated.status_code == 200 and updated.json()["root_activity"]["state"] == "running"
            pinned_page = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert len(pinned_page["rows"]) == 1
            assert pinned_page["rows"][0]["thread"]["pinned"] is True
            assert pinned_page["rows"][0]["thread"]["root_activity"]["state"] == "running"
            unpinned_page = (
                await api.get(
                    "/api/threads/activity",
                    params={"include_active": "true", "pinned": "false", "limit": 5},
                )
            ).json()
            assert unpinned_page["active_rows"] == [] and unpinned_page["rows"] == []
            release.set()
            assert (await settled(api, receipt["receipt_id"]))["status"] == "completed"
            pinned_after = (await api.get("/api/threads/activity", params={"pinned": "true", "limit": 100})).json()
            assert len(pinned_after["rows"]) == 1
            assert pinned_after["rows"][0]["thread"]["pinned"] is True
            assert pinned_after["rows"][0]["thread"]["root_activity"]["state"] == "inactive"


async def test_pinned_idle_coordinator_surfaces_active_workers_in_activity_page(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    started_count = 0
    both_started, release = Event(), Event()

    async def stream(messages, info):
        nonlocal started_count
        started_count += 1
        if started_count >= 2:
            both_started.set()
        await release.wait()
        yield "Worker done"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with listener(tmp_path, configuration_path=configuration) as (http, _):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            coordinator = (await api.post("/api/threads", json={"title": "Lead", "coordinator": True})).json()
            pin_response = await api.patch(
                f"/api/threads/{coordinator['thread_id']}/metadata",
                json={"expected_version": 1, "patch": {"pinned": True}},
            )
            assert pin_response.status_code == 200
            worker_one = (
                await api.post(
                    "/api/threads",
                    json={"title": "W1", "coordinator_thread_id": coordinator["thread_id"]},
                )
            ).json()
            worker_two = (
                await api.post(
                    "/api/threads",
                    json={"title": "W2", "coordinator_thread_id": coordinator["thread_id"]},
                )
            ).json()
            receipt_one = (
                await api.post(f"/api/threads/{worker_one['thread_id']}/submit", json={"parts": ["Run 1"]})
            ).json()
            receipt_two = (
                await api.post(f"/api/threads/{worker_two['thread_id']}/submit", json={"parts": ["Run 2"]})
            ).json()
            with fail_after(10):
                await both_started.wait()

            pinned_page = (
                await api.get(
                    "/api/threads/activity",
                    params={"pinned": "true", "include_active": "true", "limit": 100},
                )
            ).json()
            assert [row["thread"]["thread_id"] for row in pinned_page["rows"]] == [coordinator["thread_id"]]
            assert {row["thread"]["thread_id"] for row in pinned_page["active_rows"]} == {
                worker_one["thread_id"],
                worker_two["thread_id"],
            }
            for extra in (
                {"project_scope": "projectless"},
                {"project_id": "missing-project"},
                {"archived_only": "true"},
                {"query": "unmatched"},
                {"independent_only": "true"},
            ):
                scoped = (
                    await api.get(
                        "/api/threads/activity",
                        params={"pinned": "true", "include_active": "true", "limit": 100, **extra},
                    )
                ).json()
                assert scoped["active_rows"] == []

            release.set()
            assert (await settled(api, receipt_one["receipt_id"]))["status"] == "completed"
            assert (await settled(api, receipt_two["receipt_id"]))["status"] == "completed"
            after = (
                await api.get(
                    "/api/threads/activity",
                    params={"pinned": "true", "include_active": "true", "limit": 100},
                )
            ).json()
            assert after["active_rows"] == []


async def test_pinned_queries_use_partial_index_without_temp_sort(tmp_path):
    settings = StorageSettings(data_root=tmp_path)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with open_local_store(settings) as store:
        for index in range(3):
            created = await store.threads.create(
                thread_id=f"pinned-{index}",
                configuration=_configuration(),
                initial_state=_initial(),
                created_at=start + timedelta(seconds=index),
            )
            await store.threads.update_metadata(
                thread_id=created.thread_id,
                expected_version=1,
                title=None,
                archived=False,
                pinned=True,
                updated_at=start + timedelta(seconds=10 + index),
            )

        captured: list[tuple[str, object]] = []

        def on_execute(conn, cursor, statement, parameters, context, executemany):
            if "FROM thread" in statement and "pinned_at IS NOT NULL" in statement:
                captured.append((statement, parameters))

        sync_engine = store.database.engine.sync_engine
        event.listen(sync_engine, "before_cursor_execute", on_execute)
        try:
            first_rows, total = await store.threads.list(include_archived=False, pinned=True, sort="pinned", limit=2)
            assert total == 3 and len(first_rows) == 2 and first_rows[-1].pinned_at is not None
            await store.threads.list(
                include_archived=False,
                pinned=True,
                sort="pinned",
                limit=2,
                before=(first_rows[-1].pinned_at, first_rows[-1].thread_id),
            )
        finally:
            event.remove(sync_engine, "before_cursor_execute", on_execute)

        assert len(captured) >= 3
        async with store.database.engine.connect() as conn:
            for statement, parameters in captured:
                raw_conn = (await conn.get_raw_connection()).driver_connection
                cursor = await raw_conn.execute(f"EXPLAIN QUERY PLAN {statement}", parameters)
                plan_lines = [row[3] for row in await cursor.fetchall()]
                await cursor.close()
                plan = "\n".join(plan_lines)
                assert "USING INDEX ix_thread_pinned" in plan
                assert "USE TEMP B-TREE" not in plan
