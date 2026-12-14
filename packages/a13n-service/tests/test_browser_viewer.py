"""Current Browser input grants admit private VNC relays without exposing upstream URLs."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_service.infra.db import now, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.resources.providers.tables import BrowserProviderRow
from a13n_service.runs.browsers import viewer
from a13n_service.runs.browsers.tables import BrowserRow
from a13n_service.tenancy.tables import PrincipalRow
from starlette.requests import Request
from starlette.websockets import WebSocket
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError, InvalidStatus

from .http_support import serve_http
from .test_browsers import bound_run, command, setup

pytestmark = pytest.mark.anyio


async def human_browser(service, runs_kit, scripted_model, monkeypatch, url="ws://127.0.0.1:1/?token=fixture-token"):
    supplier, browser = await setup(service, runs_kit)
    original = supplier.ensure_viewer

    async def ensure(*args, **kwargs):
        grant = await original(*args, **kwargs)
        return replace(grant, url=url, state={"protocol": "vnc", "password": "fixture-password"})

    monkeypatch.setattr(supplier, "ensure_viewer", ensure)
    lease, _ = await bound_run(service, runs_kit, scripted_model, browser)
    result = await command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
    assert result["control"] == "human"
    return result, lease


async def test_viewer_rechecks_current_grant(service, runs_kit, scripted_model, monkeypatch):
    browser, _ = await human_browser(service, runs_kit, scripted_model, monkeypatch)
    assert (await viewer.authorize(service.runtime, browser["id"], "fixture-token")).password == "fixture-password"
    with pytest.raises(ServiceError, match="unavailable"):
        await viewer.authorize(service.runtime, browser["id"], "wrong")
    for refusal in ("episode", "generation", "returning", "expiry", "provider", "controller"):
        async with transaction(service.runtime.storage) as session:
            row = await session.get(BrowserRow, browser["id"])
            assert row is not None
            saved = (row.episode, row.generation, row.control, row.control_expires_at)
            if refusal == "episode":
                row.episode += 1
            elif refusal == "generation":
                row.generation += 1
            elif refusal == "returning":
                row.control = "returning"
            elif refusal == "expiry":
                row.control_expires_at = await now(session) - timedelta(seconds=1)
            elif refusal == "provider":
                provider = await session.get(BrowserProviderRow, row.provider_id)
                provider.enabled = False
            elif refusal == "controller":
                principal = await session.get_one(PrincipalRow, row.controller_id)
                principal.status = "disabled"
        with pytest.raises(ServiceError, match="unavailable"):
            await viewer.authorize(service.runtime, browser["id"], "fixture-token")
        async with transaction(service.runtime.storage) as session:
            row = await session.get(BrowserRow, browser["id"])
            row.episode, row.generation, row.control, row.control_expires_at = saved
            if refusal == "provider":
                provider = await session.get(BrowserProviderRow, row.provider_id)
                provider.enabled = True
            elif refusal == "controller":
                principal = await session.get_one(PrincipalRow, row.controller_id)
                principal.status = "active"


async def test_viewer_relay_and_public_credentials(service, runs_kit, scripted_model, monkeypatch):
    connections = []

    async def echo(socket):
        connections.append(socket)
        assert socket.request.path == "/?token=fixture-token"
        async for message in socket:
            await socket.send(message)

    async with serve(echo, "127.0.0.1", 0, subprotocols=["binary"]) as upstream:
        endpoint = f"ws://127.0.0.1:{upstream.sockets[0].getsockname()[1]}/?token=fixture-token"
        browser, _ = await human_browser(service, runs_kit, scripted_model, monkeypatch, endpoint)
        response = await service.client.post(f"{service.api}/browsers/{browser['id']}/viewer")
        assert response.status_code == 200, response.text
        public = response.json()
        assert public["protocol"] == "vnc" and public["password"] == "fixture-password"
        assert public["token"] == "fixture-token"
        assert "token" not in public["url"] and endpoint not in response.text
        assert response.headers["Cache-Control"] == "no-store"
        grant = await viewer.authorize(service.runtime, browser["id"], "fixture-token")
        request = Request(
            {
                "type": "http",
                "scheme": "https",
                "server": ("console.example", 443),
                "path": "/",
                "root_path": "",
                "headers": [],
                "router": service.app.router,
            }
        )
        assert viewer.public_viewer(request, browser["id"], grant).url.startswith("wss://console.example/")
        async with serve_http(service.app, lifespan="off") as base:
            url = base.replace("http:", "ws:") + f"/api/v1/browsers/{browser['id']}/viewer/connect"
            for protocols in (["binary"], ["binary", viewer.PROTOCOL + "wrong"]):
                with pytest.raises(InvalidStatus):
                    async with connect(url, subprotocols=protocols, proxy=None):
                        pass
            assert not connections
            async with connect(url, subprotocols=["binary", viewer.PROTOCOL + public["token"]], proxy=None) as socket:
                await socket.send(b"real websocket bytes")
                assert await socket.recv() == b"real websocket bytes"
                await socket.send(b"x" * (2**20 + 1))
                with pytest.raises(ConnectionClosedError) as error:
                    await socket.recv()
                assert error.value.rcvd is not None and error.value.rcvd.code == 1009
            assert len(connections) == 1
            await connections[0].wait_closed()
        # A disconnected viewer does not release or stop the Browser.
        assert (await service.client.get(f"{service.api}/browsers/{browser['id']}")).json()["status"] == "ready"
    # The stored grant is still current but its upstream has gone away: fail admission cleanly.
    async with serve_http(service.app, lifespan="off") as base:
        url = base.replace("http:", "ws:") + f"/api/v1/browsers/{browser['id']}/viewer/connect"
        with pytest.raises(InvalidStatus):
            async with connect(url, subprotocols=["binary", viewer.PROTOCOL + "fixture-token"], proxy=None):
                pass


async def test_oversized_viewer_frame_stops_upstream_forwarder_before_closing(monkeypatch):
    upstream_waiting = asyncio.Event()
    closing = asyncio.Event()
    stopped_waiting = asyncio.Event()
    sent = []

    async def push():
        upstream_waiting.set()
        try:
            await closing.wait()
        finally:
            stopped_waiting.set()
        yield b"concurrent upstream frame"

    @asynccontextmanager
    async def upstream(*args, **kwargs):
        yield push()

    monkeypatch.setattr(viewer, "authorize", AsyncMock(return_value=SimpleNamespace(url="ws://fixture.invalid")))
    monkeypatch.setattr(viewer, "connect", upstream)

    async def receive():
        if not sent:
            return {"type": "websocket.connect"}
        await upstream_waiting.wait()
        return {"type": "websocket.receive", "bytes": b"x" * (2**20 + 1)}

    async def send(message):
        sent.append(message)
        if message["type"] == "websocket.close":
            # While the ASGI close is in flight, a still-running forwarder would
            # try to send on Starlette's already-disconnected application state.
            closing.set()
            await stopped_waiting.wait()

    socket = WebSocket(
        {
            "type": "websocket",
            "query_string": b"",
            "app": SimpleNamespace(state=SimpleNamespace(runtime=None)),
            "subprotocols": ["binary", viewer.PROTOCOL + "fixture"],
        },
        receive,
        send,
    )
    async with asyncio.timeout(2):
        await viewer.relay(socket, "browser")
    assert [message["type"] for message in sent] == ["websocket.accept", "websocket.close"]
    assert sent[-1]["code"] == 1009


async def test_iframe_viewer_remains_direct(service, runs_kit, scripted_model):
    _, browser = await setup(service, runs_kit)
    lease, _ = await bound_run(service, runs_kit, scripted_model, browser)
    await command(service, runs_kit, browser["id"], "takeover", thread_id=lease.thread_id)
    response = await service.client.post(f"{service.api}/browsers/{browser['id']}/viewer")
    assert response.status_code == 200, response.text
    assert response.json()["url"] == "https://viewer.example/secret"
    assert response.json()["protocol"] == "iframe"
    with pytest.raises(ServiceError):
        await viewer.authorize(service.runtime, browser["id"], "secret")
