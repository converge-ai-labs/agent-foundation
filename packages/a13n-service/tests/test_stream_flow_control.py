"""Session stream isolation, backpressure, and bounded per-reader delivery history."""

import asyncio
from contextlib import aclosing, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_service.infra.redis import StreamEntry
from a13n_service.runs import routes, stream, thread_stream
from a13n_service.runs.display import StreamPosition
from a13n_service.runs.session_state import Version, Watch
from a13n_service.tenancy.access import Authenticated
from a13n_service.tenancy.authorize import Principal

pytestmark = pytest.mark.anyio


def reader(name="reader", workspace="workspace"):
    return stream.Reader(Authenticated(Principal("user", name, ()), name, "session"), workspace, "same_session")


def delta(run, sequence, attempt=1):
    return StreamEntry(
        stream.stream_key("thread"),
        f"1-{sequence}",
        {"run_id": run, "attempt": str(attempt), "sequence": str(sequence), "event": "{}"},
    )


async def test_refresh_does_not_hold_lock_or_delay_revocation_on_a_cursor_read(monkeypatch):
    hub = stream.SessionHub(SimpleNamespace(storage=object(), redis=object(), access=object()))
    denied, replaced = reader("denied"), reader("old", "another_workspace")
    hub.sessions = {denied.scope: stream.Watched(readers={denied}), replaced.scope: stream.Watched(readers={replaced})}
    db_entered, release_db, redis_entered, release_redis = (asyncio.Event() for _ in range(4))
    cursors = []

    @asynccontextmanager
    async def session(_):
        assert not hub.lock.locked()
        yield None

    async def versions(*_):
        db_entered.set()
        await release_db.wait()
        return [Version("thread", replaced.scope, (1, None, None), None)]

    async def last_ids(_, keys):
        assert not hub.lock.locked()
        assert denied.revoked
        cursors.append(keys)
        redis_entered.set()
        await release_redis.wait()
        return dict.fromkeys(keys, "0-0")

    monkeypatch.setattr(stream, "short_session", session)
    monkeypatch.setattr(stream, "repeatable", AsyncMock())
    monkeypatch.setattr(stream.observation, "snapshots", AsyncMock(return_value={}))
    monkeypatch.setattr(stream, "thread_versions", versions)
    monkeypatch.setattr(
        stream, "thread_states", AsyncMock(return_value={"thread": stream.Gap(thread_id="thread", run_id="run")})
    )
    monkeypatch.setattr(stream.mcp_inputs, "pending", AsyncMock(return_value=[]))
    monkeypatch.setattr(stream, "may_read", AsyncMock(side_effect=lambda *args: args[2].credential_id != "denied"))
    monkeypatch.setattr(stream, "last_ids", last_ids)
    monkeypatch.setattr(hub, "_prepare_watch", AsyncMock(side_effect=lambda _: (stream.Watched(), [])))

    async with asyncio.TaskGroup() as group:
        group.create_task(hub._refresh_once())
        async with asyncio.timeout(2):
            await db_entered.wait()
            fresh = reader("fresh")
            await hub.join(fresh)  # Same Session joins despite an occupied DB refresh.
            release_db.set()
            await redis_entered.wait()
            assert isinstance(await denied.receive(), stream.Close)
            hub.leave(replaced)
            replacement = reader("replacement", "another_workspace")
            threads, _, _ = await hub.join(replacement)  # Register a new watch while the old cursor read waits.
            assert threads == {}
            release_redis.set()
    assert cursors == [[stream.stream_key("thread")]]
    assert not hub.sessions[replacement.scope].threads and not hub.owners


async def test_replay_yields_before_fetching_another_page_or_the_next_thread(monkeypatch):
    watching = reader()
    bases, reads = [], []
    threads = {
        "thread": Watch((1, 1, None), "run", "first-thread"),
        "other": Watch((1, 1, None), "other_run", "second-thread"),
    }

    async def base(run_id, _):
        bases.append(run_id)
        return stream._Base(
            stream.RunSnapshot(thread_id="thread", run_id=run_id, first=1, items=[], complete=False),
            1,
            0,
            1,
            None,
            None,
        )

    async def read_range(_, key, *, after, until, count):
        reads.append((key, after, until, count))
        return [delta("run", 1), delta("run", 2)] if after == "0-0" else [delta("run", 3)]

    hub = SimpleNamespace(
        join=AsyncMock(return_value=(threads, {"thread": "1-3"}, [])),
        base=base,
        runtime=SimpleNamespace(redis=None),
        leave=Mock(),
    )
    monkeypatch.setattr(stream, "read_range", read_range)
    async with aclosing(stream.frames(hub, watching)) as frames:
        assert await anext(frames) == "first-thread" and not bases and not reads
        assert (await anext(frames)).startswith("event: items") and bases == ["run"] and not reads
        assert (await anext(frames)).startswith("event: delta") and len(reads) == 1
        assert watching.size > 0
        assert (await anext(frames)).startswith("event: delta") and len(reads) == 1
        assert (await anext(frames)).startswith("event: delta") and len(reads) == 2
        assert reads[1] == (stream.stream_key("thread"), "1-2", "1-3", stream.REPLAY_BATCH)
        watching.revoke()
        assert [frame async for frame in frames] == []
    assert watching.size == 0 and bases == ["run"]
    hub.leave.assert_called_once_with(watching)


@pytest.mark.parametrize("asgi_version", ["2.0", "2.4"])
async def test_blocked_asgi_send_times_out_and_unregisters_reader(monkeypatch, asgi_version):
    watching = reader()
    hub = stream.SessionHub(None)
    hub.sessions[watching.scope] = stream.Watched(frames={"state": "snapshot"})
    response = routes._StreamResponse(stream.frames(hub, watching))
    monkeypatch.setattr(routes, "STREAM_SEND_SECONDS", 0.02)
    sending = asyncio.Event()

    async def send(message):
        if message["type"] == "http.response.body":
            assert watching in hub.sessions[watching.scope].readers
            sending.set()
            await asyncio.Future()

    async def receive():
        await asyncio.Future()

    async with asyncio.timeout(2):
        await response({"type": "http", "asgi": {"spec_version": asgi_version}}, receive, send)
    assert sending.is_set() and not hub.sessions and not watching.size


async def test_long_lived_readers_keep_active_and_recent_delivery_positions():
    hub = SimpleNamespace(nudge=Mock(), base=AsyncMock())
    connection = stream._Connection(hub, reader())
    snapshot = thread_stream.Snapshot(1, "active", 1, None)
    resolving = SimpleNamespace(resolve=AsyncMock(return_value=(snapshot, 1)))
    view = thread_stream._View(resolving, "thread", snapshot)
    connection.follows["active"] = stream._Follow("thread", 1, 1, 1)
    await view.entry(delta("active", 1))
    for i in range(stream.RECENT_RUNS + 1):
        run_id = f"sealed-{i}"
        connection.ask(run_id, 2)
        hub.base.return_value = stream._Base(
            stream.RunSnapshot(thread_id="thread", run_id=run_id, first=1, items=[], complete=True), 1, 1, 1, None, None
        )
        assert [frame async for frame in connection.follow("thread", run_id, None)]
        await view.entry(delta(run_id, 1))
    assert len(connection.ended) == len(view.sealed) == len(view.attempts) == len(view.sequences) == stream.RECENT_RUNS
    assert not connection.asked and "sealed-0" not in connection.ended
    for i in range(stream.RECENT_RUNS + 1):
        connection.ask(str(i), 1)
    assert len(connection.asked) == stream.RECENT_RUNS and ("0", 1) not in connection.asked
    notices = hub.nudge.call_count
    assert connection.entry(delta(run_id, 1)) == []
    assert hub.nudge.call_count == notices
    resolving.resolve.reset_mock()
    assert await view.entry(delta(run_id, 1)) == []  # Recent replay neither reloads nor duplicates.
    resolving.resolve.assert_not_awaited()
    assert await view.entry(delta("active", 1)) == []  # Active continuity survived old-run eviction.
    assert connection.entry(delta("active", 2))[0].startswith("event: delta")


async def test_delayed_refresh_does_not_reopen_recently_finalized_run_after_lru_eviction(monkeypatch):
    monkeypatch.setattr(stream, "RECENT_RUNS", 2)
    hub = SimpleNamespace(base=AsyncMock())
    connection = stream._Connection(hub, reader())
    for index in range(3):
        thread_id, run_id = f"thread-{index}", f"run-{index}"
        hub.base.return_value = stream._Base(
            stream.RunSnapshot(thread_id=thread_id, run_id=run_id, first=1, items=[], complete=True),
            1,
            1,
            1,
            None,
            None,
        )
        assert [frame async for frame in connection.follow(thread_id, run_id, None)]
    assert "run-0" not in connection.ended
    hub.base.reset_mock()
    stale = stream.Update("thread-0", None, stream.Progress("run-0", 1, StreamPosition(attempt=1, sequence=1), 1), None)
    assert [frame async for frame in connection.update(stale)] == []
    hub.base.assert_not_awaited()


async def test_session_cursors_pipeline_new_threads_and_keep_the_existing_position(runtime, monkeypatch):
    from uuid import uuid4

    hub = stream.SessionHub(runtime)
    ids = [str(uuid4()) for _ in range(3)]
    first, second, existing = map(stream.stream_key, ids)
    newest = await runtime.redis.xadd(first, {"run_id": "run"})
    hub.cursors[existing] = "123-4"
    original = runtime.redis.pipeline
    commands = []

    def pipeline(*, transaction):
        assert not transaction
        pipe = original(transaction=transaction)
        execute = pipe.execute

        async def record():
            commands.append([args[:2] for args, _ in pipe.command_stack])
            return await execute()

        pipe.execute = record
        return pipe

    monkeypatch.setattr(runtime.redis, "pipeline", pipeline)
    assert await hub._cursors(ids) == dict(zip(ids, [newest, "0-0", "123-4"], strict=True))
    assert commands == [[("XREVRANGE", first), ("XREVRANGE", second)]]
