"""Real App/HTTP guest admission is independent of instance administrative access."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
import yaml
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.surfaces import NewThreadDefaults
from a13n_harness_ui.webui import create_webui

from .test_app import _CompletedReconstructor, _settings, _write_configuration
from .test_coordinators import coordinator_configuration
from .test_sharing import owned_child

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@asynccontextmanager
async def shared_server(tmp_path, *, skip_auth=False, share_computer=False, configuration=None):
    configuration = configuration or _write_configuration(tmp_path)
    owner = None

    @asynccontextmanager
    async def factory():
        nonlocal owner
        async with open_harness_ui_app(
            _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False}),
            configuration_path=configuration,
            host_mode="webui",
            share_computer=share_computer,
            instrumentation=None,
        ) as app:
            owner = app
            yield app

    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index.html").write_text("<html>Guest shell</html>")
    server = create_webui(factory, api_key=None if skip_auth else "owner-test-key", static_root=assets)
    async with server.router.lifespan_context(server):
        assert owner is not None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client:
            yield server, owner, client


async def create_link(client, scope, target_id, permission="view"):
    response = await client.post(
        "/api/shares",
        headers={"Authorization": "Bearer owner-test-key"},
        json={"scope": scope, "target_id": target_id, "permission": permission},
    )
    assert response.status_code == 200, response.text
    created = response.json()
    return f"/api/shared/{created['grant']['share_id']}", {"Authorization": f"Bearer {created['key']}"}


async def test_share_lifetime_distinguishes_omission_from_null(tmp_path):
    owner = {"Authorization": "Bearer " + "owner-test-key"}
    async with shared_server(tmp_path) as (_, _, client):
        target = {"scope": "project", "target_id": "project-main"}
        grants = []
        for payload, hours in [
            ({}, 24),
            ({"lifetime_hours": 1}, 1),
            ({"lifetime_hours": 168}, 168),
            ({"lifetime_hours": None}, None),
        ]:
            response = await client.post("/api/shares", headers=owner, json=target | payload)
            assert response.status_code == 200, response.text
            grant = response.json()["grant"]
            grants.append(grant)
            if hours is None:
                assert grant["expires_at"] is None
                guest = {"Authorization": "Bearer " + response.json()["key"]}
                access = await client.get(f"/api/shared/{grant['share_id']}/access", headers=guest)
                assert access.status_code == 200
                assert access.json()["grant"] == grant
            else:
                assert datetime.fromisoformat(grant["expires_at"]) - datetime.fromisoformat(
                    grant["created_at"]
                ) == timedelta(hours=hours)

        permanent_path = f"/api/shares/{grants[-1]['share_id']}"
        rejected = await client.patch(
            permanent_path, headers=owner, json={"permission": "prompt", "lifetime_hours": 24}
        )
        assert rejected.status_code == 400
        listed = await client.get("/api/shares", headers=owner, params=target)
        assert listed.json() == grants[::-1]


async def test_webui_send_shortcut_uses_accepted_root_configuration(tmp_path):
    root = tmp_path / "a13n-harness-ui.yaml"
    source_path = f"/api/configuration/sources/{root.name}"
    owner = {"Authorization": "Bearer owner-test-key"}
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread(title="Shared composer")
        prefix, guest = await create_link(client, "thread", thread.thread_id, permission="prompt")

        async def shortcuts():
            status = await client.get("/api/status", headers=owner)
            access = await client.get(prefix + "/access", headers=guest)
            assert status.status_code == access.status_code == 200
            return status.json()["app"]["send_shortcut"], access.json()["send_shortcut"]

        assert await shortcuts() == ("enter", "enter")
        original = root.read_text()
        body = {"content": original + "webui: {send_shortcut: mod-enter}\n"}
        denied = await client.put(source_path, headers=guest, json=body)
        assert denied.status_code == 401
        saved = await client.put(source_path, headers=owner, json=body)
        assert saved.status_code == 200, saved.text
        assert yaml.safe_load(root.read_text())["webui"]["send_shortcut"] == "mod-enter"
        assert await shortcuts() == ("mod-enter", "mod-enter")

        rejected = await client.put(
            source_path, headers=owner, json={"content": original + "webui: {send_shortcut: shift-enter}\n"}
        )
        assert rejected.status_code == 400
        assert rejected.json()["error"]["code"] == "settings_invalid"
        assert yaml.safe_load(root.read_text())["webui"]["send_shortcut"] == "mod-enter"
        assert await shortcuts() == ("mod-enter", "mod-enter")


async def test_workbench_shortcuts_follow_accepted_owner_configuration_and_stay_private(tmp_path):
    root = tmp_path / "a13n-harness-ui.yaml"
    source_path = f"/api/configuration/sources/{root.name}"
    owner = {"Authorization": "Bearer " + "owner-test-key"}
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread(title="Workbench shortcuts")
        prefix, guest = await create_link(client, "thread", thread.thread_id, permission="prompt")
        original = root.read_text()

        async def shortcuts():
            status = await client.get("/api/status", headers=owner)
            assert status.status_code == 200
            return status.json()["app"]["shortcuts"]

        assert await shortcuts() == {}
        configured = {"search_chats": "both", "terminal": "off", "new_chat": "mod-shift-o"}
        body = {
            "content": original
            + 'webui:\n  shortcuts:\n    search_chats: both\n    terminal: "off"\n    new_chat: mod-shift-o\n'
        }
        saved = await client.put(source_path, headers=owner, json=body)
        assert saved.status_code == 200, saved.text
        assert await shortcuts() == configured
        assert yaml.safe_load(root.read_text())["webui"]["shortcuts"] == configured

        shared = await client.get(prefix + "/access", headers=guest)
        assert shared.status_code == 200
        assert "shortcuts" not in shared.json()
        assert shared.json()["send_shortcut"] == "enter"

        invalid = {"content": original + "webui: {shortcuts: {search_chats: mod-shift-o}}\n"}
        rejected = await client.put(source_path, headers=owner, json=invalid)
        assert rejected.status_code == 400
        assert rejected.json()["error"]["code"] == "settings_invalid"
        assert await shortcuts() == configured


async def test_shared_access_title_tracks_metadata_and_saved_first_input(tmp_path):
    async with shared_server(tmp_path, skip_auth=True) as (_, app, client):
        thread = await app.create_thread(title="Untitled conversation")
        prefix, guest = await create_link(client, "thread", thread.thread_id)
        metadata = f"/api/threads/{thread.thread_id}/metadata"

        async def access_title():
            response = await client.get(prefix + "/access", headers=guest)
            assert response.status_code == 200
            return response.json()["title"]

        async def update_title(title):
            current = (await app.get_thread(thread.thread_id)).thread
            response = await client.patch(
                metadata,
                json={"expected_version": current.metadata_version, "patch": {"title": title}},
            )
            assert response.status_code == 200, response.text
            assert response.json()["title"] == title

        assert await access_title() == "Untitled conversation"
        await update_title(None)
        assert await access_title() is None
        await update_title("Renamed")
        assert await access_title() == "Renamed"

        app._root_runs._executor._agents = _CompletedReconstructor()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Compare the design options")
        await app.wait_root_operation(receipt.receipt_id)
        await update_title(None)
        assert await access_title() == "Compare the design options"


async def test_guest_cannot_read_other_threads_or_call_owner_apis(tmp_path):
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread(title="Shared design")
        private = await app.create_thread(title="Private design")
        prefix, headers = await create_link(client, "thread", thread.thread_id)
        response = await client.get(prefix + "/access", headers=headers)
        assert response.status_code == 200 and response.json()["title"] == "Shared design"
        assert (await client.get(prefix + "/access")).status_code == 401
        assert (
            await client.get(prefix + "/access", headers={"Authorization": "Bearer owner-test-key"})
        ).status_code == 401
        response = await client.get(prefix + f"/threads/{thread.thread_id}", headers=headers)
        assert response.status_code == 200
        assert "run" not in response.json()["available_actions"]
        assert (await client.get(prefix + f"/threads/{private.thread_id}", headers=headers)).status_code == 401
        for path in (
            "/api/status",
            "/api/update-notices",
            "/api/shares",
            "/api/configuration/sources",
            "/api/host/files",
            "/api/presence",
        ):
            assert (await client.get(path, headers=headers)).status_code == 401
        assert (await client.post(prefix + "/update-notices/check", headers=headers)).status_code in {404, 405}
        for method, path in (
            ("POST", "/api/update-notices/check"),
            ("POST", "/api/threads/read"),
            ("POST", f"/api/threads/{thread.thread_id}/unread"),
            ("GET", "/api/browser"),
            ("POST", "/api/browser/prepare"),
            ("POST", "/api/browser/scan"),
            ("POST", "/api/browser/check"),
            ("POST", "/api/browser/macos/settings"),
            ("GET", f"/api/threads/{thread.thread_id}/browser"),
            ("POST", f"/api/threads/{thread.thread_id}/browser/access"),
            ("GET", f"/api/threads/{thread.thread_id}/tool-executions"),
            *(
                ("POST", f"/api/threads/{thread.thread_id}/browser/{action}")
                for action in ("start", "reset", "close", "take-control", "handback", "viewport")
            ),
        ):
            assert (await client.request(method, path, headers=headers)).status_code == 401
        for path in (
            "/configuration/sources",
            "/host/files",
            "/selectors",
            "/status",
            f"/threads/{thread.thread_id}/browser",
        ):
            response = await client.get(prefix + path, headers=headers)
            assert response.status_code == 404
        for path in ("/threads/read", f"/threads/{thread.thread_id}/unread"):
            assert (await client.post(prefix + path, headers=headers, json={})).status_code in {404, 405}
        response = await client.post(
            prefix + f"/threads/{thread.thread_id}/submit", headers=headers, json={"parts": ["Hello"]}
        )
        assert response.status_code == 403
        assert (
            await client.get(prefix + "/access", headers={**headers, "Origin": "https://other.example"})
        ).status_code == 403


async def test_only_owner_can_extend_thread_interactions(tmp_path):
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread()
        prefix, guest = await create_link(client, "thread", thread.thread_id, permission="prompt")
        owner = {"Authorization": "Bearer owner-test-key"}
        for section, body in [
            ("decisions/extend", {"continuation_id": "1" * 64}),
            ("mcp/inputs/mcpinp_unknown/extend", None),
        ]:
            path = f"/threads/{thread.thread_id}/{section}"
            assert (await client.post(f"{prefix}{path}", headers=guest, json=body)).status_code in {404, 405}
            assert (await client.post(f"/api{path}", headers=guest, json=body)).status_code == 401
            reply = await client.post(f"/api{path}", headers=owner, json=body)
            assert reply.status_code == (409 if section.startswith("decisions") else 404), reply.text
            missing = await client.post(f"/api/threads/thread_unknown/{section}", headers=owner, json=body)
            assert missing.status_code == 404, missing.text


async def test_project_guest_creation_scope_and_permission_changes(tmp_path):
    async with shared_server(tmp_path) as (_, app, client):
        prefix, headers = await create_link(client, "project", "project-main", "prompt")
        response = await client.post(
            prefix + "/threads", headers=headers, json={"thread_id": f"thread_{uuid4().hex}", "title": "Guest idea"}
        )
        assert response.status_code == 200, response.text
        thread_id = response.json()["thread_id"]
        assert response.json()["configuration"]["project_id"] == "project-main"
        future = await app.create_thread(title="Later owner idea")
        response = await client.get(prefix + "/threads?project_id=project-other", headers=headers)
        assert {item["thread_id"] for item in response.json()["threads"]} == {thread_id, future.thread_id}
        response = await client.post(
            prefix + "/threads",
            headers=headers,
            json={"thread_id": f"thread_{uuid4().hex}", "defaults": {"project_id": None}},
        )
        assert response.status_code in {400, 422}
        response = await client.post(
            prefix + f"/threads/{thread_id}/submit",
            headers=headers,
            json={"parts": ["Hello"], "model_id": "model-other"},
        )
        assert response.status_code in {400, 422}
        share_id = prefix.rsplit("/", 1)[1]
        response = await client.patch(
            f"/api/shares/{share_id}", headers={"Authorization": "Bearer owner-test-key"}, json={"permission": "view"}
        )
        assert response.status_code == 200
        assert (
            await client.post(prefix + "/threads", headers=headers, json={"thread_id": f"thread_{uuid4().hex}"})
        ).status_code == 403
        assert (
            await client.delete(f"/api/shares/{share_id}", headers={"Authorization": "Bearer owner-test-key"})
        ).status_code == 204
        assert (await client.get(prefix + "/access", headers=headers)).status_code == 401


async def test_shared_worker_listing_and_scope_filters(tmp_path):
    configuration = coordinator_configuration(tmp_path)
    async with shared_server(tmp_path, configuration=configuration) as (_, app, client):
        main = NewThreadDefaults(project_id="project-main")
        lead = await app.create_thread(defaults=main, coordinator=True)
        other = await app.create_thread(defaults=NewThreadDefaults(project_id="project-other"), coordinator=True)
        worker = await app.create_thread(defaults=main, coordinator_thread_id=lead.thread_id, title="Alpha worker")
        sibling = await app.create_thread(defaults=main, coordinator_thread_id=lead.thread_id, title="Beta worker")
        child = await owned_child(app, worker.thread_id)
        chat, chat_headers = await create_link(client, "thread", lead.thread_id, "prompt")
        direct, direct_headers = await create_link(client, "thread", worker.thread_id)
        project, project_headers = await create_link(client, "project", "project-main")

        async def page(path, headers, **params):
            response = await client.get(path + "/threads", params=params, headers=headers)
            assert response.status_code == 200, response.text
            body = response.json()
            return {row["thread_id"] for row in body["threads"]}, body.get("next_cursor")

        assert (await page(chat, chat_headers))[0] == {lead.thread_id}
        for path, headers in ((chat, chat_headers), (project, project_headers)):
            first, cursor = await page(path, headers, coordinator_thread_id=lead.thread_id, limit=1)
            assert len(first) == 1 and cursor
            second, end = await page(path, headers, coordinator_thread_id=lead.thread_id, limit=1, cursor=cursor)
            assert first.isdisjoint(second) and first | second == {worker.thread_id, sibling.thread_id}
            assert end is None
            assert (await page(path, headers, coordinator_thread_id=lead.thread_id, query="alpha"))[0] == {
                worker.thread_id
            }
            outside = await client.get(
                path + "/threads", headers=headers, params={"coordinator_thread_id": other.thread_id}
            )
            assert outside.status_code == 401
            conflicting = await client.get(
                path + "/threads",
                headers=headers,
                params={"coordinator_thread_id": lead.thread_id, "independent_only": True},
            )
            assert conflicting.status_code == 400 and conflicting.json()["error"]["code"] == "thread_page_invalid"

        assert (await page(project, project_headers, independent_only=True))[0] == {lead.thread_id}
        assert (await page(project, project_headers, query="beta"))[0] == {sibling.thread_id}
        assert (await client.get(project + "/access", headers=project_headers)).json()["target_role"] is None
        assert (await client.get(chat + "/access", headers=chat_headers)).json()["target_role"] == "coordinator"
        assert (await client.get(chat + f"/threads/{child.thread_id}", headers=chat_headers)).status_code == 200
        detail = await client.get(direct + f"/threads/{worker.thread_id}", headers=direct_headers)
        assert detail.json()["thread"]["coordinator_thread_id"] is None
        assert (await page(direct, direct_headers, coordinator_thread_id=worker.thread_id))[0] == set()
        assert (
            await client.get(
                direct + "/threads", headers=direct_headers, params={"coordinator_thread_id": lead.thread_id}
            )
        ).status_code == 401
        for thread_id in (lead.thread_id, sibling.thread_id):
            assert (await client.get(direct + f"/threads/{thread_id}", headers=direct_headers)).status_code == 401
        assert (
            await client.post(chat + "/threads", headers=chat_headers, json={"thread_id": f"thread_{uuid4().hex}"})
        ).status_code == 403
        assert (await client.get(f"/api/threads/{worker.thread_id}", headers=chat_headers)).status_code == 401


async def test_dangerous_owner_bypass_does_not_bypass_guest_authentication(tmp_path):
    async with shared_server(tmp_path, skip_auth=True) as (_, app, client):
        thread = await app.create_thread()
        prefix, headers = await create_link(client, "thread", thread.thread_id)
        assert (await client.get(prefix + "/access")).status_code == 401
        assert (await client.get(prefix + "/access", headers=headers)).status_code == 200


async def test_guest_realtime_scope_and_revocation_disconnect(tmp_path):
    import json

    from a13n_harness_ui.share_models import ShareCreate
    from anyio import fail_after
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    from .protocol_test_support import frame_until, listener_with_app

    configuration = coordinator_configuration(tmp_path)
    async with listener_with_app(tmp_path, configuration_path=configuration) as (http, ws, app):
        lead = await app.create_thread(coordinator=True)
        thread = await app.create_thread(coordinator_thread_id=lead.thread_id)
        child = await owned_child(app, thread.thread_id)
        private = await app.create_thread()
        created = await app.sharing.create(ShareCreate(scope="thread", target_id=lead.thread_id, lifetime_hours=None))
        path = f"/api/shared/{created.grant.share_id}"
        async with connect(ws + path + "/realtime/connect", proxy=None, origin=http) as socket:
            await socket.send(json.dumps({"api_key": created.key}))
            await socket.send(json.dumps({"kind": "subscribe", "channel": "global"}))
            denied = await frame_until(socket, lambda f: f.get("channel") == "global")
            assert denied["frame"]["reason"] == "share_forbidden"
            await socket.send(
                json.dumps(
                    {"kind": "subscribe", "channel": "private", "stream": "focus", "root_thread_id": private.thread_id}
                )
            )
            denied = await frame_until(socket, lambda f: f.get("channel") == "private")
            assert denied["frame"]["reason"] == "share_unavailable"
            await socket.send(
                json.dumps(
                    {"kind": "subscribe", "channel": "shared", "stream": "focus", "root_thread_id": thread.thread_id}
                )
            )
            opened = await frame_until(socket, lambda f: f.get("channel") == "shared")
            assert "run" not in opened["frame"]["snapshot"]["thread"]["available_actions"]
            await socket.send(
                json.dumps(
                    {
                        "kind": "subscribe",
                        "channel": "lead",
                        "stream": "focus",
                        "root_thread_id": lead.thread_id,
                    }
                )
            )
            lead_frame = (await frame_until(socket, lambda f: f.get("channel") == "lead"))["frame"]
            assert lead_frame["snapshot"]["thread"]["thread"]["unarchived_worker_count"] == 1
            # Child execution output rides on its root's stream. A child itself
            # passes sharing admission but is not a root focus target.
            await socket.send(
                json.dumps(
                    {
                        "kind": "subscribe",
                        "channel": "child",
                        "stream": "focus",
                        "root_thread_id": child.thread_id,
                    }
                )
            )
            child_frame = (await frame_until(socket, lambda f: f.get("channel") == "child"))["frame"]
            assert child_frame["reason"] == "child_thread_scoped"
            assert opened["frame"]["snapshot"]["thread"]["thread"]["coordinator_thread_id"] == lead.thread_id
            await app.sharing.revoke(created.grant.share_id)
            with fail_after(3), pytest.raises(ConnectionClosed) as failure:
                while True:
                    await socket.recv()
            assert failure.value.rcvd.code == 4401


async def test_guest_draft_permission_downgrade_and_presence_scope(tmp_path):
    import json

    from a13n_harness_ui.share_models import ShareCreate
    from anyio import fail_after
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    from .protocol_test_support import frame_until, listener_with_app
    from .test_presence_protocol import report

    configuration = coordinator_configuration(tmp_path)
    async with listener_with_app(tmp_path, configuration_path=configuration) as (http, ws, app):
        lead = await app.create_thread(coordinator=True)
        thread = await app.create_thread(coordinator_thread_id=lead.thread_id)
        created = await app.sharing.create(
            ShareCreate(scope="thread", target_id=lead.thread_id, permission="prompt", lifetime_hours=None)
        )
        path = f"/api/shared/{created.grant.share_id}"
        async with (
            connect(ws + "/api/presence/connect", proxy=None, origin=http) as owner,
            connect(ws + path + "/presence/connect", proxy=None, origin=http) as guest,
        ):
            await owner.send(json.dumps({"api_key": "test-only-key"}))
            owner_id = (await frame_until(owner, lambda f: f.get("kind") == "presence"))["participant_id"]
            await owner.send(json.dumps(report({"kind": "workbench", "section": "settings"})))
            await guest.send(json.dumps({"api_key": created.key}))
            initial = await frame_until(guest, lambda f: f.get("kind") == "presence")
            assert owner_id not in {p["participant_id"] for p in initial["participants"]}
            target = {"kind": "conversation", "thread_id": thread.thread_id}
            await guest.send(json.dumps(report(target)))
            await owner.send(json.dumps(report(target)))
            same = await frame_until(guest, lambda f: owner_id in f.get("same_page_participant_ids", []))
            assert len(same["participants"]) == 2
            await guest.send(json.dumps(report({"kind": "workbench", "section": "settings"})))
            denied = await frame_until(guest, lambda f: "error" in f)
            assert denied["error"]["code"] == "share_forbidden"
        async with connect(ws + path + f"/threads/{thread.thread_id}/draft/connect", proxy=None, origin=http) as draft:
            await draft.send(json.dumps({"api_key": created.key}))
            await frame_until(draft, lambda f: f.get("kind") == "draft")
            await app.sharing.update(created.grant.share_id, "view")
            with fail_after(3), pytest.raises(ConnectionClosed) as failure:
                while True:
                    await draft.recv()
            assert failure.value.rcvd.code == 4403
        async with connect(ws + path + f"/threads/{thread.thread_id}/draft/connect", proxy=None, origin=http) as draft:
            await draft.send(json.dumps({"api_key": created.key}))
            denied = await frame_until(draft, lambda f: "error" in f)
            assert denied["error"]["code"] == "share_forbidden"


async def test_shared_browser_routes_serve_the_shell_without_instance_auth(tmp_path):
    async with shared_server(tmp_path) as (_, _, client):
        for path in ("/share/share-example", "/share/share-example/threads/thread-example"):
            response = await client.get(path)
            assert response.status_code == 200
            assert "Guest shell" in response.text
        assert (await client.get("/share/share-example/settings")).status_code == 404


@pytest.mark.parametrize("sharing", [False, True])
async def test_browser_runtime_status_and_explicit_retry(tmp_path, monkeypatch, sharing):
    from unittest.mock import AsyncMock, Mock

    from a13n_harness.capabilities.browser.cdp import Chromium
    from a13n_harness_ui.browser import HostBrowsers

    launch = AsyncMock(side_effect=RuntimeError("Missing display"))
    monkeypatch.setattr(HostBrowsers, "launch", launch)
    async with shared_server(tmp_path, share_computer=sharing) as (_, app, client):
        headers = {"Authorization": "Bearer owner-test-key"}
        assert (await client.get("/api/browser")).status_code == 401
        assert (await client.post("/api/browser/prepare")).status_code == 401
        if sharing:
            await app.browsers().prepare()
        calls = launch.await_count
        response = await client.get("/api/browser", headers=headers)
        assert response.status_code == 200
        state = response.json()
        assert state["status"] == ("failed" if sharing else "disabled")
        assert state["available"] is sharing
        assert state["configuration"]["mode"] == "auto"
        assert launch.await_count == calls
        if not sharing:
            assert "sharing" in state["error"]
            assert (await client.post("/api/browser/prepare", headers=headers)).status_code == 403
            launch.assert_not_awaited()
            return
        assert state["error"] == "Missing display"
        runtime = Chromium(Mock())
        runtime.close = AsyncMock()

        async def recover(host):
            host.runtime = runtime
            host.runtime_failed = False

        monkeypatch.setattr(HostBrowsers, "launch", recover)
        response = await client.post("/api/browser/prepare", headers=headers)
        assert response.status_code == 200
        assert response.json()["status"] == "ready"
        assert response.json()["error"] is None
        assert not app.browsers().bindings and not runtime.pages


async def test_guest_submission_cannot_replay_owner_options_capture(tmp_path):
    import base64

    from a13n_harness_ui.shared_drafts import DraftCommand, composer_document, composer_options, options_document
    from pycrdt import Map, Text

    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread()
        prefix, headers = await create_link(client, "thread", thread.thread_id, "prompt")
        draft = await app.shared_draft(thread.thread_id)
        participant = draft.attach()
        authored, options = composer_document(), options_document()
        authored.get("text", type=Text).insert(0, "Owner input")
        options.get("options", type=Map)["mode"] = "goal"
        content = base64.b64encode(authored.get_update()).decode()
        selected = base64.b64encode(options.get_update()).decode()
        await app.edit_shared_draft(
            thread.thread_id,
            participant,
            DraftCommand(
                kind="sync",
                draft_id=draft.draft_id,
                update_base64=content,
                options_update_base64=selected,
            ),
        )
        capture = {"draft_id": draft.draft_id, "update_base64": content, "options_update_base64": selected}
        response = await client.post(
            prefix + f"/threads/{thread.thread_id}/submit",
            headers=headers,
            json={"parts": ["Guest input"], "draft": capture},
        )
        assert response.status_code == 403
        assert composer_options(draft.options).mode == "goal"
        assert str(draft.document["text"]) == "Owner input"


async def test_bot_cannot_be_shared_and_existing_bot_grants_cannot_read_history(tmp_path):
    from a13n_harness_ui.bot_models import BOT_THREAD_ID
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.share_models import ShareCreate

    async with shared_server(tmp_path) as (_, app, client):
        await app._threads.bot_thread()
        command = ShareCreate(scope="thread", target_id=BOT_THREAD_ID)
        with pytest.raises(HarnessUiError) as error:
            await app.sharing.create(command)
        assert error.value.code == "share_unavailable"
        # A grant persisted by an older build must lose access too.
        created = await app.sharing._repository.create(command)
        prefix = f"/api/shared/{created.grant.share_id}"
        headers = {"Authorization": f"Bearer {created.key}"}
        for path in ("/access", f"/threads/{BOT_THREAD_ID}", f"/threads/{BOT_THREAD_ID}/transcript"):
            response = await client.get(prefix + path, headers=headers)
            assert response.status_code == 401, response.text
        project = await app.sharing.create(ShareCreate(scope="project", target_id="project-main"))
        with pytest.raises(HarnessUiError) as error:
            await app.sharing.thread(project.grant.share_id, BOT_THREAD_ID)
        assert error.value.code == "share_unavailable"


@pytest.mark.parametrize("steering", ["owner", "guest_on_guest_run", "guest_on_owner_run"])
async def test_acp_fallback_cancels_pending_permission_only_for_owner(tmp_path, steering):
    import json

    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.mcp_runtime.inputs import McpInputResponse
    from a13n_harness_ui.share_models import ShareCreate
    from a13n_harness_ui.surfaces import RootOperationStatus
    from anyio import fail_after, sleep

    from .acp_execution_support import _ui_peer_config

    journal = tmp_path / "wire.jsonl"
    configuration = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}")
    async with shared_server(tmp_path, configuration=configuration) as (_, app, client):
        thread_id = (await app.create_thread()).thread_id
        share = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id, permission="prompt"))
        prefix = f"/api/shared/{share.grant.share_id}"
        headers = {"Authorization": f"Bearer {share.key}"}
        guest_owned = steering == "guest_on_guest_run"
        if guest_owned:
            submitted = await client.post(
                f"{prefix}/threads/{thread_id}/submit", json={"parts": ["wait"]}, headers=headers
            )
            assert submitted.status_code == 200, submitted.text
            receipt_id = submitted.json()["receipt_id"]
        else:
            receipt_id = (await app.submit_thread(thread_id=thread_id, prompt="wait")).receipt_id
        with fail_after(15):
            while not (requests := await app.mcp_input_requests(thread_id)):
                await sleep(0.01)
            (request,) = requests
            answer = McpInputResponse(action="accept", content={"option": "allow"})
            if steering != "owner":
                path = f"{prefix}/operations/{receipt_id}"
                observed = await client.get(path, headers=headers)
                assert observed.status_code == 200
                assert ("steer" in observed.json()["available_actions"]) is guest_owned
                response = await client.post(f"{path}/steer", json={"parts": ["Steering follow-up"]}, headers=headers)
                assert response.status_code == 200 and response.json()["accepted"] is guest_owned, response.text
                (still_pending,) = await app.mcp_input_requests(thread_id)
                assert still_pending.model_dump(exclude={"server_time"}) == request.model_dump(exclude={"server_time"})
                await app.respond_mcp_input(thread_id, request.request_id, answer)
            else:
                offer = await app.steer_root_operation(receipt_id=receipt_id, message="Steering follow-up")
                assert offer.accepted
            outcome = await app.wait_root_operation(receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        if steering == "owner":
            with pytest.raises(HarnessUiError):
                await app.respond_mcp_input(thread_id, request.request_id, answer)
        frames = [json.loads(line) for line in journal.read_text().splitlines()]
        prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
        if steering == "guest_on_owner_run":
            assert len(prompts) == 1 and "Steering follow-up" not in str(prompts[0])
        else:
            assert len(prompts) == 2 and "Steering follow-up" in str(prompts[-1])
        assert sum(frame["kind"] == "session/cancel" for frame in frames) == int(steering == "owner")


@pytest.mark.parametrize(
    ("permission", "in_scope", "code"),
    [("view", True, "share_forbidden"), ("prompt", False, "share_unavailable")],
)
async def test_prompt_draft_socket_rejects_read_only_and_out_of_scope_guests(tmp_path, permission, in_scope, code):
    import json

    from a13n_harness_ui.share_models import ShareCreate
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed

    from .protocol_test_support import frame_until, listener_with_app

    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws, app):
        shared = await app.create_thread()
        thread = shared if in_scope else await app.create_thread()
        share = await app.sharing.create(ShareCreate(scope="thread", target_id=shared.thread_id, permission=permission))
        path = f"/api/shared/{share.grant.share_id}/threads/{thread.thread_id}/draft/connect"
        async with connect(ws + path, proxy=None, origin=http) as guest:
            await guest.send(json.dumps({"api_key": share.key}))
            frame = await frame_until(guest, lambda frame: "error" in frame)
            assert frame["error"]["code"] == code
            with pytest.raises(ConnectionClosed) as failure:
                await guest.recv()
            assert failure.value.rcvd is not None and failure.value.rcvd.code == 4404
        assert thread.thread_id not in app._shared_drafts


async def test_prompt_guest_can_read_and_receive_a_prediction_only_in_the_shared_thread(tmp_path, monkeypatch):
    import asyncio

    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.share_models import ShareCreate
    from a13n_harness_ui.shared_drafts import DraftFrame
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.models.function import FunctionModel
    from websockets.asyncio.client import connect

    from .protocol_test_support import frame_until, join_draft, listener_with_app

    configuration = _write_configuration(tmp_path)
    with configuration.open("a") as config:
        config.write(
            "auto_chat_title: false\ninput_prediction: {enabled: true, model: model-primary, include_workers: true}\n"
        )

    async def stream(_messages, _info):
        yield "Here is a first draft."

    async def run_model(self, context, model_id):
        return FunctionModel(stream_function=stream)

    release = asyncio.Event()

    async def prediction_model(self, model_id, *, thread_id, prediction=False, prediction_account=None):
        async def sample(_messages, _info):
            await release.wait()
            yield "Add an example."

        return FunctionModel(stream_function=sample)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", run_model)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", prediction_model)
    async with listener_with_app(tmp_path, configuration_path=configuration) as (http, ws, app):
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Draft a note.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        continuation_id = (await app.get_thread(thread_id)).continuation_id
        assert continuation_id is not None
        share = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id, permission="prompt"))
        prefix = f"/api/shared/{share.grant.share_id}"
        path = f"{prefix}/threads/{thread_id}"
        async with (
            httpx.AsyncClient(base_url=http, headers={"Authorization": f"Bearer {share.key}"}) as client,
            connect(ws + path + "/draft/connect", proxy=None, origin=http) as guest,
        ):
            access = await client.get(prefix + "/access")
            assert access.status_code == 200, access.text
            assert access.json()["input_prediction_enabled"] is True
            assert access.json()["input_prediction_acp_enabled"] is True
            assert access.json()["input_prediction_include_workers"] is True
            initial = await join_draft(guest, api_key=share.key)
            assert DraftFrame.model_validate(initial).prediction is None
            release.set()
            expected = {"continuation_id": continuation_id, "text": "Add an example."}
            frame = DraftFrame.model_validate(await frame_until(guest, lambda frame: frame.get("prediction")))
            assert frame.prediction is not None and frame.prediction.model_dump() == expected

        async with connect(ws + path + "/draft/connect", proxy=None, origin=http) as returning_guest:
            frame = DraftFrame.model_validate(await join_draft(returning_guest, api_key=share.key))
            assert frame.prediction is not None and frame.prediction.model_dump() == expected


async def test_guest_can_read_model_display_and_usage_only_within_scope(tmp_path):
    configuration = coordinator_configuration(tmp_path)
    model_file = tmp_path / "models" / "primary.yaml"
    model_doc = yaml.safe_load(model_file.read_text(encoding="utf-8"))
    model_doc["name"] = "GPT-5.4"
    model_doc["route"] = "openai:gpt-5.4"
    model_doc["settings"] = {
        "openai_reasoning_effort": "high",
        "openai_service_tier": "priority",
    }
    model_file.write_text(yaml.safe_dump(model_doc, sort_keys=False), encoding="utf-8")
    async with shared_server(tmp_path, configuration=configuration) as (_, app, client):
        main = NewThreadDefaults(project_id="project-main")
        lead = await app.create_thread(defaults=main, coordinator=True, title="Release lead")
        worker = await app.create_thread(defaults=main, coordinator_thread_id=lead.thread_id, title="QA worker")
        private = await app.create_thread(defaults=NewThreadDefaults(project_id="project-other"), title="Private")
        prefix, headers = await create_link(client, "thread", lead.thread_id, permission="view")

        lead_detail = await client.get(f"{prefix}/threads/{lead.thread_id}", headers=headers)
        assert lead_detail.status_code == 200, lead_detail.text
        display = lead_detail.json()["model_display"]
        assert display == {
            "agent_name": "Assistant",
            "model_name": "GPT-5.4",
            "model_identity": "openai:gpt-5.4",
            "thinking_summary": "High",
            "fast": "on",
            "external": False,
        }

        for thread_id in (lead.thread_id, worker.thread_id):
            usage = await client.get(f"{prefix}/threads/{thread_id}/usage", headers=headers)
            assert usage.status_code == 200, usage.text
            assert "combined" in usage.json() and "root" in usage.json()
            context = await client.get(f"{prefix}/threads/{thread_id}/context-usage", headers=headers)
            assert context.status_code == 200, context.text

        assert (await client.get(f"{prefix}/threads/{private.thread_id}/usage", headers=headers)).status_code == 401
        assert (
            await client.get(f"{prefix}/threads/{lead.thread_id}/configuration", headers=headers)
        ).status_code == 404
        assert (await client.get(f"{prefix}/selectors", headers=headers)).status_code == 404


async def test_project_guest_cannot_discover_or_focus_hidden_or_visible_app_threads(tmp_path):
    import json

    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.share_models import ShareCreate
    from a13n_harness_ui.thread_service import RootThreadDefaults
    from websockets.asyncio.client import connect

    from .protocol_test_support import frame_until, listener_with_app

    configuration = coordinator_configuration(tmp_path)
    async with listener_with_app(tmp_path, configuration_path=configuration) as (http, ws, app):
        defaults = RootThreadDefaults(project_id="project-main")
        ordinary = await app.create_thread(defaults=defaults, title="Project scope example")
        private = [
            await app.create_thread(defaults=defaults, title="Project scope private", app_id="companion", hidden=hidden)
            for hidden in (False, True)
        ]
        for thread in private:
            with pytest.raises(HarnessUiError) as direct:
                await app.sharing.create(ShareCreate(scope="thread", target_id=thread.thread_id))
            assert direct.value.code == "share_unavailable"

        record = await app._store.threads.get(ordinary.thread_id)
        assert record is not None
        child = await app._store.threads.create(
            thread_id=f"thread_{uuid4().hex}",
            parent_thread_id=private[0].thread_id,
            configuration=record.configuration.model_copy(update={"working_directory_mode": "custom"}),
            initial_state=record.initial_state,
        )
        created = await app.sharing.create(ShareCreate(scope="project", target_id="project-main"))
        share = f"/api/shared/{created.grant.share_id}"
        guest = {"Authorization": f"Bearer {created.key}"}
        async with httpx.AsyncClient(base_url=http, trust_env=False) as client:
            for params in ({}, {"query": "Project scope"}, {"query": "Project scope", "limit": 1}):
                result = await client.get(share + "/threads", params=params, headers=guest)
                assert result.status_code == 200, result.text
                body = result.json()
                assert [row["thread_id"] for row in body["threads"]] == [ordinary.thread_id]
                assert body["total"] == 1 and body["next_cursor"] is None
            assert (await client.get("/api/host-activity", headers=guest)).status_code == 401
            owner = {"Authorization": "Bearer test-only-key"}
            snapshot = await client.get("/api/host-activity", headers=owner)
            assert snapshot.status_code == 200 and snapshot.json() == {
                "state": "idle",
                "running_count": 0,
                "waiting_count": 0,
                "running_threads": [],
                "waiting_threads": [],
            }
            for thread in [*private, child]:
                url = f"/threads/{thread.thread_id}"
                assert (await client.get(share + url, headers=guest)).status_code == 401
                assert (await client.get("/api" + url, headers=owner)).status_code == 200

        async with connect(ws + share + "/realtime/connect", proxy=None, origin=http) as socket:
            await socket.send(json.dumps({"api_key": created.key}))
            for thread in [*private, child, ordinary]:
                channel = thread.thread_id
                await socket.send(
                    json.dumps({"kind": "subscribe", "channel": channel, "stream": "focus", "root_thread_id": channel})
                )
                frame = (await frame_until(socket, lambda message, channel=channel: message.get("channel") == channel))[
                    "frame"
                ]
                if thread.thread_id == ordinary.thread_id:
                    assert frame["snapshot"]["thread"]["thread"]["thread_id"] == channel
                else:
                    assert frame["reason"] == "share_unavailable"


async def test_webui_send_commits_before_acknowledgement_and_keeps_draft_on_db_failure(tmp_path, monkeypatch):
    import base64

    from a13n_harness_ui.shared_drafts import DraftCommand, composer_document
    from a13n_harness_ui.storage.database import write_transaction
    from anyio import Event, fail_after, sleep_forever
    from pycrdt import Text
    from sqlalchemy import text

    started = Event()

    async def block_execution(*args, **kwargs):
        started.set()
        await sleep_forever()

    async with shared_server(tmp_path) as (server, app, _):
        monkeypatch.setattr(app._root_runs._executor, "execute", block_execution)
        thread = await app.create_thread()
        thread_id = thread.thread_id
        draft = await app.shared_draft(thread_id)
        participant = draft.attach()
        authored = composer_document()
        authored.get("text", type=Text).insert(0, "A draft to preserve")
        update = base64.b64encode(authored.get_update()).decode()
        await app.edit_shared_draft(
            thread_id, participant, DraftCommand(kind="sync", draft_id=draft.draft_id, update_base64=update)
        )
        body = {"parts": ["A draft to preserve"], "draft": {"draft_id": draft.draft_id, "update_base64": update}}
        sessions = app._store.database.sessions
        await write_transaction(
            sessions,
            lambda session: session.execute(
                text("""
                CREATE TRIGGER reject_pending_prompt BEFORE INSERT ON thread_pending_prompt
                BEGIN SELECT RAISE(ABORT, 'reject pending prompt for test'); END
            """)
            ),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server, raise_app_exceptions=False),
            base_url="http://localhost",
            headers={"Authorization": f"Bearer {'owner-test-key'}"},
        ) as client:
            path = f"/api/threads/{thread_id}/submit"
            rejected = await client.post(path, json=body)
            assert rejected.status_code == 500, rejected.text
            assert str(draft.document["text"]) == "A draft to preserve"
            assert (await app._threads.get(thread_id)).last_execution is None
            assert await app._store.threads.get_pending_prompt(thread_id) is None
            assert not started.is_set()

            await write_transaction(
                sessions, lambda session: session.execute(text("DROP TRIGGER reject_pending_prompt"))
            )
            accepted = await client.post(path, json=body)
            assert accepted.status_code == 200, accepted.text
            receipt = accepted.json()["receipt_id"]
            head = await app._threads.get(thread_id)
            pending = await app._store.threads.get_pending_prompt(thread_id)
            assert head.last_execution.execution_id == receipt and head.last_execution.status == "preparing"
            assert (
                pending is not None
                and pending.execution_id == receipt
                and pending.payload.parts == ("A draft to preserve",)
            )
            assert not str(draft.document["text"])
            with fail_after(5):
                await started.wait()
            await app.cancel_root_operation(receipt)
            await app.wait_root_operation(receipt)


async def test_pending_prompt_respects_guest_permissions_in_detail_and_focus(tmp_path):
    import json
    from datetime import UTC

    from a13n_harness_ui.pending_prompt import SubmittedPrompt
    from a13n_harness_ui.share_models import ShareCreate
    from a13n_harness_ui.storage.contracts import ThreadExecution
    from a13n_harness_ui.surfaces import SkillReference
    from a13n_harness_ui.thread_files import ComposerInput
    from websockets.asyncio.client import connect

    from .protocol_test_support import frame_until, listener_with_app

    async with listener_with_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws, app):
        thread_id = (await app.create_thread()).thread_id
        payload = SubmittedPrompt.capture(
            ComposerInput(("Accepted original text",)),
            mode="goal",
            skill_references=(SkillReference(catalog_id="a" * 64, item_id="b" * 64, name="private-skill"),),
            author_scope="owner",
            had_app_context=False,
        )
        receipt = "receipt-pending"
        await app._store.threads.admit_pending_prompt(
            thread_id,
            ThreadExecution(execution_id=receipt, status="failed", submitted_at=datetime.now(UTC)),
            payload,
            context_id=None,
        )
        safe = {
            "execution_id": receipt,
            "source_id": payload.source_id,
            "parts": ["Accepted original text"],
            "can_retry": False,
        }
        for permission in ("view", "prompt"):
            share = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id, permission=permission))
            prefix = f"/api/shared/{share.grant.share_id}"
            async with httpx.AsyncClient(base_url=http, trust_env=False) as client:
                response = await client.get(
                    f"{prefix}/threads/{thread_id}", headers={"Authorization": f"Bearer {share.key}"}
                )
                assert response.status_code == 200, response.text
                detail = response.json()
                if permission == "view":
                    assert "pending_prompt" not in detail
                else:
                    assert detail["pending_prompt"] == safe
            async with connect(f"{ws}{prefix}/realtime/connect", proxy=None, origin=http) as socket:
                await socket.send(json.dumps({"api_key": share.key}))
                await socket.send(
                    json.dumps(
                        {"kind": "subscribe", "channel": "focus", "stream": "focus", "root_thread_id": thread_id}
                    )
                )
                frame = (await frame_until(socket, lambda message: message.get("channel") == "focus"))["frame"]
                projected = frame["snapshot"]["thread"]
                if permission == "view":
                    assert "pending_prompt" not in projected
                else:
                    assert projected["pending_prompt"] == safe
