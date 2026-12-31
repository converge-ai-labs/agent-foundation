from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from a13n_harness_ui.app import HarnessUiApp
from a13n_harness_ui.composition.service import RunCompositionService
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from anyio import Event, fail_after, sleep
from pydantic_ai.models.function import FunctionModel

from .app_test_support import _write_configuration, asgi_app

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

HEADERS = {"Authorization": "Bearer test-only-key"}


async def settled(api: httpx.AsyncClient, receipt: str) -> dict:
    with fail_after(10):
        while True:
            response = await api.get(f"/api/operations/{receipt}")
            assert response.status_code == 200, response.text
            value = response.json()
            if value["status"] not in {"preparing", "running"}:
                # Terminal status precedes persistence and release of the Thread's admission slot.
                thread = await api.get(f"/api/threads/{value['receipt']['thread_id']}")
                assert thread.status_code == 200, thread.text
                if thread.json()["thread"]["root_activity"]["state"] == "inactive":
                    return value
            await sleep(0.01)


async def checked_settlement(api: httpx.AsyncClient, app: HarnessUiApp, receipt: str) -> dict:
    await app.wait_root_operation(receipt, timeout_seconds=10)
    operation = (await api.get(f"/api/operations/{receipt}")).raise_for_status().json()
    thread = (await api.get(f"/api/threads/{operation['receipt']['thread_id']}")).raise_for_status().json()
    assert thread["thread"]["root_activity"]["state"] == "inactive"
    return operation


async def test_captured_configuration_never_uses_current_source_or_previous_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _write_configuration(tmp_path, instructions="private-instruction-not-for-inspection")
    second_model = tmp_path / "models/second.yaml"
    second_model.write_text((tmp_path / "models/primary.yaml").read_text().replace("model-primary", "model-second"))
    (tmp_path / "mcp").mkdir()
    (tmp_path / "mcp/docs.yaml").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "mcp_server",
                "id": "mcp-docs",
                "name": "Docs",
                "transport": {"command": "never-start-this", "environment": {"SECRET": "private-mcp-value"}},
            }
        )
    )
    agent_path = tmp_path / "agents/assistant.yaml"
    agent = yaml.safe_load(agent_path.read_text())
    agent.update(
        mcp_servers=[],
        tool_search={
            "groups": {
                "docs": {"description": "Docs", "mcp_servers": ["mcp-docs"]},
                "web": {"description": "Browser automation", "host": "browser"},
            }
        },
    )
    agent_path.write_text(yaml.safe_dump(agent))
    started, release, publishing, publish_release = Event(), Event(), Event(), Event()
    calls = 0
    original_publish = RunCompositionService.publish

    async def publish(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            publishing.set()
            await publish_release.wait()
        return await original_publish(self, *args, **kwargs)

    async def model(messages, info):
        started.set()
        await release.wait()
        yield "configuration test complete"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(RunCompositionService, "publish", publish)
    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, app):
        preview = await api.post("/api/threads/configuration-preview", json={})
        assert preview.status_code == 200, preview.text
        assert preview.json()["provenance"] == {
            "project_id": "global",
            "local_roots": "project",
            "agent_source": "global",
            "default_model_id": "agent",
            "model_controls": "agent",
            "environment_profile_id": "builtin",
            "environment_bindings": "builtin",
            "default_environment": "builtin",
            "browser_bindings": "builtin",
            "harness_plugin_ids": "global",
            "environment_run_extension_ids": "global",
            "mcp_server_ids": "agent",
        }
        created = (await api.post("/api/threads", json={})).json()
        thread_id = created["thread_id"]
        prefix = f"/api/threads/{thread_id}"
        before = (await api.get(prefix + "/configuration")).json()
        assert before["captured"] is None and before["capture_source"] == "none"
        assert before["next_run"]["provenance"]["default_model_id"] == "agent"
        assert before["next_run"]["provenance"]["model_controls"] == "agent"
        assert set(before["next_run"]["provenance"].values()) == {"thread", "agent", "project"}
        for field in ("local_roots", "environment_bindings", "default_environment", "browser_bindings"):
            assert before["next_run"]["provenance"][field] == "project"
        static = await api.get("/api/agents/agent-assistant/tool-search")
        assert static.status_code == 200, static.text
        sources = {entry["resource_id"]: entry for entry in static.json()["sources"]}
        assert sources["mcp-docs"]["presentation"] == "dormant"
        assert sources["browser"] == {
            "resource_id": "browser",
            "name": "browser",
            "kind": "host",
            "group": "web",
            "enabled": None,
            "presentation": "run_conditional",
        }
        assert sources["schedules"]["presentation"] == "run_conditional" and sources["schedules"]["group"] is None
        assert (await api.get("/api/catalog")).json()
        first = (await api.post(prefix + "/submit", json={"parts": ["first"]})).json()["receipt_id"]
        with fail_after(10):
            await started.wait()
        captured = (await api.get(prefix + "/configuration")).json()["captured"]
        assert captured["agent"]["model_id"] == "model-primary"
        assert captured["mcp_server_ids"] == []
        assert set(captured["tool_search"]["groups"]) == {"web"}
        assert captured["tool_search"]["groups"]["web"]["host"] == "browser"
        assert "private-" not in json.dumps(captured) and "authentication" in captured["omitted_fields"]
        agent["model"] = "model-second"
        saved = await api.put(
            "/api/configuration/sources/agents/assistant.yaml", json={"content": yaml.safe_dump(agent)}
        )
        assert saved.status_code == 200, saved.text
        next_root = tmp_path / "next-root"
        next_root.mkdir()
        project_path = root.parent / "projects/main.yaml"
        project = yaml.safe_load(project_path.read_text())
        project["roots"] = [{"path": str(next_root)}]
        saved_project = await api.put(
            "/api/configuration/sources/projects/main.yaml", json={"content": yaml.safe_dump(project)}
        )
        assert saved_project.status_code == 200, saved_project.text
        mutation = {"expected_version": 1, "patch": {"mcp_server_ids": []}}
        updated = await api.patch(prefix + "/configuration", json=mutation)
        assert updated.status_code == 200, updated.text
        assert (await api.patch(prefix + "/configuration", json=mutation)).status_code == 409
        during = (await api.get(prefix + "/configuration")).json()
        assert during["capture_source"] == "active_operation" and during["receipt_id"] == first
        assert during["captured"] == captured
        assert during["next_run"]["configuration"]["local_roots"] == [str(next_root)]
        assert during["next_model_id"] == "model-second" and during["next_run"]["configuration"]["version"] == 2
        assert during["next_generation_digest"] != captured["generation_digest"]
        # Invalid candidate source never replaces the last accepted generation.
        bad = await api.put("/api/configuration/sources/agents/assistant.yaml", json={"content": "not: [valid"})
        assert bad.status_code == 400, bad.text
        assert (await api.get(prefix + "/configuration")).json()["next_generation_digest"] == during[
            "next_generation_digest"
        ]
        release.set()
        assert (await checked_settlement(api, app, first))["status"] == "completed"
        saved_first = (await api.get(prefix + "/configuration")).json()
        assert saved_first["capture_source"] == "selected_continuation" and saved_first["captured"] == captured
        import asyncio

        submitting = asyncio.create_task(api.post(prefix + "/submit", json={"parts": ["second"]}))
        try:
            with fail_after(10):
                await publishing.wait()
            assert not submitting.done()  # A receipt requires a complete admission capture.
        finally:
            publish_release.set()
        second = (await submitting).json()["receipt_id"]
        preparing = (await api.get(prefix + "/configuration")).json()["captured"]
        assert preparing["agent"]["model_id"] == "model-second"
        assert (await checked_settlement(api, app, second))["status"] == "completed"
        final = (await api.get(prefix + "/configuration")).json()
        assert final["captured"]["agent"]["model_id"] == "model-second"
        assert final["captured"]["thread_configuration_version"] == 2
        assert final["captured"]["project_roots"] == [str(next_root)]
        assert final["captured"]["composition_id"] != captured["composition_id"]
        # Historical receipts remain independently inspectable through the Python App API.
        first_capture = await app.inspect_operation_configuration(first)
        assert first_capture is not None
        assert first_capture.model_dump(mode="json") == captured
    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, app):
        restored = (await api.get(prefix + "/configuration")).json()
        assert restored["captured"] == final["captured"]
        assert restored["capture_source"] == "selected_continuation" and restored["receipt_id"] is None


@pytest.mark.parametrize("legacy_retry_flag", [False, True])
async def test_saved_retried_tool_keeps_inspection_routes_available_after_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy_retry_flag: bool
) -> None:
    from a13n_harness_ui.display_history import DisplayHistory
    from a13n_harness_ui.storage.continuations import publish_continuation, read_continuation
    from a13n_harness_ui.storage.display import DisplayArchive
    from a13n_harness_ui.storage.read_models import project_continuation
    from a13n_stream_protocol.display import DisplayFold

    root = _write_configuration(tmp_path)

    async def model(messages, info):
        yield "seed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, app):
        thread_id = (await api.post("/api/threads", json={})).json()["thread_id"]
        prefix = f"/api/threads/{thread_id}"
        receipt = (await api.post(prefix + "/submit", json={"parts": ["seed"]})).json()["receipt_id"]
        assert (await checked_settlement(api, app, receipt))["status"] == "completed"
        thread = await app._store.threads.get(thread_id)
        assert thread is not None and thread.continuation is not None
        saved = await read_continuation(app._store.objects, thread.continuation, include_display=True)
        fold = DisplayFold("run-synthetic", full_content=True)
        fold.fold(
            [
                {
                    "type": "CUSTOM",
                    "name": "a13n.pydantic_ai.function_tool_result",
                    "value": {
                        "event": {
                            "part": {
                                "part_kind": "tool-return",
                                "tool_call_id": "call-synthetic",
                                "tool_name": "lookup",
                                "outcome": "retried",
                                "content": "Invalid synthetic input",
                            }
                        }
                    },
                }
            ]
        )
        (item,) = fold.items.values()
        if legacy_retry_flag:
            # Records written before this fix have the native outcome but no retry classification.
            item = item.model_copy(update={"state": "completed", "content": {**item.content, "retry": False}})
        value = saved.model_copy(update={"display": DisplayArchive(tail=DisplayHistory(items=(item,)))})
        replacement = await publish_continuation(app._store.objects, value)
        await app._store.threads.select_continuation(
            thread_id=thread_id,
            expected=thread.continuation,
            replacement=replacement,
            read_model=project_continuation(value),
        )
        assert await app._store.publish_work(thread_id, replacement, value.harness_state)

    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, _):
        for route in ("configuration", "context-usage", "transcript"):
            response = await api.get(prefix + "/" + route)
            assert response.status_code == 200, response.text
            if route == "transcript":
                parts = [part for entry in response.json()["entries"] for part in entry["parts"]]
                retry = next(part for part in parts if part["kind"] == "retry")
                assert retry["outcome"] == "retried"
                assert retry["text"] == "Invalid synthetic input"


async def test_inspection_accounts_and_notes_use_existing_owners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _write_configuration(tmp_path)
    auth = tmp_path / "grok-auth.json"
    scope = "https://issuer.example::test-client"
    auth.write_text(
        json.dumps(
            {
                scope: {
                    "key": "private-access-token",
                    "auth_mode": "oidc",
                    "create_time": datetime.now(UTC).isoformat(),
                    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                    "user_id": "account-1",
                    "refresh_token": "private-refresh-token",
                    "oidc_issuer": "https://issuer.example",
                    "oidc_client_id": "test-client",
                }
            }
        )
    )
    monkeypatch.setenv("GROK_AUTH_PATH", str(auth))
    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, app):
        account = await api.get("/api/auth/accounts/grok")
        assert account.status_code == 200, account.text
        assert account.json()["availability"] == "available" and "private-" not in account.text
        assert (await api.delete("/api/auth/accounts/grok")).json() is True
        assert (await api.get("/api/auth/accounts/grok")).json()["availability"] == "absent"
        assert (await api.delete("/api/auth/accounts/grok")).json() is False
        assert (await api.get("/api/auth/accounts/invalid")).status_code == 422
        thread_id = (await api.post("/api/threads", json={})).json()["thread_id"]
        prefix = f"/api/threads/{thread_id}"
        detail = (await api.get(prefix)).json()
        work = await api.get(prefix + "/work", params={"include": "notes"})
        assert work.status_code == 200, work.text
        notes = await app.thread_notes(thread_id=thread_id)
        assert notes.continuation_id == detail["continuation_id"]
        assert work.json()["continuation_id"] == notes.continuation_id
        assert work.json()["notes"]["available"] is False
        assert notes.notes == ()
        with pytest.raises(ThreadError) as stale:
            await app.thread_notes(thread_id=thread_id, expected_continuation_id="wrong")
        assert stale.value.code == "thread_continuation_conflict"
        context = await api.get(prefix + "/context-usage")
        assert context.status_code == 200 and context.json()["latest_request_tokens"] is None
        usage = await api.get(prefix + "/usage")
        assert usage.status_code == 200 and usage.json()["combined"]["model_requests"] == 0
        assert (await api.get("/api/configuration/sources/mcp/unknown.yaml")).status_code == 404


async def test_guarded_resource_save_reports_http_conflict_and_preserves_other_edits(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    async with asgi_app(tmp_path, configuration_path=root) as (api, _):
        catalog = (await api.get("/api/configuration/sources")).json()
        model = next(source for source in catalog["sources"] if source["resource_kind"] == "model")
        path = "/api/configuration/sources/" + model["relative_path"]
        original = (await api.get(path)).json()
        source = yaml.safe_load(original["content"])
        source["description"] = "Deep coding and review."
        saved = await api.put(
            path, json={"content": yaml.safe_dump(source), "expected_source_digest": original["source_digest"]}
        )
        assert saved.status_code == 200, saved.text
        source["description"] = "Stale guidance."
        stale = await api.put(
            path, json={"content": yaml.safe_dump(source), "expected_source_digest": original["source_digest"]}
        )
        assert stale.status_code == 409, stale.text
        accepted = (await api.get(path)).json()
        assert yaml.safe_load(accepted["content"])["description"] == "Deep coding and review."


async def test_creation_model_settings_save_applies_to_future_webui_runs_and_survives_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic_ai.models.function import DeltaToolCall

    root = _write_configuration(tmp_path)
    document = yaml.safe_load(root.read_text())
    started, release = Event(), Event()
    seen = []
    toolsets = []

    async def model(messages, info):
        seen.append(info.instructions or "")
        toolsets.append({tool.name for tool in info.function_tools})
        if len(seen) == 1:
            started.set()
            await release.wait()
            yield {0: DeltaToolCall(name="get_thread", json_args="{}", tool_call_id="call-context")}
        else:
            yield "Settings inspected"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, app):
        created = (await api.post("/api/threads", json={})).json()
        prefix = f"/api/threads/{created['thread_id']}"
        first = (await api.post(prefix + "/submit", json={"parts": ["Inspect settings"]})).json()["receipt_id"]
        with fail_after(10):
            await started.wait()
        assert "No model overrides are allowed for new chats or workers" in seen[0]
        assert "create_thread" in toolsets[0]
        assert {"create_worker", "spawn_subagent", "delegate"}.isdisjoint(toolsets[0])
        captured = (await api.get(prefix + "/configuration")).json()["captured"]
        assert "webui_sidekick" not in captured
        invalid = {**document, "agent_creation": {"allowed_models": ["model-missing"]}}
        assert (
            await api.put("/api/configuration/sources/a13n-harness-ui.yaml", json={"content": yaml.safe_dump(invalid)})
        ).status_code == 400
        document["agent_creation"] = {"allowed_models": ["model-primary"], "default_model": "model-primary"}
        saved = await api.put(
            "/api/configuration/sources/a13n-harness-ui.yaml", json={"content": yaml.safe_dump(document)}
        )
        assert saved.status_code == 200, saved.text
        assert (await api.get(prefix + "/configuration")).json()["captured"] == captured
        release.set()
        assert (await checked_settlement(api, app, first))["status"] == "completed"
        assert (
            "No model overrides are allowed for new chats or workers" in seen[1]
        )  # Later requests in the same Run retain captured instructions.
        second = (await api.post(prefix + "/submit", json={"parts": ["Inspect again"]})).json()["receipt_id"]
        assert (await checked_settlement(api, app, second))["status"] == "completed"
        assert "Agent creation models:\n- model-primary" in seen[2]
        assert "create_thread" in toolsets[1] and "create_thread" in toolsets[2]
        assert (await api.get("/api/threads")).json()["total"] == 1  # Settings never create work.
    async with asgi_app(tmp_path, configuration_path=root, sharing=True) as (api, app):
        saved = (await api.get("/api/configuration/sources/a13n-harness-ui.yaml")).json()
        assert yaml.safe_load(saved["content"])["agent_creation"] == document["agent_creation"]
        assert (await api.get("/api/threads")).json()["total"] == 1
        third = (await api.post(prefix + "/submit", json={"parts": ["Still available"]})).json()["receipt_id"]
        assert (await checked_settlement(api, app, third))["status"] == "completed"
        assert "Agent creation models:\n- model-primary" in seen[-1]


async def test_http_coordinator_skill_preview_accepts_model_controls(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    with (tmp_path / "agents/assistant.yaml").open("a", encoding="utf-8") as file:
        file.write("capabilities:\n  - capability: skills\n")

    async with asgi_app(tmp_path, configuration_path=root) as (api, _app):
        response = await api.post(
            "/api/threads/skills-preview",
            params={"coordinator": "true"},
            json={
                "project_id": "project-main",
                "default_model_id": "model-primary",
                "model_controls": {"thinking": "high"},
                "environment_bindings": [],
            },
        )
        preview = response.raise_for_status().json()
        assert preview["context_kind"] == "draft"
        assert "coordinate-pair-design" in {item["name"] for item in preview["items"]}
        assert (await api.get("/api/threads")).raise_for_status().json()["total"] == 0


async def test_http_skill_catalog_validates_submit_and_live_steering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anyio import sleep_forever

    root = _write_configuration(tmp_path)
    agent = tmp_path / "agents/assistant.yaml"
    with agent.open("a", encoding="utf-8") as file:
        file.write("capabilities:\n  - capability: skills\n")
    started = [Event(), Event()]
    calls = 0

    async def stream(messages, info):
        nonlocal calls
        event = started[calls]
        calls += 1
        event.set()
        await sleep_forever()
        yield "unreachable"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with asgi_app(tmp_path, configuration_path=root) as (api, app):
        preview = (await api.post("/api/threads/skills-preview", json={})).raise_for_status().json()
        assert preview["context_kind"] == "draft"
        skill = next(item for item in preview["items"] if item["name"] == "harness-ui-configuration")
        thread = (await api.post("/api/threads", json={})).raise_for_status().json()["thread_id"]
        prefix = f"/api/threads/{thread}"
        submit = prefix + "/submit"
        idle = (await api.get(prefix + "/skills")).raise_for_status().json()
        assert idle["context_kind"] == "idle"
        ref = {"catalog_id": preview["catalog_id"], "item_id": skill["item_id"], "name": skill["name"]}
        for invalid in ({**ref, "name": "missing"}, {**ref, "catalog_id": idle["catalog_id"], "item_id": "0" * 64}):
            rejected = await api.post(
                submit, json={"parts": ["Use $harness-ui-configuration"], "skill_references": [invalid]}
            )
            assert rejected.status_code == 400 and "Skill is unavailable" in rejected.text
        first = (
            (await api.post(submit, json={"parts": ["Use $harness-ui-configuration"], "skill_references": [ref]}))
            .raise_for_status()
            .json()["receipt_id"]
        )
        with fail_after(10):
            await started[0].wait()
        active = (await api.get(prefix + "/skills")).raise_for_status().json()
        assert active["context_kind"] == "active" and active["receipt_id"] == first
        first_url = f"/api/operations/{first}"
        operation = (await api.get(first_url)).raise_for_status().json()
        assert "steer" in operation["available_actions"]
        denied = await api.post(
            first_url + "/steer", json={"parts": ["$missing"], "skill_references": [{**ref, "name": "missing"}]}
        )
        assert denied.status_code == 400 and "Skill is unavailable" in denied.text
        steered = await api.post(
            first_url + "/steer", json={"parts": ["Check $harness-ui-configuration"], "skill_references": [ref]}
        )
        assert steered.raise_for_status().json()["accepted"]
        assert (await api.post(first_url + "/cancel")).raise_for_status().json()["accepted"]
        assert (await app.wait_root_operation(first, timeout_seconds=10)).status.value == "cancelled"
        assert (await api.get(prefix)).json()["thread"]["root_activity"]["state"] == "inactive"
        second = (await api.post(submit, json={"parts": ["A different turn"]})).raise_for_status().json()["receipt_id"]
        with fail_after(10):
            await started[1].wait()
        assert not (await api.post(first_url + "/cancel")).raise_for_status().json()["accepted"]
        assert (await api.get(f"/api/operations/{second}")).json()["status"] == "running"
        assert (await api.post(f"/api/operations/{second}/cancel")).raise_for_status().json()["accepted"]
        assert (await app.wait_root_operation(second, timeout_seconds=10)).status.value == "cancelled"
