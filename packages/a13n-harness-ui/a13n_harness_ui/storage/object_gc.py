"""Bounded checkpoint collection from durable roots and two age observations."""

import asyncio
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import partial
from itertools import batched
from pathlib import Path
from stat import S_ISREG
from time import monotonic, time
from typing import Any, Literal

from a13n_logging import get_logger
from anyio import to_thread
from filelock import FileLock, Timeout
from pydantic import BaseModel, FiniteFloat, TypeAdapter
from sqlalchemy import func, select, text

from a13n_harness_ui.errors import ObjectIntegrityError
from a13n_harness_ui.restart_models import RestartBatch

from ._workers import settle_worker
from .continuations import ContinuationDisplayV2, ContinuationPayload, DisplayPayload
from .contracts import ReferencedContinuation, StoredChildCheckpoint
from .database import DatabaseSessions, short_session
from .display_index import DisplayIndex, live_sidecars
from .display_pages import DisplayContent, DisplayPage
from .models import ChildExecutionRecord, PlannedRestartRecord, ScheduleOccurrenceRecord, ThreadRecord
from .objects import OBJECT_GRACE_SECONDS, ImmutableObjectStore, ObjectKind, ObjectRef

_SWEEP_SECONDS = 30

# Unlink outer manifests before their payload families. Within the display
# chain, visit newer files first without opening any unreachable object.
_MANAGED = (
    ObjectKind.continuation,
    ObjectKind.child_checkpoint,
    ObjectKind.continuation_display,
    ObjectKind.continuation_state,
    ObjectKind.display_segment,
    ObjectKind.display_page,
    ObjectKind.display_content,
)
_LEAVES = {ObjectKind.continuation_state, ObjectKind.thread_initial_state, ObjectKind.run_composition}
_OBSERVATIONS = TypeAdapter(dict[str, tuple[int, FiniteFloat]])


class _SegmentEdges(BaseModel):
    display: dict[str, Any]
    previous: ObjectRef | None = None


@dataclass(frozen=True, slots=True)
class SweepResult:
    status: Literal["complete", "incomplete", "busy", "roots_changed", "bounded"] = "complete"
    roots: int = 0
    reachable: int = 0
    candidates: int = 0
    verified_reads: int = 0
    cache_hits: int = 0
    reclaimed: int = 0


def _snapshot_refs(rows: tuple[Any, ...]) -> Iterator[ObjectRef]:
    initial, selected, completion, children, outcomes, occurrences, restart, sidecars = rows
    for digest, _, _ in sidecars:
        yield ObjectRef(object_kind=ObjectKind.continuation_display, object_schema_version="1", logical_digest=digest)
    for kind, pairs in (
        (ObjectKind.thread_initial_state, initial),
        (ObjectKind.continuation, selected),
        (ObjectKind.continuation, completion),
        (ObjectKind.child_checkpoint, children),
        (ObjectKind.continuation_display, outcomes),
        (ObjectKind.continuation, occurrences),
    ):
        for version, digest in pairs:
            yield ObjectRef(object_kind=kind, object_schema_version=version, logical_digest=digest)
    if restart is not None:
        for item in RestartBatch.model_validate_json(restart).items:
            yield _require(
                item.checkpoint, ObjectKind.child_checkpoint if item.execution_id else ObjectKind.continuation
            )
            yield _require(item.composition, ObjectKind.run_composition)
            if item.parent_composition is not None:
                yield _require(item.parent_composition, ObjectKind.run_composition)


def _require(ref: ObjectRef, kind: ObjectKind) -> ObjectRef:
    if ref.object_kind != kind:
        raise ValueError("Unexpected checkpoint reference kind")
    return ref


async def _mutate[R, **P](operation: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    worker = asyncio.create_task(to_thread.run_sync(partial(operation, *args, **kwargs)))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        with suppress(Exception):
            await settle_worker(worker)
        raise


def _edge_key(ref: ObjectRef) -> str:
    return f"{ref.object_kind.value}:{ref.object_schema_version}:{ref.logical_digest}"


class CheckpointPruner:
    def __init__(
        self,
        sessions: DatabaseSessions,
        objects: ImmutableObjectStore,
        root: Path,
        *,
        unreferenced_grace_seconds: float = 3600,
        clock: Callable[[], float] = time,
    ) -> None:
        self._sessions = sessions
        self._objects = objects
        self._pass_lock = root / "objects.gc.pass.lock"
        self._ledger = root / "cache" / "gc-candidates.json"
        self._grace = unreferenced_grace_seconds
        self._clock = clock
        self._edges: dict[ObjectRef, tuple[tuple[int, int, int, int, int], tuple[ObjectRef, ...]]] = {}

    async def _roots(self) -> tuple[Any, ...]:
        async with short_session(self._sessions) as session:
            await session.execute(text("BEGIN"))
            initial, selected, completion, children, occurrences = set(), set(), set(), set(), set()
            for iv, initial_digest, sv, digest, done in await session.execute(
                select(
                    ThreadRecord.initial_state_schema_version,
                    ThreadRecord.initial_state_digest,
                    ThreadRecord.continuation_schema_version,
                    ThreadRecord.continuation_digest,
                    ThreadRecord.completion_digest,
                )
            ):
                initial.add((iv, initial_digest))
                if sv is not None or digest is not None:
                    selected.add((sv, digest))
                if done is not None:
                    completion.add(("1", done))
            for version, digest in await session.execute(
                select(
                    ChildExecutionRecord.selected_checkpoint_schema_version,
                    ChildExecutionRecord.selected_checkpoint_digest,
                )
            ):
                if version is not None or digest is not None:
                    children.add((version, digest))
            outcomes = set(
                (version, digest)
                for version, digest in await session.execute(
                    select(
                        func.json_extract(ChildExecutionRecord.outcome_json, "$.display.object_schema_version"),
                        func.json_extract(ChildExecutionRecord.outcome_json, "$.display.logical_digest"),
                    ).where(ChildExecutionRecord.outcome_json.is_not(None))
                )
            )
            for digest in await session.scalars(
                select(ScheduleOccurrenceRecord.continuation_digest).where(
                    ScheduleOccurrenceRecord.finished_at.is_(None),
                    ScheduleOccurrenceRecord.continuation_digest.is_not(None),
                )
            ):
                occurrences.add(("1", digest))
            restart = await session.scalar(select(PlannedRestartRecord.payload))
            sidecars = frozenset((await session.execute(live_sidecars())).tuples())
        return initial, selected, completion, children, outcomes, occurrences, restart, sidecars

    async def _changed_snapshot(
        self, snapshot: tuple[Any, ...], checked: dict[object, tuple[int, int]]
    ) -> tuple[Any, ...] | None:
        # data_version tracks commits from other connections; total_changes covers
        # writes through this pooled connection. Neither is comparable across handles.
        async with short_session(self._sessions) as session:
            connection = await session.connection()
            driver = (await connection.get_raw_connection()).driver_connection
            version, changes = (
                await session.execute(text("SELECT data_version, total_changes() FROM pragma_data_version"))
            ).one()
        stamp = (version, changes)
        if checked.get(driver) == stamp:
            return None
        # Sample before reading the snapshot: a concurrent commit must invalidate
        # the next check, even if the current read did not yet see it.
        current = await self._roots()
        if current != snapshot:
            return current
        checked[driver] = stamp
        return None

    def _mark(self, roots: set[ObjectRef], known: set[ObjectRef] | None = None) -> tuple[set[ObjectRef], int, int]:
        reachable = set() if known is None else known
        queue = deque(roots - reachable)
        reachable.update(queue)
        cache = {} if known is None else self._edges
        hits = reads = 0
        while queue:
            ref = queue.popleft()
            path = self._objects._path_for(ref)
            info = path.stat(follow_symlinks=False)
            if not S_ISREG(info.st_mode):
                raise ValueError("Checkpoint reference is not a regular file")
            if ref.object_kind in _LEAVES:
                continue
            identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            old = self._edges.get(ref)
            if old is not None and old[0] == identity:
                children = old[1]
                hits += 1
            else:
                children = self._read_edges(ref)
                reads += 1
            cache[ref] = identity, children
            for child in children:
                if child not in reachable:
                    reachable.add(child)
                    queue.append(child)
        self._edges = cache
        return reachable, reads, hits

    def _read_edges(self, ref: ObjectRef) -> tuple[ObjectRef, ...]:
        read = self._objects._read_model
        match ref.object_kind:
            case ObjectKind.continuation:
                data = read(ref, ContinuationPayload, None).root
                composition = _require(data.run_composition, ObjectKind.run_composition)
                if isinstance(data, ReferencedContinuation):
                    native = _require(data.native_state, ObjectKind.continuation_state)
                    return (
                        (composition, native)
                        if data.display is None
                        else (composition, native, _require(data.display, ObjectKind.continuation_display))
                    )
                return (composition,)
            case ObjectKind.child_checkpoint:
                child = read(ref, StoredChildCheckpoint, None)
                composition = _require(child.run_composition, ObjectKind.run_composition)
                edges = (composition,)
                if child.authority is not None:
                    edges += (_require(child.authority.parent_composition, ObjectKind.run_composition),)
                if child.display_ref is not None:
                    edges += (_require(child.display_ref, ObjectKind.continuation_display),)
                return edges
            case ObjectKind.continuation_display:
                display = read(ref, DisplayPayload, None).root
                if isinstance(display, ContinuationDisplayV2):
                    return display.dependencies()
                previous = display.archive.prefix
            case ObjectKind.display_content:
                read(ref, DisplayContent, None)
                return ()
            case ObjectKind.display_page:
                return read(ref, DisplayPage, None).dependencies()
            case ObjectKind.display_segment:
                payload = self._objects._read_ref(ref).payload
                previous = _SegmentEdges.model_validate(payload, strict=False).previous
            case _:
                raise ValueError("Unknown checkpoint edge kind")
        return () if previous is None else (_require(previous, ObjectKind.display_segment),)

    def _old_files(self, cutoff: float) -> list[tuple[ObjectRef, int]]:
        files = []
        for kind in _MANAGED:
            aged = []
            for ref in self._objects.reference_entries(kind):
                if ref is not None and ref.object_schema_version == "1":
                    with suppress(FileNotFoundError):
                        info = self._objects._path_for(ref).stat(follow_symlinks=False)
                        if S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                            aged.append((info.st_mtime_ns, ref.logical_digest, ref))
            files.extend((ref, stamp) for stamp, _, ref in sorted(aged, key=lambda item: item[:2], reverse=True))
        return files

    def _observe(self, candidates: list[tuple[ObjectRef, int]], now: float) -> list[tuple[ObjectRef, int]]:
        try:
            old = _OBSERVATIONS.validate_json(self._ledger.read_bytes())
        except (FileNotFoundError, ValueError):
            old = {}
        entries = {}
        eligible = []
        for ref, stamp in candidates:
            key = _edge_key(ref)
            prior = old.get(key)
            if prior is not None and prior[0] == stamp and 0 < prior[1] <= now:
                entries[key] = prior
                if now - prior[1] >= self._grace:
                    eligible.append((ref, stamp))
            else:
                entries[key] = (stamp, now)
        if entries != old:
            self._ledger.parent.mkdir(parents=True, exist_ok=True)
            stage = self._ledger.with_suffix(".tmp")
            try:
                stage.write_bytes(_OBSERVATIONS.dump_json(entries))
                stage.replace(self._ledger)
            finally:
                stage.unlink(missing_ok=True)
        return eligible

    def _observe_root_change(
        self,
        current: tuple[Any, ...],
        reachable: set[ObjectRef],
        candidates: list[tuple[ObjectRef, int]],
        now: float,
        report: SweepResult,
    ) -> SweepResult:
        # Follow only newly reachable edges, including shared payloads whose mtime did not change.
        try:
            self._mark(set(_snapshot_refs(current)), reachable)
        except (OSError, ValueError, ObjectIntegrityError):
            # An unverifiable graph cannot establish which observations remain valid.
            self._observe([], now)
            return replace(report, status="incomplete")
        self._observe([item for item in candidates if item[0] not in reachable], now)
        return replace(report, status="roots_changed")

    async def prune(self, *, limit: int | None = None) -> int:
        result = await self.sweep(limit=limit)
        if result.status == "incomplete":
            get_logger(__name__).warning("Checkpoint collection incomplete; totals unavailable")
        else:
            get_logger(__name__).info(
                "Checkpoint collection: %s, %d candidates, %d reclaimed",
                result.status,
                result.candidates,
                result.reclaimed,
            )
        return result.reclaimed

    async def sweep(self, *, limit: int | None = None, dry_run: bool = False) -> SweepResult:
        if limit is not None and limit <= 0 and not dry_run:
            return SweepResult(status="bounded")
        try:
            with FileLock(self._pass_lock, timeout=0):
                return await self._collect(limit, dry_run=dry_run)
        except Timeout:
            return SweepResult(status="busy")
        except (OSError, ValueError, ObjectIntegrityError):
            return SweepResult(status="incomplete")

    async def _collect(self, limit: int | None, *, dry_run: bool) -> SweepResult:
        now = self._clock()
        cutoff = now - OBJECT_GRACE_SECONDS
        old = await to_thread.run_sync(self._old_files, cutoff)
        if not old and not dry_run:
            await _mutate(self._observe, [], now)
            return SweepResult()
        snapshot = await self._roots()
        roots = set(_snapshot_refs(snapshot))
        try:
            reachable, reads, hits = await to_thread.run_sync(self._mark, roots)
        except (OSError, ValueError, ObjectIntegrityError):
            sidecars = snapshot[-1]
            if dry_run or not sidecars:
                raise
            # The durable graph must verify independently before a broken
            # disposable sidecar is blamed for a failed mark.
            await to_thread.run_sync(self._mark, set(_snapshot_refs((*snapshot[:-1], ()))))
            index = DisplayIndex(self._sessions)
            for digest, thread_id, source_id in sidecars:
                ref = ObjectRef(
                    object_kind=ObjectKind.continuation_display, object_schema_version="1", logical_digest=digest
                )
                try:
                    await to_thread.run_sync(self._mark, {ref})
                except (OSError, ValueError, ObjectIntegrityError):
                    await index.revoke_sidecar(thread_id, source_id, digest)
            return SweepResult(status="roots_changed")
        candidates = [item for item in old if item[0] not in reachable]
        report = SweepResult(
            roots=len(roots),
            reachable=len(reachable),
            candidates=len(candidates),
            verified_reads=reads,
            cache_hits=hits,
        )
        if dry_run:
            return report
        eligible = await _mutate(self._observe, candidates, now)
        if not eligible:
            if candidates and (current := await self._roots()) != snapshot:
                return await _mutate(self._observe_root_change, current, reachable, candidates, now, report)
            return report
        if limit is None:
            limit = len(eligible)
        deadline = monotonic() + _SWEEP_SECONDS
        reclaimed = 0
        checked: dict[object, tuple[int, int]] = {}
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="checkpoint-unlink") as helper:
            for batch in batched(eligible[:limit], 64, strict=False):
                if monotonic() >= deadline:
                    return replace(report, status="bounded", reclaimed=reclaimed)
                if (current := await self._changed_snapshot(snapshot, checked)) is not None:
                    return await _mutate(
                        self._observe_root_change,
                        current,
                        reachable,
                        candidates,
                        now,
                        replace(report, reclaimed=reclaimed),
                    )
                removed = await _mutate(self._objects.remove_gc_batch, batch, cutoff, helper)
                if removed is None:
                    return replace(report, status="busy", reclaimed=reclaimed)
                reclaimed += removed
        return replace(report, status="bounded" if len(eligible) > limit else "complete", reclaimed=reclaimed)
