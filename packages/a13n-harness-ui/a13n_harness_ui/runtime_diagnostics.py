"""On-demand WebUI runtime diagnostics; only the bounded GC hook runs between reads."""

from __future__ import annotations

import asyncio
import gc
import os
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import chain
from ntpath import basename
from pathlib import Path
from threading import RLock
from time import monotonic_ns
from types import CoroutineType
from typing import TYPE_CHECKING, Literal, NamedTuple

from anyio import to_thread

from a13n_harness_ui.surfaces import SurfaceModel

if TYPE_CHECKING:
    from a13n_harness_ui.acp_sessions import AcpSessions
    from a13n_harness_ui.devices import DeviceConnections
    from a13n_harness_ui.live import HarnessUiLiveHub
    from a13n_harness_ui.root_execution import RootRunExecutor
    from a13n_harness_ui.root_run import RootRunCoordinator
    from a13n_harness_ui.side import SideSessionManager

_GC_HISTORY = 64
_FULL_SLICE = slice(None)
_SLOW_GC_NS = 500_000_000
_TOP_LIMIT = 20
_TCP_STATES = {
    b"01": "ESTABLISHED",
    b"02": "SYN_SENT",
    b"03": "SYN_RECV",
    b"04": "FIN_WAIT_1",
    b"05": "FIN_WAIT_2",
    b"06": "TIME_WAIT",
    b"07": "CLOSE",
    b"08": "CLOSE_WAIT",
    b"09": "LAST_ACK",
    b"0A": "LISTEN",
    b"0B": "CLOSING",
    b"0C": "NEW_SYN_RECV",
    b"0D": "BOUND_INACTIVE",
}


class ProcessDiagnostics(SurfaceModel):
    pid: int
    uptime_seconds: float | None = None
    rss_bytes: int | None = None
    swap_bytes: int | None = None
    vms_bytes: int | None = None
    thread_count: int | None = None
    fd_count: int | None = None
    fd_by_kind: dict[str, int] | None = None
    socket_states: dict[str, int] | None = None


class GcEvent(SurfaceModel):
    offset_ms: float
    generation: int
    duration_ms: float
    collected: int
    uncollectable: int


class GcGeneration(SurfaceModel):
    generation: int
    runs: int
    total_duration_ms: float
    max_duration_ms: float
    collected: int
    uncollectable: int


class GcDiagnostics(SurfaceModel):
    counts: tuple[int, int, int]
    thresholds: tuple[int, int, int]
    generations: tuple[GcGeneration, ...]
    recent_events: tuple[GcEvent, ...]
    recent_slow_count: int


class TaskNameCount(SurfaceModel):
    name: str
    count: int


class TimerCounts(SurfaceModel):
    total: int
    cancelled: int


class EventLoopDiagnostics(SurfaceModel):
    active_tasks: int
    top_task_names: tuple[TaskNameCount, ...]
    scheduled_timers: TimerCounts | None


class LiveHubCounts(SurfaceModel):
    active_root_streams: int
    subscribers: int
    global_replay_items: int
    global_replay_bytes: int
    root_replay_items: int
    root_replay_bytes: int


class ExecutionCounts(SurfaceModel):
    active_runs: int
    warm_side_prefixes: int
    warm_side_prefix_estimated_bytes: int
    side_sessions: int
    terminal_receipts: int
    latest_terminal_cache_entries: int


class AcpCounts(SurfaceModel):
    thread_cache_entries: int
    preview_cache_entries: int
    resident_sessions: int
    busy_resident_sessions: int
    connected_stdio_subprocesses: int


class DeviceCounts(SurfaceModel):
    reverse_carriers: int
    active_browser_scopes: int
    retained_disconnect_diagnostics: int


class ComponentCounts(SurfaceModel):
    live_hub: LiveHubCounts
    execution: ExecutionCounts
    acp: AcpCounts
    devices: DeviceCounts


class AllocationSite(SurfaceModel):
    filename: str
    line: int
    size_bytes: int
    count: int


class TracingDisabled(SurfaceModel):
    enabled: Literal[False] = False


class TracingEnabled(SurfaceModel):
    enabled: Literal[True] = True
    top_allocations: tuple[AllocationSite, ...]


class RuntimeDiagnostics(SurfaceModel):
    process: ProcessDiagnostics
    gc: GcDiagnostics
    event_loop: EventLoopDiagnostics
    components: ComponentCounts
    tracemalloc: TracingDisabled | TracingEnabled


class _Pause(NamedTuple):
    offset_ns: int
    generation: int
    duration_ns: int
    collected: int
    uncollectable: int


class _Generation(NamedTuple):
    runs: int = 0
    total_ns: int = 0
    max_ns: int = 0
    collected: int = 0
    uncollectable: int = 0


class GcTracker:
    def __init__(self) -> None:
        self._origin_ns = monotonic_ns()
        self._started_ns: int | None = None
        self._recent: list[_Pause | None] = [None] * _GC_HISTORY
        self._next = 0
        self._totals = [_Generation()] * 3
        # GC can run on a different Python thread or while a snapshot allocates.
        self._lock = RLock()

    def record(self, phase: str, info: dict[str, int]) -> None:
        now = monotonic_ns()
        if phase == "start":
            self._started_ns = now
            return
        if phase != "stop" or self._started_ns is None:
            return
        duration = now - self._started_ns
        self._started_ns = None
        generation = info["generation"]
        collected, uncollectable = info["collected"], info["uncollectable"]
        with self._lock:
            totals = self._totals[generation]
            self._totals[generation] = _Generation(
                totals.runs + 1,
                totals.total_ns + duration,
                max(totals.max_ns, duration),
                totals.collected + collected,
                totals.uncollectable + uncollectable,
            )
            self._recent[self._next] = _Pause(now - self._origin_ns, generation, duration, collected, uncollectable)
            self._next = (self._next + 1) % _GC_HISTORY

    def snapshot(self) -> GcDiagnostics:
        recent: list[_Pause | None] = []
        totals: list[_Generation] = []
        with self._lock:
            # Copy immutable entries into pre-created lists without allocating GC-tracked objects
            # inside the lock: a reentrant collection could otherwise split the two reads.
            recent[_FULL_SLICE] = self._recent
            totals[_FULL_SLICE] = self._totals
            start = self._next
        recent = recent[start:] + recent[:start]
        return GcDiagnostics(
            counts=gc.get_count(),
            thresholds=gc.get_threshold(),
            generations=tuple(
                GcGeneration(
                    generation=generation,
                    runs=runs,
                    total_duration_ms=total_ns / 1_000_000,
                    max_duration_ms=max_ns / 1_000_000,
                    collected=collected,
                    uncollectable=uncollectable,
                )
                for generation, (runs, total_ns, max_ns, collected, uncollectable) in enumerate(totals)
            ),
            recent_events=tuple(
                GcEvent(
                    offset_ms=pause.offset_ns / 1_000_000,
                    generation=pause.generation,
                    duration_ms=pause.duration_ns / 1_000_000,
                    collected=pause.collected,
                    uncollectable=pause.uncollectable,
                )
                for pause in recent
                if pause is not None
            ),
            recent_slow_count=sum(pause is not None and pause.duration_ns > _SLOW_GC_NS for pause in recent),
        )


@contextmanager
def track_gc() -> Iterator[GcTracker]:
    tracker = GcTracker()
    callback = tracker.record
    gc.callbacks.append(callback)
    try:
        yield tracker
    finally:
        gc.callbacks.remove(callback)


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _process_uptime(proc: Path, clock_ticks: int) -> float | None:
    # The comm field is parenthesized and can contain spaces and closing parens.
    fields = _read_bytes(proc / "self" / "stat").rpartition(b")")[2].split()
    try:
        return max(0.0, float(_read_bytes(proc / "uptime").split()[0]) - int(fields[19]) / clock_ticks)
    except (IndexError, ValueError):
        return None


def _file_descriptors(directory: Path) -> tuple[Counter[str] | None, set[bytes]]:
    try:
        descriptors = os.listdir(directory)
    except OSError:
        return None, set()
    kinds: Counter[str] = Counter()
    socket_inodes: set[bytes] = set()
    for descriptor in descriptors:
        try:
            target = os.readlink(directory / descriptor)
        except FileNotFoundError:
            # listdir has already closed its own descriptor; concurrent closes are also normal.
            continue
        except OSError:
            kinds["unknown"] += 1
            continue
        if target.startswith("socket:[") and target.endswith("]"):
            kinds["socket"] += 1
            inode = target[8:-1]
            if inode.isascii() and inode.isdecimal() and inode != "0":
                socket_inodes.add(inode.encode("ascii"))
        elif target.startswith("pipe:["):
            kinds["pipe"] += 1
        elif target.startswith("anon_inode:"):
            kinds["anon_inode"] += 1
        else:
            kinds["file"] += 1
    return kinds, socket_inodes


def _socket_states(net: Path, inodes: set[bytes]) -> dict[str, int] | None:
    if not inodes:
        return {}
    counts: Counter[str] = Counter()
    readable = False
    for name in ("tcp", "tcp6"):
        try:
            with (net / name).open("rb") as table:
                next(table, None)  # Header.
                for line in table:
                    fields = line.split(maxsplit=10)
                    if len(fields) > 9 and fields[9] in inodes:
                        counts[_TCP_STATES.get(fields[3], "UNKNOWN")] += 1
                        inodes.remove(fields[9])
                        if not inodes:
                            return dict(counts)
            readable = True
        except FileNotFoundError:
            # A disabled address family may have no table.
            continue
        except OSError:
            return None  # Unmatched inodes make the result incomplete.
    return dict(counts) if readable else None


def _linux_process(proc: Path, *, page_size: int, clock_ticks: int) -> ProcessDiagnostics:
    own = proc / "self"
    status = {}
    for line in _read_bytes(own / "status").splitlines():
        key, _, value = line.partition(b":")
        if key not in {b"VmRSS", b"VmSwap", b"VmSize", b"Threads"}:
            continue
        fields = value.split()
        if key == b"Threads" and len(fields) == 1 and fields[0].isdigit():
            status[key] = int(fields[0])
        elif key != b"Threads" and len(fields) == 2 and fields[1] == b"kB" and fields[0].isdigit():
            status[key] = int(fields[0]) * 1024
    rss, vms = status.get(b"VmRSS"), status.get(b"VmSize")
    if rss is None or vms is None:
        pages = _read_bytes(own / "statm").split()
        if len(pages) >= 2 and pages[0].isdigit() and pages[1].isdigit():
            rss = int(pages[1]) * page_size if rss is None else rss
            vms = int(pages[0]) * page_size if vms is None else vms
    threads = status.get(b"Threads")
    if threads is None:
        try:
            threads = len(os.listdir(own / "task"))
        except OSError:
            pass
    fd_kinds, socket_inodes = _file_descriptors(own / "fd")
    return ProcessDiagnostics(
        pid=os.getpid(),
        uptime_seconds=_process_uptime(proc, clock_ticks),
        rss_bytes=rss,
        swap_bytes=status.get(b"VmSwap"),
        vms_bytes=vms,
        thread_count=threads,
        fd_count=fd_kinds.total() if fd_kinds is not None else None,
        fd_by_kind=dict(fd_kinds) if fd_kinds is not None else None,
        socket_states=_socket_states(own / "net", socket_inodes)
        if fd_kinds is not None and not fd_kinds["unknown"]
        else None,
    )


def _process() -> ProcessDiagnostics:
    if sys.platform == "linux":
        return _linux_process(Path("/proc"), page_size=os.sysconf("SC_PAGE_SIZE"), clock_ticks=os.sysconf("SC_CLK_TCK"))
    return ProcessDiagnostics(pid=os.getpid())


def _timer_counts(loop: asyncio.AbstractEventLoop) -> TimerCounts | None:
    scheduled = getattr(loop, "_scheduled", None)
    if not isinstance(scheduled, list):
        return None
    cancelled = 0
    for handle in scheduled:
        if not isinstance(handle, asyncio.TimerHandle):
            return None
        cancelled += handle.cancelled()
    return TimerCounts(total=len(scheduled), cancelled=cancelled)


def _event_loop() -> EventLoopDiagnostics:
    loop = asyncio.get_running_loop()
    tasks = asyncio.all_tasks(loop)
    names: Counter[str] = Counter()
    for task in tasks:
        coro = task.get_coro()
        # Explicit task names can include Thread IDs or arbitrary caller strings.
        names[coro.cr_code.co_qualname if isinstance(coro, CoroutineType) else "other"] += 1
    return EventLoopDiagnostics(
        active_tasks=len(tasks),
        top_task_names=tuple(TaskNameCount(name=name, count=count) for name, count in names.most_common(_TOP_LIMIT)),
        scheduled_timers=_timer_counts(loop),
    )


def component_counts(
    live: HarnessUiLiveHub,
    runs: RootRunCoordinator,
    executor: RootRunExecutor,
    sides: SideSessionManager,
    acp: AcpSessions,
    devices: DeviceConnections,
) -> ComponentCounts:
    """Project counts on the owner loop in a single turn, without taking ownership of any resource."""
    residents = busy = connected = 0
    for entry in chain(acp._threads.values(), acp._previews.values()):
        if (resident := entry.resident) is not None:
            residents += 1
            busy += entry.lock.locked()
            connected += resident.runtime.connected
    browsers = devices.browsers
    return ComponentCounts(
        live_hub=LiveHubCounts(
            active_root_streams=len(live._root_streams) - len(live._terminal_streams),
            subscribers=sum(map(len, live._subscribers.values())),
            global_replay_items=len(live._ring),
            global_replay_bytes=live._ring_bytes,
            root_replay_items=sum(map(len, live._root_rings.values())),
            root_replay_bytes=sum(live._root_ring_bytes.values()),
        ),
        execution=ExecutionCounts(
            active_runs=len(runs._active_by_thread),
            warm_side_prefixes=len(executor._side_prefixes),
            warm_side_prefix_estimated_bytes=executor._side_prefix_bytes,
            side_sessions=sum(parent.side is not None for parent in sides._parents.values()),
            terminal_receipts=len(runs._terminal_receipts),
            latest_terminal_cache_entries=len(runs._latest_terminal),
        ),
        acp=AcpCounts(
            thread_cache_entries=len(acp._threads),
            preview_cache_entries=len(acp._previews),
            resident_sessions=residents,
            busy_resident_sessions=busy,
            # Each connected resident owns one local stdio peer. Disconnected residents may remain cached.
            connected_stdio_subprocesses=connected,
        ),
        devices=DeviceCounts(
            reverse_carriers=len(devices._browser_carriers),
            active_browser_scopes=sum(
                len(carrier.scopes) for carrier in browsers._carriers.values() if browsers.connected(carrier)
            ),
            retained_disconnect_diagnostics=sum(
                owner.last_disconnect is not None for owner in browsers._owners.values()
            ),
        ),
    )


def _allocations() -> TracingDisabled | TracingEnabled:
    import tracemalloc

    if not tracemalloc.is_tracing():
        return TracingDisabled()
    try:
        snapshot = tracemalloc.take_snapshot()
    except RuntimeError:
        # External tracing can stop between is_tracing() and take_snapshot().
        return TracingDisabled()
    return TracingEnabled(
        top_allocations=tuple(
            AllocationSite(
                filename=basename(stat.traceback[0].filename),
                line=stat.traceback[0].lineno,
                size_bytes=stat.size,
                count=stat.count,
            )
            for stat in snapshot.statistics("lineno")[:_TOP_LIMIT]
        )
    )


def _host_diagnostics() -> tuple[ProcessDiagnostics, TracingDisabled | TracingEnabled]:
    return _process(), _allocations()


async def runtime_snapshot(tracker: GcTracker, components: ComponentCounts) -> RuntimeDiagnostics:
    loop = _event_loop()
    gc_stats = tracker.snapshot()
    process, tracing = await to_thread.run_sync(_host_diagnostics)
    return RuntimeDiagnostics(process=process, gc=gc_stats, event_loop=loop, components=components, tracemalloc=tracing)
