"""Real loopback protocol clients exercise the App, not a browser mock."""

from __future__ import annotations

import base64
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import create_webui
from anyio import fail_after, sleep
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from .protocol_test_support import frame_until, listener

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def auth(client: ClientConnection) -> dict[str, Any]:
    await client.send(json.dumps({"api_key": "test-only-key"}))
    return await frame_until(client, lambda frame: frame.get("kind") == "terminal")


async def test_selector_http_serializes_only_configured_acp_profile_options(tmp_path: Path) -> None:
    config = tmp_path / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults: {agent: acp-profile}\n')
    acp_agents = tmp_path / "acp_agents"
    acp_agents.mkdir()
    (acp_agents / "profile.yaml").write_text(
        'schema_version: "1"\nkind: acp_agent\nid: acp-profile\nname: Profile\ncommand: /not-installed/acp\n'
        "default_options: {model: gemini-4-neon, mode: false, private: hidden}\n"
    )
    (acp_agents / "empty.yaml").write_text(
        'schema_version: "1"\nkind: acp_agent\nid: acp-empty\nname: Empty\ncommand: /not-installed/acp\n'
    )
    async with listener(tmp_path, configuration_path=config) as (http, _):
        async with httpx.AsyncClient(base_url=http, trust_env=False) as client:
            assert (await client.get("/api/selectors")).status_code == 401
            catalog = (
                (await client.get("/api/selectors", headers={"Authorization": "Bearer test-only-key"}))
                .raise_for_status()
                .json()
            )
        agents = {item["agent_id"]: item for item in catalog["agents"]}
        assert agents["acp-profile"]["default_options"] == {"model": "gemini-4-neon", "mode": False}
        assert agents["acp-profile"]["model_id"] is None
        assert "default_options" not in agents["acp-empty"]


async def test_interactive_auth_precedes_resource_lookup_and_checks_origin(tmp_path: Path) -> None:
    async with listener(tmp_path) as (http, ws):
        path = ws + "/api/host/terminals/missing/connect"
        async with connect(path, proxy=None, origin=http) as client:
            await client.send('{"api_key":"wrong"}')
            with pytest.raises(ConnectionClosed) as failure:
                await client.recv()
            assert failure.value.rcvd.code == 4401
        async with connect(path, proxy=None, origin=http) as client:
            await client.send('{"api_key":"test-only-key"}')
            error = json.loads(await client.recv())
            expected = "host_terminal_not_found" if os.name == "posix" else "host_terminal_unavailable"
            assert error["error"]["code"] == expected
        with pytest.raises(InvalidStatus) as failure:
            async with connect(path, proxy=None, origin="http://attacker.invalid"):
                pass
        assert failure.value.response.status_code == 403
        async with httpx.AsyncClient(base_url=http, trust_env=False) as client:
            assert (await client.get("/api/host/terminals")).status_code == 401


@pytest.mark.skipif(os.name != "posix", reason="Native POSIX PTY")
async def test_two_clients_terminal_git_refresh_disconnect_and_app_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SHELL", "/bin/bash")
    async with listener(tmp_path) as (http, ws):
        async with httpx.AsyncClient(
            base_url=http, headers={"Authorization": "Bearer test-only-key"}, trust_env=False
        ) as client:
            created = await client.post("/api/host/terminals", json={"cwd": str(tmp_path)})
            assert created.status_code == 200, created.text
            terminal = created.json()
            identity = terminal["terminal_id"]
            path = ws + f"/api/host/terminals/{identity}/connect"
            async with (
                connect(path, proxy=None, origin=http) as first,
                connect(path, proxy=None, origin=http) as second,
            ):
                first_frame, second_frame = await auth(first), await auth(second)
                assert first_frame["participant_id"] != second_frame["participant_id"]
                await first.send(json.dumps({"kind": "control", "control_epoch": 0}))
                owned = await frame_until(first, lambda f: f.get("terminal", {}).get("control_epoch") == 1)
                assert owned["terminal"]["controller"] == first_frame["participant_id"]
                await second.send(json.dumps({"kind": "control", "control_epoch": 1}))
                owned = await frame_until(second, lambda f: f.get("terminal", {}).get("control_epoch") == 2)
                assert owned["terminal"]["controller"] == second_frame["participant_id"]
                await first.send(json.dumps({"kind": "input", "control_epoch": 1, "text": "touch forbidden\n"}))
                error = await frame_until(first, lambda f: "error" in f)
                assert error["error"]["code"] == "host_terminal_control_conflict"
                command = "stty -echo; git init -q; printf 'captured\\n' > sample; git add sample; printf '__%s__\\n' STAGED\n"
                await second.send(json.dumps({"kind": "input", "control_epoch": 2, "text": command}))
                await frame_until(second, lambda f: b"__STAGED__" in base64.b64decode(f.get("data_base64", "")))
                status = await client.get("/api/host/git/status", params={"path": str(tmp_path)})
                assert status.status_code == 200, status.text
                assert any(
                    item["path"] == "sample" and item["index_status"] == "A" for item in status.json()["entries"]
                )
                assert not (tmp_path / "forbidden").exists()
            async with connect(path, proxy=None, origin=http) as rejoined:
                observed = await auth(rejoined)
                assert observed["terminal"]["state"] == "running"
                assert b"__STAGED__" in base64.b64decode(observed["data_base64"])
                assert Path(observed["terminal"]["cwd"]).samefile(tmp_path)
            assert len((await client.get("/api/host/terminals")).json()) == 1
    # The listener's App owns PTY cleanup even without explicit HTTP close.
    async with listener(tmp_path) as (http, _):
        async with httpx.AsyncClient(
            base_url=http, headers={"Authorization": "Bearer test-only-key"}, trust_env=False
        ) as client:
            assert (await client.get("/api/host/terminals")).json() == []
            assert (await client.get(f"/api/host/terminals/{identity}")).status_code == 404


def test_interactive_malformed_auth_and_sharing_opt_out(tmp_path: Path) -> None:
    @asynccontextmanager
    async def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        async with open_harness_ui_app(settings, host_mode="webui", share_computer=False, instrumentation=None) as app:
            yield app

    server = create_webui(factory, api_key="test-only-key", no_update_check=True)
    origin = "http://127.0.0.1"
    path = "ws://127.0.0.1/api/host/terminals/missing/connect"
    with TestClient(server, base_url=origin, headers={"Authorization": "Bearer test-only-key"}) as client:
        for malformed in (b"binary", "not-json", '{"api_key":"test-only-key","extra":1}'):
            with client.websocket_connect(path, headers={"Origin": origin}) as ws:
                if isinstance(malformed, bytes):
                    ws.send_bytes(malformed)
                else:
                    ws.send_text(malformed)
                with pytest.raises(WebSocketDisconnect) as failure:
                    ws.receive_text()
                assert failure.value.code == 4401
        with client.websocket_connect(path, headers={"Origin": origin}) as ws:
            ws.send_json({"api_key": "test-only-key"})
            assert ws.receive_json()["error"]["code"] == "host_terminal_disabled"
        status = client.get("/api/status").raise_for_status().json()
        assert not status["features"]["host_terminal"]
        assert client.post("/api/host/terminals", json={"cwd": str(tmp_path)}).status_code == 403
        contract = client.get("/api/openapi.json").raise_for_status().json()
        assert contract["x-interactive"]["terminal"]["input"]["$ref"].endswith("TerminalCommand")
        assert "TerminalFrame" in contract["components"]["schemas"]


@pytest.mark.skipif(os.name != "posix", reason="Native POSIX PTY")
async def test_blocked_input_disconnect_releases_controller(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHELL", "/bin/bash")
    async with listener(tmp_path) as (http, ws):
        async with httpx.AsyncClient(
            base_url=http, headers={"Authorization": "Bearer test-only-key"}, trust_env=False
        ) as client:
            identity = (await client.post("/api/host/terminals", json={"cwd": str(tmp_path)})).json()["terminal_id"]
            async with connect(ws + f"/api/host/terminals/{identity}/connect", proxy=None, origin=http) as connection:
                await auth(connection)
                await connection.send('{"kind":"control","control_epoch":0}')
                await frame_until(connection, lambda frame: frame.get("terminal", {}).get("control_epoch") == 1)
                await connection.send(
                    json.dumps(
                        {"kind": "input", "control_epoch": 1, "text": "stty raw -echo; printf '__%s__' RAW; sleep 30\n"}
                    )
                )
                await frame_until(
                    connection, lambda frame: b"__RAW__" in base64.b64decode(frame.get("data_base64", ""))
                )
                for _ in range(8):
                    await connection.send(json.dumps({"kind": "input", "control_epoch": 1, "text": "x" * 16384}))
            with fail_after(4):
                while True:
                    view = (await client.get(f"/api/host/terminals/{identity}")).json()
                    if not view["participants"]:
                        break
                    await sleep(0.02)
            assert view["controller"] is None and view["state"] == "running"
            closed = await client.delete(f"/api/host/terminals/{identity}")
            assert closed.status_code == 200 and closed.json()["state"] == "closed"
