"""Local object I/O respects read deadlines without abandoning mutations."""

import asyncio
from threading import Event

import anyio
import pytest
from a13n_service.infra.objects.local import LocalObjects

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("operation", ["get", "keys"])
async def test_local_read_times_out_before_the_disk_call_returns(tmp_path, monkeypatch, operation):
    store = LocalObjects(tmp_path, max_bytes=1024, timeout=0.1)
    entered, release, finished = Event(), Event(), Event()

    def disk(*_):
        entered.set()
        try:
            release.wait(2)
        finally:
            finished.set()

    monkeypatch.setattr(store, f"_{operation}", disk)
    call = store.get("object") if operation == "get" else store.keys("objects", limit=1)
    try:
        with pytest.raises(TimeoutError), anyio.fail_after(1):
            await call
        assert entered.is_set() and not finished.is_set()
    finally:
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)


async def test_local_put_keeps_ownership_until_the_disk_publishes(tmp_path, monkeypatch):
    store = LocalObjects(tmp_path, max_bytes=1024, timeout=1)
    release, entered = Event(), asyncio.Event()
    loop = asyncio.get_running_loop()
    original = store._put

    def disk(*args):
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(2)
        original(*args)

    monkeypatch.setattr(store, "_put", disk)
    scope = anyio.CancelScope()
    returned = asyncio.Event()

    async def write():
        with scope:
            await store.put("object", b"complete", content_type="text/plain")
        returned.set()

    async with asyncio.TaskGroup() as group:
        group.create_task(write())
        try:
            async with asyncio.timeout(1):
                await entered.wait()
            scope.cancel()
            await asyncio.sleep(0.02)
            assert not returned.is_set() and not (tmp_path / "object").exists()
        finally:
            release.set()
    assert returned.is_set() and await store.get("object") == b"complete"
