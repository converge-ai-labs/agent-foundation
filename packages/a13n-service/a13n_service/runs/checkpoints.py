"""Run objects, the fenced checkpoint commit and run-prefix cleanup.

A run writes its objects under `orgs/{org}/runs/{run}/{kind}/{attempt}/`, each to a new key and compressed with
zstd, so a key never recurs:

- `state`: a new execution state for each checkpoint;
- `tail`: the display items not yet in a page, reusing the last committed object when its bytes are unchanged;
- `pages`: display history pages, kept with the run once its page catalog records them;
- `contents` and `subagents`: large binary content and ended inline subagent states the Harness saves through
  the run's state store, kept while the run's checkpoint references them.
- `display-contents`: complete display fields and private parser state, kept by tail and page dependencies.

Only the typed pointers on the run row, its page catalog and their recorded dependencies make objects reachable,
and only a transaction proving the worker lease moves them, so a stale attempt's late bytes are garbage, never state.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Sequence
from datetime import datetime
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal

import anyio
import zstandard
from a13n_harness import HarnessState, StateStore, StoredRef
from a13n_harness.state import StoredKind
from a13n_logging import get_logger
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy import ColumnElement, and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, defer

from a13n_service.infra.db import transaction
from a13n_service.infra.errors import conflict
from a13n_service.infra.objects.interface import ObjectRef, ObjectStore, new_key, read
from a13n_service.infra.outbox import Claim, OutboxKind, OutboxRow, enqueue, prepare, settle
from a13n_service.infra.telemetry import meter
from a13n_service.runs import deferred, inbox
from a13n_service.runs.attempts import AttemptControl, Lease, LeaseLost, lock_thread_lease
from a13n_service.runs.contents import ContentObject, Contents, decode, live_continuation
from a13n_service.runs.display import Page, Snapshot, StreamPosition, Tail
from a13n_service.runs.search import vector
from a13n_service.runs.tables import AttemptRow, RunItemPageRow, RunRow, ThreadRow
from a13n_service.runs.usage import UsageReport, ingest

if TYPE_CHECKING:
    from a13n_service.runs.runtime import Runtime

# Format 2 adds the private search retention ledger; 3 adds Session hints;
# 4 adds private App originals with separate authorization bindings.
# 5 records deferred calls with alias-based Environment selection.
# New workers read older formats; old workers skip newer checkpoints. Upgrade readers first.
FORMAT = 5
READABLE_FORMATS = (1, 2, 3, 4, 5)

type ObjectKind = Literal["state", "tail", "pages", "contents", "subagents", "display-contents"]

_STORED_KINDS: dict[StoredKind, ObjectKind] = {"content": "contents", "subagent_state": "subagents"}

OBJECT_BYTES = meter.create_histogram(
    "a13n.run_object.bytes",
    unit="By",
    description="Compressed size of each run object a worker writes, by kind",
    explicit_bucket_boundaries_advisory=(1024, 4096, 16384, 65536, 262144, 1048576, 4194304, 16777216),
)
CHECKPOINT_DURATION = meter.create_histogram(
    "a13n.checkpoint.duration",
    unit="s",
    description="Time from a checkpoint's first object write to its commit",
    explicit_bucket_boundaries_advisory=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Pointer(_Frozen):
    """What the run row holds for one object: its key, digest and size, and the format that wrote it."""

    key: str
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    size: int = Field(ge=0)
    format: int


class StatePointer(Pointer):
    """`runs.checkpoint`: also the checkpoint's sequence, the attempt that committed it, and every saved value the
    state needs at any depth, which cleanup keeps."""

    seq: int = Field(ge=1)
    attempt: int = Field(ge=1)
    refs: tuple[StoredRef, ...] = ()


class TailPointer(Pointer):
    """`runs.tail`: also the stream position the display covers and the ordinals the tail holds, `first` through
    `count`; every earlier item is in a page."""

    position: StreamPosition
    first: int = Field(ge=1)
    count: int = Field(ge=0)
    refs: tuple[ContentObject, ...] = ()


class PageRef(_Frozen):
    """A written page and the ordinals of its first and last items."""

    key: str
    digest: str
    size: int
    first: int
    last: int
    refs: tuple[ContentObject, ...] = ()


class RunState(_Frozen):
    model_config = ConfigDict(extra="allow", frozen=True)

    format: Literal[1, 2, 3, 4, 5] = FORMAT
    harness: HarnessState
    seq: int = Field(ge=1)
    attempt: int = Field(ge=1)
    # The Harness deferred requests of a waiting outcome, which the successor's resume answers.
    deferred: JsonValue = None
    # A model request in this checkpoint carried the run's initial input: a resume's optional ordinary input and any
    # turn reminder. Every other run's input reaches its first request before its first checkpoint.
    resume_input_consumed: bool = False

    def to_json_bytes(self) -> bytes:
        """Serialize the complete checkpoint, reusing the Harness's encoded history."""
        if type(self) is not RunState or type(self.harness) is not HarnessState:
            return self.model_dump_json().encode()
        harness = self.harness.to_json_bytes()
        envelope = self.model_dump_json(exclude={"harness"}).encode()
        return b"".join((envelope[:-1], b',"harness":', harness, b"}"))


def run_prefix(organization_id: str, run_id: str) -> str:
    return f"orgs/{organization_id}/runs/{run_id}"


def prefix(organization_id: str, run_id: str, kind: ObjectKind) -> str:
    return f"{run_prefix(organization_id, run_id)}/{kind}"


def _attempt(key: str) -> int:
    """The attempt that wrote a run object, named by the segment before the key's final one."""
    return int(key.rsplit("/", 2)[1])


_ASYNC_ZSTD_BYTES = 8192
_ASYNC_DECOMPRESS_BYTES = 2048


def _compress_sync(data: bytes, level: int) -> bytes:
    return zstandard.ZstdCompressor(level=level).compress(data)


def _decompress_sync(data: bytes) -> bytes:
    return zstandard.ZstdDecompressor().decompress(data)


async def publish(objects: ObjectStore, lease: Lease, kind: ObjectKind, data: bytes, *, level: int) -> ObjectRef:
    """Compress and write outside any session to a new key of the lease's attempt; the caller commits the reference
    only after the store acknowledged it."""
    key = new_key(f"{prefix(lease.organization_id, lease.run_id, kind)}/{lease.number}")
    compressed = (
        await asyncio.to_thread(_compress_sync, data, level)
        if len(data) >= _ASYNC_ZSTD_BYTES
        else _compress_sync(data, level)
    )
    ref = await objects.put(key, compressed, content_type="application/zstd")
    OBJECT_BYTES.record(ref.size, {"kind": kind})
    return ref


def _publish(runtime: Runtime, lease: Lease, kind: ObjectKind, data: bytes) -> Awaitable[ObjectRef]:
    return publish(runtime.objects, lease, kind, data, level=runtime.settings.worker.compression_level)


async def load(objects: ObjectStore, pointer: Pointer | PageRef | StoredRef) -> bytes:
    """The bytes a committed reference names, verified and decompressed."""
    ref = ObjectRef(key=pointer.key, digest=pointer.digest, size=pointer.size, content_type="application/zstd")
    compressed = await read(objects, ref)
    if len(compressed) >= _ASYNC_DECOMPRESS_BYTES:
        return await asyncio.to_thread(_decompress_sync, compressed)
    return _decompress_sync(compressed)


def claimable() -> ColumnElement[bool]:
    """Runs this build claims: those whose checkpoint has a format no newer than its own. A run without one yet
    starts from its parent's, so that one decides, and a run without either always qualifies.

    A newer format waits for a newer worker during a rolling deploy. Supported older formats remain readable;
    an unsupported older format is claimed so `require_compatible` can fail it explicitly.
    """
    parent = aliased(RunRow)
    newer_parent = exists().where(parent.id == RunRow.parent_run_id, parent.checkpoint["format"].as_integer() > FORMAT)
    return or_(and_(RunRow.checkpoint.is_(None), ~newer_parent), RunRow.checkpoint["format"].as_integer() <= FORMAT)


def require_compatible(run: RunRow) -> StatePointer | None:
    """The run's checkpoint pointer, if it has one, in a format this build reads."""
    if run.checkpoint is None:
        return None
    if (pointer := StatePointer.model_validate(run.checkpoint)).format not in READABLE_FORMATS:
        raise conflict("run", run.id, "checkpoint_incompatible")
    if pointer.format < deferred.ALIAS_PATH_FORMAT and run.status in {"accepted", "running", "waiting"}:
        raise conflict("run", run.id, "environment_path_format_changed")
    return pointer


async def load_state(objects: ObjectStore, pointer: StatePointer | None) -> RunState | None:
    if pointer is None:
        return None
    return RunState.model_validate_json(await load(objects, pointer))


async def load_tail(objects: ObjectStore, pointer: TailPointer | None, *, hydrate: bool = False) -> Tail:
    if pointer is None:
        return Tail()
    tail = Tail.model_validate_json(await load(objects, pointer))
    if hydrate:
        needed = {ref.id for item in tail.items for ref in item.content_refs.values()}
        if tail.continuation_ref is not None:
            needed.add(tail.continuation_ref.id)
        refs = {ref.id: ref for ref in tail.refs if ref.id in needed}
        values = {identifier: decode(await load(objects, ref), ref) for identifier, ref in refs.items()}
        for item in tail.items:
            for field, ref in item.content_refs.items():
                item.content[field] = values[ref.id]
        if tail.continuation_ref is not None:
            from a13n_stream_protocol.display import DisplayContinuation

            tail.continuation = DisplayContinuation.model_validate(values[tail.continuation_ref.id])
    return tail


async def load_page(objects: ObjectStore, page: PageRef) -> Page:
    return Page.model_validate_json(await load(objects, page))


def near_deadline(runtime: Runtime, control: AttemptControl) -> bool:
    """An object write must land before a takeover could clean the run's prefix, so none starts near it."""
    return control.expiring(runtime.settings.objects.timeout)


class RunObjects(StateStore):
    """The Harness state store of one attempt: each value it saves becomes an object of the attempt."""

    def __init__(self, runtime: Runtime, lease: Lease, control: AttemptControl) -> None:
        super().__init__(content_threshold=runtime.settings.worker.content_bytes)
        self.runtime, self.lease, self.control = runtime, lease, control

    async def save(self, data: bytes, kind: StoredKind) -> StoredRef:
        if near_deadline(self.runtime, self.control):
            raise LeaseLost()
        ref = await _publish(self.runtime, self.lease, _STORED_KINDS[kind], data)
        return StoredRef(key=ref.key, digest=ref.digest, size=ref.size)

    async def load(self, ref: StoredRef) -> bytes:
        return await load(self.runtime.objects, ref)


class Committed(_Frozen):
    """The pointers of the checkpoint a run holds, as its current attempt last committed or restored them."""

    state: StatePointer
    tail: TailPointer

    @classmethod
    def of(cls, run: RunRow) -> Committed | None:
        if run.checkpoint is None or run.tail is None:
            return None
        return cls(state=StatePointer.model_validate(run.checkpoint), tail=TailPointer.model_validate(run.tail))


class DisplayWrite(_Frozen):
    """The display objects one commit makes the run's: its tail, and the pages its catalog gains."""

    tail: TailPointer
    pages: tuple[PageRef, ...]
    search_terms: tuple[str, ...] | None = None
    # Transient publication bytes; callers retain them only after the pointer commits.
    tail_bytes: bytes | None = Field(default=None, exclude=True, repr=False)


async def _all(writes: Sequence[Awaitable[ObjectRef]]) -> list[ObjectRef]:
    """Finish every write before a failure can seal and reclaim the prefix: ordinary gather would let another write
    publish an orphan after that final scan had already completed."""
    results = await asyncio.gather(*writes, return_exceptions=True)
    refs: list[ObjectRef] = []
    for result in results:
        if isinstance(result, BaseException):
            raise result
        refs.append(result)
    return refs


def _display_writes(
    runtime: Runtime, lease: Lease, snapshot: Snapshot, tail_bytes: bytes, reused_tail: TailPointer | None
) -> list[Awaitable[ObjectRef]]:
    """Publish changed tail bytes and every new page; state is always written independently."""
    tail = [] if reused_tail is not None else [_publish(runtime, lease, "tail", tail_bytes)]
    return [*tail, *(_publish(runtime, lease, "pages", page.model_dump_json().encode()) for page in snapshot.pages)]


def _display_write(
    snapshot: Snapshot, refs: list[ObjectRef], tail_bytes: bytes, reused_tail: TailPointer | None
) -> DisplayWrite:
    if reused_tail is None:
        tail, *refs = refs
        reused_tail = TailPointer(
            key=tail.key,
            digest=tail.digest,
            size=tail.size,
            format=FORMAT,
            position=snapshot.tail.position,
            first=snapshot.tail.first,
            count=snapshot.tail.first + len(snapshot.tail.items) - 1,
            refs=snapshot.tail.refs,
        )
    return DisplayWrite(
        tail=reused_tail,
        tail_bytes=tail_bytes,
        pages=tuple(
            PageRef(
                key=ref.key,
                digest=ref.digest,
                size=ref.size,
                first=page.items[0].ordinal,
                last=page.items[-1].ordinal,
                refs=page.refs,
            )
            for ref, page in zip(refs, snapshot.pages, strict=True)
        ),
    )


async def _contents(
    runtime: Runtime, lease: Lease, snapshot: Snapshot, contents: Contents | None, control: AttemptControl | None
) -> Snapshot:
    contents = contents or Contents()

    async def write(data: bytes) -> ObjectRef:
        if control is not None and near_deadline(runtime, control):
            raise LeaseLost()
        return await _publish(runtime, lease, "display-contents", data)

    pages = []
    for page in snapshot.pages:
        items = [await contents.item(item, write) for item in page.items]
        pages.append(page.model_copy(update={"items": items, "refs": contents.dependencies(items)}))
    items = [await contents.item(item, write) for item in snapshot.tail.items]
    refs = contents.dependencies(items)
    continuation = snapshot.tail.continuation
    continuation_ref = None
    if continuation is not None:
        continuation_ref = await contents.value("continuation", "state", continuation.model_dump(mode="json"), write)
        if continuation_ref is not None:
            refs = (*refs, continuation_ref)
        continuation = live_continuation(continuation)
    tail = snapshot.tail.model_copy(
        update={
            "items": items,
            "refs": refs,
            "continuation": continuation,
            "continuation_ref": continuation_ref,
        }
    )
    return Snapshot(pages, tail)


async def publish_display(
    runtime: Runtime,
    lease: Lease,
    snapshot: Snapshot,
    *,
    contents: Contents | None = None,
    control: AttemptControl | None = None,
    previous_tail: TailPointer | None = None,
    previous_tail_bytes: bytes | None = None,
) -> DisplayWrite:
    """Write a display snapshot outside any session."""
    snapshot = await _contents(runtime, lease, snapshot, contents, control)
    tail_bytes = snapshot.tail.model_dump_json().encode()
    reused_tail = previous_tail if tail_bytes == previous_tail_bytes else None
    return _display_write(
        snapshot,
        await _all(_display_writes(runtime, lease, snapshot, tail_bytes, reused_tail)),
        tail_bytes,
        reused_tail,
    )


async def publish_checkpoint(
    runtime: Runtime,
    lease: Lease,
    state: RunState,
    snapshot: Snapshot,
    *,
    contents: Contents | None = None,
    control: AttemptControl | None = None,
    previous_tail: TailPointer | None = None,
    previous_tail_bytes: bytes | None = None,
) -> tuple[StatePointer, DisplayWrite]:
    """Write the checkpoint's objects outside any session; `commit` makes them the run's checkpoint."""
    snapshot = await _contents(runtime, lease, snapshot, contents, control)
    tail_bytes = snapshot.tail.model_dump_json().encode()
    reused_tail = previous_tail if tail_bytes == previous_tail_bytes else None
    written, *display = await _all(
        [
            _publish(runtime, lease, "state", state.to_json_bytes()),
            *_display_writes(runtime, lease, snapshot, tail_bytes, reused_tail),
        ]
    )
    pointer = StatePointer(
        key=written.key,
        digest=written.digest,
        size=written.size,
        format=FORMAT,
        seq=state.seq,
        attempt=state.attempt,
        refs=state.harness.refs,
    )
    return pointer, _display_write(snapshot, display, tail_bytes, reused_tail)


def record_display(session: AsyncSession, run: RunRow, display: DisplayWrite) -> None:
    """Make a written tail the run's and add its pages to the catalog, in the caller's fenced transaction."""
    run.tail = display.tail.model_dump(mode="json")
    if display.search_terms is not None:
        run.search_vector = vector(display.search_terms)
    session.add_all(
        RunItemPageRow(
            run_id=run.id,
            first_ordinal=page.first,
            organization_id=run.organization_id,
            workspace_id=run.workspace_id,
            last_ordinal=page.last,
            key=page.key,
            digest=page.digest,
            size=page.size,
            refs=[ref.model_dump(mode="json") for ref in page.refs],
        )
        for page in display.pages
    )


async def lock(session: AsyncSession, lease: Lease) -> tuple[ThreadRow, RunRow, AttemptRow, datetime]:
    """Keep the lease locks, without reloading immutable inputs unused by checkpoint/steer/seal writes."""
    return await lock_thread_lease(
        session,
        lease,
        thread_options=[
            defer(column, raiseload=True)
            for column in (
                ThreadRow.message_history,
                ThreadRow.execution,
                ThreadRow.mcp_headers,
                ThreadRow.subagent,
                ThreadRow.labels,
            )
        ],
        # Keep memory_mounts loaded: its server default makes eager_defaults fetch it again on UPDATE.
        run_options=[
            defer(column, raiseload=True)
            for column in (
                RunRow.revision_selection,
                RunRow.authority,
                RunRow.mcp_headers,
                RunRow.environment_mounts,
                RunRow.resume,
                RunRow.labels,
            )
        ],
    )


async def commit(
    session: AsyncSession,
    run: RunRow,
    attempt: AttemptRow,
    *,
    previous: Committed | None,
    state: StatePointer,
    display: DisplayWrite,
    memory_cursors: dict[str, str | None],
    consumed: Sequence[str],
    result_retention_seconds: int,
    usage: Sequence[UsageReport],
    at: datetime,
) -> Committed:
    """The checkpoint commit, in the caller's transaction under the thread → run → attempt lease locks: move the
    pointers to the published objects and add the published pages to the catalog.

    The transaction also stores the memory cursors the state's history was delivered, consumes the entries the
    state incorporated and ingests pending usage, so pointers, cursors, consumption and usage move together or
    not at all; it is the checkpoint's durability point. `previous` must still be the run's pointers: any other
    value means another writer moved them, which the lease predicate already rules out, but consuming input
    against the wrong state would break at-most-once incorporation. The caller stages reclamation in the same
    transaction; no object I/O runs here.
    """
    if Committed.of(run) != previous:
        raise LeaseLost()
    run.checkpoint = state.model_dump(mode="json")
    record_display(session, run, display)
    run.memory_cursors = memory_cursors
    await inbox.consume(
        session, run.id, consumed, checkpoint_seq=state.seq, at=at, result_retention_seconds=result_retention_seconds
    )
    await ingest(session, run, attempt, usage)
    return Committed(state=state, tail=display.tail)


CLEANUP: OutboxKind = "checkpoint_cleanup"


def retire(session: AsyncSession, run: RunRow, previous: Committed | None, committed: Committed) -> None:
    """Persist deletion of the objects the pointer change retired; keys never recur, so none is needed again."""
    if previous is None:
        return
    pairs: tuple[tuple[Pointer, Pointer], ...] = ((previous.state, committed.state), (previous.tail, committed.tail))
    keys: list[JsonValue] = [old.key for old, new in pairs if old.key != new.key]
    if keys:
        enqueue(
            session,
            organization_id=run.organization_id,
            workspace_id=run.workspace_id,
            kind=CLEANUP,
            target={"run_id": run.id},
            payload={"keys": keys},
        )


async def reclaim(session: AsyncSession, run: RunRow, *, before_attempt: int | None = None) -> None:
    """Stage an orphan scan of the run prefix at takeover or seal. It keeps what this transaction captures as the
    run's: its pointers, every value its checkpoint references and every page in its catalog.

    A takeover passes the new attempt's number and deletes only earlier attempts' objects: the new attempt may
    already have published objects that nothing names yet.
    """
    session.add_all(await prepare_reclaims(session, [(run, before_attempt)]))


async def prepare_reclaims(session: AsyncSession, takeovers: Sequence[tuple[RunRow, int | None]]) -> list[OutboxRow]:
    """Capture all takeover keep sets with one page-catalog read."""
    if not takeovers:
        return []
    pages: dict[str, list[str]] = {run.id: [] for run, _ in takeovers}
    for run_id, key, refs in await session.execute(
        select(RunItemPageRow.run_id, RunItemPageRow.key, RunItemPageRow.refs).where(RunItemPageRow.run_id.in_(pages))
    ):
        pages[run_id].append(key)
        pages[run_id].extend(ref["key"] for ref in refs)
    rows: list[OutboxRow] = []
    for run, before_attempt in takeovers:
        keep: list[JsonValue] = [pointer["key"] for pointer in (run.checkpoint, run.tail) if pointer]
        if run.checkpoint is not None:
            keep += [ref.key for ref in StatePointer.model_validate(run.checkpoint).refs]
        if run.tail is not None:
            keep += [ref.key for ref in TailPointer.model_validate(run.tail).refs]
        keep += pages[run.id]
        keep = list(dict.fromkeys(keep))
        rows.append(
            prepare(
                organization_id=run.organization_id,
                workspace_id=run.workspace_id,
                kind=CLEANUP,
                target={"run_id": run.id},
                payload={"keep": keep, "before_attempt": before_attempt, "after": None},
            )
        )
    return rows


async def clean(runtime: Runtime, claimed: Claim) -> None:
    """Deliver reclamation outside sessions within one total object I/O budget.

    Record completed and interrupted calls separately: a batch deadline is not
    evidence that an individual DeleteObject exceeded its own deadline.
    """
    assert claimed.organization_id is not None
    organization_id, run_id = claimed.organization_id, claimed.target["run_id"]
    objects = runtime.cleanup_objects if runtime.cleanup_objects is not None else runtime.objects
    payload = dict(claimed.payload)
    started = monotonic()
    stats: dict[str, Any] = dict(
        mode="keys" if "keys" in payload else "scan",
        phase="start",
        listed=0,
        considered=0,
        delete_started=0,
        delete_completed=0,
        delete_milliseconds=0.0,
        delete_max_milliseconds=0.0,
        list_milliseconds=0.0,
        progressed=False,
        complete=False,
        budget_expired=False,
        outcome="error",
    )
    scope = None

    async def delete(key: str) -> None:
        stats["phase"] = "delete"
        stats["delete_started"] += 1
        at = monotonic()
        try:
            await objects.delete(key)
            stats["delete_completed"] += 1
            stats["progressed"] = True
        finally:
            duration = (monotonic() - at) * 1000
            stats["delete_milliseconds"] += duration
            stats["delete_max_milliseconds"] = max(stats["delete_max_milliseconds"], duration)

    async def delete_explicit(key: str) -> None:
        stats["considered"] += 1
        await delete(key)

    try:
        if "keys" in payload:
            keys = payload["keys"]
            stats["listed"] = len(keys)
            with anyio.fail_after(runtime.settings.objects.timeout) as scope:
                if len(keys) == 1:
                    await delete_explicit(keys[0])
                elif keys:
                    async with asyncio.TaskGroup() as deletes:
                        for key in keys:
                            deletes.create_task(delete_explicit(key))
            stats["complete"] = True
            stats["phase"] = "settle"
            async with transaction(runtime.storage) as session:
                await settle(session, claimed, "delivered")
            stats["outcome"] = "delivered"
            return

        before, keep = payload["before_attempt"], set(payload["keep"])
        with anyio.move_on_after(runtime.settings.objects.timeout) as scope:
            stats["phase"] = "list"
            at = monotonic()
            try:
                keys = await objects.keys(run_prefix(organization_id, run_id), limit=1000, after=payload["after"])
            finally:
                stats["list_milliseconds"] = (monotonic() - at) * 1000
            stats["listed"] = len(keys)
            for key in keys:
                stats["considered"] += 1
                if key not in keep and (before is None or _attempt(key) < before):
                    await delete(key)
                payload["after"] = key
                stats["progressed"] = True
            stats["complete"] = len(keys) < 1000
        if not stats["complete"] and not stats["progressed"]:
            stats["outcome"] = "no_progress"
            raise TimeoutError("Checkpoint reclamation made no progress")
        stats["last_io_phase"] = stats["phase"]
        stats["phase"] = "settle"
        async with transaction(runtime.storage) as session:
            if (
                await settle(session, claimed, "delivered" if stats["complete"] else "deferred")
                and not stats["complete"]
            ):
                await session.execute(update(OutboxRow).where(OutboxRow.id == claimed.id).values(payload=payload))
        stats["outcome"] = "delivered" if stats["complete"] else "deferred"
    finally:
        stats["budget_expired"] = scope.cancel_called if scope is not None else False
        fields = dict(
            stats,
            outbox_id=claimed.id,
            timeout_seconds=runtime.settings.objects.timeout,
            duration_ms=(monotonic() - started) * 1000,
        )
        logger = get_logger(__name__)
        log = logger.warning if stats["outcome"] in ("error", "no_progress") or stats["budget_expired"] else logger.info
        log("Checkpoint cleanup observed", extra=fields)
