"""Exercise real media and Harness-compatible tool dispatch without a vendor account."""

import asyncio
import io
import json
import math
import struct
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import av
import httpx2
import pytest
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_service.providers import nexus_signaling
from a13n_service.providers.nexus_live import NexusLiveModel
from a13n_service.providers.nexus_media import Microphone, checked_answer
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from PIL import Image
from pydantic_ai import Agent
from pydantic_ai.messages import BinaryContent

pytestmark = pytest.mark.anyio

BASE = "https://nexus.example.com/v1"
LIVE = "wss://live.example.com/v1/live/connect"


def test_reject_private_candidates():
    with pytest.raises(ValueError, match="ICE"):
        checked_answer("v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 96\r\na=candidate:1 1 udp 1 127.0.0.1 9 typ host\r\n")


def task():
    return {
        "data": {
            "protocol": "gpt-live.v1",
            "transport": "webrtc",
            "websocket_url": LIVE,
            "task_id": "live_test",
            "connection_ticket": "single-use",
        }
    }


async def test_unclaimed_task_is_cancelled_before_ticket_disclosure():
    calls = []

    def gateway(request):
        calls.append(request.method)
        if request.method == "GET":
            return httpx2.Response(200, json={"data": {"status": "created"}})
        data = task()
        data["data"]["websocket_url"] = "ws://bad.example/v1/live/connect"
        return httpx2.Response(200, json=data)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(gateway)) as client:
        with pytest.raises(ValueError, match="signaling"):
            async with nexus_signaling.open_peer(client, EndpointPolicy(), BASE, {}, "live", 30, ""):
                pytest.fail("untrusted URL accepted")
    assert calls == ["POST", "GET", "DELETE"]


async def test_duplex_screen_and_delegated_tool(monkeypatch):
    instructions = "Always respond in French."
    remote = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    speaker = Microphone()
    remote.addTrack(speaker)
    channels = asyncio.Queue()
    results = asyncio.Queue()
    remote.on("datachannel", channels.put_nowait)
    messages = asyncio.Queue()
    ended = asyncio.Event()
    socket = AsyncMock()
    socket.close_code = None
    socket.recv.side_effect = messages.get

    async def watch():
        await ended.wait()
        yield '{"type":"session_closed"}'

    socket.__aiter__.side_effect = watch

    voice = ""

    async def signal(raw):
        nonlocal voice
        frame = json.loads(raw)
        if frame["type"] == "authenticate":
            assert frame == {"type": "authenticate", "connection_ticket": "single-use"}
            await messages.put('{"type":"offer_required"}')
        elif frame["type"] == "offer":
            voice = frame["session"]["instructions"]
            await remote.setRemoteDescription(RTCSessionDescription(sdp=frame["sdp"], type="offer"))
            await remote.setLocalDescription(await remote.createAnswer())
            await messages.put(json.dumps({"type": "answer", "sdp": remote.localDescription.sdp}))
            await messages.put('{"type":"session_ready"}')
        elif frame["type"] == "end":
            ended.set()

    socket.send.side_effect = signal

    @asynccontextmanager
    async def connect(url, **kwargs):
        assert url == LIVE
        yield socket

    monkeypatch.setattr(nexus_signaling, "_NoRedirect", connect)
    # Only this test admits host candidates from a local peer.
    monkeypatch.setattr(nexus_signaling, "checked_answer", lambda sdp: RTCSessionDescription(sdp=sdp, type="answer"))
    calls = []
    plans = []
    planning = asyncio.Event()
    release = asyncio.Event()

    async def gateway(request):
        assert request.headers["Authorization"] == "Bearer local"
        payload = json.loads(request.content)
        if request.url.path == "/v1/live/tasks":
            assert payload == {"ability_key": "live", "algo_type": "live_conversation", "duration_seconds": 270}
            return httpx2.Response(200, json=task())
        assert request.url.path == "/v1/chat/completions"
        assert payload["model"] == "planner" and payload["tools"][0]["function"]["name"] == "inspect_button"
        assert instructions in payload["messages"][0]["content"]
        text, image = payload["messages"][-1]["content"]
        assert "read the label" in text["text"] and image["image_url"]["url"].startswith("data:image/jpeg;base64,")
        plans.append(payload)
        if len(plans) == 2:
            planning.set()
            await release.wait()
        fn = {"name": "inspect_button", "arguments": '{"number":7}'}
        return httpx2.Response(200, json={"choices": [{"message": {"tool_calls": [{"function": fn}]}}]})

    agent = Agent(instructions=instructions)

    @agent.tool_plain
    def inspect_button(number: int) -> str:
        calls.append(number)
        return "violet"

    async def receive(session):
        async for _ in session:
            pass

    async def hear_audio(stream):
        async for data in stream:
            if max(memoryview(data).cast("h")) > 500:
                return True

    async def read_tracks():
        audio, video = [r.track for r in remote.getReceivers() if r.track]
        while True:
            sound = await audio.recv()
            assert isinstance(sound, av.AudioFrame)
            if max(memoryview(bytes(sound.planes[0])).cast("h")) > 500:
                break
        frame = await video.recv()
        assert isinstance(frame, av.VideoFrame)
        assert frame.to_image().convert("RGB").getpixel((12, 12))[0] > 200

    buf = io.BytesIO()
    Image.new("RGB", (96, 64), "red").save(buf, format="JPEG")
    tone = struct.pack("<4800h", *(int(6000 * math.sin(i / 9)) for i in range(4800)))
    try:
        async with asyncio.timeout(12), httpx2.AsyncClient(transport=httpx2.MockTransport(gateway)) as client:
            model = NexusLiveModel("live+planner", client=client, policy=EndpointPolicy(), base=BASE, token="local")
            async with agent.realtime(model).session() as session:
                assert instructions in voice
                assert "Delegate requests for actions and tool use to the client." in voice
                assert "Wait for its result before claiming success." in voice
                reader = asyncio.create_task(receive(session))
                audio = asyncio.create_task(hear_audio(session.stream_audio()))
                try:
                    channel = await channels.get()
                    channel.on("message", results.put_nowait)
                    speaker.push(tone)
                    await session.send_audio(tone)
                    await session.send(BinaryContent(buf.getvalue(), media_type="image/jpeg"), respond=False)
                    await read_tracks()
                    if reader.done():
                        reader.result()
                    assert await audio
                    channel.send('{"type":"session.input_transcript.delta","delta":"read the label"}')
                    for _ in range(2):
                        channel.send('{"type":"session.delegation.created","delegation":{"target":"client","id":"d1"}}')
                    result = json.loads(await results.get())
                    assert result["type"] == "session.commentary.append" and result["delegation_id"] == "d1"
                    assert "violet" in result["content"]
                    assert calls == [7] and len(plans) == 1

                    # A typed correction arrives while the second delegation is planning.
                    channel.send('{"type":"session.input_transcript.delta","delta":"read the label again"}')
                    channel.send('{"type":"session.delegation.created","delegation":{"target":"client","id":"d2"}}')
                    await planning.wait()
                    await session.send("Cancel that request")
                    correction = json.loads(await results.get())
                    assert "Cancel that request" in correction["content"]
                    release.set()
                    stale = json.loads(await results.get())
                    assert stale["type"] == "session.thinking.append" and stale["delegation_id"] == "d2"
                    assert calls == [7]

                finally:
                    reader.cancel()
                    audio.cancel()
                    await asyncio.gather(reader, audio, return_exceptions=True)
            assert ended.is_set()
    finally:
        await remote.close()
