"""The session stream: every thread of a session, with its current state and the live output of its active runs.

Workers append each attempt's output deltas to the thread's Redis stream, `a13n:thread:{thread}`, and a boundary
marker after each checkpoint commit, and trim what a boundary's display covers (`ThreadStream`). Nothing there is
durable or authoritative: display objects hold the committed view, and PostgreSQL decides who may read and which
run and attempt are current.

Each Control process has one `SessionHub`. For the sessions that have readers it shares one blocking XREAD over
their threads and, every `control.stream_refresh_seconds` or sooner when a reader meets a run it does not follow,
reads their state and each reader's authority once. Sessions with Schedule targets or occurrence history also send compact
`schedule` / `occurrence` state. Every Thread uses the same output frames:

- `thread`: a thread's current state, whenever it changes;
- `items`: a run's committed items from an ordinal on, whenever the connection follows the run from a fresh base:
  on connect, for a new run or attempt, once a checkpoint covers lost output, and at seal;
- `delta`: one live event of a followed run;
- `app_ready`: committed App references that can now be opened;
- `gap`: output of a followed run was lost; its deltas are held until a checkpoint covers the loss.

A client never sends a position: every connection starts from a fresh snapshot.
"""

import asyncio
import json
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Literal
from weakref import WeakValueDictionary

from a13n_logging import exception_details, get_logger
from a13n_stream_protocol.display import FRAGMENTS, MAX_FIELD_CHARS, Item, ItemPatch
from a13n_stream_protocol.interactions import McpElicitation, PendingInteractions
from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode, models_json_schema
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.redis import StreamEntry, append, last_id, read, read_range, trim
from a13n_service.infra.telemetry import meter
from a13n_service.runs import checkpoints
from a13n_service.runs.checkpoints import PageRef, Pointer, TailPointer
from a13n_service.runs.contents import ContentObject, decode
from a13n_service.runs.display import Observed, Page, Tail
from a13n_service.runs.mcp_apps.schemas import AppReference
from a13n_service.runs.runs import NEWEST_ITEMS, newest
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schedules import observation
from a13n_service.runs.session_state import Progress, Scope, ThreadState, Watch, may_read, repeatable
from a13n_service.runs.session_state import states as thread_states
from a13n_service.runs.session_state import versions as thread_versions
from a13n_service.runs.sessions import find_session
from a13n_service.runs.tables import AttemptRow, RunItemPageRow, RunRow
from a13n_service.runs.tool_executions import mcp as mcp_inputs
from a13n_service.settings import Settings
from a13n_service.tenancy.access import Authenticated, workspace_scope

logger = get_logger(__name__)
DROPPED = meter.create_counter(
    "a13n.stream.dropped", unit="{frame}", description="Live output frames dropped before durable checkpoint recovery"
)
GAPS = meter.create_counter(
    "a13n.stream.gaps",
    unit="{gap}",
    description="Gap notifications per reader; one missing frame may affect many readers",
)
SLOW_READERS = meter.create_counter(
    "a13n.stream.slow_readers", unit="{connection}", description="Connections closed for bounded reader buffer overflow"
)

# Deltas a worker buffers while Redis is slow; beyond it output is dropped and readers see a gap.
WRITE_BUFFER = 1024
# An oversized delta is dropped the same way: readers see a gap and read the committed items.
MAX_DELTA_BYTES = 262144
# What one connection may queue before the Service closes it as too far behind; its reconnect starts afresh.
READ_BUFFER = 1024
READ_BYTES = 4 * 1024 * 1024
READ_BATCH = 256
BLOCK_MS = 1000
# A short pause after a read that returned entries, so one XREAD collects the entries of many threads.
READ_PAUSE = 0.05
KEEPALIVE_SECONDS = 15
# Bases one process builds at once: a reconnecting crowd waits here instead of exhausting the database pool.
BUILDS = 4
# Display objects kept for the followers of the same runs; a key never names other bytes.
CACHED_OBJECTS = 64

STREAM_PREFIX = "a13n:thread:"


def stream_key(thread_id: str) -> str:
    return STREAM_PREFIX + thread_id


class RunSnapshot(BaseModel):
    """A run's committed items from ordinal `first` on. The receiver deletes the items it holds from `first` on and
    inserts these; earlier items are final. `complete` marks the run's final display."""

    thread_id: str
    run_id: str
    first: int
    items: list[Item]
    complete: bool


class Delta(BaseModel):
    """One sequenced AG-UI event and its ordered display changes."""

    thread_id: str
    run_id: str
    attempt: int
    sequence: int
    event: dict[str, Any]
    item: ItemPatch | None


class Gap(BaseModel):
    """Output of a followed run was lost: its deltas are held until an `items` frame repairs it."""

    thread_id: str
    run_id: str


class AppReady(BaseModel):
    """App originals and references are committed; opening still checks access and fetches current HTML."""

    thread_id: str
    run_id: str
    apps: list[AppReference]


type FrameName = Literal["thread", "items", "delta", "app_ready", "gap", "schedule", "occurrence", "interactions"]
# The SSE `event` name of each frame and the model of its `data`.
FRAMES: dict[FrameName, type[BaseModel]] = {
    "thread": ThreadState,
    "items": RunSnapshot,
    "delta": Delta,
    "app_ready": AppReady,
    "gap": Gap,
    "schedule": observation.ScheduleEvent,
    "occurrence": observation.OccurrenceEvent,
    "interactions": PendingInteractions,
}


def frames_schema() -> dict[str, Any]:
    """The exported wire contract: each frame's `data` JSON schema by its SSE `event` name."""
    mode: JsonSchemaMode = "serialization"
    references, definitions = models_json_schema(
        [(model, mode) for model in FRAMES.values()], ref_template="#/$defs/{model}"
    )
    return {
        "title": "Session stream frames",
        "frames": {name: references[(model, mode)] for name, model in FRAMES.items()},
        **definitions,
    }


# Writing


@dataclass(frozen=True)
class WrittenPosition:
    """The last delta this attempt confirmed in Redis, replaced as one event-loop-local value."""

    attempt: int
    sequence: int
    redis_id: str


class ThreadStream:
    """One attempt's buffered appends, confirmed position, and boundary-driven trims."""

    def __init__(self, redis: Redis, settings: Settings, *, thread_id: str, run_id: str, attempt: int):
        self.redis, self.settings = redis, settings
        self.key, self.run_id, self.attempt = stream_key(thread_id), run_id, attempt
        self.buffer: asyncio.Queue[dict[str, str]] = asyncio.Queue(WRITE_BUFFER)
        self.writer: asyncio.Task[None] | None = None
        self.last_written: WrittenPosition | None = None

    async def __aenter__(self) -> "ThreadStream":
        self.writer = asyncio.create_task(self._write(), name=f"stream-{self.run_id}")
        return self

    async def __aexit__(self, *_: object) -> None:
        assert self.writer is not None
        try:
            async with asyncio.timeout(self.settings.redis.timeout):
                await self.buffer.join()
        except TimeoutError:
            pass
        finally:
            self.writer.cancel()

    def delta(self, observed: Observed) -> None:
        event = json.dumps(observed.event, separators=(",", ":"))
        patch = observed.item.model_dump_json() if observed.item is not None else "null"
        patch_bytes = len(patch.encode())
        if len(event) + patch_bytes > MAX_DELTA_BYTES and observed.item is not None:
            event_type = observed.event.get("type")
            # The patch owns display content. Keep raw event identity when its value would be sent twice.
            if event_type == "TOOL_CALL_RESULT":
                event = json.dumps(
                    {**observed.event, "content": "Result content omitted from the observation; see the display item."},
                    separators=(",", ":"),
                )
            elif event_type in FRAGMENTS:
                event = json.dumps({**observed.event, "delta": ""}, separators=(",", ":"))
        if len(event) + patch_bytes > MAX_DELTA_BYTES:
            DROPPED.add(1, {"reason": "oversized"})
            return
        self._put(
            {
                "sequence": str(observed.sequence),
                "event": event,
                "item": patch,
            }
        )

    def boundary(self, sequence: int, *, resume_after: str | None = None) -> None:
        # Commit may finish after newer deltas were appended. Only the frozen
        # checkpoint's confirmed lower bound is safe for checkpoint-driven trim.
        fields = {"sequence": str(sequence), "boundary": "1"}
        if resume_after is not None:
            fields["resume_after"] = resume_after
        self._put(fields)

    def _put(self, fields: dict[str, str]) -> None:
        try:
            self.buffer.put_nowait({"run_id": self.run_id, "attempt": str(self.attempt), **fields})
        except asyncio.QueueFull:
            DROPPED.add(1, {"reason": "write_buffer_full"})
            # Readers detect the missing sequence and wait for a checkpoint that covers it.

    async def _write(self) -> None:
        worker, timeout = self.settings.worker, self.settings.redis.timeout
        while True:
            entries = [await self.buffer.get()]
            while not self.buffer.empty() and len(entries) < READ_BATCH:
                entries.append(self.buffer.get_nowait())
            ids = await append(
                self.redis,
                self.key,
                entries,
                max_length=worker.stream_length,
                ttl=worker.stream_ttl,
                timeout=timeout,
            )
            if not ids:
                DROPPED.add(len(entries), {"reason": "redis_append_failed"})
            for entry_id, fields in zip(ids, entries, strict=bool(ids)):
                if "boundary" not in fields:
                    self.last_written = WrittenPosition(self.attempt, int(fields["sequence"]), entry_id)
            # A late marker's physical ID can follow uncovered deltas. Never
            # trim from it, even when appending the marker succeeded.
            anchors = [
                fields["resume_after"]
                for _, fields in zip(ids, entries, strict=bool(ids))
                if "boundary" in fields and "resume_after" in fields
            ]
            if anchors:
                retained = _retained_from(anchors[-1], worker.stream_trim_seconds)
                await trim(self.redis, self.key, min_id=retained, timeout=timeout)
            for _ in entries:
                self.buffer.task_done()


def _retained_from(boundary: str, window: float) -> str:
    """The oldest entry a boundary keeps: itself, or the first one appended `window` seconds before it.

    Redis assigns entry IDs from its own clock, so the boundary's ID dates the window without comparing clocks.
    """
    if window == 0:
        return boundary
    milliseconds, _, _ = boundary.partition("-")
    return f"{int(milliseconds) - round(window * 1000)}-0"


# Reading


@dataclass(frozen=True, slots=True)
class Update:
    """What one refresh found for one thread: its state frame when the state changed, its current run's progress,
    and for a thread new to the hub the Redis position after which its live entries arrive."""

    thread_id: str
    frame: str | None
    progress: Progress | None
    cursor: str | None


@dataclass(frozen=True, slots=True)
class StateFrame:
    frame: str
    human_only: bool = False


class Close:
    """The connection ends: its reader lost access or fell too far behind."""


type Signal = StreamEntry | Update | StateFrame | Close


@dataclass(eq=False)
class Reader:
    credential: Authenticated
    workspace_id: str
    session_id: str
    signals: asyncio.Queue[Signal] = field(default_factory=asyncio.Queue)
    size: int = 0
    closed: bool = False
    revoked: bool = False

    @property
    def scope(self) -> Scope:
        return Scope(self.workspace_id, self.session_id)

    def send(self, signal: Signal) -> None:
        if self.closed:
            return
        size = _size(signal)
        if isinstance(signal, Close) or self.signals.qsize() >= READ_BUFFER or self.size + size > READ_BYTES:
            if not isinstance(signal, Close):
                SLOW_READERS.add(1)
            self.closed = True
            self.signals.put_nowait(Close())
            return
        self.size += size
        self.signals.put_nowait(signal)

    def revoke(self) -> None:
        # Wake an idle reader; unlike overflow, revocation prohibits draining the queued frames.
        self.revoked = True
        self.send(Close())

    async def receive(self) -> Signal:
        signal = await self.signals.get()
        self.size -= _size(signal)
        return signal


def _size(signal: Signal) -> int:
    """Queued bytes a signal holds for this reader alone; state frames are shared by every reader."""
    return sum(len(value) for value in signal.fields.values()) if isinstance(signal, StreamEntry) else 0


@dataclass(eq=False)
class Watched:
    frames: dict[str, str] = field(default_factory=dict)
    interactions: dict[str, str] = field(default_factory=dict)
    readers: set[Reader] = field(default_factory=set)
    threads: dict[str, Watch] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Base:
    """A fresh base for following a run: its committed items from `snapshot.first` on, and where live output
    resumes."""

    snapshot: RunSnapshot
    # The run's latest attempt and the last sequence of it the items cover.
    attempt: int
    sequence: int
    # The tail's first ordinal: every earlier item is final.
    first: int
    resume_after: str | None
    # The first in-progress item shown as a preview of a large field, which live output does not extend.
    preview: int | None
    # Public references whose originals are reachable from this committed base.
    apps: tuple[AppReference, ...] = ()


class SessionHub:
    """The session streams of this process: one shared blocking XREAD and one periodic refresh."""

    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        self.sessions: dict[Scope, Watched] = {}
        # Redis key → the subscription scopes following it; one cursor per shared Thread stream.
        self.owners: dict[str, set[Scope]] = {}
        self.cursors: dict[str, str] = {}
        # Serializes refreshes and session registration, so frames reach each reader in commit order.
        self.lock = asyncio.Lock()
        self.watching: WeakValueDictionary[Scope, asyncio.Lock] = WeakValueDictionary()
        self.joined = asyncio.Event()
        self.nudged = asyncio.Event()
        self.builds = asyncio.Semaphore(BUILDS)
        self.objects: OrderedDict[str, asyncio.Task[bytes]] = OrderedDict()

    async def run(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self._read())
            group.create_task(self._refresh())

    def _subscription(self, watched: Watched, reader: Reader) -> tuple[dict[str, Watch], dict[str, str], list[str]]:
        watched.readers.add(reader)
        return (
            dict(watched.threads),
            {thread_id: self.cursors[stream_key(thread_id)] for thread_id in watched.threads},
            list(watched.frames.values()) + (list(watched.interactions.values()) if _human(reader) else []),
        )

    async def join(self, reader: Reader) -> tuple[dict[str, Watch], dict[str, str], list[str]]:
        """Readers of the same Session share its state and output subscription."""
        async with self.lock:
            watched = self.sessions.get(reader.scope)
            if watched is not None:
                return self._subscription(watched, reader)
        scope_lock = self.watching.get(reader.scope)
        if scope_lock is None:
            scope_lock = self.watching[reader.scope] = asyncio.Lock()
        async with scope_lock:
            async with self.lock:
                watched = self.sessions.get(reader.scope)
                if watched is not None:
                    return self._subscription(watched, reader)
            watched, threads = await self._prepare_watch(reader.scope)
            async with self.lock:
                # Publish the watch and its first reader together, with no cancellable gap.
                self.sessions[reader.scope] = watched
                for thread_id, watch, cursor in threads:
                    watched.threads[thread_id] = watch
                    self._add(thread_id, reader.scope, cursor)
                return self._subscription(watched, reader)

    def leave(self, reader: Reader) -> None:
        watched = self.sessions.get(reader.scope)
        if watched is None:
            return
        watched.readers.discard(reader)
        if not watched.readers:
            del self.sessions[reader.scope]
            for thread_id in watched.threads:
                self._remove(thread_id, reader.scope)

    def _remove(self, thread_id: str, scope: Scope) -> None:
        key = stream_key(thread_id)
        owners = self.owners.get(key)
        if owners is not None:
            owners.discard(scope)
            if not owners:
                del self.owners[key]
                self.cursors.pop(key, None)

    def nudge(self) -> None:
        """Refresh now: a reader met a run or attempt it does not follow yet."""
        self.nudged.set()

    async def _prepare_watch(self, scope: Scope) -> tuple[Watched, list[tuple[str, Watch, str]]]:
        async with short_session(self.runtime.storage) as session:
            await repeatable(session)
            snapshot = (await observation.snapshots(session, [scope])).get(scope)
            versions = await thread_versions(session, [(scope.workspace_id, scope.session_id)])
            states = await thread_states(session, [version.thread_id for version in versions])
            inputs = await mcp_inputs.pending(session, thread_ids=list(states))
        cursors = await asyncio.gather(*(self._cursor(version.thread_id) for version in versions))
        watched = Watched(frames=_metadata(snapshot), interactions=_interactions(inputs))
        threads = [
            (version.thread_id, version.watch(_frame("thread", states[version.thread_id])), cursor)
            for version, cursor in zip(versions, cursors, strict=True)
        ]
        return watched, threads

    async def _cursor(self, thread_id: str) -> str:
        """The thread's newest Redis entry: its live entries start after it."""
        if (cursor := self.cursors.get(stream_key(thread_id))) is not None:
            return cursor
        try:
            return await last_id(self.runtime.redis, stream_key(thread_id))
        except ServiceError:
            # Redis is down: read what it stores from now on. Earlier output reaches readers through their bases.
            return f"{time.time_ns() // 1_000_000}-0"

    def _add(self, thread_id: str, scope: Scope, cursor: str) -> None:
        """Add a thread's Redis stream to the shared read, after `cursor`."""
        key = stream_key(thread_id)
        self.cursors.setdefault(key, cursor)
        self.owners.setdefault(key, set()).add(scope)
        self.joined.set()

    async def _read(self) -> None:
        while True:
            if not self.cursors:
                self.joined.clear()
                await self.joined.wait()
                continue
            try:
                entries = await read(self.runtime.redis, dict(self.cursors), count=READ_BATCH, block_ms=BLOCK_MS)
            except ServiceError:
                # The cursors stay put, so the next read loses nothing.
                await asyncio.sleep(BLOCK_MS / 1000)
                continue
            for entry in entries:
                if entry.key not in self.cursors:
                    continue
                self.cursors[entry.key] = entry.id
                for scope in self.owners[entry.key]:
                    if (watched := self.sessions.get(scope)) is not None:
                        for reader in watched.readers:
                            reader.send(entry)
            if entries:
                await asyncio.sleep(READ_PAUSE)

    async def _refresh(self) -> None:
        while True:
            with suppress(TimeoutError):
                await asyncio.wait_for(self.nudged.wait(), timeout=self.runtime.settings.control.stream_refresh_seconds)
            self.nudged.clear()
            if not self.sessions:
                continue
            try:
                await self._refresh_once()
            except Exception as error:
                logger.warning(
                    "Session stream refresh failed",
                    extra={"error_type": type(error).__name__, "exception_details": exception_details(error)},
                )

    async def _refresh_once(self) -> None:
        """Snapshot Session state and recheck each credential before delivery."""
        async with self.lock:
            sessions = dict(self.sessions)
            readers = [reader for watched in sessions.values() for reader in watched.readers]
            async with short_session(self.runtime.storage) as session:
                await repeatable(session)
                snapshots = await observation.snapshots(session, list(sessions))
                versions = await thread_versions(
                    session, [(scope.workspace_id, scope.session_id) for scope in sessions]
                )
                scoped = {
                    scope: [version for version in versions if version.session_id == scope.session_id]
                    for scope in sessions
                }
                changed = {
                    version.thread_id
                    for scope, values in scoped.items()
                    for version in values
                    if (watch := sessions[scope].threads.get(version.thread_id)) is None or watch.key != version.key
                }
                states = await thread_states(session, list(changed)) if changed else {}
                inputs = _interactions(await mcp_inputs.pending(session, thread_ids=[v.thread_id for v in versions]))
                readable: dict[tuple[str, str], bool] = {}
                for reader in readers:
                    key = (reader.credential.credential_id, reader.workspace_id)
                    if key not in readable:
                        readable[key] = await may_read(
                            session, self.runtime.access, reader.credential, reader.workspace_id
                        )
            for reader in readers:
                if not readable[(reader.credential.credential_id, reader.workspace_id)]:
                    reader.revoke()
            new_ids = {
                version.thread_id
                for scope, values in scoped.items()
                for version in values
                if version.thread_id not in sessions[scope].threads
            }
            new = {thread_id: await self._cursor(thread_id) for thread_id in new_ids}
            # From here no await: updates and finalization reach readers in this snapshot's order.
            for scope, watched in sessions.items():
                if self.sessions.get(scope) is not watched:
                    continue
                updates: list[Update | StateFrame] = []
                metadata = _metadata(snapshots.get(scope))
                updates.extend(StateFrame(frame) for key, frame in metadata.items() if watched.frames.get(key) != frame)
                watched.frames = metadata
                current = {v.thread_id: inputs[v.thread_id] for v in scoped[scope] if v.thread_id in inputs}
                for thread_id in watched.interactions.keys() | current.keys():
                    if watched.interactions.get(thread_id) != current.get(thread_id):
                        frame = current.get(thread_id) or _frame(
                            "interactions", PendingInteractions(thread_id=thread_id, requests=())
                        )
                        updates.append(StateFrame(frame, human_only=True))
                watched.interactions = current
                for version in scoped[scope]:
                    frame = _frame("thread", states[version.thread_id]) if version.thread_id in states else None
                    cursor = new.get(version.thread_id)
                    if frame is not None:
                        watched.threads[version.thread_id] = version.watch(frame)
                    if cursor is not None:
                        self._add(version.thread_id, scope, cursor)
                    if frame is not None or version.progress is not None:
                        updates.append(Update(version.thread_id, frame, version.progress, cursor))
                for reader in watched.readers:
                    for update in updates:
                        reader.send(update)

    async def base(self, run_id: str, first: int | None) -> _Base:
        """The run's committed items from ordinal `first` on, or its newest ones as a default items read returns them
        when None, with in-progress items complete enough for live output to extend. A run sealed or on a later attempt shows unfinished items
        interrupted, as the worker of its next attempt does."""
        async with self.builds:
            try:
                return await self._base(run_id, first)
            except ServiceError as error:
                if error.code != "unavailable":
                    raise
                # A checkpoint committed after the pointer was read deletes the tail it replaced; the pointer read
                # again names the tail that replaced it, and pages are never deleted.
                return await self._base(run_id, first)

    async def _base(self, run_id: str, first: int | None) -> _Base:
        async with short_session(self.runtime.storage) as session:
            run = await session.get_one(RunRow, run_id)
            attempt = await session.scalar(select(func.max(AttemptRow.number)).where(AttemptRow.run_id == run.id)) or 0
            pointer = TailPointer.model_validate(run.tail) if run.tail is not None else None
            tail_first = pointer.first if pointer is not None else 1
            start = newest(pointer, NEWEST_ITEMS) if first is None else min(first, tail_first)
            rows = await session.scalars(
                select(RunItemPageRow)
                .where(
                    RunItemPageRow.run_id == run.id,
                    RunItemPageRow.first_ordinal < tail_first,
                    RunItemPageRow.last_ordinal >= start,
                )
                .order_by(RunItemPageRow.first_ordinal)
            )
            pages = [
                PageRef(key=row.key, digest=row.digest, size=row.size, first=row.first_ordinal, last=row.last_ordinal)
                for row in rows
            ]
            thread_id, sealed = run.thread_id, run.sealed_at is not None
        tail, loaded = await asyncio.gather(self._tail(pointer), asyncio.gather(*map(self._page, pages)))
        current = tail.position.attempt == attempt
        items = [
            item.model_copy(update={"state": "interrupted"})
            if item.state == "in_progress" and (sealed or not current)
            else item
            for item in (*(item for page in loaded for item in page.items), *tail.items)
            if item.ordinal >= start
        ]
        snapshot = RunSnapshot(
            thread_id=thread_id,
            run_id=run_id,
            first=start,
            items=items,
            complete=sealed,
        )
        refs = {ref.id: ref for ref in (*tail.refs, *(ref for page in loaded for ref in page.refs))}
        apps = {
            ref.id: ref.app.reference
            for ref in refs.values()
            if ref.purpose == "app" and ref.app is not None and ref.app.run_id == run_id
        }
        return _Base(
            snapshot,
            attempt,
            tail.position.sequence if current else 0,
            tail_first,
            tail.resume_after if current else None,
            min((item.ordinal for item in items if item.state == "in_progress" and item.content_refs), default=None),
            tuple(app for app in apps.values() if not app.unavailable),
        )

    async def _object(self, ref: Pointer | PageRef | ContentObject) -> bytes:
        """The verified bytes an object reference names, read once for every reader that needs them now."""
        task = self.objects.get(ref.key)
        if task is None or (task.done() and task.exception() is not None):
            task = asyncio.ensure_future(checkpoints.load(self.runtime.objects, ref))
            self.objects[ref.key] = task
            while len(self.objects) > CACHED_OBJECTS:
                self.objects.popitem(last=False)
        self.objects.move_to_end(ref.key)
        return await asyncio.shield(task)

    async def _page(self, ref: PageRef) -> Page:
        return Page.model_validate_json(await self._object(ref))

    async def _tail(self, pointer: TailPointer | None) -> Tail:
        """The tail, with each in-progress field within the live field limit in full rather than as a preview, so
        live output extends it. A larger field keeps its preview and reference until the item completes."""
        if pointer is None:
            return Tail()
        tail = Tail.model_validate_json(await self._object(pointer))
        refs = {ref.id: ref for ref in tail.refs}
        for item in tail.items:
            if item.state != "in_progress":
                continue
            for name, public in list(item.content_refs.items()):
                if (saved := refs[public.id]).size_bytes <= MAX_FIELD_CHARS:
                    item.content[name] = decode(await self._object(saved), saved)
                    del item.content_refs[name]
        return tail


async def open_stream(
    runtime: Runtime,
    credential: Authenticated,
    workspace_id: str,
    session_id: str,
) -> Reader:
    """Authorize the Session before HTTP starts."""
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, credential.principal, workspace_id, "read")
        found = await find_session(session, scope.workspace_id, session_id)
    return Reader(credential, scope.workspace_id, found.id)


def _human(reader: Reader) -> bool:
    return reader.credential.platform is None and reader.credential.principal.kind == "user"


def _interactions(inputs: list[McpElicitation]) -> dict[str, str]:
    threads: dict[str, list[McpElicitation]] = {}
    for item in inputs:
        threads.setdefault(item.thread_id, []).append(item)
    return {
        thread_id: _frame("interactions", PendingInteractions(thread_id=thread_id, requests=tuple(items)))
        for thread_id, items in threads.items()
    }


def _metadata(snapshot: observation.Snapshot | None) -> dict[str, str]:
    if snapshot is None:
        return {}
    return {
        **{item.schedule_id: _frame("schedule", item) for item in snapshot.schedules},
        **{item.occurrence.id: _frame("occurrence", item) for item in snapshot.occurrences},
    }


def _frame(event: FrameName, data: BaseModel) -> str:
    return f"event: {event}\ndata: {data.model_dump_json(by_alias=True)}\n\n"


def _items_frames(base: _Base) -> list[str]:
    """Only committed display can announce readiness, including reconnect, repair and final seal."""
    snapshot = base.snapshot
    frames = [_frame("items", snapshot)]
    for app in base.apps:
        frames.append(_frame("app_ready", AppReady(thread_id=snapshot.thread_id, run_id=snapshot.run_id, apps=[app])))
    return frames


def _order(entry_id: str) -> tuple[int, int]:
    milliseconds, _, sequence = entry_id.partition("-")
    return int(milliseconds), int(sequence or 0)


@dataclass
class _Follow:
    """A run this connection streams: its attempt, the last sequence delivered and the first ordinal a new base
    starts at."""

    thread_id: str
    attempt: int
    sequence: int
    first: int
    # The first item the base sent as a preview: it is sent again once final.
    preview: int | None = None
    # While set, the run's deltas are held until a checkpoint covers this sequence.
    held: int | None = None
    # A committed sequence the last refresh found ahead of the output this connection received.
    expected: int | None = None
    # Earliest provisional App supplement not yet confirmed by a committed base.
    app_sequence: int | None = None


class _Connection:
    """One session stream: the Redis position it consumed per thread and the runs it follows."""

    def __init__(self, hub: SessionHub, reader: Reader):
        self.hub, self.reader = hub, reader
        self.positions: dict[str, str] = {}
        self.follows: dict[str, _Follow] = {}
        # Runs whose final display this connection sent, and the run attempts it already asked a refresh for.
        self.ended: set[str] = set()
        self.asked: set[tuple[str, int]] = set()

    async def open(self) -> list[str]:
        threads, self.positions, frames = await self.hub.join(self.reader)
        for thread_id, watch in threads.items():
            if self.reader.revoked:
                return []
            frames.append(watch.frame)
            if watch.current_run_id is not None:
                frames += await self.follow(thread_id, watch.current_run_id, None)
        return frames

    async def handle(self, signal: StreamEntry | Update | StateFrame) -> list[str]:
        if isinstance(signal, StateFrame):
            return [signal.frame] if not signal.human_only or _human(self.reader) else []
        if isinstance(signal, StreamEntry):
            frames = self.entry(signal)
            run_id = signal.fields["run_id"]
            follow = self.follows.get(run_id)
            if (
                "boundary" in signal.fields
                and follow is not None
                and follow.held is None
                and int(signal.fields["attempt"]) == follow.attempt
                and follow.app_sequence is not None
                and int(signal.fields["sequence"]) >= follow.app_sequence
            ):
                frames += await self.follow(follow.thread_id, run_id, follow.first)
            return frames
        return await self.update(signal)

    def entry(self, entry: StreamEntry) -> list[str]:
        self.positions[entry.key.removeprefix(STREAM_PREFIX)] = entry.id
        run_id = entry.fields["run_id"]
        if (follow := self.follows.get(run_id)) is None:
            if run_id not in self.ended:
                self.ask(run_id, int(entry.fields["attempt"]))
            return []
        return self.deliver(run_id, follow, entry)

    def deliver(self, run_id: str, follow: _Follow, entry: StreamEntry) -> list[str]:
        fields = entry.fields
        attempt, sequence = int(fields["attempt"]), int(fields["sequence"])
        if follow.held is not None or attempt < follow.attempt:
            return []
        if attempt > follow.attempt:
            # Following the new attempt replays this entry from Redis.
            self.ask(run_id, attempt)
            return []
        if "boundary" in fields:
            # A boundary past the delivered output covers deltas this connection never received.
            return self.hold(run_id, follow, sequence) if sequence > follow.sequence else []
        if sequence <= follow.sequence:
            return []
        if sequence > follow.sequence + 1:
            return self.hold(run_id, follow, sequence - 1)
        if "event" not in fields:
            # An incompatible retained frame cannot be interpreted as a raw event.
            return self.hold(run_id, follow, sequence)
        follow.sequence = sequence
        delta = Delta(
            thread_id=follow.thread_id,
            run_id=run_id,
            attempt=attempt,
            sequence=sequence,
            event=json.loads(fields["event"]),
            item=json.loads(fields.get("item", "null")),
        )
        if delta.event.get("name") == "a13n.mcp_apps" and follow.app_sequence is None:
            follow.app_sequence = sequence
        return [_frame("delta", delta)]

    def hold(self, run_id: str, follow: _Follow, through: int | None) -> list[str]:
        """Hold the run's deltas until a checkpoint covers `through`, or any later one when the extent is unknown."""
        if follow.held is not None:
            return []
        follow.held = through if through is not None else follow.sequence + 1
        GAPS.add(1)
        return [_frame("gap", Gap(thread_id=follow.thread_id, run_id=run_id))]

    def ask(self, run_id: str, attempt: int) -> None:
        if (run_id, attempt) not in self.asked:
            self.asked.add((run_id, attempt))
            self.hub.nudge()

    async def update(self, update: Update) -> list[str]:
        frames = [update.frame] if update.frame is not None else []
        if update.cursor is not None:
            self.positions[update.thread_id] = update.cursor
        progress = update.progress
        for run_id, follow in list(self.follows.items()):
            if follow.thread_id == update.thread_id and (progress is None or run_id != progress.run_id):
                # Sealed: its final display.
                del self.follows[run_id]
                self.ended.add(run_id)
                if self.reader.revoked:
                    return []
                frames += _items_frames(await self.hub.base(run_id, follow.first))
        if self.reader.revoked:
            return []
        if progress is None or progress.run_id in self.ended:
            return frames
        run_id = progress.run_id
        if (follow := self.follows.get(run_id)) is None:
            return frames + await self.follow(update.thread_id, run_id, None)
        if progress.attempt > follow.attempt:
            return frames + await self.follow(update.thread_id, run_id, follow.first)
        committed = progress.position
        covered = committed.attempt == follow.attempt
        if follow.held is None and covered:
            if follow.app_sequence is not None and committed.sequence >= follow.app_sequence:
                # Covers a lost Redis boundary too; readiness never depends on receiving that marker.
                return frames + await self.follow(update.thread_id, run_id, follow.first)
            if follow.expected is not None and follow.sequence < follow.expected:
                # Output committed a whole refresh interval ago never arrived: it was lost on its way here.
                frames += self.hold(run_id, follow, follow.expected)
            elif committed.sequence > follow.sequence:
                follow.expected = committed.sequence
            elif follow.preview is not None and progress.first > follow.preview:
                # The item sent as a preview is final now.
                return frames + await self.follow(update.thread_id, run_id, follow.first)
            else:
                # Every item before the committed tail was final when this connection had received its output.
                follow.expected, follow.first = None, max(follow.first, progress.first)
        if follow.held is not None and covered and committed.sequence >= follow.held:
            return frames + await self.follow(update.thread_id, run_id, follow.first)
        return frames

    async def follow(self, thread_id: str, run_id: str, first: int | None) -> list[str]:
        """Send a fresh base of the run, then the deltas Redis retains after it up to this connection's position."""
        if self.reader.revoked:
            return []
        base = await self.hub.base(run_id, first)
        if self.reader.revoked:
            return []
        self.asked.difference_update(key for key in self.asked.copy() if key[0] == run_id)
        frames = _items_frames(base)
        if base.snapshot.complete:
            self.follows.pop(run_id, None)
            self.ended.add(run_id)
            return frames
        follow = self.follows[run_id] = _Follow(thread_id, base.attempt, base.sequence, base.first, base.preview)
        after, until = base.resume_after or "0-0", self.positions.get(thread_id, "0-0")
        try:
            while not self.reader.revoked and _order(after) < _order(until):
                batch = await read_range(
                    self.hub.runtime.redis, stream_key(thread_id), after=after, until=until, count=READ_BATCH
                )
                if not batch:
                    break
                for entry in batch:
                    if entry.fields.get("run_id") == run_id:
                        frames += self.deliver(run_id, follow, entry)
                after = batch[-1].id
        except ServiceError:
            frames += self.hold(run_id, follow, None)
        return frames


async def frames(hub: SessionHub, reader: Reader) -> AsyncIterator[str]:
    """SSE for one connection: a snapshot of the session, then live frames until it closes."""
    connection = _Connection(hub, reader)
    try:
        if reader.revoked:
            return
        for frame in await connection.open():
            if reader.revoked:
                return
            yield frame
        while not reader.revoked:
            try:
                signal = await asyncio.wait_for(reader.receive(), timeout=KEEPALIVE_SECONDS)
            except TimeoutError:
                if reader.revoked:
                    return
                yield ": keepalive\n\n"
                continue
            if reader.revoked or isinstance(signal, Close):
                return
            for frame in await connection.handle(signal):
                if reader.revoked:
                    return
                yield frame
    except (ServiceError, OperationalError, InterfaceError, PoolTimeout) as error:
        # The database or object store cannot serve this connection now; the client reconnects with backoff.
        code = error.code if isinstance(error, ServiceError) else "unavailable"
        logger.warning("Session stream closed", extra={"error_code": code, "session_id": reader.session_id})
    finally:
        hub.leave(reader)
