"""Loopback ASGI servers with an explicit startup signal."""

import asyncio
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, Literal

import uvicorn

_SERVER_SHUTDOWN_SECONDS = 5


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config) -> None:
        super().__init__(config)
        self.ready = asyncio.Event()
        self._exit = asyncio.Event()

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await super().startup(sockets)
        except SystemExit as error:
            # Uvicorn uses process exit for lifespan/bind failures; a test server owns only its task.
            raise RuntimeError("Test HTTP server exited before startup completed") from error
        self.ready.set()

    async def main_loop(self) -> None:
        counter = 0
        while not await self.on_tick(counter):
            counter = (counter + 1) % 864000
            try:
                await asyncio.wait_for(self._exit.wait(), timeout=0.1)
            except TimeoutError:
                pass

    async def _wait_tasks_to_complete(self) -> None:
        while self.server_state.connections and not self.force_exit:
            await asyncio.sleep(0.002)
        while self.server_state.tasks and not self.force_exit:
            await asyncio.sleep(0.002)
        for server in self.servers:
            await server.wait_closed()

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        for server in self.servers:
            server.close()
        for sock in sockets or []:
            sock.close()
        connections = list(self.server_state.connections)
        for connection in connections:
            connection.shutdown()
        if connections or self.server_state.tasks:
            await asyncio.sleep(0.002)
        try:
            await asyncio.wait_for(
                self._wait_tasks_to_complete(),
                timeout=self.config.timeout_graceful_shutdown,
            )
        except TimeoutError:
            for t in list(self.server_state.tasks):
                t.cancel(msg="Task cancelled, timeout graceful shutdown exceeded")
        if not self.force_exit:
            await self.lifespan.shutdown()


@asynccontextmanager
async def serve_http(app: Any, *, lifespan: Literal["auto", "on", "off"] = "auto") -> AsyncGenerator[str]:
    """Serve on an ephemeral port; cancel unfinished responses after 0.1 s during shutdown."""
    server = _Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=0, log_level="warning", lifespan=lifespan, timeout_graceful_shutdown=0.1
        )
    )
    task = asyncio.create_task(server.serve())
    # Wake the caller on startup failure too, so the original exception is reported instead of polling forever.
    task.add_done_callback(lambda _: server.ready.set())
    try:
        await asyncio.wait_for(server.ready.wait(), timeout=10)
        if not server.started:
            await task
            raise RuntimeError("Test HTTP server exited before startup completed")
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        server._exit.set()
        try:
            if server.started:
                # Uvicorn's graceful timeout covers connections and requests, not its entire shutdown.
                done, _ = await asyncio.wait((task,), timeout=_SERVER_SHUTDOWN_SECONDS)
                if not done:
                    raise TimeoutError("Test HTTP server did not finish shutting down")
                await task
        finally:
            if not server.started or not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
