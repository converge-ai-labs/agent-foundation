from __future__ import annotations

import asyncio
import gc
import os
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from a13n_harness import HarnessEvent
from a13n_harness_ui import runtime_diagnostics as diagnostics
from a13n_harness_ui.display_history import DisplayHistoryCollector
from pydantic_ai.messages import PartStartEvent, TextPart

from .test_sharing_webui import create_link, shared_server

_ROUTE = "/api/diagnostics/runtime"
_OWNER = {"Authorization": "Bearer " + "owner-test-key"}


def test_gc_tracker_bounds_history_and_unregisters_even_on_error(monkeypatch):
    original_callbacks = list(gc.callbacks)
    clock = 0
    monkeypatch.setattr(diagnostics, "monotonic_ns", lambda: clock)
    enabled = gc.isenabled()
    gc.disable()  # Drive the callback deterministically without any real collection.
    try:
        with pytest.raises(RuntimeError, match="early exit"), diagnostics.track_gc() as tracker:
            assert gc.callbacks[:-1] == original_callbacks
            callback = gc.callbacks[-1]
            assert callback == tracker.record
            callback("stop", {"generation": 1, "collected": 10, "uncollectable": 5})  # No matching start.
            for generation, duration in [(0, 2), (1, 600), (2, 500)] * 24:
                callback("start", {"generation": generation})
                clock += duration * 1_000_000
                callback("stop", {"generation": generation, "collected": 2, "uncollectable": generation})
            monkeypatch.setattr(gc, "get_count", lambda: (10, 20, 30))
            stats = tracker.snapshot()
            assert stats.counts == (10, 20, 30)
            assert stats.thresholds == gc.get_threshold()
            assert [
                (g.runs, g.total_duration_ms, g.max_duration_ms, g.collected, g.uncollectable)
                for g in stats.generations
            ] == [
                (24, 48, 2, 48, 0),
                (24, 14400, 600, 48, 24),
                (24, 12000, 500, 48, 48),
            ]
            assert len(stats.recent_events) == 64
            assert stats.recent_events[0].offset_ms == 3306
            assert stats.recent_events[-1].model_dump() == {
                "offset_ms": 26448.0,
                "generation": 2,
                "duration_ms": 500.0,
                "collected": 2,
                "uncollectable": 2,
            }
            assert stats.recent_slow_count == 21
            raise RuntimeError("early exit")
        assert gc.callbacks == original_callbacks
    finally:
        if enabled:
            gc.enable()


def test_gc_snapshot_stays_coherent_when_allocations_trigger_collection():
    thresholds, enabled = gc.get_threshold(), gc.isenabled()
    try:
        gc.enable()
        gc.set_threshold(5, 5, 5)
        for _ in range(100):
            with diagnostics.track_gc() as tracker:
                stats = tracker.snapshot()
                assert len(stats.recent_events) == min(64, sum(generation.runs for generation in stats.generations))
    finally:
        gc.set_threshold(*thresholds)
        if not enabled:
            gc.disable()


def test_linux_process_counts_only_owned_descriptors_and_tcp_states(tmp_path, monkeypatch):
    own = tmp_path / "self"
    (own / "net").mkdir(parents=True)
    (own / "fd").mkdir()
    (own / "status").write_bytes(b"Name:\tprivate-marker\nVmRSS:\t12 kB\nVmSize:\t50 kB\nVmSwap:\t3 kB\nThreads:\t7\n")
    (own / "stat").write_bytes(b"123 (command with space and ) parenthesis) S " + b"0 " * 18 + b"1200 0\n")
    (tmp_path / "uptime").write_bytes(b"100.25 842.00\n")
    pretend_links = {
        "0": "/private-marker/input.txt",
        "1": "pipe:[42]",
        "2": "anon_inode:[eventpoll]",
        "3": "socket:[701]",
        "4": "socket:[702]",
        "5": "/dev/null",
        "6": FileNotFoundError(),
    }
    for name in pretend_links:
        (own / "fd" / name).touch()

    def readlink(path):
        reply = pretend_links[path.name]
        if isinstance(reply, OSError):
            raise reply
        return reply

    monkeypatch.setattr(diagnostics, "os", SimpleNamespace(readlink=readlink, listdir=os.listdir, getpid=os.getpid))
    (own / "net" / "tcp").write_bytes(
        b"header\n"
        b"0: 00000000:1234 00000000:4321 08 0:0 0:0 0 1000 0 701 1\n"
        b"1: 00000000:1234 00000000:4321 08 0:0 0:0 0 1000 0 999 1\n"
        b"2: 00000000:1234 00000000:4321 06 0:0 0:0 0 1000 0 0 1\n"
    )
    (own / "net" / "tcp6").write_bytes(b"header\n0: 00000000:1234 00000000:4321 01 0:0 0:0 0 1000 0 702 1\n")
    snapshot = diagnostics._linux_process(tmp_path, page_size=4096, clock_ticks=100)
    assert snapshot.model_dump() == {
        "pid": os.getpid(),
        "uptime_seconds": 88.25,
        "rss_bytes": 12 * 1024,
        "swap_bytes": 3 * 1024,
        "vms_bytes": 50 * 1024,
        "thread_count": 7,
        "fd_count": 6,
        "fd_by_kind": {"file": 2, "pipe": 1, "anon_inode": 1, "socket": 2},
        "socket_states": {"CLOSE_WAIT": 1, "ESTABLISHED": 1},
    }
    pretend_links["5"] = PermissionError()
    incomplete = diagnostics._linux_process(tmp_path, page_size=4096, clock_ticks=100)
    assert incomplete.fd_by_kind == {"file": 1, "pipe": 1, "anon_inode": 1, "socket": 2, "unknown": 1}
    assert incomplete.socket_states is None


def test_tcp_counts_distinguish_an_absent_table_from_an_unreadable_one(tmp_path, monkeypatch):
    (tmp_path / "tcp").write_bytes(b"header\n0: 00000000:1234 00000000:4321 08 0:0 0:0 0 1000 0 701 1\n")
    assert diagnostics._socket_states(tmp_path, {b"701", b"702"}) == {"CLOSE_WAIT": 1}
    original_open = Path.open

    def read_table(path, *args, **kwargs):
        if path == tmp_path / "tcp6":
            raise PermissionError
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", read_table)
    assert diagnostics._socket_states(tmp_path, {b"701", b"702"}) is None
    assert diagnostics._socket_states(tmp_path, {b"701"}) == {"CLOSE_WAIT": 1}


def test_linux_process_falls_back_to_statm_and_tasks_and_keeps_missing_values_null(tmp_path):
    own = tmp_path / "self"
    (own / "task" / "123").mkdir(parents=True)
    (own / "statm").write_bytes(b"19 8 4 0 0 0 0\n")
    snapshot = diagnostics._linux_process(tmp_path, page_size=4096, clock_ticks=100)
    assert snapshot.rss_bytes == 8 * 4096
    assert snapshot.vms_bytes == 19 * 4096
    assert snapshot.thread_count == 1
    assert snapshot.swap_bytes is snapshot.uptime_seconds is snapshot.fd_count is snapshot.fd_by_kind is None
    assert snapshot.socket_states is None
    assert diagnostics._timer_counts(SimpleNamespace()) is None


async def _diagnostic_waiter(release: asyncio.Event) -> None:
    await release.wait()


async def _publish_root(app, thread_id):
    run_id = f"run-{thread_id}"
    collector = DisplayHistoryCollector(())
    collector.observe(
        HarnessEvent(
            thread_id=thread_id,
            run_id=run_id,
            sequence=1,
            occurred_at=datetime.now(UTC),
            event=PartStartEvent(index=0, part=TextPart(content="private-marker")),
        )
    )
    await app._live_hub.publish(
        run_kind="root",
        root_thread_id=thread_id,
        parent_thread_id=None,
        thread_id=thread_id,
        run_id=run_id,
        events=(),
        display=collector.drain(),
    )
    return run_id


def _seed_manager_counts(app, patch):
    # Seed owned slots rather than starting unrelated ACP/Device peers or model Runs.
    patch.setitem(app._root_runs._active_by_thread, "private-marker", "run-private-marker")
    patch.setitem(app._root_runs._terminal_receipts, "finished", None)
    patch.setitem(app._root_runs._latest_terminal, "finished", object())
    patch.setitem(app._root_executor._side_prefixes, "prefix", (object(), 32, 0.0))
    patch.setattr(app._root_executor, "_side_prefix_bytes", 32)
    patch.setitem(app._sides._parents, "side-held", SimpleNamespace(side=object()))
    patch.setitem(app._sides._parents, "side-empty", SimpleNamespace(side=None))
    patch.setitem(
        app._acp_sessions._threads,
        "thread",
        SimpleNamespace(lock=asyncio.Lock(), resident=SimpleNamespace(runtime=SimpleNamespace(connected=False))),
    )
    patch.setitem(app._acp_sessions._threads, "empty", SimpleNamespace(lock=asyncio.Lock(), resident=None))
    patch.setitem(
        app._acp_sessions._previews,
        "preview",
        SimpleNamespace(lock=asyncio.Lock(), resident=SimpleNamespace(runtime=SimpleNamespace(connected=True))),
    )
    patch.setitem(app._devices._browser_carriers, object(), None)
    patch.setitem(app._devices.browsers._owners, "device", SimpleNamespace(last_disconnect=object()))
    patch.setitem(
        app._devices.browsers._carriers,
        "device",
        SimpleNamespace(
            device_id="device",
            scopes={"first": object(), "second": object()},
            live=lambda: True,
            connection=SimpleNamespace(is_closed=False),
        ),
    )
    patch.setitem(
        app._devices.browsers._carriers,
        "stale",
        SimpleNamespace(device_id="stale", scopes={"stale": object()}, live=lambda: False),
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("migrated_databases")
async def test_owner_runtime_diagnostics_reads_active_state_without_heap_walk(tmp_path, monkeypatch):
    original_callbacks = list(gc.callbacks)
    async with shared_server(tmp_path) as (_, app, client):
        assert len(gc.callbacks) == len(original_callbacks) + 1
        await _publish_root(app, "private-marker-active")
        terminal_id = await _publish_root(app, "private-marker-terminal")
        await app._live_hub.finish_root(
            thread_id="private-marker-terminal", run_id=terminal_id, saved_continuation_id=None
        )
        expected_replay_items = len(await app._live_hub.snapshot())
        assert expected_replay_items > 0
        async with app._live_hub.subscribe(root_thread_id="private-marker-active"):
            release = asyncio.Event()
            tasks = [asyncio.create_task(_diagnostic_waiter(release), name="private-marker") for _ in range(2)]
            loop = asyncio.get_running_loop()
            timer = loop.call_later(3600, release.set)
            cancelled_timer = loop.call_later(7200, release.set)
            cancelled_timer.cancel()
            try:
                with monkeypatch.context() as patch:
                    _seed_manager_counts(app, patch)
                    patch.setattr(gc, "get_objects", lambda *args: pytest.fail("unexpected GC heap walk"))
                    patch.setattr(gc, "collect", lambda *args: pytest.fail("unexpected forced GC"))
                    patch.setattr(tracemalloc, "is_tracing", lambda: False)
                    patch.setattr(tracemalloc, "take_snapshot", lambda: pytest.fail("unexpected allocation snapshot"))
                    async with app._acp_sessions._previews["preview"].lock:
                        response = await client.get(_ROUTE, headers=_OWNER)
            finally:
                timer.cancel()
                release.set()
                await asyncio.gather(*tasks)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert "private-marker" not in response.text
        snapshot = diagnostics.RuntimeDiagnostics.model_validate_json(response.content)
        assert snapshot.process.pid == os.getpid()
        assert len(snapshot.gc.counts) == len(snapshot.gc.thresholds) == len(snapshot.gc.generations) == 3
        assert len(snapshot.gc.recent_events) <= 64
        assert snapshot.event_loop.active_tasks >= len(tasks) + 1
        names = {site.name.rpartition(".")[2]: site.count for site in snapshot.event_loop.top_task_names}
        assert names["_diagnostic_waiter"] == 2
        if snapshot.event_loop.scheduled_timers is not None:
            assert snapshot.event_loop.scheduled_timers.total >= 2
            assert snapshot.event_loop.scheduled_timers.cancelled >= 1
        live = snapshot.components.live_hub
        assert (live.active_root_streams, live.subscribers) == (1, 1)
        assert live.global_replay_items == live.root_replay_items == expected_replay_items
        assert live.global_replay_bytes == live.root_replay_bytes > 0
        assert snapshot.components.execution.model_dump() == {
            "active_runs": 1,
            "warm_side_prefixes": 1,
            "warm_side_prefix_estimated_bytes": 32,
            "side_sessions": 1,
            "terminal_receipts": 1,
            "latest_terminal_cache_entries": 1,
        }
        assert snapshot.components.acp.model_dump() == {
            "thread_cache_entries": 2,
            "preview_cache_entries": 1,
            "resident_sessions": 2,
            "busy_resident_sessions": 1,
            "connected_stdio_subprocesses": 1,
        }
        assert snapshot.components.devices.model_dump() == {
            "reverse_carriers": 1,
            "active_browser_scopes": 2,
            "retained_disconnect_diagnostics": 1,
        }
        assert snapshot.tracemalloc.model_dump() == {"enabled": False}
    assert gc.callbacks == original_callbacks


def test_timer_counts_distinguish_cancelled_handles_still_in_queue():
    loop = asyncio.new_event_loop()
    try:
        active = loop.call_later(10, lambda: None)
        cancelled = loop.call_later(20, lambda: None)
        cancelled.cancel()
        assert diagnostics._timer_counts(SimpleNamespace(_scheduled=[active, cancelled])) == diagnostics.TimerCounts(
            total=2, cancelled=1
        )
    finally:
        loop.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("migrated_databases")
async def test_scoped_share_cannot_read_owner_runtime_diagnostics(tmp_path):
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread(title="Diagnostic access test")
        prefix, guest_headers = await create_link(client, "thread", thread.thread_id, permission="prompt")
        assert (await client.get(prefix + "/access", headers=guest_headers)).status_code == 200
        assert (await client.get(_ROUTE, headers=guest_headers)).status_code == 401
        assert (await client.get(_ROUTE)).status_code == 401
        assert (await client.get(prefix + "/diagnostics/runtime", headers=guest_headers)).status_code == 404


@pytest.mark.anyio
@pytest.mark.usefixtures("migrated_databases")
async def test_runtime_diagnostics_follows_explicit_owner_auth_bypass(tmp_path):
    async with shared_server(tmp_path, skip_auth=True) as (_, _, client):
        assert (await client.get(_ROUTE)).status_code == 200
        assert (await client.get(_ROUTE, headers={"Origin": "https://example.invalid"})).status_code == 403


def test_allocation_sites_are_only_captured_when_python_is_already_tracing():
    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        assert diagnostics._allocations().model_dump() == {"enabled": False}
        tracemalloc.start()
    try:
        allocation = bytearray(2 * 1024 * 1024)
        snapshot = diagnostics._allocations()
        assert isinstance(snapshot, diagnostics.TracingEnabled)
        assert 1 <= len(snapshot.top_allocations) <= 20
        assert all("/" not in site.filename and "\\" not in site.filename for site in snapshot.top_allocations)
        assert any(
            site.filename == "test_runtime_diagnostics.py" and site.size_bytes >= len(allocation) and site.line > 0
            for site in snapshot.top_allocations
        )
    finally:
        if not was_tracing:
            tracemalloc.stop()
    assert tracemalloc.is_tracing() == was_tracing
