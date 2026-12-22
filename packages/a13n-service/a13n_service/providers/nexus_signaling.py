"""NexusHub Live task and one-time signaling ticket lifecycle."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpx2
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from websockets.asyncio.client import ClientConnection, connect

from a13n_service.infra.outbound import validate_ws_endpoint
from a13n_service.providers.nexus_media import Peer, checked_answer

MAX_DURATION = 270


class _NoRedirect(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


async def _receive(socket: ClientConnection, expected: str) -> dict[str, Any]:
    event = json.loads(await socket.recv())
    if event.get("type") != expected:
        raise ConnectionError(f"NexusHub Live expected {expected}")
    return event


async def _watch(socket: ClientConnection, peer: Peer) -> None:
    try:
        async for raw in socket:
            kind = json.loads(raw).get("type")
            if kind == "session_closed":
                return
            if kind == "error":
                raise ConnectionError("NexusHub Live signaling failed")
    finally:
        peer.closed.set()


@asynccontextmanager
async def _signal(url: str, ticket: str, peer: Peer, instructions: str) -> AsyncIterator[None]:
    async with _NoRedirect(url, open_timeout=8, close_timeout=2, max_size=131072, proxy=None) as socket:
        await socket.send(json.dumps({"type": "authenticate", "connection_ticket": ticket}))
        await _receive(socket, "offer_required")
        try:
            offer = {"type": "offer", "sdp": await peer.offer(), "session": {"instructions": instructions}}
            await socket.send(json.dumps(offer))
            answer = await _receive(socket, "answer")
            await peer.pc.setRemoteDescription(checked_answer(answer["sdp"]))
            await _receive(socket, "session_ready")
            watcher = asyncio.create_task(_watch(socket, peer))
            try:
                await peer.ready.wait()
                yield
                if watcher.done():
                    watcher.result()
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
        finally:
            with anyio.move_on_after(3, shield=True):
                if socket.close_code is None:
                    await socket.send('{"type":"end"}')


@asynccontextmanager
async def open_peer(
    client: httpx2.AsyncClient,
    policy: EndpointPolicy,
    base: str,
    headers: dict[str, str],
    ability: str,
    duration: int,
    instructions: str,
) -> AsyncIterator[Peer]:
    url = base + "/live/tasks"
    payload = {"ability_key": ability, "algo_type": "live_conversation", "duration_seconds": duration}
    # A deadline for startup only. A Live task is never retried automatically.
    async with asyncio.timeout(25) as startup:
        response = await client.post(url, headers=headers, json=payload, follow_redirects=False)
        response.raise_for_status()
        data = response.json()["data"]
        task_id = data["task_id"]
        if not re.fullmatch(r"live_[\w-]{1,80}", task_id):
            raise ValueError("Invalid NexusHub Live task ID")
        claimed = False
        peer = Peer()
        try:
            ws = data["websocket_url"]
            parsed = urlsplit(ws)
            if (data.get("protocol"), data.get("transport")) != ("gpt-live.v1", "webrtc"):
                raise ValueError("Unexpected NexusHub Live protocol")
            if parsed.scheme != "wss" or parsed.query or parsed.path != "/v1/live/connect":
                raise ValueError("Invalid NexusHub Live signaling URL")
            await validate_ws_endpoint(policy, ws)
            async with _signal(ws, data["connection_ticket"], peer, instructions):
                claimed = True
                startup.reschedule(None)
                yield peer
        finally:
            with anyio.move_on_after(4, shield=True):
                await peer.pc.close()
            if not claimed:
                # A lost offer may already have reached Azure. Only cancel unclaimed tasks.
                with anyio.move_on_after(4, shield=True):
                    status = await client.get(f"{url}/{task_id}", headers=headers, follow_redirects=False)
                    if status.is_success and status.json()["data"]["status"] == "created":
                        await client.delete(f"{url}/{task_id}", headers=headers, follow_redirects=False)
