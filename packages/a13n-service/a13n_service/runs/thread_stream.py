"""The thread stream: provisional live output of one thread's runs, carried by Redis and served as SSE.

Workers append output deltas to the thread's Redis stream, `a13n:thread:{thread}`, and a boundary marker after each
checkpoint, and trim what the boundary's display covers once a short retention window passes: the stream carries the
in-flight tail. Nothing here is durable or authoritative: display objects hold the durable view, and PostgreSQL
decides who may read and which attempt is current. The route turns what the process's `ThreadHub` reads from both
into data frames and three control frames, so a client can always fall back to the durable view:

- `changed {version}`: the thread snapshot is stale; re-read the thread.
- `reset {run_id}`: the run changed attempt; discard its provisional output and re-read its items.
- `gap {run_id, position?}`: output is missing through a known position, or transport continuity is unknown.

This surface stays alongside the session stream (`a13n_service.runs.stream`): it lets a client resume from a Redis
entry ID or a `{attempt}-{sequence}` position, which the session stream trades for one snapshot-based connection per
session that repairs lost output on its own.
"""

import asyncio
import json
from collections import OrderedDict, defaultdict
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any, Literal

from a13n_logging import exception_details, get_logger
from a13n_stream_protocol.display import ItemPatch
from pydantic import BaseModel, Field
from pydantic.json_schema import JsonSchemaMode, models_json_schema
from sqlalchemy import func, select
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError, invalid
from a13n_service.infra.redis import StreamEntry, last_id, read, read_entry, read_range
from a13n_service.runs.display import StreamPosition
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.stream import GAPS, STREAM_PREFIX, remember, stream_key
from a13n_service.runs.tables import AttemptRow, RunRow, ThreadRow
from a13n_service.runs.threads import get_run, get_thread
from a13n_service.tenancy.access import Access, Authenticated, reauthenticate, workspace_scope

logger = get_logger(__name__)

# Entries one connection may fall behind before it skips ahead and reports a gap.
READ_BUFFER = 1024
READ_BATCH = 256
BLOCK_MS = 1000
KEEPALIVE_SECONDS = 15

# A stream entry ID as Redis assigns it: the only cursor `Last-Event-ID` may name.
EVENT_ID = r"^\d{1,20}-\d{1,20}$"
POSITION = r"^(0|[1-9][0-9]{0,19})-(0|[1-9][0-9]{0,19})$"


class Delta(BaseModel):
    """One sequenced AG-UI event and its ordered display changes."""

    run_id: str
    attempt: int
    sequence: int
    event: dict[str, Any]
    item: ItemPatch | None


class Boundary(BaseModel):
    """The run committed a checkpoint whose display covers the attempt up to `sequence`."""

    run_id: str
    attempt: int
    sequence: int


class Changed(BaseModel):
    version: int


class RunSignal(BaseModel):
    """The payload of `reset` and `gap`."""

    run_id: str


class Gap(RunSignal):
    """Missing output through this position, or unknown after transport loss."""

    position: str | None = Field(default=None, pattern=POSITION)


@dataclass(frozen=True)
class Resume:
    run_id: str
    position: StreamPosition


type FrameName = Literal["delta", "boundary", "changed", "reset", "gap"]
# The SSE `event` name of each frame and the model of its `data`.
FRAMES: dict[FrameName, type[BaseModel]] = {
    "delta": Delta,
    "boundary": Boundary,
    "changed": Changed,
    "reset": RunSignal,
    "gap": Gap,
}


def frames_schema() -> dict[str, Any]:
    """The exported wire contract: each frame's `data` JSON schema by its SSE `event` name."""
    mode: JsonSchemaMode = "serialization"
    references, definitions = models_json_schema(
        [(model, mode) for model in dict.fromkeys(FRAMES.values())], ref_template="#/$defs/{model}"
    )
    return {
        "title": "Thread stream frames",
        "frames": {name: references[(model, mode)] for name, model in FRAMES.items()},
        **definitions,
    }


# Reading: the writer, `ThreadStream`, and the Redis key are shared with the session stream.


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What a stream needs from PostgreSQL: the thread version and its active run's latest attempt."""

    version: int
    run_id: str | None
    attempt: int
    last_run_id: str | None


class Revoked(Exception):
    """The reader lost access; its stream ends."""


type Signal = StreamEntry | Snapshot | Revoked | None  # None: Redis failed, deltas may be missing


@dataclass(eq=False)
class Reader:
    credential: Authenticated
    workspace_id: str
    thread_id: str
    signals: asyncio.Queue[Signal] = field(default_factory=lambda: asyncio.Queue(READ_BUFFER))
    overflowed: bool = False
    dropped: Gap | None = None
    revoked: bool = False

    def send(self, signal: Signal) -> None:
        # Revocation is sticky, including when the bounded delivery queue is full.
        if self.revoked:
            return
        if isinstance(signal, Revoked):
            self.revoked = True
        try:
            self.signals.put_nowait(signal)
        except asyncio.QueueFull:
            if isinstance(signal, StreamEntry):
                fields = signal.fields
                target = Gap(run_id=fields["run_id"], position=f"{fields['attempt']}-{fields['sequence']}")
                if not self.overflowed:
                    self.dropped = target
                elif self.dropped is not None:
                    if self.dropped.run_id != target.run_id:
                        self.dropped = None
                    elif _order(target.position or "0-0") > _order(self.dropped.position or "0-0"):
                        self.dropped = target
            else:
                self.dropped = None
            self.overflowed = True


def _latest_attempt(run_id: InstrumentedAttribute[str | None] | InstrumentedAttribute[str]):
    return select(func.coalesce(func.max(AttemptRow.number), 0)).where(AttemptRow.run_id == run_id)


async def _snapshots(session: AsyncSession, thread_ids: list[str]) -> dict[str, Snapshot]:
    latest = _latest_attempt(ThreadRow.current_run_id).correlate(ThreadRow).scalar_subquery()
    rows = await session.execute(
        select(ThreadRow.id, ThreadRow.version, ThreadRow.current_run_id, latest, ThreadRow.last_run_id).where(
            ThreadRow.id.in_(thread_ids)
        )
    )
    return {thread_id: Snapshot(version, current, attempt, last) for thread_id, version, current, attempt, last in rows}


async def _may_read(session: AsyncSession, access: Access, credential: Authenticated, workspace_id: str) -> bool:
    """Whether the credential still reads the workspace; an unavailable database decides nothing."""
    try:
        principal = await reauthenticate(session, access, credential)
        await workspace_scope(session, principal, workspace_id, "read")
    except ServiceError as error:
        if error.code == "unavailable":
            raise
        return False
    return True


class ThreadHub:
    """All thread streams of this process share one blocking XREAD and one periodic authority pass."""

    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        self.readers: dict[str, set[Reader]] = {}
        self.cursors: dict[str, str] = {}
        self.joined = asyncio.Event()

    async def run(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self._read())
            group.create_task(self._refresh())

    async def join(self, reader: Reader) -> str:
        """Register the reader and return the position after which it receives live entries."""
        key = stream_key(reader.thread_id)
        if key not in self.cursors:
            position = await last_id(self.runtime.redis, key)
            self.cursors.setdefault(key, position)
        # No await between reading the cursor and registering: live entries start exactly after it.
        self.readers.setdefault(reader.thread_id, set()).add(reader)
        self.joined.set()
        return self.cursors[key]

    def leave(self, reader: Reader) -> None:
        readers = self.readers.get(reader.thread_id, set())
        readers.discard(reader)
        if not readers:
            self.readers.pop(reader.thread_id, None)
            self.cursors.pop(stream_key(reader.thread_id), None)

    async def snapshot(self, thread_id: str) -> Snapshot | None:
        async with short_session(self.runtime.storage) as session:
            return (await _snapshots(session, [thread_id])).get(thread_id)

    async def resolve(self, thread_id: str, run_id: str) -> tuple[Snapshot, int | None] | None:
        """Read the active attempt and the requested run's final attempt in one database snapshot."""
        active = _latest_attempt(ThreadRow.current_run_id).correlate(ThreadRow).scalar_subquery()
        sealed = (
            select(_latest_attempt(RunRow.id).correlate(RunRow).scalar_subquery())
            .where(RunRow.thread_id == ThreadRow.id, RunRow.id == run_id, RunRow.sealed_at.is_not(None))
            .correlate(ThreadRow)
            .scalar_subquery()
        )
        async with short_session(self.runtime.storage) as session:
            row = (
                await session.execute(
                    select(ThreadRow.version, ThreadRow.current_run_id, active, ThreadRow.last_run_id, sealed).where(
                        ThreadRow.id == thread_id
                    )
                )
            ).one_or_none()
        if row is None:
            return None
        version, current, attempt, last, final = row
        return Snapshot(version, current, attempt, last), final

    async def _read(self) -> None:
        while True:
            if not self.cursors:
                self.joined.clear()
                await self.joined.wait()
                continue
            try:
                entries = await read(self.runtime.redis, dict(self.cursors), count=READ_BATCH, block_ms=BLOCK_MS)
            except ServiceError:
                for readers in self.readers.values():
                    for reader in readers:
                        reader.send(None)
                await asyncio.sleep(BLOCK_MS / 1000)
                continue
            for entry in entries:
                if entry.key not in self.cursors:
                    continue
                self.cursors[entry.key] = entry.id
                for reader in self.readers.get(entry.key.removeprefix(STREAM_PREFIX), ()):
                    reader.send(entry)

    async def _refresh(self) -> None:
        while True:
            await asyncio.sleep(self.runtime.settings.control.stream_refresh_seconds)
            if not self.readers:
                continue
            try:
                await self._refresh_once()
            except Exception as error:
                logger.warning(
                    "Thread stream refresh failed",
                    extra={"error_type": type(error).__name__, "exception_details": exception_details(error)},
                )

    async def _refresh_once(self) -> None:
        """One snapshot query for every watched thread, and one authority check per credential and workspace."""
        groups: dict[tuple[str, str], list[Reader]] = defaultdict(list)
        for readers in self.readers.values():
            for reader in readers:
                if not reader.revoked:
                    groups[reader.credential.credential_id, reader.workspace_id].append(reader)
        async with short_session(self.runtime.storage) as session:
            snapshots = await _snapshots(session, list(self.readers))
            for key, readers in groups.items():
                if not await _may_read(session, self.runtime.access, readers[0].credential, key[1]):
                    # A reader registered during the check is subject to the same refusal.
                    for active in self.readers.values():
                        for reader in active:
                            if (reader.credential.credential_id, reader.workspace_id) == key:
                                reader.send(Revoked())
                    continue
                for reader in readers:
                    snapshot = snapshots.get(reader.thread_id)
                    reader.send(snapshot if snapshot is not None else Revoked())


async def open_stream(
    runtime: Runtime, credential: Authenticated, workspace_id: str, thread_id: str, resume: Resume | None = None
) -> Reader:
    """Authorize before the response starts, so refusals are ordinary HTTP errors."""
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, credential.principal, workspace_id, "read")
        thread = await get_thread(session, scope.workspace_id, thread_id)
        if resume is not None:
            run = await get_run(session, scope.workspace_id, resume.run_id)
            if run.thread_id != thread.id:
                raise invalid("run", "The resume run does not belong to this thread")
            latest = await session.scalar(select(func.max(AttemptRow.number)).where(AttemptRow.run_id == run.id))
            if resume.position.attempt > (latest or 0):
                raise invalid("position", "The resume position names a future attempt")
    return Reader(credential, scope.workspace_id, thread.id)


def _frame(event: FrameName, data: BaseModel, entry_id: str | None = None) -> str:
    if event == "gap":
        GAPS.add(1)
    head = f"id: {entry_id}\n" if entry_id is not None else ""
    return f"{head}event: {event}\ndata: {data.model_dump_json()}\n\n"


def _order(entry_id: str) -> tuple[int, int]:
    milliseconds, _, sequence = entry_id.partition("-")
    return int(milliseconds), int(sequence or 0)


@dataclass
class _View:
    """The thread snapshot and independent delivery positions for current and sealed runs."""

    hub: ThreadHub
    thread_id: str
    snapshot: Snapshot
    sequences: OrderedDict[tuple[str, int], int] = field(default_factory=OrderedDict)
    attempts: OrderedDict[str, int] = field(default_factory=OrderedDict)
    sealed: OrderedDict[str, int] = field(default_factory=OrderedDict)
    last_run_id: str | None = None
    resume_key: tuple[str, int] | None = None

    def sequence(self, run_id: str, attempt: int, sequence: int) -> None:
        keep = () if self.snapshot.run_id is None else ((self.snapshot.run_id, self.snapshot.attempt),)
        if self.resume_key is not None:
            keep += (self.resume_key,)
        remember(self.sequences, (run_id, attempt), sequence, keep=keep)

    def seed(self, entry: StreamEntry) -> None:
        fields = entry.fields
        self.sequence(fields["run_id"], int(fields["attempt"]), int(fields["sequence"]))

    def gap(self) -> list[str]:
        run_id = self.snapshot.run_id or self.last_run_id or self.snapshot.last_run_id
        return [_frame("gap", Gap(run_id=run_id))] if run_id is not None else []

    def observe_attempt(self, run_id: str | None, attempt: int) -> list[str]:
        """Keep attempt history across a change of current Run, and reset when its attempt advances."""
        if run_id is None:
            return []
        previous = self.attempts.get(run_id, 0)
        keep = () if self.snapshot.run_id is None else (self.snapshot.run_id,)
        remember(self.attempts, run_id, max(previous, attempt), keep=keep)
        if attempt <= previous:
            return []
        return [_frame("reset", RunSignal(run_id=run_id))] if previous else []

    def update(self, snapshot: Snapshot) -> list[str]:
        if snapshot.version < self.snapshot.version or (
            snapshot.run_id == self.snapshot.run_id and snapshot.attempt < self.snapshot.attempt
        ):
            return []
        frames: list[str] = []
        if snapshot.version != self.snapshot.version:
            frames.append(_frame("changed", Changed(version=snapshot.version)))
        self.snapshot = snapshot
        return frames + self.observe_attempt(snapshot.run_id, snapshot.attempt)

    async def _attempt(self, run_id: str, attempt: int, frames: list[str]) -> int | None:
        if run_id in self.sealed:
            self.sealed.move_to_end(run_id)
            return self.sealed[run_id]
        if run_id == self.snapshot.run_id and attempt <= self.snapshot.attempt:
            return self.snapshot.attempt
        # Redis can arrive after seal, or race an older active snapshot. Look up both
        # possibilities together; only a verified final attempt may outlive its snapshot.
        state = await self.hub.resolve(self.thread_id, run_id)
        if state is None:
            return None
        snapshot, sealed = state
        frames.extend(self.update(snapshot))
        if sealed is not None:
            remember(self.sealed, run_id, sealed)
            frames.extend(self.observe_attempt(run_id, sealed))
            return sealed
        return self.snapshot.attempt if run_id == self.snapshot.run_id else None

    async def entry(self, entry: StreamEntry) -> list[str]:
        fields = entry.fields
        run_id, attempt, sequence = fields["run_id"], int(fields["attempt"]), int(fields["sequence"])
        frames: list[str] = []
        if attempt != await self._attempt(run_id, attempt, frames):
            return frames
        self.last_run_id = run_id
        if "boundary" in fields:
            # A boundary past this connection's last sequence of the attempt covers deltas it never received: dropped
            # by the writer or removed before it read them. After the gap's re-read, deltas continue from the boundary.
            if self.sequences.get((run_id, attempt), 0) < sequence:
                frames.append(_frame("gap", Gap(run_id=run_id, position=f"{attempt}-{sequence}")))
            self.sequence(run_id, attempt, max(self.sequences.get((run_id, attempt), 0), sequence))
            return [*frames, _frame("boundary", Boundary(run_id=run_id, attempt=attempt, sequence=sequence), entry.id)]
        expected = self.sequences.get((run_id, attempt), 0) + 1
        if sequence < expected:
            return frames
        if sequence > expected:
            frames.append(_frame("gap", Gap(run_id=run_id, position=f"{attempt}-{sequence - 1}")))
        self.sequence(run_id, attempt, sequence)
        if "event" not in fields:
            # An incompatible retained frame cannot be interpreted as a raw event.
            return [*frames, _frame("gap", Gap(run_id=run_id, position=f"{attempt}-{sequence}"))]
        delta = Delta(
            run_id=run_id,
            attempt=attempt,
            sequence=sequence,
            event=json.loads(fields["event"]),
            item=json.loads(fields.get("item", "null")),
        )
        return [*frames, _frame("delta", delta, entry.id)]


async def frames(
    hub: ThreadHub, reader: Reader, last_event_id: str | None, resume: Resume | None = None
) -> AsyncGenerator[str]:
    """SSE for one connection: retained entries after its cursor, then live entries and control frames."""
    redis, key = hub.runtime.redis, stream_key(reader.thread_id)
    view: _View | None = None
    try:
        try:
            live_after = await hub.join(reader)
        except ServiceError:
            snapshot = await hub.snapshot(reader.thread_id)
            if snapshot is not None:
                run_id = snapshot.run_id or (resume.run_id if resume is not None else snapshot.last_run_id)
                if run_id is not None:
                    yield _frame("gap", Gap(run_id=run_id))
            return
        # Read PostgreSQL after fixing the replay horizon, so the initial attempt
        # cannot predate a replacement already represented in retained entries.
        snapshot = await hub.snapshot(reader.thread_id)
        if snapshot is None or reader.revoked:
            return
        view = _View(hub, reader.thread_id, snapshot)
        if resume is not None:
            view.resume_key = (resume.run_id, resume.position.attempt)
            view.sequence(resume.run_id, resume.position.attempt, resume.position.sequence)
            view.observe_attempt(resume.run_id, resume.position.attempt)
            view.last_run_id = resume.run_id
        initial = view.observe_attempt(snapshot.run_id, snapshot.attempt)
        selected_attempt = None
        if resume is not None:
            selected_attempt = await view._attempt(resume.run_id, resume.position.attempt, initial)
        if reader.revoked:
            return
        for frame in initial:
            if reader.revoked:
                return
            yield frame
        after = "0-0"
        if last_event_id is not None:
            seen = await read_entry(redis, key, last_event_id)
            if reader.revoked:
                return
            if resume is None:
                after = last_event_id
                if seen is not None:
                    view.seed(seen)
                else:
                    for frame in view.gap():
                        yield frame
            elif seen is not None:
                fields = seen.fields
                # A hint cannot skip output beyond the client's coverage or from another attempt/run.
                if (
                    selected_attempt == resume.position.attempt
                    and "boundary" not in fields
                    and fields["run_id"] == resume.run_id
                    and int(fields["attempt"]) == resume.position.attempt
                    and int(fields["sequence"]) <= resume.position.sequence
                ):
                    after = last_event_id
            # An absent or incompatible hint replays retained entries against the business position.
            # Its absence alone says nothing about whether the required suffix is missing.
        while not reader.revoked and _order(after) < _order(live_after):
            batch = await read_range(redis, key, after=after, until=live_after, count=READ_BATCH)
            if not batch:
                break
            for entry in batch:
                if reader.revoked:
                    return
                for frame in await view.entry(entry):
                    if reader.revoked:
                        return
                    yield frame
            after = batch[-1].id
        view.resume_key = None
        while not reader.revoked:
            try:
                signal = await asyncio.wait_for(reader.signals.get(), timeout=KEEPALIVE_SECONDS)
            except TimeoutError:
                if reader.revoked:
                    return
                yield ": keepalive\n\n"
                continue
            if reader.revoked:
                return
            if reader.overflowed:
                dropped = reader.dropped
                reader.overflowed, reader.dropped = False, None
                if dropped is not None:
                    yield _frame("gap", dropped)
                else:
                    # Loss across identities/control signals has no single coverage
                    # target. Discard queued stale evidence and reload the baseline.
                    while not reader.signals.empty():
                        reader.signals.get_nowait()
                    refreshed = await hub.snapshot(reader.thread_id)
                    if reader.revoked or refreshed is None:
                        return
                    for frame in view.update(refreshed):
                        yield frame
                    view.sequences.clear()
                    if view.snapshot.run_id is not None:
                        yield _frame("reset", RunSignal(run_id=view.snapshot.run_id))
                    continue
            match signal:
                case StreamEntry():
                    for frame in await view.entry(signal):
                        if reader.revoked:
                            return
                        yield frame
                case Snapshot():
                    for frame in view.update(signal):
                        yield frame
                case Revoked():
                    return
                case None:
                    for frame in view.gap():
                        yield frame
    except (ServiceError, OperationalError, InterfaceError, PoolTimeout):
        if view is not None and not reader.revoked:
            for frame in view.gap():
                yield frame
    finally:
        hub.leave(reader)
