"""Test-only MCP transport substitution for UI recipe tests."""

import asyncio
import sys
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

import pytest
from a13n_harness_ui.mcp_runtime.inputs import Inputs
from fastmcp.client.transports import FastMCPTransport, StdioTransport, StreamableHttpTransport
from pytest import FixtureRequest

from .mcp_apps_server import create_server


@pytest.fixture
def mcp_app_wire(monkeypatch: pytest.MonkeyPatch, request: FixtureRequest):
    # Preserve the real recipe and effective credential fingerprint while replacing only the MCP wire.
    args = ["in-process-mcp-apps"]
    connect = StdioTransport.connect_session

    @asynccontextmanager
    async def connect_memory(self, **kwargs):
        if self.args == args:
            async with FastMCPTransport(create_server()).connect_session(**kwargs) as session:
                yield session
        else:
            async with connect(self, **kwargs) as session:
                yield session

    monkeypatch.setattr(StdioTransport, "connect_session", connect_memory)
    command = {"command": sys.executable, "arguments": args}
    if getattr(request, "param", "command") == "command":
        return command

    url = "https://in-process-mcp-apps.invalid/mcp"
    connect_http = StreamableHttpTransport.connect_session

    @asynccontextmanager
    async def connect_http_memory(self, **kwargs):
        if self.url == url:
            async with FastMCPTransport(create_server()).connect_session(**kwargs) as session:
                yield session
        else:
            async with connect_http(self, **kwargs) as session:
                yield session

    monkeypatch.setattr(StreamableHttpTransport, "connect_session", connect_http_memory)
    return {"url": url}


class ObservedInputs(Inputs):
    """Wait on the production notification, after the request has been published."""

    def __init__(self, changed: Callable[[str], Awaitable[None]], *, timeout_seconds: float = 300):
        self.changed = asyncio.Event()

        async def observe(thread_id: str) -> None:
            await changed(thread_id)
            self.changed.set()

        super().__init__(observe, timeout_seconds=timeout_seconds)

    async def pending(self, thread_id: str):
        async with asyncio.timeout(10):
            while True:
                self.changed.clear()
                for item in self.requests({thread_id}):
                    if item.state == "pending":
                        return item
                await self.changed.wait()
