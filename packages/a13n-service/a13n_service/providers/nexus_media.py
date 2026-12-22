"""Worker-owned WebRTC media for a NexusHub GPT-Live conversation."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from fractions import Fraction
from ipaddress import ip_address
from typing import Any

import av
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.mediastreams import MediaStreamError
from aiortc.sdp import SessionDescription
from PIL import Image
from pydantic_ai.realtime.codec import AudioDelta

RATE = 24_000
SAMPLES = RATE // 50  # 20 ms of mono PCM16


class Microphone(AudioStreamTrack):
    """Keep the clock running through silence, bounding queued microphone latency."""

    def __init__(self) -> None:
        super().__init__()
        self.buffer = bytearray()
        self.origin: float | None = None
        self.pts = 0

    def push(self, data: bytes) -> None:
        if len(data) % 2:
            raise ValueError("Unaligned PCM16")
        self.buffer.extend(data)
        del self.buffer[: -SAMPLES * 2 * 25]

    async def recv(self) -> av.AudioFrame:
        if self.origin is None:
            self.origin = time.monotonic()
        await asyncio.sleep(max(0, self.origin + self.pts / RATE - time.monotonic()))
        data = bytes(self.buffer[: SAMPLES * 2])
        del self.buffer[: SAMPLES * 2]
        frame = av.AudioFrame(format="s16", layout="mono", samples=SAMPLES)
        frame.planes[0].update(data.ljust(SAMPLES * 2, b"\0"))
        frame.sample_rate = RATE
        frame.time_base = Fraction(1, RATE)
        frame.pts = self.pts
        self.pts += SAMPLES
        return frame


def _decode(data: bytes) -> av.VideoFrame:
    from io import BytesIO

    with Image.open(BytesIO(data), formats=["JPEG"]) as image:
        if image.width * image.height > 16_000_000:
            raise ValueError("Oversized Live image")
        image.thumbnail((1280, 1280))
        return av.VideoFrame.from_image(image.convert("RGB"))


class Screen(VideoStreamTrack):
    """Encode the newest available screen frame, never a backlog of old screens."""

    def __init__(self) -> None:
        super().__init__()
        self.changed = asyncio.Event()
        self.latest: bytes | None = None
        self.flush = False
        self.origin = time.monotonic()

    async def recv(self) -> av.VideoFrame:
        # Some receivers only release a decoded frame on the next RTP timestamp.
        # Follow a still screen with one extra frame, without running an idle video loop.
        if self.flush:
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=0.2)
            except TimeoutError:
                pass
        else:
            await self.changed.wait()
        self.flush = self.changed.is_set()
        self.changed.clear()
        assert self.latest is not None
        frame = await asyncio.to_thread(_decode, self.latest)
        frame.time_base = Fraction(1, 90_000)
        frame.pts = int((time.monotonic() - self.origin) * 90_000)
        return frame


def checked_answer(sdp: str) -> RTCSessionDescription:
    # Do not let a signaling response send ICE probes to private hosts or mDNS names.
    if len(sdp) > 65_536:
        raise ValueError("Oversized Live answer")
    for section in SessionDescription.parse(sdp).media:
        for candidate in section.ice_candidates:
            addr = ip_address(candidate.ip)
            if not addr.is_global or addr.is_multicast:
                raise ValueError("Invalid Live ICE address")
    return RTCSessionDescription(sdp=sdp, type="answer")


class Peer:
    def __init__(self) -> None:
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.mic = Microphone()
        self.screen = Screen()
        self.pc.addTransceiver(self.mic, direction="sendrecv")
        self.pc.addTransceiver(self.screen, direction="sendonly")
        self.channel = self.pc.createDataChannel("oai-events")
        self.ready = asyncio.Event()
        self.closed = asyncio.Event()
        self.messages: asyncio.Queue[str] = asyncio.Queue(128)
        self.channel.on("open", self.ready.set)
        self.channel.on("close", self.closed.set)

        @self.channel.on("message")
        def receive(raw: str | bytes) -> None:
            if not isinstance(raw, str) or len(raw) > 65536 or self.messages.full():
                self.closed.set()
                return
            self.messages.put_nowait(raw)

        @self.pc.on("connectionstatechange")
        def state() -> None:
            if self.pc.connectionState in {"failed", "closed"}:
                self.closed.set()

    async def offer(self) -> str:
        await self.pc.setLocalDescription(await self.pc.createOffer())
        return self.pc.localDescription.sdp

    def send(self, event: dict[str, Any]) -> None:
        if self.channel.readyState != "open" or self.channel.bufferedAmount > 262144:
            raise ConnectionError("NexusHub Live data channel unavailable")
        self.channel.send(json.dumps(event, ensure_ascii=False))

    async def audio(self) -> AsyncIterator[AudioDelta]:
        track = next(r.track for r in self.pc.getReceivers() if r.track and r.track.kind == "audio")
        converter = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        try:
            while True:
                frame = await track.recv()
                assert isinstance(frame, av.AudioFrame)
                for chunk in converter.resample(frame):
                    yield AudioDelta(bytes(chunk.planes[0])[: chunk.samples * 2])
        except MediaStreamError:
            self.closed.set()
