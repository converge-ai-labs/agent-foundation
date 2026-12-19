"""End-to-end backend and WebSocket protocol tests for multi-drafts and atomic promotion."""

from __future__ import annotations

import base64
import json
from copy import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from a13n_harness_ui.errors import AppStateError, StoreConflictError
from a13n_harness_ui.shared_drafts import (
    DraftCommand,
    NewDraftCreate,
    NewDraftDetail,
    NewDraftPromoteRequest,
    composer_document,
    composer_values,
    options_document,
)
from a13n_harness_ui.storage.database import transaction
from a13n_harness_ui.storage.models import WebuiNewDraftRecord
from a13n_harness_ui.thread_files import AttachmentUpload
from anyio import Event, create_task_group, fail_after, sleep, wait_all_tasks_blocked
from pycrdt import Map, Text
from websockets.asyncio.client import connect
from websockets.typing import Origin

from .app_test_support import _write_configuration, asgi_app
from .protocol_test_support import draft_document, frame_until, join_draft, listener_with_app, sync_draft
from .test_device_configuration import binding, device

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def test_openapi_documents_creation_and_replay_statuses() -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings
    from a13n_harness_ui.webui import create_webui, openapi_document

    schema = openapi_document(create_webui(lambda: open_harness_ui_app(HarnessUiSettings()), api_key=None))
    for path, model in (
        ("/api/new-drafts", "NewDraftDetail"),
        ("/api/new-drafts/{draft_id}/promote", "NewDraftPromoted"),
    ):
        responses = schema["paths"][path]["post"]["responses"]
        for status in ("200", "201"):
            assert responses[status]["content"]["application/json"]["schema"] == {
                "$ref": f"#/components/schemas/{model}"
            }


async def test_new_draft_creation_requires_confirmed_scope_when_supplied(tmp_path: Path) -> None:
    configuration = _write_configuration(tmp_path)
    async with asgi_app(tmp_path / "first", configuration_path=configuration) as (api, _):
        first = (await api.get("/api/setup")).json()

    async with asgi_app(tmp_path / "second", configuration_path=configuration) as (api, _):
        second = (await api.get("/api/setup")).json()
        assert first["configuration_path"] == second["configuration_path"]
        assert first["draft_scope"] != second["draft_scope"]
        draft_id = "draft_" + "a" * 32
        draft = _draft_command(draft_id).model_dump(mode="json")
        rejected = await api.post("/api/new-drafts", json=draft | {"expected_draft_scope": first["draft_scope"]})
        assert rejected.status_code == 409, rejected.text
        assert rejected.json()["error"]["code"] == "draft_scope_conflict"
        assert (await api.get("/api/new-drafts")).json() == []

        created = await api.post("/api/new-drafts", json=draft | {"expected_draft_scope": second["draft_scope"]})
        assert created.status_code == 201, created.text
        assert created.json()["draft_id"] == draft_id


async def test_unsent_listing_excludes_hidden_app_threads(tmp_path: Path) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, _, app):
        visible = await app.create_thread()
        hidden = await app.create_thread(hidden=True)
        for thread in (visible, hidden):
            draft = await app.shared_draft(thread.thread_id)
            doc = composer_document()
            doc.get("text", type=Text).insert(0, "Unsent reply")
            await app.edit_shared_draft(
                thread.thread_id,
                draft.attach(),
                DraftCommand(
                    kind="sync", draft_id=draft.draft_id, update_base64=base64.b64encode(doc.get_update()).decode()
                ),
            )
            assert draft.unsent_since is not None
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as api:
            response = await api.get("/api/drafts")
        assert response.status_code == 200
        (reply,) = response.json()
        assert reply["thread_id"] == visible.thread_id
        assert set(reply) == {"thread_id", "draft_id", "unsent_since"}


async def test_new_draft_detail_keeps_explicit_nulls_and_acp_options(tmp_path: Path) -> None:
    defaults = {
        "project_id": None,
        "local_roots": [str(tmp_path)],
        "environment_bindings": [],
        "default_environment": None,
    }
    acp_options = {"scope": "acp-scope", "values": {"mode": "review"}}
    async with asgi_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (api, _):
        created = await api.post("/api/new-drafts", json={"defaults": defaults, "acp_options": acp_options})
        assert created.status_code == 201, created.text
        detail = created.json()
        route = f"/api/new-drafts/{detail['draft_id']}"
        loaded = await api.get(route)
        assert loaded.status_code == 200, loaded.text
        patched = await api.patch(route, json={"expected_version": detail["config_version"], "defaults": defaults})
        assert patched.status_code == 200, patched.text
        for reply in (detail, loaded.json(), patched.json()):
            assert reply.keys() == NewDraftDetail.model_fields.keys()
            assert reply["defaults"] == defaults
            assert reply["acp_options"] == {**acp_options, "labels": {}, "roles": {}}


@pytest.mark.parametrize("defaults", [{"project_id": "project-main"}, {}], ids=["selected-project", "global-project"])
async def test_new_draft_round_trip_keeps_inherited_project_directories(
    tmp_path: Path, defaults: dict[str, str]
) -> None:
    configuration = _write_configuration(tmp_path)
    devices = tmp_path / "devices"
    devices.mkdir()
    (devices / "build.yaml").write_text(device().model_dump_json())
    bindings = [binding().model_dump(mode="json")]
    project = tmp_path / "projects/main.yaml"
    with project.open("a") as file:
        file.write(f"defaults: {json.dumps({'environment_bindings': bindings, 'default_environment': 'workspace'})}\n")

    async with asgi_app(tmp_path, configuration_path=configuration) as (api, _):
        seed = composer_document()
        seed.get("text", type=Text).insert(0, "Use the Project's directories")
        created = await api.post(
            "/api/new-drafts",
            json={"defaults": defaults, "update_base64": base64.b64encode(seed.get_update()).decode()},
        )
        assert created.status_code == 201, created.text
        detail = created.json()
        route = f"/api/new-drafts/{detail['draft_id']}"
        loaded = await api.get(route)
        assert loaded.status_code == 200, loaded.text
        patched = await api.patch(
            route, json={"expected_version": detail["config_version"], "defaults": loaded.json()["defaults"]}
        )
        assert patched.status_code == 200, patched.text

        expected_directories = {
            "project_id": "project-main",
            "working_directory_mode": "project",
            "local_roots": [str(tmp_path / "workspace")],
            "environment_bindings": bindings,
            "default_environment": "workspace",
        }
        for reply in (detail, loaded.json(), patched.json()):
            preview = await api.post("/api/threads/configuration-preview", json=reply["defaults"])
            assert preview.status_code == 200, preview.text
            effective = preview.json()["configuration"]
            assert {key: effective[key] for key in expected_directories} == expected_directories
            assert reply["defaults"] == defaults
            assert reply["acp_options"] is None

        promoted = await api.post(f"{route}/promote", json={"expected_version": patched.json()["config_version"]})
        assert promoted.status_code == 201, promoted.text
        effective = promoted.json()["thread"]["configuration"]
        assert {key: effective[key] for key in expected_directories} == expected_directories

        rejected = await api.post("/api/threads/configuration-preview", json={**defaults, "default_environment": None})
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["error"]["code"] == "thread_environment_invalid"


async def test_new_draft_crud_cas_and_discard(tmp_path: Path) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, _ws, _app):
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as api:
            draft_id = "draft_" + "a" * 32
            initial = composer_document()
            initial.get("text", type=Text).insert(0, "Plan gateway refactor\nSecond line")
            payload = {
                "draft_id": draft_id,
                "defaults": {"project_id": "project-one"},
                "update_base64": base64.b64encode(initial.get_update()).decode(),
            }
            first = await api.post("/api/new-drafts", json=payload)
            assert first.status_code == 201
            body = first.json()
            assert body["draft_id"] == draft_id
            assert body["config_version"] == 1
            assert body["preview_text"] == "Plan gateway refactor"
            assert body["defaults"]["project_id"] == "project-one"

            # Idempotent create with the same draft_id returns 200 without duplicating.
            duplicate = await api.post("/api/new-drafts", json=payload)
            assert duplicate.status_code == 200
            assert duplicate.json()["draft_id"] == draft_id

            listed = (await api.get("/api/new-drafts")).json()
            assert len(listed) == 1
            assert listed[0]["draft_id"] == draft_id
            assert listed[0]["project_id"] == "project-one"
            assert listed[0]["preview_text"] == "Plan gateway refactor"

            # CAS config update succeeds on matching version and rejects stale version.
            updated = await api.patch(
                f"/api/new-drafts/{draft_id}",
                json={"expected_version": 1, "defaults": {"project_id": "project-two"}, "coordinator": True},
            )
            assert updated.status_code == 200
            assert updated.json()["config_version"] == 2
            assert updated.json()["defaults"]["project_id"] == "project-two"
            assert updated.json()["coordinator"] is True

            stale = await api.patch(
                f"/api/new-drafts/{draft_id}",
                json={"expected_version": 1, "defaults": {"project_id": "project-one"}},
            )
            assert stale.status_code == 409
            assert stale.json()["error"]["code"] == "draft_config_conflict"

            # Upload an attachment, read it back, then discard cleans both row and files.
            uploaded = await api.post(
                f"/api/new-drafts/{draft_id}/attachments?name=notes.txt",
                content=b"hello draft attachment",
                headers={"Content-Type": "text/plain"},
            )
            assert uploaded.status_code == 201
            attachment_id = uploaded.json()["attachment_id"]
            assert (await api.get(f"/api/new-drafts/{draft_id}/attachments/{attachment_id}")).content == (
                b"hello draft attachment"
            )

            discarded = await api.delete(f"/api/new-drafts/{draft_id}")
            assert discarded.status_code == 204
            assert (await api.get(f"/api/new-drafts/{draft_id}")).status_code == 404
            assert (await api.get("/api/new-drafts")).json() == []
            assert not (tmp_path / "data/drafts" / draft_id).exists()
            assert (await api.delete(f"/api/new-drafts/{draft_id}")).status_code == 204
            retried = await api.post("/api/new-drafts", json=payload)
            assert (retried.status_code, retried.json()["error"]["code"]) == (409, "draft_discarded")
            assert (await api.get(f"/api/new-drafts/{draft_id}")).status_code == 404
            assert (await api.patch(f"/api/new-drafts/{draft_id}", json={"expected_version": 2})).status_code == 404
            assert (await api.post(f"/api/new-drafts/{draft_id}/promote", json={})).status_code == 404
            assert (
                await api.post(f"/api/new-drafts/{draft_id}/attachments?name=file.txt", content=b"text")
            ).status_code == 404
            async with connect(_ws + f"/api/new-drafts/{draft_id}/connect", proxy=None, origin=Origin(http)) as peer:
                await peer.send('{"api_key":"test-only-key"}')
                assert (await frame_until(peer, lambda frame: "error" in frame))["error"]["code"] == "draft_missing"
                await peer.wait_closed()
                assert peer.close_code == 4404
            stored = await _app._store.new_drafts.get(draft_id)
            assert stored is not None and stored.discarded_at is not None
            assert (stored.document_update, stored.preview_text, stored.defaults_json) == (b"", "", "{}")


async def test_new_draft_crdt_collaborative_edit_concurrent_promote_and_attachment_handoff(tmp_path: Path) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws, app):
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as api:
            draft_id = "draft_" + "b" * 32
            seed = composer_document()
            seed.get("text", type=Text).insert(0, "Initial ")
            created = await api.post(
                "/api/new-drafts",
                json={
                    "draft_id": draft_id,
                    "defaults": {"project_id": None},
                    "update_base64": base64.b64encode(seed.get_update()).decode(),
                },
            )
            assert created.status_code == 201

            # Upload two attachments: one live inline, one dormant (for undo preservation).
            live_upload = await api.post(
                f"/api/new-drafts/{draft_id}/attachments?name=live.txt",
                content=b"live-bytes",
                headers={"Content-Type": "text/plain"},
            )
            dormant_upload = await api.post(
                f"/api/new-drafts/{draft_id}/attachments?name=undo.txt",
                content=b"undo-bytes",
                headers={"Content-Type": "text/plain"},
            )
            assert live_upload.status_code == 201 and dormant_upload.status_code == 201
            live_id = live_upload.json()["attachment_id"]
            dormant_id = dormant_upload.json()["attachment_id"]

            ws_url = ws + f"/api/new-drafts/{draft_id}/connect"
            async with (
                connect(ws_url, proxy=None, origin=Origin(http)) as peer_a,
                connect(ws_url, proxy=None, origin=Origin(http)) as peer_b,
            ):
                frame_a = await join_draft(peer_a)
                frame_b = await join_draft(peer_b)
                assert frame_a["draft_id"] == draft_id
                assert frame_b["draft_id"] == draft_id

                doc_a = draft_document(frame_a)
                live_key = "inline-11111111-1111-1111-1111-111111111111"
                dormant_key = "inline-22222222-2222-2222-2222-222222222222"
                attachments = doc_a.get("attachments", type=Map)
                attachments[live_key] = live_id
                attachments[dormant_key] = dormant_id
                text_a = doc_a.get("text", type=Text)
                text_a.insert(len(str(text_a)), f"prompt \ufffc{live_key}\ufffc")
                await sync_draft(peer_a, draft_id, doc_a)

                synced_b = await frame_until(
                    peer_b, lambda f: f.get("kind") == "draft" and "prompt" in str(draft_document(f)["text"])
                )
                prompt_text, live_refs = composer_values(draft_document(synced_b))
                assert "Initial prompt" in prompt_text
                assert live_refs == (live_id,)

                # Race two promote calls concurrently: exactly one wins (201), one gets 200.
                results: list[httpx.Response] = []

                async def do_promote(source_id: str) -> None:
                    resp = await api.post(
                        f"/api/new-drafts/{draft_id}/promote",
                        json={"expected_version": 1, "source_id": source_id},
                    )
                    results.append(resp)

                async with create_task_group() as group:
                    group.start_soon(do_promote, "input_" + "1" * 32)
                    group.start_soon(do_promote, "input_" + "2" * 32)

                statuses = sorted(r.status_code for r in results)
                assert statuses == [200, 201]
                winner = next(r.json() for r in results if r.status_code == 201)
                loser = next(r.json() for r in results if r.status_code == 200)
                assert winner["created_now"] is True
                assert loser["created_now"] is False
                thread_id = winner["thread"]["thread_id"]
                assert loser["thread"]["thread_id"] == thread_id

                # Peer websocket receives terminal redirect frame with converted_thread_id.
                with fail_after(5):
                    closed_frame = await frame_until(
                        peer_b,
                        lambda f: f.get("kind") == "draft" and f.get("closed") is True,
                    )
                assert closed_frame["converted_thread_id"] == thread_id

            # Both live and dormant attachments were handed off intact to the new Thread.
            assert (await api.get(f"/api/threads/{thread_id}/attachments/{live_id}")).content == b"live-bytes"
            assert (await api.get(f"/api/threads/{thread_id}/attachments/{dormant_id}")).content == b"undo-bytes"
            # Draft staging directory was cleaned up post-commit and draft disappeared from active index.
            assert not (tmp_path / "data/drafts" / draft_id).exists()
            assert (await api.get("/api/new-drafts")).json() == []
            # Handed-off Thread shared draft keeps exact draft_id incarnation.
            async with connect(
                ws + f"/api/threads/{thread_id}/draft/connect", proxy=None, origin=Origin(http)
            ) as thread_ws:
                handed = await join_draft(thread_ws)
                assert handed["draft_id"] == draft_id
                assert "Initial prompt" in str(draft_document(handed)["text"])

            # Explicit discard on promoted draft fails 409 without deleting the created Thread.
            assert (await api.delete(f"/api/new-drafts/{draft_id}")).status_code == 409
            assert (await api.get(f"/api/threads/{thread_id}")).status_code == 200

            # Deleting the converted Thread NEVER turns the draft back into an active draft.
            detail = (await api.get(f"/api/threads/{thread_id}")).json()
            await app.delete_thread(thread_id=thread_id, expected_version=detail["thread"]["metadata_version"])
            assert (await api.get("/api/new-drafts")).json() == []
            repromote = await api.post(f"/api/new-drafts/{draft_id}/promote", json={})
            assert repromote.status_code == 409
            assert repromote.json()["error"]["code"] == "draft_promoted_thread_deleted"


async def test_empty_new_draft_auto_cleans_after_last_editor_leaves_and_coordinator_delete_clears_owner(
    tmp_path: Path,
) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws, app):
        app._empty_draft_grace_seconds = 0.05
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as api:
            # 1. Empty draft auto-cleanup after last editor detaches.
            empty_id = "draft_" + "c" * 32
            seed = composer_document()
            seed.get("text", type=Text).insert(0, "temp")
            assert (
                await api.post(
                    "/api/new-drafts",
                    json={"draft_id": empty_id, "update_base64": base64.b64encode(seed.get_update()).decode()},
                )
            ).status_code == 201
            async with connect(ws + f"/api/new-drafts/{empty_id}/connect", proxy=None, origin=Origin(http)) as conn:
                frame = await join_draft(conn)
                doc = draft_document(frame)
                del doc.get("text", type=Text)[:]
                await sync_draft(conn, empty_id, doc)
                await frame_until(conn, lambda f: f.get("kind") == "draft" and str(draft_document(f)["text"]) == "")
                # While editor is still connected, draft exists in DB (for undo) even though absent from active list.
                assert (await api.get("/api/new-drafts")).json() == []
                assert (await api.get(f"/api/new-drafts/{empty_id}")).status_code == 200
            # After editor detaches and grace elapses, empty draft is deleted.
            for _ in range(30):
                if (await api.get(f"/api/new-drafts/{empty_id}")).status_code == 404:
                    break
                await sleep(0.05)
            assert (await api.get(f"/api/new-drafts/{empty_id}")).status_code == 404

            # 2. Deleting a Coordinator clears coordinator_thread_id on unconverted worker drafts.
            from a13n_harness_ui.surfaces import NewThreadDefaults

            projects = (await api.get("/api/projects")).json()
            project_id = projects[0]["project_id"]
            coord = await app.create_thread(defaults=NewThreadDefaults(project_id=project_id), coordinator=True)
            worker_draft_id = "draft_" + "d" * 32
            worker_doc = composer_document()
            worker_doc.get("text", type=Text).insert(0, "Worker task")
            assert (
                await api.post(
                    "/api/new-drafts",
                    json={
                        "draft_id": worker_draft_id,
                        "defaults": {"project_id": project_id},
                        "coordinator_thread_id": coord.thread_id,
                        "update_base64": base64.b64encode(worker_doc.get_update()).decode(),
                    },
                )
            ).status_code == 201
            await app.delete_thread(thread_id=coord.thread_id, expected_version=coord.metadata_version)
            refreshed = (await api.get(f"/api/new-drafts/{worker_draft_id}")).json()
            assert refreshed["coordinator_thread_id"] is None
            assert refreshed["config_version"] == 2


def _draft_command(draft_id: str, prompt: str = "Draft input") -> NewDraftCreate:
    doc = composer_document()
    doc.get("text", type=Text).insert(0, prompt)
    return NewDraftCreate(draft_id=draft_id, update_base64=base64.b64encode(doc.get_update()).decode())


@pytest.mark.parametrize("room", ["warm", "cold", "unloaded"])
async def test_submit_immediately_after_promoting_without_thread_editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, room: str
) -> None:
    from contextlib import AsyncExitStack

    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.models.function import FunctionModel

    async def model(_messages, _info):
        yield "Completed"

    async def resolve(_self, _context, _model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws, app):
        async with (
            httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as api,
            AsyncExitStack() as editors,
        ):
            draft_id = "draft_" + "d" * 32
            command = _draft_command(draft_id)
            created = await api.post("/api/new-drafts", json=command.model_dump(mode="json"))
            assert created.status_code == 201, created.text
            update = command.update_base64
            if room == "warm":
                peer = await editors.enter_async_context(
                    connect(ws + f"/api/new-drafts/{draft_id}/connect", proxy=None, origin=Origin(http))
                )
                initial = await join_draft(peer)
                doc = draft_document(initial)
                doc.get("text", type=Text).insert(0, "Edited: ")
                await sync_draft(peer, draft_id, doc)
                synced = await frame_until(
                    peer,
                    lambda frame: (
                        frame.get("kind") == "draft" and composer_values(draft_document(frame))[0].startswith("Edited")
                    ),
                )
                update = synced["update_base64"]
            else:
                assert draft_id not in app._new_shared_drafts

            promoted = await api.post(f"/api/new-drafts/{draft_id}/promote", json={})
            assert promoted.status_code == 201, promoted.text
            thread_id = promoted.json()["thread"]["thread_id"]
            assert thread_id in app._shared_drafts
            capture = {"draft_id": draft_id, "update_base64": update}
            body = {"parts": ["Edited: Draft input" if room == "warm" else "Draft input"], "draft": capture}
            if room == "unloaded":
                removed = app._shared_drafts.pop(thread_id)
                assert not removed.participants
                for missing_storage in (False, True):
                    if missing_storage:
                        missing_thread = await app.create_thread()
                        destination = missing_thread.thread_id
                        rejected_body = body
                    else:
                        destination = thread_id
                        rejected_body = {**body, "draft": {**capture, "draft_id": "draft_" + "f" * 32}}
                    rejected = await api.post(f"/api/threads/{destination}/submit", json=rejected_body)
                    assert rejected.status_code == 409, rejected.text
                    assert rejected.json()["error"]["code"] == "draft_instance_conflict"
                    assert destination not in app._shared_drafts

            receipt = await api.post(f"/api/threads/{thread_id}/submit", json=body)
            assert receipt.status_code == 200, receipt.text
            assert receipt.json()["receipt_id"]
            stored = await app._store.drafts.get(thread_id)
            assert stored is not None and stored.draft_id == draft_id and stored.unsent_since is None
            cleared = composer_document()
            cleared.apply_update(stored.document_update)
            assert composer_values(cleared) == ("", ())
            assert (await api.get("/api/drafts")).json() == []
            async with connect(ws + f"/api/threads/{thread_id}/draft/connect", proxy=None, origin=Origin(http)) as peer:
                frame = await join_draft(peer)
                assert frame["draft_id"] == draft_id
                assert composer_values(draft_document(frame)) == ("", ())


async def test_cold_promotion_fences_editor_join(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (_, _, app):
        draft_id = "draft_" + "e" * 32
        await app.create_new_draft(_draft_command(draft_id))
        creating, release, joining = Event(), Event(), Event()
        create = app._threads.create
        promoted = []
        redirects = []

        async def blocked_create(**kwargs):
            creating.set()
            await release.wait()
            return await create(**kwargs)

        monkeypatch.setattr(app._threads, "create", blocked_create)

        async def promote():
            promoted.append(await app.promote_new_draft(draft_id))

        async def join():
            joining.set()
            async with app.new_draft_editor(draft_id) as (draft, _):
                redirects.append(draft.converted_thread_id)

        with fail_after(5):
            async with create_task_group() as group:
                group.start_soon(promote)
                await creating.wait()
                group.start_soon(join)
                await joining.wait()
                await wait_all_tasks_blocked()
                assert not redirects and draft_id not in app._new_shared_drafts
                release.set()
        assert redirects == [promoted[0].thread.thread_id]


async def test_empty_draft_cleanup_fences_rejoining_editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (_, _, app):
        app._empty_draft_grace_seconds = 0
        draft_id = "draft_" + "f" * 32
        await app.create_new_draft(NewDraftCreate(draft_id=draft_id))
        deleting, release, joining = Event(), Event(), Event()
        delete = app._store.new_drafts.delete_if_empty
        outcomes = []

        async def blocked_delete(identity):
            deleting.set()
            await release.wait()
            return await delete(identity)

        monkeypatch.setattr(app._store.new_drafts, "delete_if_empty", blocked_delete)

        async def join():
            joining.set()
            try:
                async with app.new_draft_editor(draft_id):
                    outcomes.append("attached")
            except AppStateError as error:
                outcomes.append(error.code)

        with fail_after(5):
            async with create_task_group() as group:
                group.start_soon(app._cleanup_empty_new_draft, draft_id)
                await deleting.wait()
                group.start_soon(join)
                await joining.wait()
                await wait_all_tasks_blocked()
                assert not outcomes
                release.set()
        assert outcomes == ["draft_missing"]
        with pytest.raises(AppStateError, match="discarded"):
            await app.create_new_draft(_draft_command(draft_id))


async def test_expiry_reserves_identity_without_retaining_draft_contents(tmp_path: Path) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (_, _, app):
        draft_id = "draft_" + "9" * 32
        await app.create_new_draft(_draft_command(draft_id))
        async with transaction(app._store.database.sessions) as session:
            row = await session.get(WebuiNewDraftRecord, draft_id)
            assert row is not None
            row.updated_at = datetime.now(UTC) - timedelta(days=31)
        await app._prune_drafts()
        saved = await app._store.new_drafts.get(draft_id)
        assert saved is not None and saved.discarded_at is not None and not saved.document_update
        with pytest.raises(AppStateError, match="discarded"):
            await app.create_new_draft(_draft_command(draft_id, "Offline edit"))


async def test_cross_app_promotion_returns_database_winner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (_, _, app):
        draft_id = "draft_" + "8" * 32
        await app.create_new_draft(_draft_command(draft_id))
        other = copy(app)
        other._new_draft_locks = {}
        other._new_shared_drafts = {}
        other._new_draft_summary_state = {}
        finished, creating = [], []
        both_creating = Event()
        create = app._threads.create

        async def race(**kwargs):
            creating.append(kwargs)
            if len(creating) == 2:
                both_creating.set()
            await both_creating.wait()
            return await create(**kwargs)

        monkeypatch.setattr(app._threads, "create", race)

        async def promote(owner, source):
            finished.append(await owner.promote_new_draft(draft_id, NewDraftPromoteRequest(source_id=source)))

        with fail_after(5):
            async with create_task_group() as group:
                group.start_soon(promote, app, "input_" + "1" * 32)
                group.start_soon(promote, other, "input_" + "2" * 32)
        winner, loser = sorted(finished, key=lambda result: not result.created_now)
        assert winner.created_now and not loser.created_now
        assert winner.thread.thread_id == loser.thread.thread_id
        assert winner.conversion_source_id == loser.conversion_source_id


async def test_failed_promotion_removes_only_its_staged_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws, app):
        draft_id = "draft_" + "7" * 32
        await app.create_new_draft(_draft_command(draft_id))
        attachment = await app.stage_new_draft_attachment(draft_id, AttachmentUpload(name="file.txt", data=b"data"))
        async with connect(ws + f"/api/new-drafts/{draft_id}/connect", proxy=None, origin=Origin(http)) as peer:
            doc = draft_document(await join_draft(peer))
            key = "inline-11111111-1111-1111-1111-111111111111"
            doc.get("attachments", type=Map)[key] = attachment.attachment_id
            await sync_draft(peer, draft_id, doc)
            await frame_until(
                peer, lambda f: f.get("kind") == "draft" and key in draft_document(f).get("attachments", type=Map)
            )
            failed = []

            async def refuse(*, thread_id, **_kwargs):
                failed.append(thread_id)
                assert (await app._thread_files.read(thread_id, attachment.attachment_id))[1] == b"data"
                raise StoreConflictError("Test rollback", code="draft_config_conflict")

            with monkeypatch.context() as patch:
                patch.setattr(app._store.threads, "create", refuse)
                with pytest.raises(StoreConflictError, match="Test rollback"):
                    await app.promote_new_draft(draft_id)
            assert len(failed) == 1 and not app._thread_files.directory(failed[0]).exists()
            assert (await app.read_new_draft_attachment(draft_id, attachment.attachment_id))[1] == b"data"
            promoted = await app.promote_new_draft(draft_id)
            assert promoted.thread.thread_id != failed[0] and promoted.created_now
            assert (await app._thread_files.read(promoted.thread.thread_id, attachment.attachment_id))[1] == b"data"


async def test_initial_prediction_and_caller_thread_identity_are_rejected(tmp_path: Path) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, _, app):
        draft_id = "draft_" + "6" * 32
        options = options_document()
        options.get("options", type=Map)["prediction"] = {"continuation_id": "fake", "text": "Injected"}
        async with httpx.AsyncClient(base_url=http, headers={"Authorization": "Bearer test-only-key"}) as api:
            payload = _draft_command(draft_id).model_dump(exclude_none=True)
            rejected = await api.post(
                "/api/new-drafts",
                json={
                    **payload,
                    "options_update_base64": base64.b64encode(options.get_update()).decode(),
                },
            )
            assert rejected.status_code == 400 and "Host owns" in rejected.json()["error"]["message"]
            assert (await api.post("/api/new-drafts", json=payload)).status_code == 201
            existing = await app.create_thread()
            response = await api.post(f"/api/new-drafts/{draft_id}/promote", json={"thread_id": existing.thread_id})
            assert response.status_code == 400
            assert (await app.get_new_draft(draft_id)).converted_thread_id is None


async def test_draft_webui_routes_are_recognized_for_direct_loads(tmp_path: Path) -> None:
    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, _, _):
        async with httpx.AsyncClient(base_url=http) as client:
            for path in ("/drafts", f"/drafts/draft_{'7' * 32}"):
                response = await client.get(path)
                assert response.status_code in {200, 503}
                if response.status_code == 503:
                    assert response.json()["error"]["code"] == "assets_unavailable"
            unknown = await client.get("/drafts/a/extra")
            assert unknown.status_code == 404
            assert unknown.json()["error"]["code"] == "not_found"
