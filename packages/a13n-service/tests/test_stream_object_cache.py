"""A stream cache shares verified reads without retaining disconnected readers' objects."""

import asyncio
from types import SimpleNamespace

import pytest
from a13n_service.runs import checkpoints, stream

pytestmark = pytest.mark.anyio


async def test_inflight_object_survives_waiter_cancellation(monkeypatch):
    hub = stream.SessionHub(SimpleNamespace(objects=object()))
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []
    reference = checkpoints.Pointer(key="objects/a", digest="a" * 64, size=1, format=1)

    async def load(objects, pointer):
        calls.append(pointer)
        started.set()
        await finish.wait()
        return b"a"

    monkeypatch.setattr(checkpoints, "load", load)
    first = asyncio.create_task(hub._object(reference))
    await started.wait()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert len(hub.inflight) == 1
    finish.set()
    assert await hub._object(reference) == b"a"
    assert calls == [reference]
    assert not hub.inflight and not hub.objects


async def test_verified_cache_is_bounded_expires_and_clears_after_last_leave(monkeypatch):
    hub = stream.SessionHub(SimpleNamespace(objects=object()))
    one, two = [stream.Reader(None, "workspace", "session") for _ in range(2)]
    hub.sessions[one.scope] = stream.Watched(readers={one, two})
    clock = SimpleNamespace(monotonic=lambda: now)
    now = 0.0
    calls = []

    async def load(objects, pointer):
        calls.append(pointer.key)
        return b"x" * pointer.size

    monkeypatch.setattr(checkpoints, "load", load)
    monkeypatch.setattr(stream, "time", clock)
    monkeypatch.setattr(stream, "CACHED_OBJECT_BYTES", 4)
    monkeypatch.setattr(stream, "CACHED_OBJECTS", 2)
    monkeypatch.setattr(stream, "CACHED_OBJECT_SECONDS", 1.0)

    def pointer(key, size):
        return checkpoints.Pointer(key=f"objects/{key}", digest=key * 64, size=size, format=1)

    a, b, c, d = pointer("a", 3), pointer("b", 2), pointer("c", 1), pointer("d", 1)
    for ref in (a, b, c, d, c):
        assert await hub._object(ref) == b"x" * ref.size
    assert calls == [a.key, b.key, c.key, d.key]
    assert [key[0] for key in hub.objects] == [d.key, c.key]
    assert hub.object_bytes == 2
    now = 1.0
    await hub._object(c)
    assert calls[-1] == c.key and calls.count(c.key) == 2
    hub.leave(one)
    assert hub.objects
    hub.leave(two)
    assert not hub.objects and hub.object_bytes == 0
