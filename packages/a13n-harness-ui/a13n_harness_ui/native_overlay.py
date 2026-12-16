"""Bounded IPC and subprocess ownership for the optional macOS overlay."""

from __future__ import annotations

import asyncio
import json
import struct
import sys
from collections.abc import Mapping
from contextlib import suppress
from typing import Any, BinaryIO, Literal

MAX_MESSAGE = 128 * 1024
_HEADER = struct.Struct("!I")


def pack_message(value: Mapping[str, Any]) -> bytes:
    payload = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > MAX_MESSAGE:
        raise ValueError("Native overlay message is too large")
    return _HEADER.pack(len(payload)) + payload


def _length(header: bytes) -> int:
    if len(header) != _HEADER.size:
        raise EOFError
    (length,) = _HEADER.unpack(header)
    if not 0 < length <= MAX_MESSAGE:
        raise ValueError("Invalid native overlay message size")
    return length


def _decode(payload: bytes, length: int) -> dict[str, Any]:
    if len(payload) != length:
        raise EOFError
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("Expected native overlay message object")
    return value


def read_message(stream: BinaryIO) -> dict[str, Any]:
    length = _length(stream.read(_HEADER.size))
    return _decode(stream.read(length), length)


async def _read_async(stream: asyncio.StreamReader) -> dict[str, Any]:
    length = _length(await stream.readexactly(_HEADER.size))
    return _decode(await stream.readexactly(length), length)


NativeOverlayEvent = Literal["yield", "stop", "unavailable"]


class NativeOverlay:
    def __init__(
        self, process: asyncio.subprocess.Process, events: asyncio.Queue[tuple[NativeOverlay, NativeOverlayEvent]]
    ) -> None:
        self._process = process
        self._events = events
        self._reader: asyncio.Task[None] | None = None
        self._unavailable: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._closed = False

    @property
    def available(self) -> bool:
        return not self._closed and self._unavailable is None

    def report_unavailable(self) -> None:
        if self.available:
            # A render can hold the session's selection lock. Queue delivery must not wait for it.
            self._unavailable = asyncio.create_task(self._events.put((self, "unavailable")))

    @classmethod
    async def start(
        cls, synthetic_event_tag: int, events: asyncio.Queue[tuple[NativeOverlay, NativeOverlayEvent]]
    ) -> NativeOverlay | None:
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "a13n_harness_ui._native_overlay",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            return None
        overlay = cls(process, events)
        try:
            assert process.stdout is not None
            async with asyncio.timeout(3):
                await overlay._write({"type": "start", "synthetic_event_tag": synthetic_event_tag})
                ready = await _read_async(process.stdout)
            if ready.get("type") == "ready":
                overlay._reader = asyncio.create_task(overlay._listen())
                return overlay
        except (TimeoutError, EOFError, asyncio.IncompleteReadError, OSError, ValueError):
            pass
        except BaseException:
            await overlay.close()
            raise
        await overlay.close()
        return None

    async def _write(self, value: Mapping[str, Any]) -> None:
        assert self._process.stdin is not None
        async with self._lock:
            self._process.stdin.write(pack_message(value))
            await self._process.stdin.drain()

    async def update(
        self, *, mode: str, yielded: bool, target_id: str | None, overlay: Mapping[str, Any] | None
    ) -> bool:
        if not self.available or self._process.returncode is not None:
            return False
        try:
            async with asyncio.timeout(1):
                await self._write(
                    {"type": "update", "mode": mode, "yielded": yielded, "target_id": target_id, "overlay": overlay}
                )
        except (TimeoutError, OSError, ValueError):
            return False
        return True

    async def _listen(self) -> None:
        assert self._process.stdout is not None
        try:
            while self.available:
                message = await _read_async(self._process.stdout)
                kind = message.get("type")
                if kind == "yield":
                    await self._events.put((self, "yield"))
                elif kind == "stop":
                    await self._events.put((self, "stop"))
        except (EOFError, asyncio.IncompleteReadError, OSError, ValueError):
            self.report_unavailable()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        tasks = tuple(task for task in (self._reader, self._unavailable) if task is not None)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._process.stdin is not None:
            self._process.stdin.close()
        if self._process.returncode is None:
            with suppress(ProcessLookupError):
                self._process.terminate()
        try:
            async with asyncio.timeout(2):
                await self._process.communicate()
        except TimeoutError:
            with suppress(ProcessLookupError):
                self._process.kill()
            await self._process.communicate()
