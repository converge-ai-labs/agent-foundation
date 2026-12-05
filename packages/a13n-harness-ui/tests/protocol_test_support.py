"""Loopback transport helpers for socket boundaries that ASGI cannot represent."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import create_webui
from anyio import Event, fail_after
from websockets.asyncio.client import ClientConnection


@asynccontextmanager
async def listener(
    tmp_path: Path, *, sharing: bool = True, configuration_path: Path | None = None
) -> AsyncGenerator[tuple[str, str]]:
    async with listener_with_app(tmp_path, sharing=sharing, configuration_path=configuration_path) as (http, ws, _):
        yield http, ws


@asynccontextmanager
async def listener_with_app(
    tmp_path: Path, *, sharing: bool = True, configuration_path: Path | None = None
) -> AsyncGenerator[tuple[str, str, HarnessUiApp]]:
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    app: HarnessUiApp | None = None

    @asynccontextmanager
    async def factory() -> AsyncGenerator[HarnessUiApp]:
        nonlocal app
        async with open_harness_ui_app(
            settings,
            configuration_path=configuration_path,
            host_mode="webui",
            share_computer=sharing,
            instrumentation=None,
        ) as opened:
            app = opened
            yield opened

    server = create_webui(factory, api_key="test-only-key")
    ready = Event()
    stop_event = asyncio.Event()

    class FixtureServer(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            try:
                await super().startup(sockets)
            finally:
                ready.set()

        async def main_loop(self) -> None:
            await self.on_tick(0)
            if not self.should_exit:
                await stop_event.wait()

    native = FixtureServer(uvicorn.Config(server, log_level="error", lifespan="on", ws="websockets-sansio"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        task = asyncio.create_task(native.serve(sockets=[sock]))
        try:
            with fail_after(20):
                await ready.wait()
            assert native.started and app is not None, "Listener stopped before startup"
            yield f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}", app
        finally:
            native.should_exit = True
            stop_event.set()
            with fail_after(15):
                await task


async def frame_until(client: ClientConnection, predicate: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    with fail_after(5):
        while True:
            frame = json.loads(await client.recv())
            if predicate(frame):
                return frame
